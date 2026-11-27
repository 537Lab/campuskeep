"""Explicitly synthetic semester display, never a Canvas/account success receipt."""
import json
import time
from pathlib import Path
from urllib.parse import urlsplit


def enabled(root):
    try:
        config = json.loads((Path(root).parent / 'config.json').read_text(encoding="utf-8"))
        return (config.get('demo_semester') is True and config.get('rc_offline') is True
                and config.get('rc2_desktop') is False
                and urlsplit(config.get('canvas_url', '')).hostname == 'canvas.example.invalid')
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def project(view, root):
    if not enabled(root):
        return view
    from action_priority import project as action_project
    clock = time.time()
    try:
        examples = json.loads((Path(root) / 'DEMO_SEMESTER.json').read_text(encoding="utf-8")).get('submissions', {})
    except (OSError, ValueError, AttributeError):
        examples = {}
    view['demo_semester'] = {'label': '合成演示学期 · 无真实 Canvas、账号或提交',
                             'source': 'synthetic_seed_not_online_observation'}
    for task in view.get('tasks', []):
        if task.get('kind') != 'canvas':
            continue
        old = task.get('canvas_status') or {}
        raw = examples.get(task.get('key')) or old.get('raw') or {}
        workflow = raw.get('workflow_state')
        state = workflow if workflow in ('submitted', 'unsubmitted', 'graded') else 'unknown'
        labels = {'submitted': '已提交', 'unsubmitted': '未提交', 'graded': '已评分',
                  'unknown': '状态未知'}
        task['canvas_status'] = {**old, 'demo': True, 'current': False, 'state': state,
                                 'workflow_state': state, 'label': '演示 · ' + labels[state],
                                 'received': True if state in ('submitted', 'graded') else False if state == 'unsubmitted' else None,
                                 'resolved': state in ('submitted', 'graded'), 'graded': state == 'graded',
                                 'reason': '合成情境，仅供试用；没有读取真实 Canvas，也不是提交回执。',
                                 'submitted_at': raw.get('submitted_at')}
        task.update(demo=True, source_verified=False, source_current=False,
                    deadline_authoritative=False, native_enabled=False)
        task.update(action_project(task, clock))
        task['inbox_group'] = task['task_view']['legacy_group']
        task['bucket'] = task['inbox_group']
    return view
