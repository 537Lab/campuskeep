"""Bounded health messages with durable history; never persist exception payloads."""
import datetime as dt,json,os,tempfile
from pathlib import Path

def atomic(p,value):
    fd,tmp=tempfile.mkstemp(prefix=p.name+'.',suffix='.tmp',dir=p.parent)
    try:
        with os.fdopen(fd,'w') as f:json.dump(value,f,ensure_ascii=False)
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def notify_result(root,status,errors,important,send,reason=None,change_fingerprint=None):
    root=Path(root);now=dt.datetime.now().astimezone();limits=[x for x in errors if x[2] in ('HTTP_403','HTTP_404')];faults=[x for x in errors if x[2] not in ('HTTP_403','HTTP_404')]
    if status=='deferred':
        # Ordinary lid/sleep events should not wake or alarm the user. Retain
        # prior fault fingerprints so a pause does not erase real failure state.
        with open(root/'HEALTH_HISTORY.jsonl','a') as f:
            f.write(json.dumps({'at':now.isoformat(),'status':status,'reason':reason,'notified':False,'message':'合盖/睡眠暂停，开盖后继续，原始数据保留。'},ensure_ascii=False)+'\n')
        return
    cloud='cloud_' in status
    try:cloudstate=json.loads((root/'CLOUD_RESULT.json').read_text(encoding="utf-8")).get('status','unknown')
    except (OSError,ValueError):cloudstate='unknown'
    if status=='failed':
        cause='凭证无法读取，请登录并检查钥匙串' if reason and 'keychain' in reason else '同步中断/超时；保留旧资料，下一定时轮次重试'
        if reason in ('network_unavailable_after_retries','profile_network_error'):cause='网络连续失败，已停止本轮重复请求；保留旧资料并安排重试'
        elif reason=='run_budget_exceeded_retry_scheduled':cause='本轮跨越休眠或运行超时，已安排重试；旧资料保留'
        elif reason=='profile_HTTP_401':cause='Canvas 授权被拒绝(401)，请检查 token 是否失效'
        message=cause+'。打开 CampusKeep 的同步健康页。'
    elif cloud or faults:
        details=[]
        if cloud:details.append('云盘最终状态写入失败，请核对资料校验时间' if cloudstate in ('status_publication_failed','final_status_publication_failed') else '云盘上传/校验未完成')
        if faults:details.append(str(len(faults))+'项 Canvas 网络或接口错误')
        message='；'.join(details)+'。检查网络/代理，下一轮重试；详见 CampusKeep 的同步健康页。'
    elif limits:message='资料已更新；'+str(len(limits))+'项 Canvas 接口不可访问(403/404)，具体原因未获 API 确认。详见 CampusKeep 的同步健康页。'
    else:message='同步已恢复，资料和云盘校验正常。'
    marker=root/'HEALTH_NOTICE_STATE.json'
    try:prior=json.loads(marker.read_text(encoding="utf-8"))
    except (OSError,ValueError):prior={}
    fingerprint=sorted([list(x) for x in limits]);limited_only=bool(limits) and not cloud and not faults and status!='failed'
    repeated=limited_only and prior.get('limits')==fingerprint and prior.get('last_status')==status and prior.get('health_notice_accepted',False)
    needs=status=='failed' or cloud or faults or (limits and not repeated) or (not limits and prior.get('last_status') not in (None,'success'))
    fault_fingerprint=[status,reason,cloudstate if cloud else None,sorted({e[2] for e in faults})]
    recent_fault=False
    try:recent_fault=(now-dt.datetime.fromisoformat(prior['fault_notified_at'])).total_seconds()<7200
    except (KeyError,ValueError,TypeError):pass
    repeated_fault=bool(status=='failed' or cloud or faults) and recent_fault and prior.get('fault_fingerprint')==fault_fingerprint and prior.get('health_notice_accepted',False)
    needs=needs and not repeated_fault
    delivered=[]
    if needs:delivered.append(bool(send(message,root)))
    repeated_changes=bool(important and change_fingerprint and prior.get('change_fingerprint')==change_fingerprint and prior.get('change_notice_accepted'))
    change_accepted=prior.get('change_notice_accepted',False)
    if important and not repeated_changes:
        change_accepted=bool(send('课程有新公告/文件/作业或分组变化，请打开 CampusKeep 的最近变化。',root));delivered.append(change_accepted)
    event={'at':now.isoformat(),'status':status,'reason':reason,'permission_limits':len(limits),'other_errors':len(faults),'cloud_status':cloudstate,'message':message,'notified':bool(delivered),'command_results':delivered,'important_changes':bool(important),'unchanged_limits_notice_suppressed':repeated,'repeated_fault_notice_suppressed':repeated_fault,'repeated_changes_notice_suppressed':repeated_changes}
    with open(root/'HEALTH_HISTORY.jsonl','a') as f:f.write(json.dumps(event,ensure_ascii=False)+'\n')
    atomic(marker,{'limited_day':now.date().isoformat() if limited_only else None,'limits':fingerprint,'last_status':status,'health_notice_accepted':delivered[0] if needs else prior.get('health_notice_accepted',False),'fault_fingerprint':fault_fingerprint,'fault_notified_at':now.isoformat() if needs and (faults or cloud or status=='failed') and delivered[0] else prior.get('fault_notified_at'),'change_fingerprint':change_fingerprint if important else prior.get('change_fingerprint'),'change_notice_accepted':change_accepted})


def notify_readability(root,send):
    root=Path(root)
    try:state=json.loads((root/'assistant_shared/READABILITY_STATUS.json').read_text(encoding="utf-8"))
    except (OSError,ValueError):return
    marker=root/'READABILITY_NOTICE_STATE.json'
    try:prior=json.loads(marker.read_text(encoding="utf-8"))
    except (OSError,ValueError):prior={}
    day=dt.datetime.now().astimezone().date().isoformat()
    faults=sorted((e['key'],e['status'],e.get('error')) for e in state.get('failures',[]))
    signature=json.dumps(faults,sort_keys=True)
    changed=prior.get('signature')!=signature
    due=changed or prior.get('day')!=day or not prior.get('accepted',False)
    accepted=prior.get('accepted',False)
    if faults and due:
        accepted=bool(send(str(len(faults))+' 份课件转换/索引失败，原件仍保留；详见 GPT 入口的 READABILITY_STATUS。',root))
    elif changed and not faults and prior.get('has_failures'):
        accepted=bool(send('课件转换/索引已恢复，GPT 可读取最新阅读副本。',root))
    atomic(marker,{'day':day,'signature':signature,'has_failures':bool(faults),'accepted':accepted,'generated_at':state.get('generated_at')})
