"""Rebuild/readability-check/publish existing Canvas snapshots without re-fetching Canvas."""
import json
from sync import atomic,packed,now,cloud_adapter,Failure,notify
from power_state import Deferred,schedule_state

def republish(cfg,root):
    from study_health import notify_readability
    from study_reader import build
    try:
        result=json.loads((root/'RUN_RESULT.json').read_text(encoding="utf-8"))
        if result.get('status')=='running':raise Failure('canvas_snapshot_not_finalized_run_sync_first')
        adapter=cloud_adapter(cfg['cloud_adapter']);state=adapter.publish(root)
        if state not in ('remote_check_passed','disabled','local_mirror_written_remote_unverified'):
            raise Failure('cloud_remote_unverified')
        readiness=json.loads((root/'assistant_shared/READABILITY_STATUS.json').read_text(encoding="utf-8"))
        # Preserve the original Canvas completion/observation times and errors.
        result['status']=result['status'].split(';')[0]
        if readiness.get('status')=='attention_required':result['status']+='; reading_failure'
        previous_refresh=result.get('last_cloud_refresh_at')
        result.pop('final_status_publication',None)
        result['last_cloud_refresh_at']=now()
        result['cloud']={k:cfg['cloud_adapter'].get(k) for k in ['type','remote']}
        result['cloud_state_file']='CLOUD_RESULT.json'
        result['readability']={k:readiness.get(k) for k in ['status','generated_at','deck_count','indexed_count','derived_pdf_count']}
        atomic(root/'RUN_RESULT.json',packed(result));atomic(root/'LAST_COMPLETED_RUN.json',packed(result))
        try:adapter.finalize(root)
        except Exception as error:
            deferred=isinstance(error,Deferred)
            result['status']+='; cloud_deferred' if deferred else '; cloud_failure'
            result['final_status_publication']='deferred' if deferred else 'failed'
            if previous_refresh is None:result.pop('last_cloud_refresh_at',None)
            else:result['last_cloud_refresh_at']=previous_refresh
            atomic(root/'RUN_RESULT.json',packed(result));atomic(root/'LAST_COMPLETED_RUN.json',packed(result))
            if not deferred:
                cloud_status=str(error) if isinstance(error,Failure) and str(error) in ('unsafe_existing_cloud_mirror','cloud_remote_safety_check_failed') else 'final_status_publication_failed'
                atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':cloud_status}))
            raise
        atomic(root/'CLOUD_REFRESH_RESULT.json',packed({'at':now(),'status':'verified' if state=='remote_check_passed' else state,'canvas_source_started_at':result.get('started_at'),'canvas_source_finished_at':result.get('at'),'readability':result['readability']}))
        notify_readability(root,notify);build(root)
        schedule_state(root,'idle')
        print('cloud_refreshed_canvas_times_preserved')
        return 0 if readiness.get('status')=='ready' else 1
    except Deferred as error:
        atomic(root/'CLOUD_REFRESH_RESULT.json',packed({'at':now(),'status':'deferred','reason':str(error)}))
        atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'deferred','reason':str(error)}))
        schedule_state(root,'waiting_for_open_lid',str(error))
        print('cloud_refresh_deferred: '+str(error));return 0
    except Exception as error:
        reason=str(error) if isinstance(error,Failure) else type(error).__name__
        atomic(root/'CLOUD_REFRESH_RESULT.json',packed({'at':now(),'status':'failed','reason':reason}))
        schedule_state(root,'retry_scheduled',reason)
        notify('GPT 资料重新发布失败，原始 Canvas 副本保留。查看 CLOUD_REFRESH_RESULT.json。',root)
        print('cloud_refresh_failed: '+reason);return 1
