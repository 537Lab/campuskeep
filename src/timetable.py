"""周课表管理与 .ics 课表解析模块（纯标准库，本地优先）。

支持三轨合一：
1. 自动合并 Canvas 同步到的课程日历事件（calendar_events）；
2. 导入高校教务系统导出的 .ics 课表文件（自动按课程编号关联课程主题色）；
3. 学生手动添加/编辑/删除每周固定上课节次。
"""
import datetime as dt
import re
import uuid
from itertools import groupby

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
    return re.sub(r"\\([nN,;\\])", lambda m: " " if m[1] in "nN" else m[1], text or "").strip()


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
        return parsed.replace(tzinfo=source_tz)
    except (ValueError, OverflowError):
        return None


def _match_course_scope(text, courses):
    if not courses:
        return ""
    hay = str(text or "").upper()
    compact_hay = re.sub(r"\s+", "", hay)
    codes = {re.sub(r"\s+", "", code) for code in COURSE_CODE_RE.findall(hay)}
    for c in courses:
        sc = str(c.get("scope") or "")
        if not sc.startswith("course_"):
            continue
        raw_code = str(c.get("course") or c.get("course_code") or "").upper()
        # 去除前缀学期号如 202609CS5187 -> CS5187
        m = COURSE_CODE_RE.search(raw_code)
        code = re.sub(r"\s+", "", m.group(1)) if m else re.sub(r"\s+", "", raw_code)
        if len(code) >= 4 and code in (codes if m else compact_hay):
            return sc
    return ""


def _event_times(ev):
    source = _parse_ics_dt(ev.get("DTSTART"), ev.get("DTSTART_TZID"))
    if source is None:
        return None
    end = _parse_ics_dt(ev["DTEND"], ev.get("DTEND_TZID")) if "DTEND" in ev else None
    try:
        start = source.astimezone()
        if "DTEND" in ev:
            if end is None:
                return None
            end = end.astimezone()
        else:
            duration = re.fullmatch(r"\+?PT(?:(\d{1,5})H)?(?:(\d{1,5})M)?(?:(\d{1,5})S)?",
                                    ev.get("DURATION", "PT50M").upper())
            if not duration:
                return None
            h, m, s = map(int, duration.groups("0"))
            end = (start.astimezone(dt.timezone.utc) + dt.timedelta(hours=h, minutes=m, seconds=s)).astimezone()
    except (OverflowError, ValueError):
        return None
    if end.date() != start.date() or end <= start or (end.hour, end.minute) <= (start.hour, start.minute):
        return None
    return source, start, end


def _rule_date(value, tzid, source, *, until=False):
    if re.fullmatch(r"\d{8}", value):
        return dt.datetime.strptime(value, "%Y%m%d").date()
    instant = _parse_ics_dt(value, tzid)
    if instant is None:
        raise ValueError("timetable_ics_invalid")
    if instant.tzinfo:
        instant = instant.astimezone(source.tzinfo)
    if until:
        return instant.date() - dt.timedelta(days=instant.time() < source.time())
    return instant.date() if instant.time() == source.time() else None


def _local_spans(source, start, end, first, period, repeats):
    # 有限学期逐次换算，夏令时导致本地星期或钟点改变时才拆分记录。
    last = first + dt.timedelta(days=period * repeats) if repeats is not None else None
    if source.tzinfo is None:
        yield first, last, start.date() - source.date(), start.time(), end.time()
        return

    def local_slot(day):
        local = dt.datetime.combine(day, source.timetz()).astimezone()
        finish = (local.astimezone(dt.timezone.utc) + (end - start)).astimezone()
        if local.date() != finish.date() or local.time() >= finish.time():
            raise ValueError("timetable_ics_invalid")
        return local.date() - day, local.time(), finish.time()

    if repeats is None:
        yield first, None, *local_slot(first)
        return
    days = (first + dt.timedelta(days=period * n) for n in range(repeats + 1))
    for slot, group in groupby(days, local_slot):
        span = list(group)
        yield span[0], span[-1], *slot


def _weekly_rule(ev, source):
    parts = ev["RRULE"].upper().split(";")
    rule = dict(part.split("=", 1) for part in parts)
    if (len(rule) != len(parts) or rule.pop("FREQ", "") != "WEEKLY"
            or rule.keys() - {"COUNT", "UNTIL", "INTERVAL", "WKST", "BYDAY"}
            or {"COUNT", "UNTIL"} <= rule.keys()):
        raise ValueError("timetable_ics_invalid")
    for key in ("COUNT", "INTERVAL"):
        if key in rule and not re.fullmatch(r"0*[1-9][0-9]{0,9}", rule[key]):
            raise ValueError("timetable_ics_invalid")
    interval = int(rule.get("INTERVAL", 1))
    period = 7 * interval
    days = {BYDAY_MAP[d] for d in rule["BYDAY"].split(",")} if "BYDAY" in rule else {source.isoweekday()}
    week = BYDAY_MAP[rule.get("WKST", "MO")]
    position = (source.isoweekday() - week) % 7
    offsets = sorted(((day - week) % 7 - position) % period for day in days)
    count = int(rule["COUNT"]) if "COUNT" in rule else None
    until = _rule_date(rule["UNTIL"], None, source, until=True) if "UNTIL" in rule else None
    return interval, offsets, count, until


def _split_future(master, change):
    """单一周节次按原始序号拆分。停课占 COUNT，调课后随原节次移动。"""
    times = _event_times(master)
    if (not times or master.get("STATUS", "").upper() == "CANCELLED"
            or "RRULE" in change or "EXDATE" in change):
        raise ValueError("timetable_ics_range_unsupported")
    source = times[0]
    interval, offsets, count, until = _weekly_rule(master, source)
    period = 7 * interval
    rid = _parse_ics_dt(change["RECURRENCE-ID"], change["RECURRENCE-ID_TZID"])
    if not rid or offsets != [0] or (rid.tzinfo is None) != (source.tzinfo is None):
        raise ValueError("timetable_ics_range_unsupported")
    if rid.tzinfo:
        rid = rid.astimezone(source.tzinfo)
    if until:
        count = (until - source.date()).days // period + 1
    before, remainder = divmod((rid.date() - source.date()).days, period)
    if (rid.time() != source.time() or remainder or before < 0
            or (count is not None and before >= count)):
        raise ValueError("timetable_ics_range_unsupported")

    rule = f"FREQ=WEEKLY;INTERVAL={interval}"
    if before:
        master["RRULE"] = f"{rule};COUNT={before}"
    else:
        master["STATUS"] = "CANCELLED"
    if change.get("STATUS", "").upper() == "CANCELLED":
        return
    moved = _parse_ics_dt(change.get("DTSTART"), change.get("DTSTART_TZID"))
    if not moved or moved.tzinfo != source.tzinfo:
        raise ValueError("timetable_ics_range_unsupported")
    change["RRULE"] = rule if count is None else f"{rule};COUNT={count - before}"
    shift = moved.date() - rid.date()
    for value, tz in master.get("EXDATE", []):
        day = _rule_date(value, tz, source)
        if day and day >= rid.date():
            change.setdefault("EXDATE", []).append(((day + shift).strftime("%Y%m%d"), None))


def _ranges(ev, source, start, end):
    """按原时区计算周次，COUNT 在扣除停课前跨星期计数。"""
    skipped = {_rule_date(v, tz, source) for v, tz in ev.get("EXDATE", [])}
    skipped.discard(None)
    if "RRULE" not in ev:
        if source.date() not in skipped:
            yield start.date(), start.date(), start.time(), end.time(), {}
        return

    interval, offsets, count, until = _weekly_rule(ev, source)
    period = 7 * interval
    for index, offset in enumerate(offsets):
        first = source.date() + dt.timedelta(days=offset)
        repeats = None
        if count is not None:
            repeats = (count - index - 1) // len(offsets)
        elif until:
            repeats = (until - first).days // period
        if repeats is not None and repeats < 0:
            continue
        for begin, last, shift, a, b in _local_spans(source, start, end, first, period, repeats):
            dates = {"interval_weeks": interval}
            if last is None and source.tzinfo:
                # 保存原时区墙上时间；start_date 和停课日仍以首节投影为周次锚点。
                dates.update(tzid=str(source.tzinfo), source_start=dt.datetime.combine(begin, source.time()).isoformat(),
                             duration_seconds=int((end - start).total_seconds()))
            skips = sorted((day + shift).isoformat() for day in skipped
                           if day >= begin and (not last or day <= last) and (day - begin).days % period == 0)
            if last and len(skips) == (last - begin).days // period + 1:
                continue
            if skips:
                dates["excluded_dates"] = skips
            yield begin + shift, last + shift if last else None, a, b, dates


def _slot(row):
    return (int(row.get("weekday", 0)), row.get("start_time"), row.get("end_time"),
            str(row.get("title", "")).lower())


def _dated_slot(row):
    return (_slot(row), row["start_date"], row.get("end_date"), row.get("interval_weeks"),
            tuple(row.get("excluded_dates", ())), row["location"], row["course_scope"],
            row.get("tzid"), row.get("source_start"), row.get("duration_seconds"))


def parse_ics_timetable(ics_text, courses=None, *, replace_ics=False):
    """从教务/日历 .ics 文本提取每周课程节次，自动关联课程并去重。"""
    if not isinstance(ics_text, str) or len(ics_text.encode("utf-8", errors="ignore")) > 2 * 1024 * 1024:
        raise ValueError("timetable_ics_invalid")
    if "BEGIN:VEVENT" not in ics_text.upper():
        raise ValueError("timetable_ics_empty")

    events = []
    cur = None
    stack = []
    for line in _unfold_ics_lines(ics_text.removeprefix("\ufeff")):
        up = line.upper()
        if up.startswith("BEGIN:"):
            stack.append(up[6:])
            if up == "BEGIN:VEVENT":
                if cur is not None:
                    raise ValueError("timetable_ics_invalid")
                cur = {}
            continue
        if up.startswith("END:"):
            if not stack or stack.pop() != up[4:]:
                raise ValueError("timetable_ics_invalid")
            if up == "END:VEVENT":
                events.append(cur)
                cur = None
            continue
        if cur is None or stack[-1] != "VEVENT" or ":" not in line:
            continue
        left, val = line.split(":", 1)
        prop, *params = left.split(";")
        prop = prop.strip().upper()
        if prop in ("RDATE", "EXRULE") or (prop == "RRULE" and prop in cur):
            raise ValueError("timetable_ics_invalid")
        if prop == "RECURRENCE-ID":
            ranges = [p.split("=", 1)[1].strip('"').upper() for p in params if p.upper().startswith("RANGE=")]
            if prop in cur or (ranges and ranges != ["THISANDFUTURE"]):
                raise ValueError("timetable_ics_range_unsupported")
            if ranges:
                cur["THISANDFUTURE"] = True
        if prop in ("DTSTART", "DTEND", "EXDATE", "RECURRENCE-ID"):
            tzid = next((p[5:].strip('"') for p in params if p.upper().startswith("TZID=")), None)
            if prop == "EXDATE":
                cur.setdefault(prop, []).extend((v.strip(), tzid) for v in val.split(","))
                continue
            cur[prop + "_TZID"] = tzid
        if prop in ("SUMMARY", "LOCATION", "DESCRIPTION", "DTSTART", "DTEND", "RRULE",
                    "DURATION", "STATUS", "UID", "RECURRENCE-ID"):
            cur[prop] = val.strip()
    if stack:
        raise ValueError("timetable_ics_invalid")

    masters = {e["UID"]: e for e in events if e.get("UID") and "RECURRENCE-ID" not in e}
    future = {}
    for ev in events:
        uid = ev.get("UID")
        master = masters.get(uid)
        if ev.get("THISANDFUTURE"):
            if not master or uid in future:
                raise ValueError("timetable_ics_range_unsupported")
            future[uid] = ev
        if "RECURRENCE-ID" in ev and master:
            if not ev.get("THISANDFUTURE"):
                master.setdefault("EXDATE", []).append((ev["RECURRENCE-ID"], ev["RECURRENCE-ID_TZID"]))
            for field in ("SUMMARY", "DESCRIPTION", "LOCATION"):
                ev.setdefault(field, master.get(field, ""))
            if "DTEND" not in ev and "DURATION" not in ev and (times := _event_times(master)):
                ev["DURATION"] = f"PT{int((times[2] - times[1]).total_seconds())}S"

    for ev in events:
        uid = ev.get("UID")
        if uid in future and ev is not masters[uid] and ev is not future[uid]:
            raise ValueError("timetable_ics_range_unsupported")
    for uid, change in future.items():
        try:
            _split_future(masters[uid], change)
        except (KeyError, ValueError, OverflowError):
            raise ValueError("timetable_ics_range_unsupported") from None

    dedup = {}
    for ev in events:
        if ev.get("STATUS", "").upper() == "CANCELLED":
            continue
        title = _clean_text(_unescape_ics(ev.get("SUMMARY")), 120)
        times = _event_times(ev)
        if not title or not times:
            if "RECURRENCE-ID" in ev or (replace_ics and not re.fullmatch(r"\d{8}", ev.get("DTSTART", ""))):
                raise ValueError("timetable_ics_invalid")
            continue
        desc = _clean_text(_unescape_ics(ev.get("DESCRIPTION")), 200)
        course_scope = _match_course_scope(title + " " + desc, courses)
        try:
            ranges = list(_ranges(ev, *times))
        except (KeyError, ValueError, OverflowError):
            raise ValueError("timetable_ics_invalid") from None
        for first, last, start, end, dates in ranges:
            row = normalize_entry({
                "title": title,
                "course_scope": course_scope,
                "weekday": first.isoweekday(),
                "start_time": start.strftime("%H:%M"),
                "end_time": end.strftime("%H:%M"),
                "location": _unescape_ics(ev.get("LOCATION")),
                "note": desc if desc != title else "",
                "source": "ics",
            })
            row.update(dates, start_date=first.isoformat())
            if last:
                row["end_date"] = last.isoformat()
            dedup.setdefault(_dated_slot(row), row)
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
                for key in ("teacher", "note"):
                    if key not in body:
                        entry[key] = r.get(key, "")
                if all(r.get(k) == v for k, v in entry.items() if k != "source"):
                    return {"ok": True, "entry": r, "count": len(rows)}
                entry["source"] = "manual"
                if r.get("start_date"):
                    delta = dt.timedelta(days=entry["weekday"] - r["weekday"])
                    for key in ("start_date", "end_date"):
                        if key in r:
                            entry[key] = (dt.date.fromisoformat(r[key]) + delta).isoformat()
                    if "excluded_dates" in r:
                        entry["excluded_dates"] = [(dt.date.fromisoformat(d) + delta).isoformat()
                                                   for d in r["excluded_dates"]]
                    if "interval_weeks" in r:
                        entry["interval_weeks"] = r["interval_weeks"]
                    if r.get("tzid") and all(entry[k] == r[k] for k in ("weekday", "start_time", "end_time")):
                        for key in ("tzid", "source_start", "duration_seconds"):
                            entry[key] = r[key]
                next_rows.append(entry)
                updated = True
            elif isinstance(r, dict):
                next_rows.append(r)
        if not updated:
            if body.get("id"):
                raise ValueError("timetable_invalid_entry")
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
    parsed = parse_ics_timetable(ics_text, courses=courses, replace_ics=replace_ics)
    if not parsed:
        raise ValueError("timetable_ics_empty")
    with wb.lock:
        rows = wb.store.setting(TIMETABLE_KEY, [])
        if not isinstance(rows, list):
            rows = []
        base = [r for r in rows if isinstance(r, dict) and (not replace_ics or r.get("source") != "ics")]
        weekly = {_slot(r) for r in base if not r.get("start_date")}
        existing = {_dated_slot(r) for r in base if r.get("start_date")}
        added = 0
        for item in parsed:
            if (item.get("tzid") or _slot(item) not in weekly) and _dated_slot(item) not in existing:
                base.append(item)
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
