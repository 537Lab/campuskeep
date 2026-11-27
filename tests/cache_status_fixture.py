"""Real Catalog unsafe/ambiguous/missing states, isolated synthetic inputs only."""
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=True)
    config=root/'synthetic-config.json'
    config.write_text(json.dumps({'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_root':str(root)}))
    os.environ['CAMPUSKEEP_CONFIG']=str(config)

from interrupted_download_fixture import InterruptedFixture,fixture,RawStore,Catalog,version,PDF


class CacheStatusFixture(InterruptedFixture):
    def __init__(self,data):
        super().__init__(data)
        self.cache_control=self.root/'cache-status-control.json'
        self.last_cache_control=None
        self.set_cache_mode(sys.argv[2] if len(sys.argv)>2 else 'clear')

    def set_cache_mode(self,mode):
        if mode not in ('unsafe','ambiguous','missing','clear'):raise ValueError('invalid synthetic cache mode')
        meta=self.metadata['9099'];revision=version(meta)
        raw=RawStore(self.root)
        raw.db.execute("DELETE FROM downloads WHERE scope=? AND id=?",('course_4','9099'))
        raw.db.execute("DELETE FROM objects WHERE scope=? AND kind=? AND id=?",('course_4','module_file_9099','9099'))
        raw.db.commit()
        expected={'unsafe':'UNSAFE_PATH','ambiguous':'AMBIGUOUS','missing':'MISSING_LOCAL','clear':'VERSION_NOT_DOWNLOADED'}[mode]
        if mode in ('unsafe','missing'):
            path=self.root/('courses/course_5/files' if mode=='unsafe' else 'courses/course_4/files')/'9099'/revision/meta['filename']
            if mode=='unsafe':path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(PDF)
            elif path.exists():path.unlink()
            raw.db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',('course_4','9099',revision,str(path),hashlib.sha256(PDF).hexdigest()))
            raw.db.commit()
        elif mode=='ambiguous':
            raw.ingest('course_4','module_file_9099',[dict(meta,display_name='【合成】冲突名称.pdf')],
                       'synthetic-conflict',observed_at='2026-10-29T12:00:00Z',complete=False)
        raw.db.close()
        entry=next(f for f in Catalog(self.root,'https://canvas.invalid').entries if f['key']==self.target)
        assert entry['status']==expected,(entry['status'],expected)
        self.cache_mode=mode

    def controls(self):
        if hasattr(self,'cache_control') and self.cache_control.exists():
            value=json.loads(self.cache_control.read_text())
            if value!=self.last_cache_control:
                self.last_cache_control=value
                self.set_cache_mode(value['mode'])
        return super().controls()

    def state(self):
        value=super().state()
        value['_qa_cache']={'mode':self.cache_mode}
        return value


fixture.AstraFixture=CacheStatusFixture
if __name__=='__main__':fixture.serve(sys.argv[1])
