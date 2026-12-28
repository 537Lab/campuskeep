"""Explicitly synthetic semester display, never a Canvas/account success receipt."""
import datetime as dt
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


def is_runtime_demo_mode(wb):
    """Return True when the in-memory read-only demo semester is active on ``wb``."""
    return bool(getattr(wb, '_runtime_demo_mode', False))


def set_runtime_demo_mode(wb, active):
    """Toggle in-memory demo mode without touching config.json, Keychain, or SQLite."""
    if type(active) is not bool:
        raise ValueError('demo_mode_invalid')
    lock = getattr(wb, 'lock', None)
    if lock is not None:
        with lock:
            wb._runtime_demo_mode = active
            wb._overview_cache = None
    else:
        wb._runtime_demo_mode = active
        wb._overview_cache = None
    return active


def _iso_utc(epoch_ts):
    return (
        dt.datetime.fromtimestamp(float(epoch_ts), tz=dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace('+00:00', 'Z')
    )


def build_synthetic_demo_ledger(now=None):
    """Build a strictly fictional courseware ledger for the in-memory demo semester."""
    clock = float(time.time() if now is None else now)
    obs_old = _iso_utc(clock - 5 * 86400)
    obs_new = _iso_utc(clock - 6 * 3600)
    return {
        'status': 'ok',
        'note': '示例学期合成记录（仅用于演示界面，不代表真实课程或文件变动）。',
        'summary': {
            'silently_replaced': 1,
            'local_hash_drift': 1,
            'missing_local_copy': 1,
        },
        'courses': {
            'course_9101': {
                'silently_replaced': [{
                    'reason': 'same_name',
                    'old': {
                        'id': '910101',
                        'version': 'demo1111aaaa',
                        'name': 'Week05_Trees_Slides.pdf',
                        'hash8': '1a2b3c4d',
                        'last_seen': obs_old,
                    },
                    'new': {
                        'id': '910109',
                        'version': 'demo2222bbbb',
                        'name': 'Week05_Trees_Slides.pdf',
                        'hash8': '5e6f7a8b',
                        'updated_at': obs_new,
                        'last_seen': obs_new,
                    },
                }],
                'local_hash_drift': [],
                'missing_local_copy': [{
                    'id': '910102',
                    'version': 'demo3333cccc',
                    'name': 'Lab4_Starter_Template.zip',
                    'hash8': None,
                    'reason': 'not_downloaded',
                    'last_seen': obs_new,
                }],
            },
            'course_9102': {
                'silently_replaced': [],
                'local_hash_drift': [{
                    'id': '910201',
                    'version': 'demo4444dddd',
                    'name': 'Ch06_MLE_Notes.pdf',
                    'hash8': '9c0d1e2f',
                    'actual_hash8': '7b8c9d0e',
                    'last_seen': obs_old,
                }],
                'missing_local_copy': [],
            },
        },
    }


def build_synthetic_demo_view(token='', now=None):
    """Build a complete, fictional, read-only demo semester view in memory.

    Contains zero real university names, course codes, student records, or disk paths.
    """
    import settings
    from exam_authority import build_exam_authority
    from tonight_priority import build_tonight_priority

    clock = float(time.time() if now is None else now)
    tz = settings.timezone()
    today = dt.datetime.fromtimestamp(clock, tz=tz).date()
    now_iso = _iso_utc(clock)
    sync_iso = _iso_utc(clock - 35 * 60)
    due_cs_lab4 = clock + 18 * 3600
    due_stat_ps3 = clock + 36 * 3600
    due_econ_case = clock + 4 * 86400
    due_writ_essay = clock - 3 * 86400
    due_cs_lab3 = clock - 5 * 86400
    unlock_lab4 = clock - 7 * 86400

    def weights(course_id, *groups, drop_lowest=0):
        return {'weighted_groups': True, 'assignment_groups': [
            {'id': int(f'{course_id}{index}'), 'name': name, 'weight': weight,
             'rules': {'drop_lowest': drop_lowest} if drop_lowest and index == 1 else {}}
            for index, (name, weight) in enumerate(groups, 1)]}

    courses = [
        {
            'scope': 'course_9101',
            'id': 9101,
            'course_id': 9101,
            'course_code': 'CS101',
            'code': 'CS101',
            'course_name': 'CS101 · 数据结构',
            'name': '数据结构',
            'test_data': True,
            **weights('9101', ('实验作业', 30), ('期中考试', 30), ('期末考试', 40)),
        },
        {
            'scope': 'course_9102',
            'id': 9102,
            'course_id': 9102,
            'course_code': 'STAT202',
            'code': 'STAT202',
            'course_name': 'STAT202 · 概率统计',
            'name': '概率统计',
            'test_data': True,
            **weights('9102', ('作业', 30), ('期中考试', 20), ('期末考试', 50)),
        },
        {
            'scope': 'course_9103',
            'id': 9103,
            'course_id': 9103,
            'course_code': 'ECON105',
            'code': 'ECON105',
            'course_name': 'ECON105 · 微观经济学',
            'name': '微观经济学',
            'test_data': True,
            # A drop-lowest rule on purpose: the grade page must refuse to estimate here.
            **weights('9103', ('平时作业', 40), ('期中考试', 25), ('期末考试', 35), drop_lowest=1),
        },
        {
            'scope': 'course_9104',
            'id': 9104,
            'course_id': 9104,
            'course_code': 'WRIT102',
            'code': 'WRIT102',
            'course_name': 'WRIT102 · 学术写作',
            'name': '学术写作',
            'test_data': True,
            **weights('9104', ('写作作业', 60), ('课堂展示', 40)),
        },
    ]

    def make_demo_status(state, *, submitted_at=None, score=None, points=None, redo=False):
        labels = {'submitted': '已提交', 'unsubmitted': '未提交', 'graded': '已评分', 'unknown': '状态未知'}
        return {
            'needs_resubmission': redo,
            'demo': True,
            'current': False,
            'state': state,
            'workflow_state': state,
            'label': '演示 · ' + labels.get(state, '状态未知'),
            'received': True if state in ('submitted', 'graded') else False if state == 'unsubmitted' else None,
            'resolved': state in ('submitted', 'graded'),
            'graded': state == 'graded',
            'score': score,
            'points_possible': points,
            'grade_visibility': 'visible' if state == 'graded' else 'hidden',
            'submitted_at': submitted_at,
            'reason': '示例学期合成数据，仅供体验界面，不会读取真实账号或写入文件。',
            'raw': {'workflow_state': state, 'submitted_at': submitted_at, 'score': score},
        }

    def assessment(scope, group, points):
        found = next(g for c in courses if c['scope'] == scope for g in c['assignment_groups'] if g['name'] == group)
        return {'points_possible': points, 'assignment_group_id': found['id'],
                'group_name': group, 'group_weight': found['weight']}

    def past_task(number, scope, title, group, points, days_ago, *, score=None, note='', status='done'):
        """A finished graded task, or one returned for resubmission when no score is given."""
        course = next(c for c in courses if c['scope'] == scope)
        key, due = f'{scope}/assignments/{number}', clock - days_ago * 86400
        return {
            'key': key,
            'source_key': key,
            'scope': scope,
            'course': course['code'],
            'course_code': course['code'],
            'course_name': course['course_name'],
            'kind': 'canvas',
            'title': title,
            'status': status,
            'priority': 'normal',
            'points_possible': points,
            'due_at': _iso_utc(due),
            'source_due_at': _iso_utc(due),
            'due_epoch': due,
            'demo': True,
            'source_verified': False,
            'source_current': False,
            'deadline_authoritative': False,
            'native_enabled': False,
            'note': note,
            'canvas_status': make_demo_status('submitted' if score is None else 'graded', submitted_at=_iso_utc(due - 7200),
                                              score=score, points=points, redo=score is None),
            'assessment': assessment(scope, group, points),
            'local_files': {'entries': []},
        }

    tasks = [
        {
            'key': 'course_9101/assignments/1001',
            'source_key': 'course_9101/assignments/1001',
            'scope': 'course_9101',
            'course': 'CS101',
            'course_code': 'CS101',
            'course_name': 'CS101 · 数据结构',
            'kind': 'canvas',
            'title': 'Lab 4：二叉堆与优先队列',
            'status': 'todo',
            'priority': 'urgent',
            'points_possible': 15,
            'due_at': _iso_utc(due_cs_lab4),
            'source_due_at': _iso_utc(due_cs_lab4),
            'due_epoch': due_cs_lab4,
            'source_unlock_at': _iso_utc(unlock_lab4),
            'source_lock_at': _iso_utc(due_cs_lab4 + 24 * 3600),
            'demo': True,
            'source_verified': False,
            'source_current': False,
            'deadline_authoritative': False,
            'native_enabled': False,
            'note': '注意打包成 zip 提交到主入口，不要误交到备用入口。',
            'description': '实现最小堆插入、弹出与堆化操作，并附带简要时间复杂度说明。',
            'canvas_status': make_demo_status('unsubmitted', points=15),
            'assessment': assessment('course_9101', '实验作业', 15),
            'submission_guard': [
                {
                    'key': 'course_9101/assignments/1001',
                    'role': 'main',
                    'title': 'Lab 4 主提交入口',
                    'unlock_at': _iso_utc(unlock_lab4),
                    'due_at': _iso_utc(due_cs_lab4),
                    'observed_at': sync_iso,
                    'allowed_extensions': ['zip', 'py'],
                    'naming': ['命名格式：CS101_Lab4_<学号占位>.zip'],
                },
                {
                    'key': 'course_9101/assignments/1002',
                    'role': 'backup',
                    'title': 'Lab 4 备用入口（Backup）',
                    'unlock_at': _iso_utc(unlock_lab4),
                    'due_at': _iso_utc(due_cs_lab4 + 3600),
                    'observed_at': sync_iso,
                    'allowed_extensions': ['zip'],
                    'naming': ['仅在主入口拥堵且老师通知时启用。'],
                },
            ],
            'local_files': {'entries': []},
        },
        {
            'key': 'course_9102/assignments/2001',
            'source_key': 'course_9102/assignments/2001',
            'scope': 'course_9102',
            'course': 'STAT202',
            'course_code': 'STAT202',
            'course_name': 'STAT202 · 概率统计',
            'kind': 'canvas',
            'title': 'Problem Set 3：最大似然估计',
            'status': 'todo',
            'priority': 'high',
            'points_possible': 10,
            'due_at': _iso_utc(due_stat_ps3),
            'source_due_at': _iso_utc(due_stat_ps3),
            'due_epoch': due_stat_ps3,
            'demo': True,
            'source_verified': False,
            'source_current': False,
            'deadline_authoritative': False,
            'native_enabled': False,
            'note': '需导出单份清晰 PDF，手写推导请拍照正放。',
            'description': '完成第 1–4 题的似然函数推导与无偏性验证。',
            'canvas_status': make_demo_status('unsubmitted', points=10),
            'assessment': assessment('course_9102', '作业', 10),
            'submission_guard': [
                {
                    'key': 'course_9102/assignments/2001',
                    'role': 'main',
                    'title': 'PS3 PDF 提交入口',
                    'unlock_at': _iso_utc(unlock_lab4),
                    'due_at': _iso_utc(due_stat_ps3),
                    'observed_at': sync_iso,
                    'allowed_extensions': ['pdf'],
                    'naming': ['命名格式：STAT202_PS3_<姓名占位>.pdf'],
                },
            ],
            'local_files': {'entries': []},
        },
        {
            'key': 'course_9103/assignments/3001',
            'source_key': 'course_9103/assignments/3001',
            'scope': 'course_9103',
            'course': 'ECON105',
            'course_code': 'ECON105',
            'course_name': 'ECON105 · 微观经济学',
            'kind': 'canvas',
            'title': '市场失灵案例短评（800 字）',
            'status': 'todo',
            'priority': 'normal',
            'points_possible': 20,
            'due_at': _iso_utc(due_econ_case),
            'source_due_at': _iso_utc(due_econ_case),
            'due_epoch': due_econ_case,
            'demo': True,
            'source_verified': False,
            'source_current': False,
            'deadline_authoritative': False,
            'native_enabled': False,
            'note': '结合一个外部性或公共品案例画出供需图。',
            'description': '任选现实生活中的外部性案例，用边际社会成本框架分析。',
            'canvas_status': make_demo_status('unsubmitted', points=20),
            'assessment': assessment('course_9103', '平时作业', 20),
            'local_files': {'entries': []},
        },
        {
            'key': 'course_9104/assignments/4002',
            'source_key': 'course_9104/assignments/4002',
            'scope': 'course_9104',
            'course': 'WRIT102',
            'course_code': 'WRIT102',
            'course_name': 'WRIT102 · 学术写作',
            'kind': 'canvas',
            'title': '期末展示选题确认（待老师公布截止时间）',
            'status': 'todo',
            'priority': 'medium',
            'points_possible': 5,
            'due_at': None,
            'source_due_at': None,
            'due_epoch': None,
            'demo': True,
            'source_verified': False,
            'source_current': False,
            'deadline_authoritative': False,
            'native_enabled': False,
            'note': '先准备 2 个备选题目，等待课上确认提交窗口。',
            'description': '在讨论区回复本组初步研究问题。',
            'canvas_status': make_demo_status('unsubmitted', points=5),
            'assessment': assessment('course_9104', '课堂展示', 5),
            'local_files': {'entries': []},
        },
        {
            'key': 'course_9101/assignments/1000',
            'source_key': 'course_9101/assignments/1000',
            'scope': 'course_9101',
            'course': 'CS101',
            'course_code': 'CS101',
            'course_name': 'CS101 · 数据结构',
            'kind': 'canvas',
            'title': 'Lab 3：哈希表与冲突解决',
            'status': 'done',
            'priority': 'normal',
            'points_possible': 15,
            'due_at': _iso_utc(due_cs_lab3),
            'source_due_at': _iso_utc(due_cs_lab3),
            'due_epoch': due_cs_lab3,
            'demo': True,
            'source_verified': False,
            'source_current': False,
            'deadline_authoritative': False,
            'native_enabled': False,
            'canvas_status': make_demo_status('submitted', submitted_at=_iso_utc(due_cs_lab3 - 3600), points=15),
            'assessment': assessment('course_9101', '实验作业', 15),
            'local_files': {'entries': []},
        },
        {
            'key': 'course_9104/assignments/4001',
            'source_key': 'course_9104/assignments/4001',
            'scope': 'course_9104',
            'course': 'WRIT102',
            'course_code': 'WRIT102',
            'course_name': 'WRIT102 · 学术写作',
            'kind': 'canvas',
            'title': 'Essay 1：文献综述初稿',
            'status': 'done',
            'priority': 'normal',
            'points_possible': 100,
            'due_at': _iso_utc(due_writ_essay),
            'source_due_at': _iso_utc(due_writ_essay),
            'due_epoch': due_writ_essay,
            'demo': True,
            'source_verified': False,
            'source_current': False,
            'deadline_authoritative': False,
            'native_enabled': False,
            'canvas_status': make_demo_status('graded', submitted_at=_iso_utc(due_writ_essay - 7200), score=88, points=100),
            'assessment': assessment('course_9104', '写作作业', 100),
            'local_files': {'entries': []},
        },
        past_task(3000, 'course_9103', '读书笔记 2：供需弹性', '平时作业', 20, 2, status='todo',
                  note='老师批注：图 1 坐标轴标反了，请改正后重交。'),
        past_task(998, 'course_9101', 'Lab 1：链表与栈', '实验作业', 15, 26, score=14),
        past_task(999, 'course_9101', 'Lab 2：递归与排序', '实验作业', 15, 16, score=12.5),
        past_task(1999, 'course_9102', 'Problem Set 1：条件概率', '作业', 10, 24, score=9),
        past_task(2000, 'course_9102', 'Problem Set 2：常见分布', '作业', 10, 12, score=8),
        past_task(2002, 'course_9102', '期中考试', '期中考试', 100, 9, score=76),
        past_task(2999, 'course_9103', '读书笔记 1：机会成本', '平时作业', 20, 14, score=17),
    ]

    from action_priority import project as action_project
    for _task in tasks:
        _task.update(action_project(_task, clock))
        _task['inbox_group'] = _task['task_view']['legacy_group']
        _task['bucket'] = _task['inbox_group']

    announcements = [
        {
            'key': 'course_9102/announcements/2101',
            'scope': 'course_9102',
            'course': 'STAT202',
            'course_code': 'STAT202',
            'course_name': 'STAT202 · 概率统计',
            'kind': 'announcements',
            'title': '示例公告：期末可带双面手写 A4 纸',
            'published_at': _iso_utc(clock - 2 * 86400),
            'updated_at': _iso_utc(clock - 2 * 86400),
            'summary': '更新考规：与第 1 周大纲不同，本次期末考试允许携带一张双面手写 A4 速查纸，请务必核对最新公告原文。',
            'brief': {'summary': '期末改为可带一张双面手写 A4 速查纸，旧大纲写的是单面。'},
            'demo': True,
            'unread': True,
        },
        {
            'key': 'course_9101/announcements/1102',
            'scope': 'course_9101',
            'course': 'CS101',
            'course_code': 'CS101',
            'course_name': 'CS101 · 数据结构',
            'kind': 'announcements',
            'title': '示例公告：期中考试须知',
            'published_at': _iso_utc(clock - 3 * 86400),
            'updated_at': _iso_utc(clock - 3 * 86400),
            'summary': '期中考试为闭卷。可带一张手写 A4 速查纸。可使用无编程功能的计算器。',
            'brief': {'summary': '期中闭卷，可带一张手写 A4 和无编程功能的计算器。'},
            'demo': True,
            'unread': False,
        },
        {
            # Posted before the syllabus was first seen and without revision wording, so
            # nothing proves which statement is newer: a genuine conflict.
            'key': 'course_9102/announcements/2100',
            'scope': 'course_9102',
            'course': 'STAT202',
            'course_code': 'STAT202',
            'course_name': 'STAT202 · 概率统计',
            'kind': 'announcements',
            'title': '示例公告：计算器说明',
            'published_at': _iso_utc(clock - 30 * 86400),
            'updated_at': _iso_utc(clock - 30 * 86400),
            'summary': '期末考试不得使用计算器。',
            'brief': {'summary': '公告写期末不能用计算器，和大纲说法不一致。'},
            'demo': True,
            'unread': False,
        },
        {
            'key': 'course_9101/announcements/1101',
            'scope': 'course_9101',
            'course': 'CS101',
            'course_code': 'CS101',
            'course_name': 'CS101 · 数据结构',
            'kind': 'announcements',
            'title': '示例公告：Week05 树结构讲义已替换第 12 页',
            'published_at': _iso_utc(clock - 6 * 3600),
            'updated_at': _iso_utc(clock - 6 * 3600),
            'summary': '老师静默更新了 Week05_Trees_Slides.pdf，修正了 AVL 旋转示意图。请重新下载最新版核对。',
            'brief': {'summary': 'Week05 讲义修正了旋转示意图，建议查看差异。'},
            'demo': True,
            'unread': True,
        },
        {
            'key': 'course_9103/announcements/3101',
            'scope': 'course_9103',
            'course': 'ECON105',
            'course_code': 'ECON105',
            'course_name': 'ECON105 · 微观经济学',
            'kind': 'announcements',
            'title': '示例公告：本周答疑时间调整至周四下午',
            'published_at': _iso_utc(clock - 26 * 3600),
            'updated_at': _iso_utc(clock - 26 * 3600),
            'summary': '本周助教答疑改在周四 15:00-17:00，欢迎携带案例短评提纲来交流。',
            'brief': {'summary': '答疑时间临时调至周四 15:00-17:00。'},
            'demo': True,
            'unread': False,
        },
        {
            'key': 'course_9104/announcements/4101',
            'scope': 'course_9104',
            'course': 'WRIT102',
            'course_code': 'WRIT102',
            'course_name': 'WRIT102 · 学术写作',
            'kind': 'announcements',
            'title': '示例公告：Essay 1 反馈评语已发布',
            'published_at': _iso_utc(clock - 40 * 3600),
            'updated_at': _iso_utc(clock - 40 * 3600),
            'summary': '文献综述批改完成，主要建议集中在引用格式统一与段落过渡句。',
            'brief': {'summary': 'Essay 1 批改完成，可查阅引用与结构建议。'},
            'demo': True,
            'unread': False,
        },
    ]

    folders = [
        {'scope': 'course_9101', 'id': 'f_9101_w', 'name': '讲义 Slides', 'full_name': 'course files/讲义 Slides', 'parent_folder_id': None},
        {'scope': 'course_9101', 'id': 'f_9101_l', 'name': '实验 Labs', 'full_name': 'course files/实验 Labs', 'parent_folder_id': None},
        {'scope': 'course_9102', 'id': 'f_9102_n', 'name': '笔记 Notes', 'full_name': 'course files/笔记 Notes', 'parent_folder_id': None},
        {'scope': 'course_9103', 'id': 'f_9103_r', 'name': '案例 Readings', 'full_name': 'course files/案例 Readings', 'parent_folder_id': None},
        {'scope': 'course_9104', 'id': 'f_9104_g', 'name': '写作规范 Guides', 'full_name': 'course files/写作规范 Guides', 'parent_folder_id': None},
    ]

    file_entries = [
        {
            'key': 'course_9101/910109',
            'scope': 'course_9101',
            'file_id': '910109',
            'name': 'Week05_Trees_Slides.pdf',
            'folder_id': 'f_9101_w',
            'folder_path': '讲义 Slides',
            'size': 2457600,
            'status': 'AVAILABLE',
            'updated_at': _iso_utc(clock - 6 * 3600),
            'demo': True,
        },
        {
            'key': 'course_9101/910102',
            'scope': 'course_9101',
            'file_id': '910102',
            'name': 'Lab4_Starter_Template.zip',
            'folder_id': 'f_9101_l',
            'folder_path': '实验 Labs',
            'size': 48128,
            'status': 'MISSING',
            'updated_at': _iso_utc(clock - 20 * 3600),
            'demo': True,
        },
        {
            'key': 'course_9102/910201',
            'scope': 'course_9102',
            'file_id': '910201',
            'name': 'Ch06_MLE_Notes.pdf',
            'folder_id': 'f_9102_n',
            'folder_path': '笔记 Notes',
            'size': 1520400,
            'status': 'AVAILABLE',
            'updated_at': _iso_utc(clock - 4 * 86400),
            'demo': True,
        },
        {
            'key': 'course_9103/910301',
            'scope': 'course_9103',
            'file_id': '910301',
            'name': 'Externalities_Case_Pack.pdf',
            'folder_id': 'f_9103_r',
            'folder_path': '案例 Readings',
            'size': 980120,
            'status': 'AVAILABLE',
            'updated_at': _iso_utc(clock - 5 * 86400),
            'demo': True,
        },
        {
            'key': 'course_9104/910401',
            'scope': 'course_9104',
            'file_id': '910401',
            'name': 'Citation_Quick_Guide.pdf',
            'folder_id': 'f_9104_g',
            'folder_path': '写作规范 Guides',
            'size': 412000,
            'status': 'AVAILABLE',
            'updated_at': _iso_utc(clock - 9 * 86400),
            'demo': True,
        },
    ]

    timetable_entries = [
        {'id': 'demo-tt-1', 'course': 'CS101', 'title': 'CS101 数据结构', 'weekday': 1, 'start_time': '09:30', 'end_time': '11:20', 'location': 'A301', 'source': 'demo'},
        {'id': 'demo-tt-2', 'course': 'STAT202', 'title': 'STAT202 概率统计', 'weekday': 2, 'start_time': '14:00', 'end_time': '15:50', 'location': 'C108', 'source': 'demo'},
        {'id': 'demo-tt-3', 'course': 'ECON105', 'title': 'ECON105 微观经济学', 'weekday': 3, 'start_time': '10:30', 'end_time': '12:20', 'location': 'B205', 'source': 'demo'},
        {'id': 'demo-tt-4', 'course': 'WRIT102', 'title': 'WRIT102 学术写作', 'weekday': 4, 'start_time': '16:00', 'end_time': '17:50', 'location': 'D402', 'source': 'demo'},
    ]

    # Only the source texts are fictional; the rules come from the same parser as real courses.
    def written(days):
        day = today + dt.timedelta(days=days)
        return f'{day.month}月{day.day}日'

    def at(days, hour):
        return dt.datetime.combine(today + dt.timedelta(days=days), dt.time(hour), tzinfo=tz).isoformat()

    syllabi = {
        'course_9101': f'实验占 30%，期中考试占 30%，期末考试占 40%。期末考试 {written(19)} 09:00–11:00。',
        'course_9102': '作业占 30%，期中考试占 20%，期末考试占总评 50%，闭卷。期末考试可带一张单面手写 A4 纸。'
                       f'期末考试可用普通科学计算器。期末考试 {written(12)} 14:00–16:30，地点：综合楼 C108（示例考场）。',
        'course_9103': '作业占 40%，期中考试占 25%，期末考试占 35%。期中考试为开卷，可用基础计算器。'
                       f'期中考试 {written(9)} 10:30–12:00。',
    }
    sources = [dict(scope=scope, key=scope + '/syllabus', kind='syllabus', title='示例课程大纲', text=text,
                    last_seen=sync_iso, first_seen=_iso_utc(clock - 25 * 86400)) for scope, text in syllabi.items()]
    sources += [dict(scope=n['scope'], key=n['key'], kind='announcements', title=n['title'], text=n['summary'],
                     published_at=n['published_at'], last_seen=sync_iso) for n in announcements]
    sources.append(dict(scope='course_9101', key='course_9101/calendar_events/1103', kind='calendar_events',
                        title='CS101 期中考试', start_at=at(5, 14), end_at=at(5, 16), location_name='教学楼 B204（示例考场）',
                        updated_at=_iso_utc(clock - 10 * 86400), last_seen=sync_iso))
    rules = build_exam_authority(sources, tz)
    for course in courses:
        course['exam_authority'] = rules.get(course['scope'], [])

    ledger = build_synthetic_demo_ledger(now=clock)
    tonight = build_tonight_priority(tasks, courses, material_ledger=ledger, now=clock, last_sync_at=sync_iso, tz=tz)

    return {
        'demo_semester': {
            'label': '当前为示例学期（合成演示数据，不会写入你的真实文件）',
            'source': 'synthetic_memory_demo_not_real_canvas',
            'interactive': True,
        },
        'offline_rc': True,
        'source_index_status': {'status': 'DEMO', 'note': '示例学期合成数据'},
        'news_status': {'status': 'DEMO', 'note': '示例学期合成动态'},
        'local_files': {'status': 'DEMO', 'entries': file_entries, 'folders': folders},
        'tasks': tasks,
        'news': announcements,
        'news_timeline': announcements,
        'activities': announcements,
        'announcements': announcements,
        'courses': courses,
        'candidates': [],
        'decks': [],
        'lectures': [],
        'lecture_error': None,
        'lecture_state': 'disabled',
        'jobs': [],
        'now': now_iso,
        'tonight_priority': tonight,
        'health': {'LAST_COMPLETED_RUN': {'at': sync_iso, 'status': 'demo'}},
        'source_health': [],
        'trust_coverage': {'status': 'DEMO'},
        'timetable': {'entries': timetable_entries, 'canvas_events': []},
        'calendar_events': [],
        'desktop_sync': {
            'available': False,
            'status': 'demo',
            'origin': 'https://canvas.example.invalid',
            'connection': {'status': 'demo'},
            'course_scope': [9101, 9102, 9103, 9104],
            'course_catalog': [],
        },
        'file_sync': {'status': 'idle'},
        'file_download': {'status': 'idle'},
        'cloud_sync': {'status': 'disabled', 'config': {'type': 'disabled'}},
        'app_update': {'status': 'idle', 'policy': 'manual'},
        'auto_sync': {'mode': 'manual'},
        'notifications': {'enabled': False, 'recent': []},
        'workspace_preferences': {'setup_wizard_completed': True},
        'native_available': False,
        'reminders': {},
        'desktop': {},
        'desktop_native': {},
        'background_error': None,
        'token': token,
        'version': 1,
        'runtime': {'demo': True},
        'briefs_status': {'status': 'disabled'},
        'next_task_change_at': None,
    }


def build_synthetic_demo_cheatsheet_source(now=None):
    """Return (overview, ledger) tuple for read-only demo cheatsheet/ledger endpoints."""
    clock = float(time.time() if now is None else now)
    return build_synthetic_demo_view(now=clock), build_synthetic_demo_ledger(now=clock)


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
