"""周课表管理与 .ics 课表解析模块（纯标准库，本地优先）。

支持三轨合一：
1. 自动合并 Canvas 同步到的课程日历事件（calendar_events）；
2. 导入高校教务系统导出的 .ics 课表文件（自动按课程编号关联课程主题色）；
3. 学生手动添加/编辑/删除每周固定上课节次。
"""
import datetime as dt
import re
import uuid

MAX_ENTRIES = 150
TIMETABLE_KEY = "rc610_timetable"
BYDAY_MAP = {"MO": 1, "TU": 2, "WE": 3, "TH": 4, "FR": 5, "SA": 6, "SU": 7}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
COURSE_CODE_RE = re.compile(r"([A-Za-z]{2,6}\s?\d{3,5}[A-Za-z]?)")


def _clean_text(value, limit=160):
    return " ".join(str(value or "").split()).strip()[:limit]


def _parse_hhmm(value):
    s = str(value or "").strip()
    m = TIME_RE.fullmatch(s)
    if not m:
        raise ValueError("timetable_invalid_time")
    return f"{m.group(1)}:{m.group(2)}", int(m.group(1)) * 60 + int(m.group(2))


def normalize_entry(raw):
    """校验并规范化单条周课表节次。"""
    if not isinstance(raw, dict):
        raise ValueError("timetable_invalid_entry")
    title = _clean_text(raw.get("title"), 120)
    if not title:
        raise ValueError("timetable_title_required")
    try:
        weekday = int(raw.get("weekday"))
    except (TypeError, ValueError):
        raise ValueError("timetable_invalid_weekday") from None
    if not 1 <= weekday <= 7:
        raise ValueError("timetable_invalid_weekday")
    start_str, start_min = _parse_hhmm(raw.get("start_time"))
    end_str, end_min = _parse_hhmm(raw.get("end_time"))
    if end_min <= start_min:
        raise ValueError("timetable_invalid_time_range")
    entry_id = str(raw.get("id") or "").strip()
    if not entry_id or not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", entry_id):
        entry_id = "tt-" + uuid.uuid4().hex[:12]
    course_scope = str(raw.get("course_scope") or "").strip()
    if course_scope and not re.fullmatch(r"course_[1-9][0-9]{0,19}", course_scope):
        course_scope = ""
    source = str(raw.get("source") or "manual").strip()
    if source not in ("manual", "ics"):
        source = "manual"
    return {
        "id": entry_id,
        "title": title,
        "course_scope": course_scope,
        "weekday": weekday,
        "start_time": start_str,
        "end_time": end_str,
        "location": _clean_text(raw.get("location"), 120),
        "teacher": _clean_text(raw.get("teacher"), 80),
        "note": _clean_text(raw.get("note"), 240),
        "source": source,
    }


def _unfold_ics_lines(ics_text):
    raw_lines = str(ics_text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    for line in raw_lines:
        if line.startswith((" ", "\t")) and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def _unescape_ics(text):
    return (
        str(text or "")
        .replace("\\n", " ")
        .replace("\\N", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _parse_ics_dt(raw_val, tzid=None):
    """解析 UTC、IANA 时区或本地浮点时间；无效日期返回 None。"""
    val = str(raw_val or "").strip()
    if not re.fullmatch(r"\d{8}T\d{6}Z?", val):
        return None
    source_tz = None
    if tzid is not None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        if val.endswith("Z"):
            raise ValueError("timetable_ics_invalid")
        try:
            source_tz = ZoneInfo(tzid)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("timetable_ics_invalid") from None
    elif val.endswith("Z"):
        source_tz = dt.timezone.utc
    try:
        parsed = dt.datetime.strptime(val[:15], "%Y%m%dT%H%M%S")
        return parsed.replace(tzinfo=source_tz).astimezone()
    except (ValueError, OverflowError):
        return None


def _match_course_scope(text, courses):
    if not courses:
        return ""
    hay = str(text or "").upper()
    compact_hay = re.sub(r"\s+", "", hay)
    for c in courses:
        sc = str(c.get("scope") or "")
        if not sc.startswith("course_"):
            continue
        raw_code = str(c.get("course") or c.get("course_code") or "").upper()
        # 去除前缀学期号如 202609CS5187 -> CS5187
        m = COURSE_CODE_RE.search(raw_code)
        code = re.sub(r"\s+", "", m.group(1)) if m else re.sub(r"\s+", "", raw_code)
        if code and len(code) >= 4 and code in compact_hay:
            return sc
    return ""


def parse_ics_timetable(ics_text, courses=None):
    """从教务/日历 .ics 文本提取每周课程节次，自动关联课程并去重。"""
    if not isinstance(ics_text, str) or len(ics_text.encode("utf-8", errors="ignore")) > 2 * 1024 * 1024:
        raise ValueError("timetable_ics_invalid")
    if "BEGIN:VEVENT" not in ics_text.upper():
        raise ValueError("timetable_ics_empty")

    lines = _unfold_ics_lines(ics_text)
    events = []
    cur = None
    nested_depth = 0
    for line in lines:
        up = line.upper()
        if up.startswith("BEGIN:"):
            if up == "BEGIN:VEVENT" and cur is None:
                cur = {}
                nested_depth = 0
            elif cur is not None:
                nested_depth += 1
            continue
        if up.startswith("END:"):
            if cur is not None:
                if nested_depth:
                    nested_depth -= 1
                elif up == "END:VEVENT":
                    events.append(cur)
                    cur = None
            continue
        if cur is None or nested_depth or ":" not in line:
            continue
        left, val = line.split(":", 1)
        parts = left.split(";")
        prop = parts[0].strip().upper()
        if prop in ("SUMMARY", "LOCATION", "DESCRIPTION", "DTSTART", "DTEND", "RRULE"):
            cur[prop] = val.strip()
            if prop in ("DTSTART", "DTEND"):
                cur[prop + "_TZID"] = None
                for param in parts[1:]:
                    key, sep, value = param.partition("=")
                    if sep and key.upper() == "TZID":
                        cur[prop + "_TZID"] = value.strip('"')

    dedup = {}
    for ev in events:
        start_dt = _parse_ics_dt(ev.get("DTSTART"), ev.get("DTSTART_TZID"))
        if not start_dt:
            continue
        if "DTEND" in ev:
            end_dt = _parse_ics_dt(ev["DTEND"], ev.get("DTEND_TZID"))
            if not end_dt or end_dt <= start_dt:
                continue
        else:
            try:
                end_dt = start_dt + dt.timedelta(minutes=50)
            except OverflowError:
                continue
        if end_dt.date() != start_dt.date():
            continue
        start_str = start_dt.strftime("%H:%M")
        end_str = end_dt.strftime("%H:%M")
        if end_str <= start_str:
            continue
        title = _clean_text(_unescape_ics(ev.get("SUMMARY")), 120)
        if not title:
            continue
        location = _clean_text(_unescape_ics(ev.get("LOCATION")), 120)
        desc = _clean_text(_unescape_ics(ev.get("DESCRIPTION")), 200)
        course_scope = _match_course_scope(title + " " + desc, courses)

        weekdays = []
        rrule = str(ev.get("RRULE") or "").upper()
        m_byday = re.search(r"BYDAY=([A-Z,]+)", rrule)
        if m_byday:
            raw_start = ev["DTSTART"]
            source_date = dt.date(int(raw_start[:4]), int(raw_start[4:6]), int(raw_start[6:8]))
            day_shift = (start_dt.date() - source_date).days
            for tok in m_byday.group(1).split(","):
                code = tok[-2:]
                if code in BYDAY_MAP:
                    weekdays.append((BYDAY_MAP[code] - 1 + day_shift) % 7 + 1)
        if not weekdays:
            weekdays = [start_dt.isoweekday()]

        for wd in weekdays:
            dedup_key = (wd, start_str, end_str, title.lower())
            if dedup_key in dedup:
                continue
            dedup[dedup_key] = normalize_entry({
                "title": title,
                "course_scope": course_scope,
                "weekday": wd,
                "start_time": start_str,
                "end_time": end_str,
                "location": location,
                "note": desc if desc and desc != title else "",
                "source": "ics",
            })
            if len(dedup) > MAX_ENTRIES:
                raise ValueError("timetable_limit_reached")

    return sorted(dedup.values(), key=lambda r: (r["weekday"], r["start_time"], r["title"]))


def save_entry(wb, body):
    entry = normalize_entry(body)
    with wb.lock:
        rows = wb.store.setting(TIMETABLE_KEY, [])
        if not isinstance(rows, list):
            rows = []
        updated = False
        next_rows = []
        for r in rows:
            if isinstance(r, dict) and r.get("id") == entry["id"]:
                next_rows.append(entry)
                updated = True
            elif isinstance(r, dict):
                next_rows.append(r)
        if not updated:
            if len(next_rows) >= MAX_ENTRIES:
                raise ValueError("timetable_limit_reached")
            next_rows.append(entry)
        next_rows.sort(key=lambda r: (int(r.get("weekday", 1)), str(r.get("start_time", "00:00"))))
        wb.store.set_setting(TIMETABLE_KEY, next_rows)
    return {"ok": True, "entry": entry, "count": len(next_rows)}


def delete_entry(wb, entry_id):
    eid = str(entry_id or "").strip()
    if not eid:
        raise ValueError("timetable_invalid_entry")
    with wb.lock:
        rows = wb.store.setting(TIMETABLE_KEY, [])
        if not isinstance(rows, list):
            rows = []
        next_rows = [r for r in rows if isinstance(r, dict) and r.get("id") != eid]
        wb.store.set_setting(TIMETABLE_KEY, next_rows)
    return {"ok": True, "count": len(next_rows)}


def import_ics(wb, ics_text, courses=None, replace_ics=False):
    parsed = parse_ics_timetable(ics_text, courses=courses)
    if not parsed:
        raise ValueError("timetable_ics_empty")
    with wb.lock:
        rows = wb.store.setting(TIMETABLE_KEY, [])
        if not isinstance(rows, list):
            rows = []
        base = [r for r in rows if isinstance(r, dict) and (not replace_ics or r.get("source") != "ics")]
        existing_keys = {
            (int(r.get("weekday", 0)), str(r.get("start_time", "")), str(r.get("end_time", "")), str(r.get("title", "")).lower())
            for r in base
        }
        added = 0
        for item in parsed:
            k = (item["weekday"], item["start_time"], item["end_time"], item["title"].lower())
            if k not in existing_keys:
                base.append(item)
                existing_keys.add(k)
                added += 1
        if len(base) > MAX_ENTRIES:
            raise ValueError("timetable_limit_reached")
        removed_ics = replace_ics and any(isinstance(r, dict) and r.get("source") == "ics" for r in rows)
        if not added and removed_ics:
            raise ValueError("timetable_replace_empty")
        if added:
            base.sort(key=lambda r: (int(r.get("weekday", 1)), str(r.get("start_time", "00:00"))))
            wb.store.set_setting(TIMETABLE_KEY, base)
    return {"ok": True, "imported": added, "parsed": len(parsed), "total": len(base)}


def project_timetable(wb, view):
    """汇总本机周课表节次与 Canvas 官方日历事件。"""
    saved = wb.store.setting(TIMETABLE_KEY, [])
    entries = [r for r in saved if isinstance(r, dict)] if isinstance(saved, list) else []
    canvas_events = []
    raw_events = view.get("calendar_events") if isinstance(view, dict) else []
    if isinstance(raw_events, list):
        for ev in raw_events:
            if not isinstance(ev, dict):
                continue
            start_at = str(ev.get("start_at") or "").strip()
            end_at = str(ev.get("end_at") or "").strip()
            title = _clean_text(ev.get("title"), 140)
            if not title or not start_at:
                continue
            canvas_events.append({
                "id": str(ev.get("id") or ""),
                "title": title,
                "course_scope": str(ev.get("context_code") or "") if str(ev.get("context_code") or "").startswith("course_") else "",
                "start_at": start_at,
                "end_at": end_at or start_at,
                "all_day": bool(ev.get("all_day")),
                "location": _clean_text(ev.get("location_name") or ev.get("location_address"), 120),
                "url": str(ev.get("html_url") or ""),
                "source": "canvas",
            })
    return {"entries": entries, "canvas_events": canvas_events}
