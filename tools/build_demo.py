#!/usr/bin/env python3
"""Build a self-contained synthetic semester. Does not install or launch it.

构建独立合成演示 App；不安装、不启动、不读取 Canvas 或用户课程。
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / 'src')]


def seed(root):
    from sync import Store
    from local_files import version
    from study_portal import build as build_index
    from workbench_store import Store as PersonalStore
    clock = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    iso = lambda d: d.isoformat()
    courses = []
    titles = [
        ['特征缩放与梯度下降', '分类模型实验', '模型评估报告', '决策树实践', '聚类结果复盘', '学习曲线分析', '期末项目提案'],
        ['关系模型与查询', 'SQL 联接练习', '索引选择报告', '事务与并发实验', '数据清洗笔记', '数据库设计', '数据仓库小项目'],
        ['需求与验收标准', '架构决策记录', '单元测试实践', '代码评审复盘', '迭代计划', '发布与回滚演练'],
    ]
    for cid, name in enumerate(['机器学习基础', '数据系统设计', '软件工程实践'], 1):
        courses.append({'id': cid, 'course_code': 'DEMO10' + str(cid),
                        'name': 'DEMO10' + str(cid) + ' · ' + name + '（合成）',
                        'test_data': True, 'workflow_state': 'available',
                        'term': {'id': 202601, 'name': '2026 秋 · 合成演示学期'},
                        'enrollments': [{'type': 'student', 'enrollment_state': 'active'}]})
    store = Store(root)
    planned = []
    submissions = {}
    store.ingest('account', 'known_courses', courses, 'demo-courses', observed_at=iso(clock))
    for course, names in zip(courses, titles):
        cid = course['id']; scope = 'course_' + str(cid); assignments = []
        for j, title in enumerate(names):
            aid = cid * 100 + j + 1
            # 第 1 门课的第 2 项设为已过截止 1 天且未提交，演示漏交醒目提醒
            if cid == 1 and j == 1:
                due = clock.replace(hour=23, minute=59, second=0, microsecond=0) - dt.timedelta(days=1)
            else:
                due = clock.replace(hour=23, minute=59, second=0, microsecond=0) + dt.timedelta(days=j + 1)
            workflow = 'submitted' if j in (2, 5) else 'graded' if j == 4 else 'unsubmitted'
            needs_resubmission = (cid == 2 and j == 3)
            submission = {
                'workflow_state': workflow,
                'submitted_at': iso(clock - dt.timedelta(days=1)) if workflow != 'unsubmitted' else None,
                'score': 92 if workflow == 'graded' else None,
                'grade': 'A-' if workflow == 'graded' else None,
            }
            if needs_resubmission:
                submission['workflow_state'] = 'submitted'
                submission['submitted_at'] = iso(clock - dt.timedelta(days=2))
            body = {'id': aid, 'name': title, 'published': True, 'due_at': iso(due),
                    'html_url': f'https://canvas.example.invalid/courses/{cid}/assignments/{aid}',
                    'submission_types': ['online_upload'], 'submission': submission,
                    'description': f'<p>【合成演示资料，不是真实课程要求】{title}。</p><ol><li>阅读关联讲义，记录核心概念。</li><li>完成一个小实验并写出分析。</li><li>提交 PDF 报告与可复现代码。</li></ol><p>个人计划和来源记录分别保存。</p><p><a class="instructure_file_link" href="https://canvas.example.invalid/courses/{cid}/files/{cid * 1000 + 1}/download">本周讲义.pdf</a></p>'}
            assignments.append(body)
            submissions[scope + '/assignments/' + str(aid)] = submission
            personal_due = clock.replace(hour=18, minute=0, second=0, microsecond=0) + dt.timedelta(days=0 if j == 0 else j)
            # 覆盖多样化真实学生场景：
            # j==0: 今日个人目标 + 进行中 + 详细笔记
            # j==2: Canvas 已提交，但学生自己保留了复盘计划（验证「继续我的计划」）
            # j==6: 历史已归档项
            p_status = 'archived' if j == 6 else 'doing' if j in (0, 2) else 'done' if workflow in ('submitted', 'graded') else 'todo'
            p_due = personal_due.timestamp() if (workflow == 'unsubmitted' or j == 2) else None
            p_note = ('演示个人计划：先读讲义，再跑实验，最后复查报告。' if j == 0
                      else '已提交初版报告，准备结合实验数据再写一段复盘总结。' if j == 2
                      else '')
            planned.append((scope + '/assignments/' + str(aid), {'status': p_status,
                            'personal_due': p_due,
                            'note': p_note,
                            'reminder_offset': 'off'}))
        before = [dict(a) for a in assignments]
        before[0]['due_at'] = iso(dt.datetime.fromisoformat(assignments[0]['due_at']) - dt.timedelta(days=2))
        store.ingest(scope, 'assignments', before, 'demo-before', observed_at=iso(clock - dt.timedelta(hours=2)))
        store.ingest(scope, 'assignments', assignments, 'demo-after', observed_at=iso(clock - dt.timedelta(minutes=30)))
        folders = [
            {'id': cid * 100 + 1, 'name': 'course files', 'parent_folder_id': None, 'context_id': cid, 'context_type': 'Course'},
            {'id': cid * 100 + 2, 'name': 'Lectures', 'parent_folder_id': cid * 100 + 1, 'context_id': cid, 'context_type': 'Course'},
            {'id': cid * 100 + 3, 'name': 'Week 1', 'parent_folder_id': cid * 100 + 2, 'context_id': cid, 'context_type': 'Course'},
            {'id': cid * 100 + 4, 'name': 'Assignments', 'parent_folder_id': cid * 100 + 1, 'context_id': cid, 'context_type': 'Course'},
        ]
        store.ingest(scope, 'folders', folders, 'demo-folders', observed_at=iso(clock))
        files = []
        for fid, filename, content_type, folder_id in [
            (cid * 1000 + 1, 'Week1_Lecture_Slides.pdf', 'application/pdf', cid * 100 + 3),
            (cid * 1000 + 2, 'Lab1_Assignment_Checklist.md', 'text/markdown', cid * 100 + 4),
        ]:
            if filename.endswith('.pdf'):
                text = f'DEMO10{cid} - Synthetic course material. Read, experiment, reflect.'
                stream = f'BT /F1 14 Tf 50 720 Td ({text}) Tj ET'.encode()
                bodies = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                          b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
                          b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream',
                          b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
                chunks = [b'%PDF-1.4\n']; offsets = []
                for number, body in enumerate(bodies, 1):
                    offsets.append(sum(map(len, chunks))); chunks.append(str(number).encode() + b' 0 obj\n' + body + b'\nendobj\n')
                xref = sum(map(len, chunks))
                chunks.append(b'xref\n0 6\n0000000000 65535 f \n' + b''.join(('%010d 00000 n \n' % n).encode() for n in offsets))
                chunks.append(('trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % xref).encode())
                data = b''.join(chunks)
            else:
                data = '# 合成演示 · 实验检查清单\n\n- 说明输入与预期输出\n- 保留实验参数与复现方法\n- 对照要求复查结果\n'.encode()
            body = {'id': fid, 'course_id': cid, 'folder_id': folder_id, 'filename': filename, 'display_name': filename,
                    'content-type': content_type, 'size': len(data), 'updated_at': iso(clock - dt.timedelta(days=1)),
                    'url': f'https://canvas.example.invalid/courses/{cid}/files/{fid}/download'}
            revision = version(body); path = root / 'courses' / scope / 'files' / str(fid) / revision / filename
            path.parent.mkdir(parents=True); path.write_bytes(data)
            store.db.execute('insert into downloads values(?,?,?,?,?)', (scope, str(fid), revision, str(path), hashlib.sha256(data).hexdigest()))
            files.append(body)
        store.db.commit()
        store.ingest(scope, 'files', files, 'demo-files', observed_at=iso(clock))
        store.ingest(scope, 'announcements', [{'id': cid * 10, 'title': '合成演示 · 本周实验与作业安排',
                       'posted_at': iso(clock - dt.timedelta(hours=4)), 'published_at': iso(clock - dt.timedelta(hours=4)),
                       'html_url': f'https://canvas.example.invalid/courses/{cid}/discussion_topics/{cid * 10}',
                       'message': '<p>演示通知：请阅读本周讲义，先完成实验，再检查报告。此内容不来自真实 Canvas。</p>'}],
                     'demo-announcements', observed_at=iso(clock))
    store.db.commit(); store.db.close()
    (root / 'DEMO_SEMESTER.json').write_text(json.dumps({'kind': 'synthetic_display_only_not_online_proof',
                                                         'submissions': submissions}, ensure_ascii=False, indent=2) + '\n', encoding="utf-8")
    payload = build_index(root)
    personal = PersonalStore(root)
    for key, state in planned:
        personal.save_state(key, state, event='synthetic_demo_seed')
    assert len(payload['courses']) == 3 and len(planned) == 20
    return {'courses': 3, 'assignments': 20, 'cached_materials': 6, 'changed_deadlines': 3,
            'submission_source': 'synthetic display fields, not a verified online receipt'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output-root', type=Path, required=True)
    p.add_argument('--runtime-resources', type=Path, required=True)
    p.add_argument('--port', type=int, default=18603)
    args = p.parse_args()
    base = args.output_root.expanduser().resolve()
    if base.exists():
        raise ValueError('demo_requires_fresh_output_root')
    donor = args.runtime_resources.resolve()
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=REPO, text=True).strip()
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=REPO, text=True).strip():
        raise ValueError('demo_requires_clean_committed_checkout')
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(('127.0.0.1', args.port))
    os.umask(0o077)
    private = base / 'private'; root = private / 'data'
    root.mkdir(parents=True, mode=0o700)
    for name in ('recordings', 'logs', 'tmp'):
        (private / name).mkdir(mode=0o700)
    config = private / 'config.json'
    config.write_text(json.dumps({'canvas_url': 'https://canvas.example.invalid', 'data_root': str(root),
                       'recordings_root': str(private / 'recordings'), 'timezone': 'Asia/Shanghai',
                       'cloud_adapter': {'type': 'disabled'}, 'rc_offline': True, 'rc2_desktop': False,
                       'rc41': False, 'rc52': True, 'rc53': True, 'hide_synthetic_courses': False,
                       'demo_semester': True}, ensure_ascii=False, indent=2) + '\n', encoding="utf-8")
    config.chmod(0o600)
    os.environ['CAMPUSKEEP_CONFIG'] = str(config)
    os.environ['TMPDIR'] = str(private / 'tmp')
    import tempfile
    tempfile.tempdir = str(private / 'tmp')
    from tools.develop import stage_service_sources
    from service_resources import resource_files, resource_digest
    stage = base / 'service-input'
    stage_service_sources(commit, stage)
    for name in ('pypdf', 'typing_extensions.py', 'third_party'):
        source = donor / 'service' / name
        if source.is_dir(): shutil.copytree(source, stage / name)
        else: shutil.copy2(source, stage / name)
    sys.path.append(str(stage))
    seeded = seed(root)
    app = base / 'CampusKeep Demo.app'
    resources = app / 'Contents/Resources'
    python = resources / 'python/bin/python3.13'
    files = resource_files(stage)
    identity = lambda path: hashlib.sha256(str(path).encode()).hexdigest()
    manifest = {'version': 1, 'python_executable': str(python),
                'python_sha256': hashlib.sha256((donor / 'python/bin/python3.13').read_bytes()).hexdigest(),
                'release_directory': str(resources / 'service'), 'files': files,
                'code_resources_sha256': resource_digest(files), 'root': str(root),
                'root_identity': identity(root), 'root_device': root.stat().st_dev, 'root_inode': root.stat().st_ino,
                'config_path': str(config), 'config_identity': identity(config),
                'server_sha256': files['workbench_server.py'], 'source_commit': commit}
    manifest_path = base / 'ServiceManifest.input.json'
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding="utf-8")
    from build_native import build
    build(app, service_manifest=manifest_path, offline_rc=True, service_source=stage,
          rc2_port=args.port, demo_runtime=donor)
    print(json.dumps({'app': str(app), 'source_commit': commit, 'data_root': str(root),
                      'bundle_id': 'io.github.537lab.campuskeep.demo.m1.20261122',
                      'port': args.port, 'seed': seeded, 'installed': False, 'launched': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
