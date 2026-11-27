"""Direct task attachment path; real Catalog association and offline transfer.

Synthetic source proof and student projection remain fixture inputs, not a full
requester or Canvas proof chain. Nothing reads a user's config or databases.
"""
import copy
import json
import os
from pathlib import Path
import sys

if __name__ == '__main__':
    root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=True)
    config=root/'synthetic-config.json'
    config.write_text(json.dumps({'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_root':str(root)}))
    os.environ['CAMPUSKEEP_CONFIG']=str(config)

from key_transition_fixture import KeyTransitionFixture,fixture,Catalog


class DetailAttachmentFixture(KeyTransitionFixture):
    def state(self):
        value=super().state()
        catalog=Catalog(self.root,'https://canvas.invalid')
        for task in value['tasks']:
            key=task['key']
            if key not in catalog.source_bindings:continue
            digest,seen=catalog.source_bindings[key]
            # Same provenance fields consumed by the real Catalog association.
            item=dict(task,source_object_hash=digest,source_last_seen=seen)
            if (self.root/'attachment-binding-unavailable').exists():item['source_object_hash']='unconfirmed'
            task['local_files']=catalog.association(key,item)
            task['work_entry']['attachments']=copy.deepcopy(task['local_files'])
        return value


fixture.AstraFixture=DetailAttachmentFixture
if __name__ == '__main__':fixture.serve(sys.argv[1])
