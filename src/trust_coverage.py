"""Pure local coverage presentation. Endpoint access never proves item truth."""
import datetime as dt

LABELS = {'OK': '可读取 · 本轮有观察', 'PARTIAL': '部分可用 · 需核对',
          'UNAVAILABLE': '本次无法读取', 'STALE': '历史记录 · 需刷新', 'UNKNOWN': '未确认'}


def impact(endpoint):
    if endpoint.startswith(('assignment_', 'assignments', 'submission_')):
        return '作业、提交与成绩', '逐项提交以 Canvas 来源确认为准；课程日期仍需核对个人/section/group 适用性。'
    if endpoint.startswith(('announcement', 'discussion')):
        return '公告与讨论', '影响最近变化、中文解读及公告待办；旧内容保留，不代表没有新公告。'
    if endpoint.startswith(('file', 'folder', 'referenced_file_', 'module_file_')):
        return '文件与课件', '影响新版本发现及课件检索；可读元数据不证明原件已下载或索引成功。'
    if endpoint.startswith(('group', 'member')):
        return '小组与成员', '影响小组资源和分组判断；不可读取不能推断没有小组。'
    if endpoint.startswith(('quiz', 'rubric')):
        return '测验与评分依据', '影响测验提交和评分解释；不可读取不能推断无需提交或没有成绩。'
    if endpoint.startswith(('module', 'page')):
        return '模块与课程正文', '影响模块、正文和引用资料检索；旧副本仍可阅读。'
    if endpoint.startswith('calendar'):
        return '日历与日期', '日历覆盖不等于学生有效截止日期已核实。'
    return '课程与账户资料', '影响课程发现、注册状态或上下文；局部成功不能推广为全账户覆盖。'


def coverage(rows, generation, now=None, stale_hours=6):
    now = now or dt.datetime.now(dt.timezone.utc)
    generation = generation if isinstance(generation, dict) else {}
    rows = rows if isinstance(rows, list) else []
    def instant(value):
        try:
            stamp = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
            return stamp if stamp.tzinfo is not None else None
        except (AttributeError, ValueError, TypeError):
            return None
    def age(value):
        try:
            stamp = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
            if stamp.tzinfo is None or stamp > now + dt.timedelta(minutes=5):
                return None
            return max(0, (now - stamp).total_seconds() / 3600)
        except (AttributeError, ValueError, TypeError):
            return None
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw = row.get('status', 'unknown')
        confirmation = row.get('source_confirmation')
        confirmation = confirmation if isinstance(confirmation, dict) else {}
        elapsed = age(row.get('last_success'))
        checked_age = age(row.get('checked'))
        matched = (generation.get('verified') is True and confirmation.get('source_generation_id') == generation.get('id')
                   and confirmation.get('confirmed_in_generation') is True
                   and confirmation.get('endpoint') == row.get('endpoint')
                   and instant(row.get('checked')) is not None
                   and instant(row.get('checked')) == instant(row.get('last_success'))
                   == instant(confirmation.get('observation_at'))
                   == instant(confirmation.get('checked'))
                   == instant(confirmation.get('last_success')))
        if checked_age is not None and checked_age > stale_hours:
            status = 'STALE'
        elif checked_age is None:
            status = 'UNKNOWN'
        elif raw in ('HTTP_403', 'HTTP_404'):
            status = 'UNAVAILABLE'
        elif raw != 'ok':
            status = ('UNKNOWN' if elapsed is None else
                      'STALE' if elapsed > stale_hours else 'PARTIAL')
        elif elapsed is None:
            status = 'UNKNOWN'
        elif elapsed > stale_hours:
            status = 'STALE'
        elif not matched:
            status = 'UNKNOWN'
        elif generation.get('status') == 'partial_failure':
            status = 'PARTIAL'
        elif confirmation.get('status') == 'current' and generation.get('status') in ('success', 'success_with_limits'):
            status = 'OK'
        else:
            status = 'UNKNOWN'
        feature, consequence = impact(str(row.get('endpoint', '')))
        result.append(dict(row, coverage_status=status, coverage_label=LABELS[status],
                           feature=feature, consequence=consequence,
                           age_hours=round(elapsed, 2) if elapsed is not None else None))
    features = []
    for feature in dict.fromkeys(row['feature'] for row in result):
        subset = [row for row in result if row['feature'] == feature]
        statuses = {row['coverage_status'] for row in subset}
        # Summary refers only to listed observations, never unobserved endpoints.
        status = next(iter(statuses)) if len(statuses) == 1 else 'PARTIAL'
        features.append({'feature': feature, 'status': status, 'label': LABELS[status],
                         'consequence': subset[0]['consequence'], 'observed_endpoints': len(subset)})
    return {'rows': result, 'features': features,
            'counts': {key: sum(row['coverage_status'] == key for row in result) for key in LABELS},
            'note': '仅覆盖本地已记录的接口；未出现的接口与账户当前权限未确认。403/404 不证明删除，也不解释具体拒绝原因。',
            'stale_hours': stale_hours}
