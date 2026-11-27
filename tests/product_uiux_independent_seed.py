"""Only modify synthetic fixture created by guarded flow bridge, never real data."""
import datetime as dt,hashlib,json,sqlite3,sys
from pathlib import Path
root=Path(sys.argv[1]);assert root.parent==Path('/private/tmp') and root.name.startswith('campuskeep-flow-browser-independent-')
p=root/'data/assistant_shared/STUDY_INDEX.json';index=json.loads(p.read_text())
# Fixed date requested by user. Browser uses Shanghai timezone, retaining authority false.
tonight='2026-10-09T23:59:00+08:00'
with sqlite3.connect(root/'data/history.sqlite3') as db:
 for item in index['items']:
  if item['key']=='course_1/assignments/10':
   body=json.loads(db.execute("SELECT body FROM objects WHERE scope='course_1' AND kind='assignments' AND id='10'").fetchone()[0]);body.update(due_at=tonight,name='今晚参考截止 · October 9 cached assignment')
   encoded=json.dumps(body,ensure_ascii=False,sort_keys=True);digest=hashlib.sha256(encoded.encode()).hexdigest();db.execute("UPDATE objects SET body=?,hash=? WHERE scope='course_1' AND kind='assignments' AND id='10'",(encoded,digest));item.update(due_at=tonight,title=body['name'],source_object_hash=digest)
p.write_text(json.dumps(index,ensure_ascii=False))
with sqlite3.connect(root/'data/history.sqlite3') as db:
 for at,before,after in [('2026-10-09T10:00:00+08:00','2026-10-09T20:00:00+08:00','2026-10-09T22:00:00+08:00'),('2026-10-09T11:00:00+08:00','2026-10-09T22:00:00+08:00',tonight)]:
  db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',(at,'course_1','assignments','10','updated',json.dumps({'id':10,'name':'今晚参考截止','due_at':before}),json.dumps({'id':10,'name':'今晚参考截止','due_at':after})))
