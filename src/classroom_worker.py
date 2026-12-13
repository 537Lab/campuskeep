"""One explicitly selected recording, processed by the optional local engine."""
import datetime,hashlib,json,os,sys
from platform_compat import lock_file
from pathlib import Path
from workbench_store import Store,load
from classroom_library import Library
from power_state import ensure_awake,Deferred
import transcribe as engine

def run(root,recordings,sid):
    store=Store(root);row=Library(root,recordings,store).get(sid)
    with (Path(root)/'classroom.lock').open('a') as lock:
        try:lock_file(lock,exclusive=True,nonblocking=True)
        except (BlockingIOError,OSError):raise Deferred('another_transcription_running')
        ensure_awake(force=True)
        source=Path(row['source']);before=engine.digest(source);course=source.parent.parent
        if before!=row['source_sha256']:raise RuntimeError('source_changed')
        if row['status']=='transcribed' and row.get('source_sha256')==before:return {'status':'already_transcribed'}
        settings=load(course/'词表/配置.json',{'language':None,'prompt_file':'Initial_Prompt.txt'})
        prompt_path=course/'词表'/settings.get('prompt_file','Initial_Prompt.txt')
        prompt=prompt_path.read_text(encoding='utf-8').strip() if prompt_path.exists() else ''
        output=course/'02_转写'/(source.stem+'_'+before[:8])
        if (output/'暂停.json').exists():raise Deferred('user_paused')
        config_id=hashlib.sha256((prompt+str(settings.get('language'))+'offline-engine-v1').encode()).hexdigest()[:8]
        attempt=output/('run_'+config_id);attempt.mkdir(parents=True,exist_ok=True)
        os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',BUZZ_DISABLE_TELEMETRY='1')
        (attempt/'使用的词表.txt').write_text(prompt+'\n',encoding='utf-8')
        srts,duration=engine.transcribe(source,attempt,prompt,settings.get('language'),dict(os.environ))
        ensure_awake(force=True)
        if (output/'暂停.json').exists():raise Deferred('user_paused')
        checks=[engine.check_srt(p) for p in srts]
        if engine.digest(source)!=before:raise RuntimeError('source_changed')
        manifest=load(attempt/'engine_manifest.json',{})
        info={'source':str(source),'source_sha256':before,'engine':manifest.get('engine','offline_transcriber'),'language':settings.get('language') or 'auto','prompt_file':str(prompt_path),'completed_at':datetime.datetime.now().astimezone().isoformat(),'srt_files':[str(p.relative_to(output)) for p in srts],'checks':checks,'quality':'原始机器转写，非人工校对稿','audio_duration_seconds':duration}
        tmp=output/'完成.tmp.json';tmp.write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(output/'完成.json')
        return {'status':'transcribed','duration':duration}
if __name__=='__main__':
    try:print(json.dumps(run(*sys.argv[1:]),ensure_ascii=False))
    except Deferred as e:print(json.dumps({'status':'deferred','reason':str(e)}));sys.exit(77 if str(e)=='user_paused' else 75)
    except Exception as e:print(json.dumps({'status':'failed','reason':type(e).__name__}));sys.exit(1)
