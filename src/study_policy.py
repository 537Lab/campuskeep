"""Evidence-based importance. Grades, obligation and urgency are separate."""
import hashlib,json,re

LABELS={'graded':'最高优先 · Canvas 有正分值','important':'不计分也重要','routine':'一般学习资料','optional':'低优先级 / 自愿','review':'重要程度待核实'}

def positive_canvas_points(item):
    """Canvas points are an attention signal, not a claim about final-grade weight."""
    points=(item.get('assessment') or {}).get('points_possible')
    return isinstance(points,(int,float)) and not isinstance(points,bool) and points>0

def classify(item):
    title=item.get('title',item.get('name',''));body=item.get('text','')
    text=title+'\n'+body;kind=item.get('kind');assessment=item.get('assessment') or {}
    points=assessment.get('points_possible');weight=assessment.get('group_weight')
    explicit_no=re.search(r'non[- ]mark[- ]bearing|not (?:be )?(?:graded|marked)|ungraded|not count (?:towards?|for)|不计分|不計分',text,re.I)
    # A buried mention of an optional sub-step must not downgrade the task.
    optional=re.search(r'\boptional(?:ly)?\b|自愿|自願',title,re.I)
    if not optional:optional=re.search(r'^\s*(?:you (?:can|may)|students may|participation is)\s+(?:optionally|optional)\b|^\s*(?:optional|自愿|自願)[:：]',body,re.I)
    required=re.search(r'\b(?:mandatory|compulsory|required|must|submit|register|enrol|enroll)\b|必须|必須|务必|务必|强制|提交|报名|報名',text,re.I)
    serious=re.search(r'\b(?:exam(?:ination)?|mid[- ]?term|venue (?:change|changed)|class cancel|cancelled class|reschedul|safety|academic integrity|group(?:ing)?|project requirements?)\b|考试|考試|安全|分组|分組|调课|停课|改期',text,re.I)
    positive=positive_canvas_points(item)
    excluded_reasons=[]
    if assessment.get('omit_from_final_grade') is True:excluded_reasons.append('Canvas 标记不计入总评')
    if assessment.get('grading_type')=='not_graded':excluded_reasons.append('Canvas 标记为不评分')
    if assessment.get('weighted_groups') is True and weight==0:excluded_reasons.append('作业组权重为零')
    evidence=[];grade='unknown'
    if positive:
        grade='points_excluded' if excluded_reasons else ('grading_conflict' if explicit_no else 'canvas_graded')
        evidence.append('Canvas 配置 '+str(points)+' 分；因此优先核对，不能据此推断总评占比')
        evidence.extend(excluded_reasons)
        if explicit_no:evidence.append('原文出现“'+explicit_no[0]+'”；请核对它指整个作业还是局部内容')
    elif explicit_no:grade='not_counted';evidence.append('原文明确：'+explicit_no[0])
    elif excluded_reasons:grade='not_counted';evidence.extend(excluded_reasons)
    if serious:evidence.append('重要事项线索：'+serious[0])
    if required:evidence.append('操作要求线索：'+required[0])
    if optional:evidence.append('原文包含自愿 / 可选说明')
    if positive:category='graded'
    elif optional:category='optional'
    elif serious or required and (kind=='assignments' or grade=='not_counted'):category='important'
    elif kind=='assignments' and grade=='unknown':category='review'
    elif required:category='important'
    else:category='routine'
    # Positive points are a Canvas fact, never a fabricated course percentage.
    high=category in ('graded','important','review')
    label=LABELS[category]
    return {'category':category,'label':label,'level':'high' if high else ('low' if category=='optional' else 'normal'),
            'grade_status':grade,'points':points,'group_weight':weight,'evidence':evidence or ['没有足够证据判定必须行动；保留原文供核对'],
            'requires_action':bool((required or kind=='assignments') and not optional),'action_is_optional':bool(optional),
            'translation_mode':'full' if high else 'summary','reminder_strategy':'multiple' if high else 'inbox_only',
            'method':'source_rules_v2','uncertainty':'Canvas 正分值固定最高优先级；是否必须提交及总评占比须核对原文与课程规则'}

def content_hash(item):
    fields={k:item.get(k) for k in ['key','kind','title','text','due_at','source','assessment','source_links']}
    return hashlib.sha256(json.dumps(fields,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def local_steps(item):
    """Safe fallback steps distinguish recommendations from teacher requirements."""
    policy=classify(item);steps=[];source=item.get('source')
    if not policy['requires_action'] and not policy['action_is_optional']:return []
    steps.append({'text':'打开原文核对完整要求与附件；下列通用流程不替代老师说明。','source':source,'basis':'操作建议'})
    if policy['action_is_optional']:
        wording='先核对可选项目的评分影响，再决定是否参加 / 提交；Canvas 显示正分值。' if positive_canvas_points(item) else '先决定是否参加 / 提交，这是可选事项。'
        steps.append({'text':wording,'source':source,'basis':'原文可选说明与 Canvas 分值' if positive_canvas_points(item) else '原文可选说明'})
    if item.get('kind')=='assignments':
        a=item.get('assessment') or {};types=a.get('submission_types') or []
        if 'online_upload' in types:steps.append({'text':'按原文完成文件，检查格式与文件名，再到 Canvas 作业入口上传。','source':source,'basis':'Canvas 支持文件上传'})
        elif 'online_text_entry' in types:steps.append({'text':'按原文完成内容，到 Canvas 作业入口填写在线文本。','source':source,'basis':'Canvas 支持在线文本'})
        else:steps.append({'text':'按原文确认提交入口；当前 API 未提供足够信息，不能代猜。','source':source,'basis':'待核实'})
        steps.append({'text':'确认提交成功及提交时间，保留回执；本地勾选完成不会替你提交。','source':source,'basis':'操作建议'})
    else:steps.append({'text':'按原文要求操作；若需要报名或分组，确认页面返回成功，再记录个人完成状态。','source':source,'basis':'操作建议'})
    return steps
