"""One bounded mock HTTP E2E through C1 admission, P2a and real Workbench."""
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO/'src'), str(REPO/'tools')]
from run_rc2_live import create_authorization
from rc2_multicourse import LiveMulticourseSession
from desktop_sync import DesktopSync
from workbench_server import Workbench
from sync import Store
import c1_live


class BoundedProductFlow(unittest.TestCase):
    def test_once_complete_mock_chain(self):
        with tempfile.TemporaryDirectory() as temp:
            outer=Path(temp).resolve();parent=outer/'attempt';parent.mkdir(mode=0o700)
            control=outer/'control';control.mkdir(mode=0o700)
            product=parent/'product';product.mkdir(mode=0o700);(product/'data').mkdir(mode=0o700)
            cfg=product/'config.json';cfg.write_text(json.dumps({'canvas_url':'https://canvas.cityu.edu.hk','data_root':str(product/'data'),'rc_offline':True,'rc2_desktop':True}));cfg.chmod(0o600)
            formal=outer/'formal';formal.mkdir();source=outer/'source.json';source.write_text(json.dumps({'canvas_url':'https://canvas.cityu.edu.hk','data_root':str(formal)}));source.chmod(0o600)
            auth,binding,plan,sha=create_authorization(parent,product,control,source)
            calls=[]
            class Response(io.BytesIO):
                status=200
                def __init__(self,url,data,link=''):
                    super().__init__(json.dumps(data).encode());self.url=url;self.headers={'Link':link}
                def geturl(self):return self.url
            class Opener:
                def open(self,request,timeout):
                    url=request.full_url;calls.append(url)
                    self.assert_get=request.get_method()=='GET' and request.data is None and timeout==10
                    path=urlsplit(url).path;page=int(parse_qs(urlsplit(url).query).get('page',['1'])[0]);link=f'<{url}&page=2>; rel="next"' if page==1 and 'profile' not in path else ''
                    if 'profile' in path:return Response(url,{'id':4242})
                    if path=='/api/v1/courses':return Response(url,[{'id':cid,'name':f'Real structure {cid}','course_code':f'TEST{cid}','enrollments':[{'type':'student','enrollment_state':'active'}]} for cid in ([991] if page==1 else [992])],link)
                    cid=int(path.split('/')[4]);oid=cid*10+page
                    row={'id':oid,'course_id':cid,'html_url':f'https://canvas.cityu.edu.hk/courses/{cid}/'+('assignments/' if 'assignments' in path else 'discussion_topics/')+str(oid)}
                    if 'assignments' in path:row.update(name=f'Task {oid}',description='<p>Submit a PDF report.</p>',due_at=f'2026-11-{page:02d}T10:00:00Z')
                    else:row.update(title=f'Notice {oid}',message='<p>Read this announcement.</p>',posted_at=f'2026-10-{page+10:02d}T02:00:00Z')
                    return Response(url,[row],link)
            opener=Opener()
            with patch.dict(os.environ,CAMPUSKEEP_CONFIG=str(cfg)),patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')),patch.object(c1_live,'build_opener',return_value=opener),patch.object(c1_live.credentials,'read',return_value='synthetic-only'),patch.object(c1_live.credentials,'inspect_credential',return_value={'status':'present','account':auth.credential_account}):
                session=LiveMulticourseSession(auth,binding,plan,sha).admit()
                choices=session.discover();self.assertEqual([c['id'] for c in choices],[991,992]);self.assertEqual(len(calls),3)
                self.assertFalse(any('/assignments' in u or 'discussion_topics' in u for u in calls))
                with self.assertRaises(Exception):session.collect(None)
                session.confirm([991,992])
                wb=Workbench(product/'data',product/'recordings','missing-helper');wb.recordings_snapshot=lambda:{'rows':[],'error':None,'state':'disabled'}
                store=Store(product/'data');store.db.close()
                # Personal data exists before collection, not rebuilt from Canvas.
                wb.action({'action':'add_task','title':'My own plan','course':'Personal','note':'retain me'})
                desktop=DesktopSync(wb);summary=session.collect(desktop)
                self.assertEqual(summary['requests'],20);self.assertEqual(summary['round_changes'][1],0)
                self.assertEqual(summary['assignments'],4);self.assertEqual(summary['announcements'],4)
                view=wb.overview();self.assertEqual(len(view['courses']),2);self.assertEqual(len(view['announcements']),4)
                self.assertTrue(all(not c['test_data'] for c in view['courses']))
                self.assertEqual(len(view['tasks']),5)
                reopened=Workbench(product/'data',product/'recordings','missing-helper')
                self.assertTrue(any(t['title']=='My own plan' for t in reopened.store.tasks()))
                self.assertEqual(json.loads((product/'data/SYNC_CHECKPOINT.json').read_text())['state'],'complete')
                self.assertTrue(opener.assert_get)
                self.assertEqual(session.ledger.execute('SELECT count(*) FROM requests').fetchone()[0],20)
                session.close()
                self.assertEqual(len(calls),20)


if __name__=='__main__':unittest.main()
