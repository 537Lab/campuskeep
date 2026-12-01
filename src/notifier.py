"""本地到期原生通知引擎与单条任务系统日历导入（macOS / Windows 跨平台）。

特点：
- 仅依据本机已保存的 personal_due（个人提醒时间）触发系统原生通知，零网络、零外部依赖；
- 通过 (task_key, personal_due) 去重记录，绝不重复轰炸；
- 支持单条任务生成含 VALARM 提醒的 .ics 并交由系统日历（macOS Apple 日历 / Windows 日历）直接打开导入。
"""
from contextlib import nullcontext
import datetime as dt
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

NOTIFIED_KEY = "rc610_notified_reminders"
NOTIFY_PREF_KEY = "rc610_notify_enabled"


def _escape_applescript(text):
    return str(text or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")[:180]


def send_os_notification(title, body, *, launch_guard=None):
    """发送系统原生桌面通知（macOS 交由 Swift 宿主 UNUserNotificationCenter 发送应用级通知，避免脚本图标；Windows 使用 Toast）。"""
    safe_title = _escape_applescript(title or "CampusKeep")
    safe_body = _escape_applescript(body or "")
    if sys.platform == "darwin":
        # macOS 原生应用内统一通过 Swift 宿主 UNUserNotificationCenter 投递应用通知（带 CampusKeep 图标），
        # 不再调用 osascript（否则系统通知会显示脚本编辑器图标）。
        return True
    if sys.platform == "win32":
        try:
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                "$n = $t.GetElementsByTagName('text');"
                f"$n.Item(0).AppendChild($t.CreateTextNode('{safe_title.replace(chr(39), '')}')) > $null;"
                f"$n.Item(1).AppendChild($t.CreateTextNode('{safe_body.replace(chr(39), '')}')) > $null;"
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($t);"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('CampusKeep').Show($toast);"
            )
            from platform_compat import windows_system_exe
            argv = [windows_system_exe("powershell.exe"), "-NoProfile", "-Command", ps]
            guard = launch_guard(argv) if callable(launch_guard) else nullcontext()
            with guard:
                res = subprocess.run(argv, timeout=8, check=False, capture_output=True)
            return res.returncode == 0
        except Exception:
            return False
    return False


def build_single_task_ics(task):
    """为单条任务生成含 VALARM 提醒的标准 .ics 日历文件字节流。"""
    title = str(task.get("title") or "学习任务").strip()
    course = str(task.get("course") or "").strip()
    summary = f"[{course}] {title}" if course and not title.upper().startswith(course.upper()) else title
    due_epoch = task.get("personal_due") or task.get("personal_due_override")
    if isinstance(due_epoch, (int, float)) and due_epoch > 0:
        start_dt = dt.datetime.fromtimestamp(float(due_epoch), tz=dt.timezone.utc)
    else:
        raw_due = str(task.get("source_due_at") or task.get("due_at") or "").strip()
        start_dt = None
        if raw_due:
            try:
                parsed = dt.datetime.fromisoformat(raw_due.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=dt.timezone.utc)
                start_dt = parsed.astimezone(dt.timezone.utc)
            except Exception:
                start_dt = None
        if start_dt is None:
            start_dt = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    end_dt = start_dt + dt.timedelta(minutes=30)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dt_start = start_dt.strftime("%Y%m%dT%H%M%SZ")
    dt_end = end_dt.strftime("%Y%m%dT%H%M%SZ")

    def esc(val):
        return (
            str(val or "")
            .replace("\\", "\\\\")
            .replace("\r\n", "\\n")
            .replace("\n", "\\n")
            .replace(",", "\\,")
            .replace(";", "\\;")
        )

    note = str(task.get("note") or "").strip()
    url = str(task.get("source") or "").strip()
    import hashlib as _hashlib
    stable_id = _hashlib.sha256(str(task.get("key") or summary).encode("utf-8")).hexdigest()[:24]
    uid = f"campuskeep-task-{stable_id}@campuskeep.local"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//CampusKeep//Task Reminder 6.10//ZH",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{dt_start}",
        f"DTEND:{dt_end}",
        f"SUMMARY:{esc(summary)}",
    ]
    if note:
        lines.append(f"DESCRIPTION:{esc(note)}")
    if url.startswith(("https://", "http://")):
        lines.append(f"URL:{url}")
    lines.extend([
        "BEGIN:VALARM",
        "TRIGGER:-PT15M",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{esc(summary)}",
        "END:VALARM",
        "BEGIN:VALARM",
        "TRIGGER:PT0M",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{esc(summary)}",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ])
    return "\r\n".join(lines).encode("utf-8")


class ReminderNotifier:
    """轻量后台提醒调度器：每 30 秒检查到达个人提醒时间的任务并推送原生通知。"""

    def __init__(self, wb, launch_guard=None):
        self.wb = wb
        self.launch_guard = launch_guard
        self._lock = threading.Lock()
        self._recent = []
        self._started = False

    def enabled(self):
        try:
            val = self.wb.store.setting(NOTIFY_PREF_KEY, True)
            return val is not False
        except Exception:
            return True

    def set_enabled(self, flag):
        with self.wb.lock:
            self.wb.store.set_setting(NOTIFY_PREF_KEY, bool(flag))
        return {"ok": True, "enabled": bool(flag)}

    def recent_events(self):
        with self._lock:
            return list(self._recent[-10:])

    def start(self):
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._loop, name="campuskeep-notifier", daemon=True).start()

    def _loop(self):
        time.sleep(8)
        while True:
            try:
                self.check_once()
            except Exception:
                pass
            time.sleep(30)

    def check_once(self):
        if not self.enabled():
            return 0
        now_ts = time.time()
        fired = 0
        try:
            states = self.wb.store.task_states()
            notified = self.wb.store.setting(NOTIFIED_KEY, {})
            if not isinstance(notified, dict):
                notified = {}
        except Exception:
            return 0
        if not states:
            return 0
        # 读取任务标题映射（直接轻量读取，不触发全盘 Catalog）
        title_map = {}
        try:
            for t in self.wb.store.tasks():
                title_map[t.get("key")] = (t.get("course") or "", t.get("title") or "")
        except Exception:
            pass
        changed = False
        for key, st in states.items():
            if not isinstance(st, dict):
                continue
            if st.get("status") in ("done", "archived"):
                continue
            due = st.get("personal_due")
            if not isinstance(due, (int, float)) or due <= 0:
                continue
            # 到达提醒时间且在过去 7 天补发窗口内（防周末合盖休眠超 24 小时后漏掉未完成任务提醒）
            if not (now_ts - 7 * 86400 <= due <= now_ts + 30):
                continue
            marker = f"{key}:{int(due)}"
            if notified.get(marker):
                continue
            course, title = title_map.get(key, ("", st.get("title") or "学习任务"))
            label = f"{course} · {title}".strip(" ·")
            note = str(st.get("note") or "").strip()
            body = f"提醒时间已到：{label}" + (f"（{note[:40]}）" if note else "")
            accepted = send_os_notification("CampusKeep 提醒", body, launch_guard=self.launch_guard)
            if not accepted:
                continue
            notified[marker] = int(now_ts)
            changed = True
            fired += 1
            with self._lock:
                self._recent.append({"id": marker, "key": key, "title": label, "body": body, "at": int(now_ts)})
                self._recent = self._recent[-20:]
        if changed:
            # 按 8 天补发窗口自然淘汰过期记录，不硬裁 200 条导致 7 天内未完成提醒反复触发
            cutoff = int(now_ts) - 8 * 86400
            trimmed = {k: v for k, v in notified.items() if isinstance(v, (int, float)) and v >= cutoff}
            try:
                with self.wb.lock:
                    self.wb.store.set_setting(NOTIFIED_KEY, trimmed)
            except Exception:
                pass
        return fired
