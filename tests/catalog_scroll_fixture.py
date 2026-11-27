"""Deterministic transient Catalog UNAVAILABLE, actual Catalog on READY."""
import json,os,sys
from pathlib import Path
R=Path(__file__).resolve().parents[1]
if __name__=='__main__':
 p=Path(sys.argv[1]).resolve();p.mkdir(parents=True,mode=0o700);c=p/'synthetic-config.json';c.write_text(json.dumps({'canvas_url':'https://canvas.invalid','data_root':str(p),'timezone':'Asia/Hong_Kong'}));os.environ['CAMPUSKEEP_CONFIG']=str(c)
from key_transition_fixture import KeyTransitionFixture,fixture
class ScrollFixture(KeyTransitionFixture):
 def state(self):
  value=super().state();phase=self.root/'catalog-phase.json'
  if phase.exists() and json.loads(phase.read_text())=='unavailable':value['local_files']={'status':'UNAVAILABLE','entries':[],'folders':[],'note':'【合成】目录暂不可安全读取，不表示没有文件。'}
  if phase.exists() and json.loads(phase.read_text())=='short-ready':value['local_files']['entries']=value['local_files']['entries'][:20]
  return value
fixture.AstraFixture=ScrollFixture
if __name__=='__main__':fixture.serve(sys.argv[1])
