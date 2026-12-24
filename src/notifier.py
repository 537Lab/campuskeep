"""本地到期原生通知引擎与单条任务系统日历导入（macOS / Windows 跨平台）。

特点：
- 仅依据本机已保存的 personal_due（个人提醒时间）触发系统原生通知，零网络、零外部依赖；
- 通过 (task_key, personal_due) 去重记录，绝不重复轰炸；
- 支持单条任务生成含 VALARM 提醒的 .ics 并交由系统日历（macOS Apple 日历 / Windows 日历）直接打开导入。
"""
from collections import deque
from contextlib import nullcontext
import datetime as dt
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from calendar_export import _epoch, _escape_ics, _ics_bytes, _personal_due, _safe_ics_url, _source_due

NOTIFIED_KEY = "rc610_notified_reminders"
NOTIFY_PREF_KEY = "rc610_notify_enabled"


def _escape_applescript(text):
    return str(text or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")[:180]


def _clean_toast_text(text):
    return str(text or "").replace("\x00", "").replace("\r", " ").replace("\n", " ")[:180]


def send_os_notification(title, body, *, launch_guard=None):
    """发送系统原生桌面通知（macOS 交由 Swift 宿主 UNUserNotificationCenter 发送应用级通知，避免脚本图标；Windows 使用 Toast）。"""
    if sys.platform == "darwin":
        # macOS 原生应用内统一通过 Swift 宿主 UNUserNotificationCenter 投递应用通知（带 CampusKeep 图标），
        # 不再调用 osascript（否则系统通知会显示脚本编辑器图标）。
        return True
    if sys.platform == "win32":
        try:
            # 不可信文本一律经环境变量传入，绝不拼入 PowerShell 脚本（阻断弯引号 ‘ ’ ‚ ‛ 等定界符注入）
            toast_title = _clean_toast_text(title or "CampusKeep")
            toast_body = _clean_toast_text(body or "")
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                "$n = $t.GetElementsByTagName('text');"
                "$n.Item(0).AppendChild($t.CreateTextNode($env:CK_NOTIFY_TITLE)) > $null;"
                "$n.Item(1).AppendChild($t.CreateTextNode($env:CK_NOTIFY_BODY)) > $null;"
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($t);"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('CampusKeep').Show($toast);"
            )
            from platform_compat import windows_system_exe
            argv = [windows_system_exe("powershell.exe"), "-NoProfile", "-Command", ps]
            run_env = dict(os.environ, CK_NOTIFY_TITLE=toast_title, CK_NOTIFY_BODY=toast_body)
            guard = launch_guard(argv) if callable(launch_guard) else nullcontext()
            with guard:
                res = subprocess.run(argv, timeout=8, check=False, capture_output=True, env=run_env)
            return res.returncode == 0
        except Exception:
            return False
    return False


def build_single_task_ics(task):
    """为单条任务生成含 VALARM 提醒的标准 .ics 日历文件字节流。"""
    title = str(task.get("title") or "学习任务").strip()
    course = str(task.get("course") or "").strip()
    personal = (task.get('kind') == 'manual' or task.get('personal_due') is not None
                or bool(task.get('personal_due_override')))
    due_epoch = _epoch(_personal_due(task) if personal else _source_due(task))
    if due_epoch is None or _epoch(due_epoch + 30 * 60) is None:
        raise ValueError('invalid_calendar_time')
    start_dt = dt.datetime.fromtimestamp(due_epoch, tz=dt.timezone.utc)
    label = f"[{course}] {title}" if course and not title.upper().startswith(course.upper()) else title
    summary = ('[个人计划] ' if personal else '[Canvas DDL] ') + label
    if personal:
        description = '我的学习计划目标'
    else:
        description = 'Canvas 已核实截止' if task.get('deadline_authoritative') else 'Canvas 记录截止参考'
    end_dt = start_dt + dt.timedelta(minutes=30)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dt_start = start_dt.strftime("%Y%m%dT%H%M%SZ")
    dt_end = end_dt.strftime("%Y%m%dT%H%M%SZ")

    note = str(task.get("note") or "").strip()
    if note:
        description += '\n备注: ' + note
    url = _safe_ics_url(task.get("source"))
    import hashlib as _hashlib
    uid_seed = ('personal:' if personal else 'official:') + str(task.get("key") or label)
    stable_id = _hashlib.sha256(uid_seed.encode("utf-8")).hexdigest()[:24]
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
        f"SUMMARY:{_escape_ics(summary)}",
        f"DESCRIPTION:{_escape_ics(description)}",
    ]
    if url:
        lines.append(f"URL:{url}")
    lines.extend([
        "BEGIN:VALARM",
        "TRIGGER:-PT15M",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{_escape_ics(summary)}",
        "END:VALARM",
        "BEGIN:VALARM",
        "TRIGGER:PT0M",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{_escape_ics(summary)}",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ])
    return _ics_bytes(lines)


def _due_marker(key, state, now):
    if not isinstance(state, dict) or state.get("status") in ("done", "archived"):
        return None
    due = state.get("personal_due", state.get("due_epoch") if key.startswith("manual/") else None)
    # 休眠后最多补发七天内的提醒，不提前消耗尚未到时的目标。
    if isinstance(due, (int, float)) and due > 0 and now - 7 * 86400 <= due <= now:
        return f"{key}:{int(due)}"
    return None


class ReminderNotifier:
    """轻量后台提醒调度器：每 30 秒检查到达个人提醒时间的任务并推送原生通知。"""

    def __init__(self, wb, launch_guard=None):
        self.wb = wb
        self.launch_guard = launch_guard
        self._lock = threading.Lock()
        # 与 syncNativeReminders 的计划上限和 90 秒补发信号窗口一致。
        self._recent = deque(maxlen=300)
        self._unrecorded = {}
        self._disable_count = 0
        self._started = False

    def enabled(self):
        return self.wb.store.setting(NOTIFY_PREF_KEY, True) is True

    def set_enabled(self, flag):
        with self.wb.lock:
            self.wb.store.set_setting(NOTIFY_PREF_KEY, bool(flag))
            if not flag:
                with self._lock:
                    self._disable_count += 1
                    self._recent.clear()
        return {"ok": True, "enabled": bool(flag)}

    def recent_events(self):
        now = time.time()
        with self._lock:
            while self._recent and now - self._recent[0]["at"] >= 90:
                self._recent.popleft()
            recent = list(self._recent)
        if not recent:
            return []
        # 宿主轮询前，用户可能已完成、清空或改期。
        states = self.wb.store.task_states([event["key"] for event in recent])
        return [event for event in recent
                if event["id"] == _due_marker(event["key"], states.get(event["key"]), now)]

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
            except (sqlite3.Error, ValueError, OSError) as error:
                print("Reminder check failed:", type(error).__name__, file=sys.stderr)
            time.sleep(30)

    def check_once(self):
        with self._lock:
            disable_count = self._disable_count
        now_ts = time.time()
        fired = 0
        try:
            if not self.enabled():
                return 0
            states = self.wb.store.task_states()
            notified = self.wb.store.setting(NOTIFIED_KEY, {})
            if not isinstance(notified, dict):
                return 0
        except (sqlite3.Error, ValueError):
            return 0
        pending = {key: marker for key, state in states.items()
                   if (marker := _due_marker(key, state, now_ts))
                   and marker not in notified and marker not in self._unrecorded}
        # 有到期任务时才读取标题。
        if pending:
            title_map = {t["key"]: (t.get("course") or "", t.get("title") or "")
                         for t in self.wb.store.tasks() if t["key"] in pending}
        for key, marker in pending.items():
            # 读取标题或投递上一条通知期间，用户可能已完成或改期。
            try:
                latest = self.wb.store.task_states() if len(pending) == 1 else self.wb.store.task_states((key,))
                st = latest.get(key)
            except (sqlite3.Error, ValueError):
                break  # 保留已经送达的去重记录，剩余任务下一轮重试。
            if _due_marker(key, st, time.time()) != marker:
                continue
            course, title = title_map.get(key, ("", st.get("title") or "学习任务"))
            label = f"{course} · {title}".strip(" ·")
            note = str(st.get("note") or "").strip()
            body = f"提醒时间已到：{label}" + (f"（{note[:40]}）" if note else "")
            with self._lock:
                if self._disable_count != disable_count:
                    break
            accepted = send_os_notification("CampusKeep 提醒", body, launch_guard=self.launch_guard)
            if not accepted:
                continue
            self._unrecorded[marker] = int(now_ts)
            fired += 1
            with self._lock:
                if self._disable_count != disable_count:
                    break
                self._recent.append({"id": marker, "key": key, "title": label, "body": body, "at": int(time.time())})
        if self._unrecorded:
            # 数据库写入失败时，下一轮只重试登记，不能再次投递。
            notified.update(self._unrecorded)
            # 按 8 天补发窗口自然淘汰过期记录，不硬裁 200 条导致 7 天内未完成提醒反复触发
            cutoff = int(now_ts) - 8 * 86400
            trimmed = {k: v for k, v in notified.items() if isinstance(v, (int, float)) and v >= cutoff}
            try:
                with self.wb.lock:
                    self.wb.store.set_setting(NOTIFIED_KEY, trimmed)
            except sqlite3.Error:
                return fired
            self._unrecorded.clear()
        return fired
