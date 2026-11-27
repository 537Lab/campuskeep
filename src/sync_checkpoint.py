"""Resume only fully checked course/group units, within a bounded freshness window."""
import datetime as dt, hashlib, json, os, tempfile
from pathlib import Path

class Checkpoint:
    def __init__(self, root, run_id, max_age_seconds=7200, clock=None):
        self.path=Path(root)/'SYNC_CHECKPOINT.json'
        self.clock=clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.max_age=max_age_seconds; self.run_id=run_id; self.reused=0
        try:
            self.data=json.loads(self.path.read_text(encoding="utf-8"))
            age=(self.clock()-dt.datetime.fromisoformat(self.data['started_at'])).total_seconds()
            if self.data.get('schema')!=1 or self.data.get('state')=='complete' or not 0<=age<self.max_age: raise ValueError()
            if not isinstance(self.data.get('scopes'),dict): raise ValueError()
            if not isinstance(self.data.get('runs'),list) or not all(isinstance(r,str) for r in self.data['runs']): raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            self.data={'schema':1,'started_at':self.clock().isoformat(),'state':'collecting','scopes':{},'runs':[]}
        if run_id not in self.data['runs']: self.data['runs'].append(run_id)
        self.save()
    @staticmethod
    def signature(metadata):
        return hashlib.sha256(json.dumps(metadata,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    def reuse(self, scope, metadata):
        entry=self.data['scopes'].get(scope)
        try:
            if entry and entry.get('signature')==self.signature(metadata):
                age=(self.clock()-dt.datetime.fromisoformat(entry['completed_at'])).total_seconds()
                if not isinstance(entry['errors'],list) or any(len(e)!=3 or e[2] not in ('HTTP_403','HTTP_404') for e in entry['errors']):return None
                if 0<=age<self.max_age:
                    self.reused+=1
                    return entry
        except (KeyError,ValueError,TypeError,AttributeError):return None
        return None
    def invalidate(self, scope):
        if self.data['scopes'].pop(scope,None) is not None:self.save()
    def complete_scope(self, scope, metadata, errors):
        # Failed/partial responses never become reusable checkpoints.
        if any(e[2] not in ('HTTP_403','HTTP_404') for e in errors):
            self.invalidate(scope); return
        self.data['scopes'][scope]={'signature':self.signature(metadata),'completed_at':self.clock().isoformat(),
                                   'errors':[list(e) for e in errors],'run_id':self.run_id}
        self.save()
    def finish(self):
        self.data['state']='complete'; self.save()
    def save(self):
        fd,tmp=tempfile.mkstemp(prefix=self.path.name+'.',dir=self.path.parent)
        try:
            with os.fdopen(fd,'w') as f: json.dump(self.data,f,ensure_ascii=False)
            os.replace(tmp,self.path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
