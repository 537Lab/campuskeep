"""Settings metadata and metadata-only inspection; no config/credential contents."""
import html
import re
import stat
from pathlib import Path

# One module catalog for API, UI and module-specific documentation links.
MODULES = (
    dict(id='canvas', name='Canvas 核心同步 / Core sync', maturity='core',
         purpose='保留可访问的课程、文件和原始历史。 / Preserve accessible courses, files and source history.',
         effects='会读取 Canvas API、下载资料并写入本地历史；不会提交作业。 / Reads Canvas and downloads files; no assignment submission.',
         setup='先安装本地核心，确认学校允许使用 API token，再通过本机隐藏输入保存凭证；首次联网需你主动执行。 / Install the core and store the token locally before explicitly running sync.',
         heading='## 1. 基础环境', anchor='canvas', evidence='config', source='src/sync.py'),
    dict(id='schedule', name='定时同步 / Scheduler', maturity='core',
         purpose='按计划采集，合盖暂停并检查错过的轮次。 / Scheduled collection with lid deferral and missed-slot checks.',
         effects='启用后台计划会自动访问 Canvas 并写入本地资料。 / Enabling the schedule causes automatic Canvas reads and local writes.',
         setup='先验证手动同步，再按安装指南启用计划；当前页面不检查或注册系统后台任务。 / Verify manual sync before installing a schedule; this page does not inspect or register jobs.',
         heading='## 4. 定时同步', anchor='schedule', evidence=None, source='install.py'),
    dict(id='cloud', name='云盘镜像 / Cloud mirror', maturity='optional',
         purpose='单向发布课程文件与阅读副本；上传成功不证明 GPT 能读取。 / One-way course-file and reading-copy publishing; upload does not prove GPT access.',
         effects='可能上传课程文本和笔记到云盘，本地文件夹也可能由云盘客户端上传。 / May upload course content and notes, including through a synced local folder.',
         setup='默认关闭。新建空的专用目标目录，按指南选择本地文件夹或 rclone；另行验证云端和 GPT 读取。 / Disabled by default; use a new empty dedicated destination and separately verify cloud/GPT access.',
         heading='## 5. 可选云盘镜像与 GPT 读取', anchor='cloud', evidence='config', source='src/sync.py'),
    dict(id='ai', name='AI 摘要与翻译 / Summaries and translation', maturity='experimental',
         purpose='为选定公告和作业生成中文解读，保留原文。 / Chinese explanations for selected notices and assignments with originals retained.',
         effects='启用且同意 provider 后会发送选定文本，可能产生费用。 / Enabled, consented providers receive selected text and may charge fees.',
         setup='默认不要求 AI。单独选择 provider、发送范围和预算，安全保存密钥并用无隐私示例验证。 / Choose a provider, scope and budget, store keys safely and verify with a nonsensitive sample.',
         heading='## 6. 可选翻译和摘要', anchor='ai', evidence='translation', source='src/study_briefs.py'),
    dict(id='classroom', name='课堂录音与转写 / Classroom transcription', maturity='experimental',
         purpose='本机转写录音，展示时间轴和课件匹配候选。 / Local transcription, timelines and candidate course-material matches.',
         effects='转写使用本机算力并写入结果；主动选择云端导出会上传文字。 / Uses local compute and writes transcripts; explicitly chosen cloud exports upload text.',
         setup='安装受支持的本地 ASR 引擎和模型，按课程目录放入原音并授予目录访问；需要时安装 ffmpeg。 / Install a supported local ASR engine/model, use the course recording folders and grant folder access; ffmpeg may be needed.',
         heading='## 7. 可选课堂录音转写和资料匹配', anchor='classroom', evidence='config', source='src/classroom_library.py'),
    dict(id='reminders', name='Apple 提醒事项 / Apple Reminders', maturity='experimental',
         purpose='把符合来源门控的事项和个人待办接入系统提醒。 / System reminders for source-gated items and personal tasks.',
         effects='授权与同步会创建或修改提醒事项；iCloud 可能同步到其他设备。 / Authorization and sync can create/change reminders and propagate through iCloud.',
         setup='先单独构建原生助手，再授予提醒事项权限，并用测试事项验证保存和读回；来源日期仍受可信门控。 / Build the helper, grant Reminders access and verify test-item readback; source dates remain trust-gated.',
         heading='## 8. 可选 Apple Reminders 与系统通知', anchor='native', evidence='native', source='src/native_reminders.py'),
    dict(id='notifications', name='系统通知 / Native notifications', maturity='experimental',
         purpose='在本机展示可点击的变化通知。 / Clickable local change notifications.',
         effects='会在系统显示通知；显示受权限和专注模式影响。 / Displays system notifications, subject to permissions and Focus settings.',
         setup='需要原生助手与独立通知权限，先验证测试通知；文件存在不证明系统允许通知。 / Requires the helper and notification permission; verify a test notification separately.',
         heading='## 8. 可选 Apple Reminders 与系统通知', anchor='native', evidence='native', source='macos/main.swift'),
    dict(id='gmail', name='Gmail 只读缓存 / Read-only mail cache', maturity='optional',
         purpose='限量读取邮件到独立本地缓存，不合并进 Canvas 界面。 / Bounded mail reads into a separate local cache, outside the Canvas UI.',
         effects='会访问 Gmail 并把邮件正文保存本机；不发送、修改或删除邮件。 / Reads Gmail and caches message bodies locally; no mail sending/modification/deletion.',
         setup='默认关闭。自行配置 Google OAuth Desktop client、只读授权与限定查询；凭证只在本机设置。 / Disabled by default; configure an OAuth Desktop client, read-only authorization and a narrow query locally.',
         heading='## 9. 邮箱接入', anchor='gmail', evidence='config', source='src/gmail_readonly.py'),
    dict(id='native', name='原生窗口与助手 / Native wrapper and helper', maturity='experimental',
         purpose='用原生窗口打开工作台，提供系统提醒与通知桥接。 / Opens the workbench in a native window and bridges system reminders/notifications.',
         effects='安装会写入应用目录；授权后相关模块可能修改系统状态。 / Installation writes application files; authorized integrations can change system state.',
         setup='Apple Silicon、macOS 14+、匹配的 Swift/SDK 工具链；公开安装器不构建助手，没有预编译签名应用。 / Requires Apple Silicon, macOS 14+ and matching Swift/SDK tools; no installer-built or signed precompiled helper.',
         heading='## 8. 可选 Apple Reminders 与系统通知', anchor='native', evidence='native', source='macos/main.swift'),
)
STATUS_LABELS = {
    'UNKNOWN': '未知 / Unknown',
    'NOT_CONFIGURED': '未发现配置文件 / No configuration file found',
    'FILE_PRESENT': '配置文件存在 · 未核验 / File present, not checked',
    'NOT_INSTALLED': '未发现助手文件 / Helper file not found',
    'HELPER_PRESENT': '助手文件存在 · 未核验 / Helper present, not checked',
}
DOCUMENTS = {'setup': 'docs/setup.md', 'modules': 'docs/modules.md',
             'features': 'docs/features-and-dependencies.md', 'privacy': 'docs/privacy.md'}


def regular_file_status(path):
    """Only lstat metadata; never follow aliases or open configuration contents."""
    path = Path(path).absolute()
    try:
        # Reject symlink ancestors too, before inspecting the next component.
        for parent in reversed(path.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode):
                return 'UNKNOWN'
        info = path.lstat()
        return 'FILE_PRESENT' if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else 'UNKNOWN'
    except FileNotFoundError:
        return 'NOT_CONFIGURED'
    except OSError:
        return 'UNKNOWN'


def settings_snapshot(config_file, translation_file, native_binary):
    evidence = {'config': regular_file_status(config_file),
                'translation': regular_file_status(translation_file),
                'native': regular_file_status(native_binary)}
    rows = []
    for module in MODULES:
        status = evidence.get(module['evidence'], 'UNKNOWN')
        if module['evidence'] == 'native':
            status = {'FILE_PRESENT': 'HELPER_PRESENT', 'NOT_CONFIGURED': 'NOT_INSTALLED'}.get(status, status)
        rows.append({k: module[k] for k in ('id', 'name', 'maturity', 'purpose', 'effects', 'setup')} | {
            'status': status, 'status_label': STATUS_LABELS[status],
            'enabled': 'UNKNOWN', 'runtime': 'UNKNOWN',
            'availability': 'SOURCE_SUPPORTED',
            'evidence_note': '仅检查文件类型/存在；不读取内容、凭证、权限或历史运行结果。共享配置存在不证明此模块已配置。 / File metadata only; a shared file does not establish module configuration, permissions or runtime success.',
            'docs_path': 'docs/setup.md#' + module['anchor'],
            'docs_url': '/docs/setup#' + module['anchor'],
        })
    return {'schema_version': 1, 'read_only': True, 'modules': rows,
            'index_url': '/docs/modules', 'index_path': 'docs/modules.md',
            'note': '查看与刷新不会启用模块、测试连接或触发同步。启用/运行状态未知；文件存在不证明配置有效，缺少记录不证明关闭。 / Viewing and refreshing do not enable modules, test connections or sync. Enabled/runtime states are unknown.'}


def documentation_page(key, repo_root):
    """Serve only fixed repository docs; escape all prose and preserve fixed anchors."""
    if key not in DOCUMENTS:
        return None
    directory = Path(repo_root)
    if not (directory / 'docs').is_dir():
        directory = directory.parent  # source src/ versus installed app/
    content = (directory / DOCUMENTS[key]).read_text(encoding='utf-8')
    # Render only fixed relative doc links and explicit safe anchors. No raw HTML.
    escaped = html.escape(content)
    escaped = re.sub(r'&lt;a id=&quot;([a-z]+)&quot;&gt;&lt;/a&gt;', r'</pre><span id="\1"></span><pre>', escaped)
    escaped = re.sub(r'\[([^\]\n]+)\]\((setup|features-and-dependencies|privacy|modules)\.md(#[a-z]+)?\)',
                     lambda m: '<a href="/docs/' + {'features-and-dependencies':'features'}.get(m[2], m[2]) + (m[3] or '') + '">' + m[1] + '</a>', escaped)
    return ('<!doctype html><html lang="zh-Hans"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>CampusKeep · 模块指南 / Module guide</title><link rel="stylesheet" href="/app.css">'
            '<body class="settings-doc"><a href="/#settings">返回 Settings / Back</a> · <a href="/docs/modules">模块目录 / Modules</a><pre>'
            + escaped + '</pre></body></html>').encode()
