"""离线学期档案预览、导出与安全定位模块。

实现 CampusKeep 核心主张「Own your academic history」：
- 仅导出用户选定课程的公开学业事实、已验证的本地原件与个人计划笔记；
- 严禁写入或打包 config.json、Token、Cookie、Keychain 等任何凭据信息；
- 诚实暴露未下载、缺失或无法读取的缺口清单，不做虚假“全量”承诺。
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote

from local_files import Catalog
from platform_compat import (
    atomic_replace_with_retry,
    fit_path_for_windows,
    is_reparse_or_symlink,
    open_path_native,
    safe_chmod,
    sanitize_filename_segment,
)
from settings import canvas_url, timezone as app_timezone


SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9.\-_\u4e00-\u9fff\u3000-\u303f\uff00-\uffef ]+')
SAFE_ARCHIVE_ID_RE = re.compile(r'^[A-Za-z0-9_-]{6,64}$')
CREDENTIAL_KEYS = ('token', 'canvas_token', 'authorization', 'cookie', 'secret', 'api_key')


def _safe_filename(name, fallback='material'):
    """生成跨平台安全单段文件名：防目录穿越、Windows 保留名、截断尾点与 UTF-16 超长。"""
    base = Path(str(name or fallback)).name
    return sanitize_filename_segment(base, fallback=fallback, max_utf16_units=140, pattern=SAFE_FILENAME_RE)


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _format_ts(value):
    """将 ISO 字符串或 Unix 时间戳按用户/系统本地时区格式化为可读本地时间。"""
    if value is None or value == '':
        return '未提供'
    try:
        tz = app_timezone()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return dt.datetime.fromtimestamp(value, tz).strftime('%Y-%m-%d %H:%M')
        parsed = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(tz).strftime('%Y-%m-%d %H:%M')
    except (ValueError, TypeError, OverflowError, OSError):
        return str(value)


def _format_size(size):
    if not isinstance(size, (int, float)) or size < 0:
        return '—'
    if size >= 1048576:
        return f'{size / 1048576:.1f} MB'
    return f'{max(1, round(size / 1024))} KB'


def _scope_of(item):
    if item.get('scope'):
        return item['scope']
    if item.get('course_scope'):
        return item['course_scope']
    key = str(item.get('key') or '')
    if '/' in key:
        first = key.split('/', 1)[0]
        if first.startswith(('course_', 'group_')):
            return first
    return ''


def _collect_dataset(wb, scopes=None):
    """从 Workbench 只读聚合待预览或导出的课程、任务、公告、文件与缺口清单。"""
    view = wb.overview()
    all_courses = list(view.get('courses') or [])
    if scopes is not None:
        if not isinstance(scopes, list) or any(not isinstance(s, str) for s in scopes):
            raise ValueError('invalid_archive_scopes')
        selected_scopes = {s for s in scopes if s}
        courses = [c for c in all_courses if _scope_of(c) in selected_scopes]
        all_scopes = {_scope_of(c) for c in all_courses if _scope_of(c)}
        include_manual_unscoped = '' in scopes or bool(all_scopes) and all_scopes <= selected_scopes
    else:
        courses = all_courses
        selected_scopes = {_scope_of(c) for c in courses if _scope_of(c)}
        include_manual_unscoped = True

    tasks = [
        t for t in (view.get('tasks') or [])
        if (_scope_of(t) in selected_scopes) or (include_manual_unscoped and t.get('kind') == 'manual' and not _scope_of(t))
    ]
    announcements = [
        a for a in (view.get('announcements') or [])
        if _scope_of(a) in selected_scopes
    ]
    activities = {
        a.get('key'): a for a in (view.get('activities') or [])
        if a.get('key')
    }
    catalog_view = view.get('local_files') or {}
    catalog_unavailable = catalog_view.get('status') == 'UNAVAILABLE'
    source_unavailable = (view.get('source_index_status') or {}).get('status') == 'UNAVAILABLE'

    files = [
        f for f in (catalog_view.get('entries') or [])
        if _scope_of(f) in selected_scopes
    ]

    gaps = []
    if source_unavailable:
        gaps.append({
            'kind': 'source_index_unavailable',
            'scope': 'global',
            'title': '来源索引未能完整读取',
            'detail': '部分课程或作业记录可能缺失；当前档案仅包含已读取到的内容。'
        })
    if catalog_unavailable:
        gaps.append({
            'kind': 'local_catalog_unavailable',
            'scope': 'global',
            'title': '本地资料目录不可读取',
            'detail': catalog_view.get('note') or '无法验证本地附件数量与文件状态。'
        })

    available_files = []
    for entry in files:
        status = entry.get('status')
        if status == 'AVAILABLE':
            available_files.append(entry)
        else:
            reason_map = {
                'VERSION_NOT_DOWNLOADED': '尚未下载到本地缓存',
                'MISSING_LOCAL': '本地缓存文件已缺失',
                'AMBIGUOUS': '存在多份冲突元数据，需在 Canvas 核对',
                'UNSAFE_PATH': '路径校验未通过，未纳入离线包',
            }
            gaps.append({
                'kind': 'file_unavailable',
                'scope': _scope_of(entry),
                'file_key': entry.get('key'),
                'title': entry.get('name') or '未命名资料',
                'status': status or 'UNKNOWN',
                'detail': reason_map.get(status, entry.get('note') or '文件暂不可离线打包'),
            })

    # 检查未关联明确适用截止或缺失观察的任务
    for task in tasks:
        if task.get('source_state') == 'missing':
            gaps.append({
                'kind': 'assignment_missing_observation',
                'scope': _scope_of(task),
                'key': task.get('key'),
                'title': task.get('title') or '未知作业',
                'detail': '最近一次完整来源观察未看到此作业，已保留历史缓存记录。',
            })

    total_changes = 0
    for task in tasks:
        changes = task.get('source_changes') or activities.get(task.get('key'), {}).get('source_changes') or []
        total_changes += len(changes)

    course_summaries = []
    for c in courses:
        sc = _scope_of(c)
        c_tasks = [t for t in tasks if _scope_of(t) == sc]
        c_ann = [a for a in announcements if _scope_of(a) == sc]
        c_files = [f for f in files if _scope_of(f) == sc]
        c_avail = [f for f in c_files if f.get('status') == 'AVAILABLE']
        c_gaps = [f for f in c_files if f.get('status') != 'AVAILABLE']
        course_summaries.append({
            'scope': sc,
            'code': c.get('code') or c.get('course') or c.get('name') or sc,
            'name': c.get('course_name') or c.get('name') or sc,
            'term': (c.get('term') or {}).get('name') or '',
            'assignments_count': len([t for t in c_tasks if t.get('kind') == 'canvas']),
            'manual_tasks_count': len([t for t in c_tasks if t.get('kind') == 'manual']),
            'announcements_count': len(c_ann),
            'files_available_count': len(c_avail),
            'files_available_bytes': sum(int(f.get('size') or 0) for f in c_avail if isinstance(f.get('size'), (int, float))),
            'files_gap_count': len(c_gaps),
        })

    notes_count = sum(
        1 for t in tasks
        if (t.get('note') or '').strip() or t.get('personal_due') is not None or t.get('status') != 'todo'
    )

    return {
        'view': view,
        'courses': courses,
        'course_summaries': course_summaries,
        'tasks': tasks,
        'announcements': announcements,
        'activities': activities,
        'files': files,
        'available_files': available_files,
        'gaps': gaps,
        'summary': {
            'courses_count': len(courses),
            'assignments_count': len([t for t in tasks if t.get('kind') == 'canvas']),
            'manual_tasks_count': len([t for t in tasks if t.get('kind') == 'manual']),
            'announcements_count': len(announcements),
            'changes_count': total_changes,
            'files_available_count': len(available_files),
            'files_available_bytes': sum(int(f.get('size') or 0) for f in available_files if isinstance(f.get('size'), (int, float))),
            'gaps_count': len(gaps),
            'notes_count': notes_count,
        },
    }


def _history_list(wb):
    exports_root = (wb.root.parent / 'exports').resolve()
    raw = wb.store.setting('semester_archives', []) or []
    records = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        dir_name = item.get('directory_name') or ''
        exists = bool(dir_name and (exports_root / dir_name).is_dir())
        records.append({
            'archive_id': item.get('archive_id'),
            'exported_at': item.get('exported_at'),
            'directory_name': dir_name,
            'zip_name': item.get('zip_name'),
            'summary': item.get('summary') or {},
            'files_copied': item.get('files_copied', 0),
            'total_bytes': item.get('total_bytes', 0),
            'gaps_count': item.get('gaps_count', 0),
            'exists': exists,
        })
    return records


def preview_archive(wb, scopes=None):
    """生成学期档案导出前的只读预览与缺口清单。"""
    with wb.lock:
        dataset = _collect_dataset(wb, scopes=scopes)
        return {
            'ok': True,
            'courses': dataset['course_summaries'],
            'summary': dataset['summary'],
            'gaps': dataset['gaps'][:60],
            'gaps_total': len(dataset['gaps']),
            'demo_mode': bool(dataset['view'].get('demo_semester')),
            'history': _history_list(wb),
        }


def _render_offline_html(dataset, copied_map, exported_at, archive_id, include_notes):
    """渲染零外链、纯自包含、支持检索与课程筛选的离线学期档案 HTML。"""
    courses = dataset['courses']
    tasks = dataset['tasks']
    announcements = dataset['announcements']
    activities = dataset['activities']
    files = dataset['files']
    gaps = dataset['gaps']
    summary = dataset['summary']
    is_demo = bool(dataset['view'].get('demo_semester'))

    course_sections = []
    for c in courses:
        sc = _scope_of(c)
        c_raw_code = str(c.get('code') or c.get('course') or sc)
        c_raw_name = str(c.get('course_name') or c.get('name') or sc)
        c_heading = c_raw_name if c_raw_name.startswith(c_raw_code) else f'{c_raw_code} · {c_raw_name}'
        c_code = html.escape(c_raw_code)
        c_term = html.escape(str((c.get('term') or {}).get('name') or '未注明学期'))
        c_tasks = [t for t in tasks if _scope_of(t) == sc]
        c_ann = [a for a in announcements if _scope_of(a) == sc]
        c_files = [f for f in files if _scope_of(f) == sc]

        task_cards = []
        for t in c_tasks:
            cs = t.get('canvas_status') or {}
            tv = t.get('task_view') or {}
            status_label = html.escape(str(tv.get('canvas_label') or cs.get('label') or '状态未知'))
            raw_due = t.get('source_due_at') or t.get('recorded_source_due_at') or t.get('source_due')
            due_str = _format_ts(raw_due) if raw_due else '未设置截止日期'
            personal_due = _format_ts(t.get('personal_due')) if t.get('personal_due') else '未设置'
            p_status = {'todo': '待处理', 'doing': '进行中', 'waiting': '稍后处理', 'done': '个人已完成', 'archived': '已归档'}.get(t.get('status'), '待处理')
            req_text = html.escape(str((t.get('work_entry') or {}).get('original_text') or t.get('text') or '暂无正文记录。'))

            changes = t.get('source_changes') or activities.get(t.get('key'), {}).get('source_changes') or []
            changes_html = ''
            if changes:
                rows_ch = []
                for ch in changes:
                    lbl = html.escape(' · '.join(ch.get('labels') or ['来源变化']))
                    obs = html.escape(_format_ts(ch.get('at')))
                    if 'due_at' in (ch.get('changed_fields') or []):
                        rows_ch.append(f'<li><b>{lbl}</b>（观察于 {obs}）：<code>{html.escape(_format_ts(ch.get("date_before")))}</code> → <code>{html.escape(_format_ts(ch.get("date_after")))}</code></li>')
                    else:
                        rows_ch.append(f'<li><b>{lbl}</b>（观察于 {obs}）</li>')
                changes_html = f'<div class="subblock"><h4>官方变更历史</h4><ul>{"".join(rows_ch)}</ul></div>'

            t_files = (t.get('local_files') or {}).get('entries') or []
            files_html = ''
            if t_files:
                f_items = []
                for f in t_files:
                    rel = copied_map.get(f.get('key'))
                    fname = html.escape(str(f.get('name') or '未命名文件'))
                    if rel:
                        f_items.append(f'<li><a href="{html.escape(quote(rel, safe="/"))}" target="_blank" rel="noopener noreferrer">{fname}</a> <span class="tag ok">已打包 · {_format_size(f.get("size"))}</span></li>')
                    else:
                        f_items.append(f'<li>{fname} <span class="tag warn">未打包（{html.escape(str(f.get("status") or "未缓存"))}）</span></li>')
                files_html = f'<div class="subblock"><h4>关联资料</h4><ul>{"".join(f_items)}</ul></div>'

            notes_html = ''
            if include_notes and ((t.get('note') or '').strip() or t.get('personal_due') is not None or t.get('status') != 'todo'):
                note_body = html.escape(str(t.get('note') or '无文字备注'))
                notes_html = (
                    f'<div class="personal-box"><b>我的计划与笔记</b>'
                    f'<p>个人进度：{html.escape(p_status)} · 个人目标：{html.escape(personal_due)}</p>'
                    f'<p class="note-body">{note_body}</p></div>'
                )

            search_note = (t.get("note") or "") if include_notes else ""
            task_cards.append(
                f'<article class="card searchable" data-course="{html.escape(sc)}" data-search="{html.escape((t.get("title","") + " " + search_note + " " + c_code).lower())}">'
                f'<div class="card-head"><h3>{html.escape(str(t.get("title") or "未命名作业"))}</h3>'
                f'<span class="tag">{status_label}</span></div>'
                f'<p class="meta">Canvas 截止：{html.escape(due_str)} · 观察时间：{html.escape(_format_ts(cs.get("observed_at") or t.get("observed_at")))}</p>'
                f'<details open><summary>作业要求原文</summary><pre class="prose">{req_text}</pre></details>'
                f'{changes_html}{files_html}{notes_html}'
                f'</article>'
            )

        ann_cards = []
        for a in c_ann:
            ann_cards.append(
                f'<article class="card searchable" data-course="{html.escape(sc)}" data-search="{html.escape((a.get("title","") + " " + (a.get("text") or "")).lower())}">'
                f'<div class="card-head"><h3>{html.escape(str(a.get("title") or "课程公告"))}</h3>'
                f'<span class="meta">{html.escape(_format_ts(a.get("source_published_at") or a.get("published_at")))}</span></div>'
                f'<pre class="prose">{html.escape(str(a.get("text") or "暂无正文。"))}</pre>'
                f'</article>'
            )

        file_rows = []
        for f in c_files:
            rel = copied_map.get(f.get('key'))
            fname = html.escape(str(f.get('name') or '未命名文件'))
            fpath = html.escape(str(f.get('folder_path') or '课程文件'))
            if rel:
                file_rows.append(
                    f'<tr class="searchable" data-course="{html.escape(sc)}" data-search="{html.escape((fname + " " + fpath + " " + c_code).lower())}">'
                    f'<td><a href="{html.escape(quote(rel, safe="/"))}" target="_blank" rel="noopener noreferrer">{fname}</a></td>'
                    f'<td>{fpath}</td><td>{_format_size(f.get("size"))}</td>'
                    f'<td><span class="tag ok">已打包原件</span></td></tr>'
                )
            else:
                file_rows.append(
                    f'<tr class="searchable" data-course="{html.escape(sc)}" data-search="{html.escape((fname + " " + fpath + " " + c_code).lower())}">'
                    f'<td>{fname}</td><td>{fpath}</td><td>{_format_size(f.get("size"))}</td>'
                    f'<td><span class="tag warn">{html.escape(str("未打包" if f.get("status") == "AVAILABLE" else f.get("status") or "未缓存"))}</span></td></tr>'
                )

        course_sections.append(
            f'<section class="course-section" data-course-section="{html.escape(sc)}">'
            f'<div class="course-header"><div><h2>{html.escape(c_heading)}</h2><p class="meta">{c_term} · {len(c_tasks)} 项作业 · {len(c_ann)} 条公告 · {len(c_files)} 份资料</p></div></div>'
            f'<h3>作业与要求</h3>'
            f'{"".join(task_cards) if task_cards else "<p class=meta>本课程暂无作业记录。</p>"}'
            f'<h3>课程公告</h3>'
            f'{"".join(ann_cards) if ann_cards else "<p class=meta>本课程暂无公告记录。</p>"}'
            f'<h3>课程资料清单</h3>'
            f'{("<table class=file-table><thead><tr><th>文件名</th><th>目录</th><th>大小</th><th>离线状态</th></tr></thead><tbody>" + "".join(file_rows) + "</tbody></table>") if file_rows else "<p class=meta>本课程暂无资料记录。</p>"}'
            f'</section>'
        )

    manual_tasks = [t for t in tasks if t.get('kind') == 'manual' and not _scope_of(t)]
    manual_html = ''
    if manual_tasks and include_notes:
        cards = []
        for t in manual_tasks:
            cards.append(
                f'<article class="card searchable" data-course="personal" data-search="{html.escape((t.get("title","") + " " + (t.get("note") or "")).lower())}">'
                f'<div class="card-head"><h3>{html.escape(str(t.get("title") or "个人待办"))}</h3><span class="tag">个人待办</span></div>'
                f'<p class="meta">个人目标：{html.escape(_format_ts(t.get("personal_due") or t.get("due_epoch")))}</p>'
                f'<p class="note-body">{html.escape(str(t.get("note") or "无备注"))}</p>'
                f'</article>'
            )
        manual_html = f'<section class="course-section" data-course-section="personal"><h2>个人待办（未绑定课程）</h2>{"".join(cards)}</section>'

    gaps_html = ''
    if gaps:
        gap_items = ''.join(
            f'<li><b>{html.escape(str(g.get("title") or ""))}</b>：{html.escape(str(g.get("detail") or ""))}</li>'
            for g in gaps
        )
        gaps_html = f'<section class="gaps-box"><h2>未打包与缺失清单（{len(gaps)} 项）</h2><p class="meta">CampusKeep 诚实记录导出时未在本地缓存或无法读取的项目，不冒充完整全量备份。</p><ul>{gap_items}</ul></section>'

    course_pills = ''.join(
        f'<button type="button" class="pill" data-filter-course="{html.escape(_scope_of(c))}">{html.escape(str(c.get("code") or c.get("course") or c.get("name") or _scope_of(c)))}</button>'
        for c in courses
    )

    return f'''<!doctype html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CampusKeep 离线学期档案 · {html.escape(archive_id)}</title>
<style>
:root{{--bg:#E7EDF5;--surface:#FFFFFF;--subtle:#F4F6FA;--ink:#0F172A;--muted:#64748B;--line:rgba(15,23,42,.09);--accent:#2B59FF;--accent-soft:#EEF3FF;--plan:#7C3AED;--plan-soft:#F3EEFF;--ok:#059669;--ok-bg:#E6F8F1;--amber:#D97706;--amber-bg:#FEF5E6;color-scheme:light dark}}
@media(prefers-color-scheme:dark){{:root{{--bg:#080B12;--surface:#121826;--subtle:#192235;--ink:#F1F5F9;--muted:#94A3B8;--line:rgba(255,255,255,.09);--accent:#6D93FF;--accent-soft:rgba(109,147,255,.16);--plan:#A78BFA;--plan-soft:rgba(167,139,250,.16);--ok:#34D399;--ok-bg:rgba(52,211,153,.16);--amber:#FBBF24;--amber-bg:rgba(251,191,36,.16)}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI","PingFang SC","Helvetica Neue",sans-serif;padding:28px 18px 64px}}
.wrap{{max-width:1040px;margin:0 auto;background:var(--surface);border:1px solid var(--line);border-radius:20px;padding:28px 32px;box-shadow:0 12px 36px rgba(15,23,42,.07)}}
header{{border-bottom:1px solid var(--line);padding-bottom:20px;margin-bottom:24px}}
h1{{margin:0 0 6px;font-size:26px;font-weight:750;letter-spacing:-.5px}}h2{{font-size:19px;margin:28px 0 12px}}h3{{font-size:15.5px;margin:18px 0 10px}}h4{{font-size:12.5px;margin:0 0 6px;color:var(--muted)}}
.meta{{color:var(--muted);font-size:13px;margin:4px 0}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:18px 0}}
.stat{{background:var(--subtle);border:1px solid var(--line);border-radius:12px;padding:12px 14px}}.stat b{{display:block;font-size:22px;color:var(--accent);font-variant-numeric:tabular-nums}}
.toolbar{{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:20px 0}}
.toolbar input{{flex:1 1 240px;padding:9px 13px;border-radius:10px;border:1px solid var(--line);background:var(--subtle);color:var(--ink);font:inherit}}
.pill{{border:1px solid var(--line);background:var(--surface);color:var(--muted);border-radius:999px;padding:6px 13px;font-size:12.5px;font-weight:600;cursor:pointer}}
.pill.active{{background:var(--accent-soft);color:var(--accent);border-color:var(--accent)}}
.card{{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:12px}}
.card-head{{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}}.card-head h3{{margin:0}}
.tag{{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:650;background:var(--accent-soft);color:var(--accent);white-space:nowrap}}
.tag.warn{{background:var(--amber-bg);color:var(--amber)}}.tag.ok{{background:var(--ok-bg);color:var(--ok)}}
.prose{{white-space:pre-wrap;font:14px/1.7 inherit;margin:8px 0 0;color:var(--ink);overflow-wrap:anywhere}}
.personal-box{{margin-top:12px;padding:12px 14px;border-radius:10px;background:var(--plan-soft);border:1px solid rgba(124,58,237,.22)}}
.note-body{{margin:6px 0 0;white-space:pre-wrap}}.subblock{{margin-top:12px;padding-top:10px;border-top:1px solid var(--line)}}
.subblock ul{{margin:6px 0 0;padding-left:18px;font-size:13px}}
.file-table{{width:100%;border-collapse:collapse;background:var(--surface);border:1px solid var(--line);border-radius:12px;overflow:hidden;font-size:13px}}
.file-table th,.file-table td{{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line)}}.file-table th{{color:var(--muted);font-weight:600;background:var(--subtle)}}
.gaps-box{{background:var(--amber-bg);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin:20px 0}}.gaps-box h2{{margin-top:0;color:var(--amber);font-size:16px}}
a{{color:var(--accent);text-decoration:none;font-weight:600}}a:hover{{text-decoration:underline}}[hidden]{{display:none!important}}
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>CampusKeep 离线学期档案</h1>
  <p class="meta">Own your academic history · 导出编号 {html.escape(archive_id)} · 生成时间 {html.escape(_format_ts(exported_at))}</p>
  <p class="meta">{"【合成演示数据，非真实 Canvas 记录】" if is_demo else "离线只读档案包 · 不包含登录凭据与 Token · 双击本地链接即可直接打开已打包原件。"}</p>
  <div class="stats">
    <div class="stat"><span>课程</span><b>{summary['courses_count']}</b></div>
    <div class="stat"><span>作业</span><b>{summary['assignments_count']}</b></div>
    <div class="stat"><span>已打包原件</span><b>{len(copied_map)}</b></div>
    <div class="stat"><span>个人笔记/计划</span><b>{summary['notes_count']}</b></div>
    <div class="stat"><span>未打包缺口</span><b>{len(gaps)}</b></div>
  </div>
</header>
{gaps_html}
<div class="toolbar">
  <input type="search" id="archive-search" placeholder="搜索作业标题、要求或个人笔记…" aria-label="搜索档案内容">
  <button type="button" class="pill active" data-filter-course="all">全部课程</button>
  {course_pills}
</div>
<main id="archive-main">
{"".join(course_sections)}
{manual_html}
</main>
</div>
<script>
(function(){{
  var activeCourse='all';
  var search=document.getElementById('archive-search');
  var pills=document.querySelectorAll('[data-filter-course]');
  function apply(){{
    var q=(search.value||'').trim().toLowerCase();
    document.querySelectorAll('.searchable').forEach(function(item){{
      var text=item.getAttribute('data-search')||'';
      item.hidden=Boolean(q&&text.indexOf(q)===-1);
    }});
    document.querySelectorAll('[data-course-section]').forEach(function(sec){{
      var sc=sec.getAttribute('data-course-section');
      var matchesCourse=(activeCourse==='all'||sc===activeCourse);
      if(!matchesCourse){{sec.hidden=true;return;}}
      if(!q){{sec.hidden=false;return;}}
      sec.hidden=!Array.prototype.some.call(sec.querySelectorAll('.searchable'),function(el){{return !el.hidden}});
    }});
  }}
  search.addEventListener('input',apply);
  pills.forEach(function(p){{
    p.addEventListener('click',function(){{
      activeCourse=p.getAttribute('data-filter-course');
      pills.forEach(function(b){{b.classList.toggle('active',b===p)}});
      apply();
    }});
  }});
}})();
</script>
</body>
</html>
'''


def _iter_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from _iter_strings(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _iter_strings(item)


def _assert_no_credentials_leaked(text_blobs):
    """拒绝导出文本中的 JSON 凭据字段。"""
    pattern = re.compile(r'"(?:' + '|'.join(CREDENTIAL_KEYS) + r')"\s*:', re.I)
    for blob in text_blobs:
        if pattern.search(blob):
            raise ValueError('archive_credential_leak_detected')


def export_archive(wb, scopes=None, include_files=True, include_notes=True, create_zip=True):
    """在 private/exports 下创建自包含离线学期档案包与清单。"""
    with wb.lock:
        dataset = _collect_dataset(wb, scopes=scopes)
        exports_root = (wb.root.parent / 'exports').resolve()
        exports_root.mkdir(parents=True, exist_ok=True)
        safe_chmod(exports_root, 0o700)

        now = dt.datetime.now(app_timezone())
        exported_at = now.isoformat()
        archive_id = f"{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        dir_name = f"CampusKeep-Archive-{archive_id}"
        final_dir = exports_root / dir_name
        staging_dir = exports_root / f".staging-{archive_id}"
        zip_name = f'{dir_name}.zip' if create_zip else None
        tmp_zip = exports_root / f'.{zip_name}.tmp' if create_zip else None
        final_zip = exports_root / zip_name if create_zip else None
        if any(path.exists() or path.is_symlink() for path in (final_dir, staging_dir, tmp_zip, final_zip) if path is not None):
            raise FileExistsError('archive_directory_collision')
        staging_dir.mkdir(mode=0o700)
        safe_chmod(staging_dir, 0o700)

        copied_files = []
        copied_map = {}
        runtime_gaps = list(dataset['gaps'])
        if not include_files:
            runtime_gaps.extend({
                'kind': 'file_excluded', 'scope': _scope_of(entry),
                'file_key': entry.get('key'), 'title': entry.get('name') or entry.get('key'),
                'detail': '本次导出未选择打包原件。',
            } for entry in dataset['available_files'])
        total_bytes = 0
        manifest_files = []
        directory_published = False
        zip_published = False

        try:
            # 1. 复制已验证本地原件（按 scope / file_id / version[:12] 严格隔离，写临时文件验证后再发布）
            if include_files:
                catalog = Catalog(wb.root, canvas_url())
                for entry in dataset['available_files']:
                    key = entry.get('key')
                    sc = _scope_of(entry) or 'unscoped'
                    fid = _safe_filename(entry.get('file_id') or 'file', 'file')
                    ver = _safe_filename(str(entry.get('version') or 'v0')[:12], 'v0')
                    fname = _safe_filename(entry.get('name') or entry.get('filename') or 'material', 'material')
                    rel_parent = Path('files') / _safe_filename(sc, 'course') / fid / ver
                    dest_parent = staging_dir / rel_parent
                    dest_tmp = None
                    try:
                        dest = fit_path_for_windows(dest_parent, fname, reserve_suffix_units=20)
                        rel = dest.relative_to(staging_dir)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest_tmp = dest.with_name(f'.{dest.name}.{uuid.uuid4().hex[:8]}.tmp')
                        with catalog.open_verified(key) as verified:
                            with dest_tmp.open('wb') as out_handle:
                                shutil.copyfileobj(verified.stream, out_handle)
                                out_handle.flush()
                                os.fsync(out_handle.fileno())
                            if not verified.unchanged():
                                raise ValueError('archive_source_file_changed')
                        atomic_replace_with_retry(dest_tmp, dest)
                        dest_tmp = None
                        safe_chmod(dest, 0o600)
                        sha = _sha256_file(dest)
                        fsize = dest.stat().st_size
                        total_bytes += fsize
                        rel_str = rel.as_posix()
                        copied_map[key] = rel_str
                        copied_files.append({
                            'key': key,
                            'scope': sc,
                            'file_id': entry.get('file_id'),
                            'version': entry.get('version'),
                            'name': entry.get('name'),
                            'relative_path': rel_str,
                            'size': fsize,
                            'sha256': sha,
                        })
                        manifest_files.append({'path': rel_str, 'size': fsize, 'sha256': sha})
                    except Exception as error:
                        if dest_tmp is not None:
                            try:
                                dest_tmp.unlink(missing_ok=True)
                            except OSError:
                                pass
                        runtime_gaps.append({
                            'kind': 'file_copy_failed',
                            'scope': sc,
                            'file_key': key,
                            'title': entry.get('name') or key,
                            'detail': f'导出时未能读取或验证原件（{type(error).__name__}），已跳过该文件。',
                        })

            # 2. 写入每门课的个人计划与笔记 Markdown
            if include_notes:
                notes_dir = staging_dir / 'notes'
                notes_dir.mkdir(mode=0o700, exist_ok=True)
                by_scope = {}
                for task in dataset['tasks']:
                    by_scope.setdefault(_scope_of(task) or 'personal', []).append(task)
                for sc, rows in sorted(by_scope.items()):
                    lines = [f'# {sc} · 个人学习计划与笔记', f'导出时间：{exported_at}', '']
                    has_content = False
                    for t in rows:
                        note_txt = (t.get('note') or '').strip()
                        if note_txt or t.get('personal_due') is not None or t.get('status') != 'todo':
                            has_content = True
                            p_due = _format_ts(t.get('personal_due')) if t.get('personal_due') else '未设置'
                            lines.append(f"## {t.get('title') or t.get('key')}")
                            lines.append(f"- 个人进度：{t.get('status', 'todo')} | 个人目标：{p_due}")
                            if note_txt:
                                lines.append(f"- 笔记：{note_txt}")
                            lines.append('')
                    if has_content:
                        rel_note = Path('notes') / f'{_safe_filename(sc, "notes")}-notes.md'
                        note_text = '\n'.join(lines)
                        _assert_no_credentials_leaked([note_text])
                        note_bytes = note_text.encode('utf-8')
                        (staging_dir / rel_note).write_bytes(note_bytes)
                        manifest_files.append({
                            'path': rel_note.as_posix(),
                            'size': len(note_bytes),
                            'sha256': _sha256_bytes(note_bytes),
                        })
                        total_bytes += len(note_bytes)

            # 3. 写入自包含离线 HTML 阅读器
            dataset_for_render = dict(dataset, gaps=runtime_gaps)
            html_text = _render_offline_html(dataset_for_render, copied_map, exported_at, archive_id, include_notes)
            _assert_no_credentials_leaked([html.unescape(html_text)])
            html_bytes = html_text.encode('utf-8')
            (staging_dir / 'index.html').write_bytes(html_bytes)
            manifest_files.append({
                'path': 'index.html',
                'size': len(html_bytes),
                'sha256': _sha256_bytes(html_bytes),
            })
            total_bytes += len(html_bytes)

            # 4. 写入 COVERAGE.md
            cov_lines = [
                f'# CampusKeep 离线学期档案覆盖说明 ({archive_id})',
                '',
                f'- 导出时间：{exported_at}',
                f'- 涵盖课程：{dataset["summary"]["courses_count"]} 门',
                f'- 涵盖作业：{dataset["summary"]["assignments_count"]} 项',
                f'- 已打包原件：{len(copied_files)} 份',
                f'- 未打包/缺失项：{len(runtime_gaps)} 项',
                '',
                '> 说明：本档案仅包含用户在本地合法取得并验证过的副本及个人计划；不包含 Canvas Token、Cookie 或账号凭据。',
                '',
            ]
            if runtime_gaps:
                cov_lines.append('## 缺失与未打包清单')
                for g in runtime_gaps:
                    cov_lines.append(f'- [{g.get("scope", "")}] {g.get("title", "")}：{g.get("detail", "")}')
            cov_text = '\n'.join(cov_lines) + '\n'
            _assert_no_credentials_leaked([cov_text])
            cov_bytes = cov_text.encode('utf-8')
            (staging_dir / 'COVERAGE.md').write_bytes(cov_bytes)
            manifest_files.append({
                'path': 'COVERAGE.md',
                'size': len(cov_bytes),
                'sha256': _sha256_bytes(cov_bytes),
            })
            total_bytes += len(cov_bytes)

            # 5. 写入 MANIFEST.json
            manifest = {
                'schema': 'campuskeep.semester-archive.v1',
                'archive_id': archive_id,
                'exported_at': exported_at,
                'demo_mode': bool(dataset['view'].get('demo_semester')),
                'include_files': bool(include_files),
                'include_notes': bool(include_notes),
                'courses': dataset['course_summaries'],
                'summary': {**dataset['summary'], 'files_copied': len(copied_files), 'gaps_count': len(runtime_gaps)},
                'gaps': runtime_gaps,
                'copied_files': copied_files,
                'files': manifest_files,
            }
            manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'
            _assert_no_credentials_leaked([manifest_text, *_iter_strings(manifest)])
            manifest_bytes = manifest_text.encode('utf-8')
            (staging_dir / 'MANIFEST.json').write_bytes(manifest_bytes)
            total_bytes += len(manifest_bytes)

            # 6. 先完成 ZIP，再发布目录、ZIP 与历史记录；失败只撤回本次新建产物。
            if create_zip:
                allowed_rel_paths = sorted({m['path'] for m in manifest_files} | {'MANIFEST.json'})
                with zipfile.ZipFile(tmp_zip, 'x', compression=zipfile.ZIP_DEFLATED) as zf:
                    for rel_str in allowed_rel_paths:
                        file_path = staging_dir / rel_str
                        arcname = Path(dir_name) / rel_str
                        zf.write(file_path, arcname.as_posix())
                safe_chmod(tmp_zip, 0o600)

            staging_dir.rename(final_dir)
            directory_published = True
            if create_zip:
                atomic_replace_with_retry(tmp_zip, final_zip)
                zip_published = True

            record = {
                'archive_id': archive_id,
                'exported_at': exported_at,
                'directory_name': dir_name,
                'zip_name': zip_name,
                'summary': manifest['summary'],
                'files_copied': len(copied_files),
                'total_bytes': total_bytes,
                'gaps_count': len(runtime_gaps),
            }
            history = [r for r in (wb.store.setting('semester_archives', []) or []) if isinstance(r, dict)]
            history.insert(0, record)
            wb.store.set_setting('semester_archives', history[:20])
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            if directory_published:
                shutil.rmtree(final_dir)
            if tmp_zip is not None:
                tmp_zip.unlink(missing_ok=True)
            if zip_published:
                final_zip.unlink()
            raise

        return {
            'ok': True,
            'archive': {**record, 'exists': True},
            'gaps': runtime_gaps[:30],
        }


def reveal_archive(wb, archive_id):
    """安全地在 Finder 中显示已导出的学期档案目录。"""
    if not isinstance(archive_id, str) or not SAFE_ARCHIVE_ID_RE.fullmatch(archive_id):
        raise ValueError('invalid_archive_id')
    exports_root = (wb.root.parent / 'exports').resolve()
    records = wb.store.setting('semester_archives', []) or []
    match = next((r for r in records if isinstance(r, dict) and r.get('archive_id') == archive_id), None)
    if not match:
        raise ValueError('archive_not_found')
    dir_name = match.get('directory_name') or ''
    target = (exports_root / dir_name).resolve()
    if not dir_name or target.parent != exports_root or is_reparse_or_symlink(target) or not target.is_dir():
        raise ValueError('archive_path_unavailable')
    try:
        from rc_runtime import dispatch_archive_reveal
        return dispatch_archive_reveal(target)
    except ImportError:
        if not open_path_native(target, reveal=True):
            raise ValueError('archive_reveal_failed')
        return {'ok': True, 'status': 'OPEN_REQUESTED'}
