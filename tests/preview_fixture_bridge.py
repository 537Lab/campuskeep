"""Persistent stdin JSON bridge; all fixtures disposable and credentials mocked."""
import json
from pathlib import Path
import sys
import tempfile
from preview_fixture import PreviewFixture
repo=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='campuskeep-ui-preview-',dir='/private/tmp') as temporary:
    fixture=PreviewFixture(repo,temporary)
    for line in sys.stdin:
        try:
            request=json.loads(line);method=request['method'];payload=request.get('payload')
            if method=='init':result={'root':temporary,'state':fixture.state()}
            elif method=='state':result=fixture.state()
            elif method=='settings':result=fixture.settings()
            elif method=='preferences':result=fixture.preferences(payload)
            elif method=='integration':result=fixture.integrations.save(payload) if payload is not None else fixture.integrations.snapshot()
            elif method=='credential':result=fixture.credential(payload)
            elif method=='action':result=fixture.action(payload)
            elif method=='calls':result=fixture.calls
            elif method=='raw':result={'task_states':fixture.store.task_states(),'config':json.loads(fixture.config.read_text()),'translation':json.loads(fixture.integrations.translation.read_text()) if fixture.integrations.translation.exists() else None,'credential_presence':fixture.credentials}
            elif method=='mutate-config':
                record=json.loads(fixture.config.read_text());record['canvas_budget_seconds']=1000;fixture.config.write_text(json.dumps(record));result={'mutated':True}
            else:raise ValueError('preview_method_unavailable')
            print(json.dumps(result,ensure_ascii=False),flush=True)
        except (ValueError,OSError,KeyError,TypeError) as error:
            label=str(error) if isinstance(error,ValueError) and str(error).startswith(('integration_','credential_','preview_')) else 'preview_operation_unavailable'
            print(json.dumps({'error':label}),flush=True)
