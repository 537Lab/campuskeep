"""Large file activity cannot trigger irrelevant AI/PDF input preparation."""
import sys
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from ai_organizer import Organizer,CACHE_KEY
from workbench_store import Store

class LargeLibraryProjection(unittest.TestCase):
    def test_files_are_excluded_and_empty_summary_cache_does_not_prepare_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            wb=type('WB',(),{'root':Path(folder),'store':Store(folder),'lock':threading.RLock()})()
            organizer=Organizer(wb)
            view={'tasks':[{'key':'course_1/assignments/7'}],
                  'news_timeline':[{'key':f'course_1/files/{n}'} for n in range(1,2201)]}
            with patch.object(organizer,'prepare',side_effect=AssertionError('Unrequested source or PDF read')):
                answer=organizer.project(view)
            self.assertEqual(len(answer['news_timeline']),2200)
            self.assertTrue(all(row['ai_summary']['status']=='disabled' for row in answer['news_timeline']))
    def test_saved_source_summary_still_uses_evidence_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            wb=type('WB',(),{'root':Path(folder),'store':Store(folder),'lock':threading.RLock()})()
            key='course_1/assignments/7';wb.store.set_setting(CACHE_KEY,{'identity':{'key':key,'status':'ready'}})
            organizer=Organizer(wb)
            with patch.object(organizer,'cached',return_value={'status':'ready','evidence_checked':True}) as cached:
                answer=organizer.project({'tasks':[{'key':key}]})
            cached.assert_called_once();self.assertTrue(answer['tasks'][0]['ai_summary']['evidence_checked'])

if __name__=='__main__':unittest.main()
