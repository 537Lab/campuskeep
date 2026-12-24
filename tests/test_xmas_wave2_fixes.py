import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import sync
import timetable

APP = (ROOT / "src/web/app.js").read_text()


class AccountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = sync.Store(self.root)
        self.addCleanup(self.store.db.close)
        self.base = "https://school.invalid"

    def run_sync(self, principal, source):
        api = sync.API(source, "synthetic")
        def get(path, params=None, receipt_pages=None):
            if path == "users/self/profile":
                receipt_pages.append(sync.page_metadata(source + "/api/v1/" + path))
                return {"id": principal}
            return []
        api.get = get
        with patch.object(sync, "ensure_awake"):
            return sync.Sync({"canvas_url": source}, api, self.store, metadata_only=True).run()

    def test_cli_profile_and_origin_cannot_change(self):
        self.assertEqual(self.run_sync(41, self.base), 0)
        for principal, source in [(42, self.base), (41, "https://other.invalid")]:
            with self.assertRaisesRegex(sync.Failure, "account_changed"):
                self.run_sync(principal, source)
        self.assertEqual(self.store.objects("account", "profile"), [{"id": 41}])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM observations WHERE kind='profile'").fetchone(), (1,))
        self.assertEqual(len(list((self.root / "raw/account/profile").glob("*.json"))), 1)

    def test_desktop_binding_before_first_cli_write(self):
        db = sqlite3.connect(self.root / "workbench.sqlite3")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,body TEXT)")
        db.execute("INSERT INTO settings VALUES('desktop_principal',?)", (json.dumps({"id": 41, "origin": self.base}),))
        db.commit()
        for principal, source in [(42, self.base), (41, "https://other.invalid")]:
            with self.assertRaisesRegex(sync.Failure, "account_changed"):
                self.run_sync(principal, source)
        self.assertFalse((self.root / "raw").exists())
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM objects").fetchone(), (0,))

    def test_desktop_legacy_evidence(self):
        self.store.db.execute("CREATE TABLE rc2_source_evidence(body TEXT)")
        self.store.db.execute("INSERT INTO rc2_source_evidence VALUES(?)", (json.dumps({"authenticated_profile_id": 41}),))
        with self.assertRaisesRegex(sync.Failure, "account_changed"):
            self.run_sync(42, self.base)
        self.assertFalse((self.root / "raw").exists())


def js_between(start, end):
    a = APP.index(start)
    return APP[a:APP.index(end, a)]


def run_js(code, tz="UTC"):
    subprocess.run(["node", "-e", "const assert = require('node:assert/strict');\n" + code],
                   env=dict(os.environ, TZ=tz), check=True)


class WebTests(unittest.TestCase):
    def test_recovery_uses_verified_navigation_and_deadline(self):
        swift = (ROOT / "macos/DesktopHost.swift").read_text()
        retry = swift.split("private func scheduleContentProcessRecovery()")[1].split("func userNotificationCenter")[0]
        self.assertIn("maxContentProcessRetries = 3", swift)
        self.assertIn("contentProcessRetryCount += 1", retry)
        self.assertIn("beginReconnect(", retry)
        self.assertNotIn("web.load(", retry)
        reconnect = swift.split("private func beginReconnect(")[1].split("private func isTrustedPage")[0]
        self.assertNotIn("contentProcessRetryCount=0", reconnect)
        self.assertLess(reconnect.index("connectionDeadline = deadline"), reconnect.index("localService.connect("))
        self.assertLess(reconnect.index("guard good else"), reconnect.index("web.load("))
        self.assertIn('== "failed"', swift)

    def test_first_state_failure(self):
        run_js(js_between("  async function refresh()", "  let livePollBusy") + """
          const messages = [];
          const banner = { innerHTML: '' };
          const window = { campuskeepPageReady: false, webkit:{messageHandlers:{campuskeepPage:{postMessage: m => messages.push(m)}}} };
          const pageDidRender = () => { window.campuskeepPageReady = true; messages.push('ready'); };
          let S, refreshPromise, startupRenderFailed, reason;
          const $ = id => id === '#banner' ? banner : null, localJSON = async () => {throw Error(reason)};
          (async () => {
            reason = 'superseded_local_state';
            await refresh();
            assert.deepEqual(messages, []);
            reason = 'network failure';
            await refresh();
            assert.equal(startupRenderFailed, true);
            assert.deepEqual(messages, []);
            assert.ok(banner.innerHTML.includes('本地资料与笔记安全保留'));
            // Once state S is loaded, a superseded refresh during wake-up restores page readiness
            S = {};
            reason = 'superseded_local_state';
            await refresh();
            assert.equal(window.campuskeepPageReady, true);
            assert.deepEqual(messages, ['ready']);
          })();
        """)

    def test_task_form_concurrent_writes(self):
        run_js(js_between("  function personalDueOf(", "  function rawDueOf(")
               + js_between("  function genOperationId()", "  function syncTaskFormStatus(")
               + """
          const window = {}, key = 'manual/1', tasks = () => S.tasks;
          const genTask = () => ({key, note:'old', personal_due:31, personal_revision:'a'.repeat(64)});
          let S, draftState, f, server, calls, message, stateObservationWatermark, stateRequestSequence = 0;
          const $ = id => id === '#task-edit' ? f : null;
          const renderAll = () => {}, syncNativeReminders = () => {};
          const toast = m => {message=m}, humanError = err => err.message;
          const refresh = async () => {
            S = overlayInFlightTaskState({tasks:[{...server}]});
            return true;
          };
          const api = async body => {
            calls.push(body);
            if (body.expected_revision !== server.personal_revision) throw Error('task_revision_conflict');
            Object.assign(server, body.patch);
            return {personal_revision:'c'.repeat(64)};
          };
          function open() {
            S = {tasks:[genTask()]};
            const t = tasks()[0];
            server = {...genTask(), personal_revision:'b'.repeat(64)};
            calls = []; message = '';
            f = {id:'task-edit', dataset:{key}, isConnected:true,
                 elements:{note:{value:'old'}, personal_due:{value:'1970-01-01T00:00'}}};
          """ + js_between("      const form = $('#task-edit');\n      form.baseline", "    } else if (drawer.kind === 'news')")
               + """
          }
          async function submit() {
            const e = {preventDefault(){}};
          """ + js_between("    if (f.id === 'task-edit')", "    if (f.id === 'new-task-form')")
               + """
          }
          (async () => {
            open();
            server.note = 'other';
            f.elements.personal_due.value = '1970-01-01T01:00';
            await submit();
            assert.deepEqual(calls.map(c => c.patch), [{personal_due:3600},{personal_due:3600}]);
            assert.equal(server.note,'other');
            assert.equal(server.personal_due,3600);
            open();
            server.personal_due = 99;
            f.elements.note.value = 'edited';
            await submit();
            assert.deepEqual(calls[1].patch, {note:'edited'});
            assert.equal(server.personal_due,99);
            open();
            server.note = 'other';
            f.elements.note.value = 'draft';
            await submit();
            assert.equal(calls.length,1);
            assert.equal(server.note,'other');
            assert.equal(tasks()[0].note,'other');
            assert.equal(message,'task_revision_conflict');
            assert.equal(f.elements.note.value,'draft');
            assert.equal(f.dataset.dirty,'true');
            await submit();
            assert.equal(calls.length,1);
            open();
            f.elements.note.value = 'mine';
            server.note = 'new before submit';
            await refresh();
            await submit();
            assert.equal(calls.length,0);
            assert.equal(message,'task_revision_conflict');
          })();
        """)


class TimetableTests(unittest.TestCase):
    master = """BEGIN:VEVENT
UID:lecture
SUMMARY:Lecture
DTSTART;TZID=America/New_York:20260105T090000
DURATION:PT1H
RRULE:FREQ=WEEKLY;COUNT=7
EXDATE;TZID=America/New_York:20260112T090000,20260202T090000
END:VEVENT
"""
    change = """BEGIN:VEVENT
UID:lecture
RECURRENCE-ID;RANGE=THISANDFUTURE;TZID=America/New_York:20260119T090000
DTSTART;TZID=America/New_York:20260120T100000
LOCATION:Room 2
END:VEVENT
"""

    def setUp(self):
        self.addCleanup(time.tzset)
        tz = patch.dict(os.environ, TZ="UTC")
        tz.start()
        self.addCleanup(tz.stop)
        time.tzset()

    def test_long_finite_dst(self):
        from zoneinfo import ZoneInfo
        data = self.master.replace("COUNT=7", "COUNT=151").split("EXDATE")[0] + "END:VEVENT"
        rows = timetable.parse_ics_timetable(data)
        self.assertEqual(len(rows), 7)
        actual = {}
        for row in rows:
            day = dt.date.fromisoformat(row["start_date"])
            while day <= dt.date.fromisoformat(row["end_date"]):
                self.assertNotIn(day, actual)
                actual[day] = row["start_time"], row["end_time"]
                day += dt.timedelta(weeks=1)
        self.assertEqual(len(actual), 151)
        first = dt.datetime(2026, 1, 5, 9, tzinfo=ZoneInfo("America/New_York"))
        for i in range(151):
            start = (first + dt.timedelta(weeks=i)).astimezone(dt.timezone.utc)
            self.assertEqual(actual[start.date()], (start.strftime("%H:%M"), (start + dt.timedelta(hours=1)).strftime("%H:%M")))

    def test_infinite_series_display_week(self):
        data = self.master.replace(";COUNT=7", "")
        rows = timetable.parse_ics_timetable(data)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["tzid"], "America/New_York")
        self.assertEqual(rows[0]["source_start"], "2026-01-05T09:00:00")
        # Sunday evening in New York becomes Monday in winter, Sunday in summer (UTC).
        late = data.split("EXDATE")[0].replace("20260105T090000", "20260104T190000") + "END:VEVENT"
        late_rows = timetable.parse_ics_timetable(late)
        run_js(js_between("  function fmtDateInputValue(", "  function fmtSize(")
               + js_between("  const WEEK_MS =", "  function openTimetableEditModal")
               + "const S = {timetable:{entries:" + json.dumps(rows) + "}};"
               + """
          const courseToneMap = () => new Map(), E = String, ttWeekOffset = 0;
          const RealDate = Date;
          let today;
          global.Date = class extends RealDate {
            constructor(...args) { super(...(args.length ? args : [today])); }
          };
          today = '2026-01-05';
          assert.match(renderTimetablePage().html, /周一 · 1\/5 · 14:00–15:00/);
          today = '2026-01-12';
          assert.equal(renderTimetablePage().contextBadge, null);
          today = '2028-07-03';
          assert.match(renderTimetablePage().html, /周一 · 7\/3 · 13:00–14:00/);
          """ + "S.timetable.entries = " + json.dumps(late_rows) + ";" + """
          assert.match(renderTimetablePage().html, /周日 · 7\/9 · 23:00–24:00/);
          today = '2026-01-05';
          assert.match(renderTimetablePage().html, /周一 · 1\/5 · 00:00–01:00/);
        """)

    def test_range_moves_remaining_count_and_exclusions(self):
        before, after = timetable.parse_ics_timetable(self.change + self.master)
        self.assertEqual((before["end_date"], before["excluded_dates"]), ("2026-01-12", ["2026-01-12"]))
        self.assertEqual((after["start_date"], after["end_date"], after["excluded_dates"]),
                         ("2026-01-20", "2026-02-17", ["2026-02-03"]))
        self.assertEqual((after["title"], after["location"], after["start_time"], after["end_time"]),
                         ("Lecture", "Room 2", "15:00", "16:00"))

    def test_range_until_interval_and_cancellation(self):
        data = self.master.replace("COUNT=7", "INTERVAL=2;UNTIL=20260216T140000Z")
        before, after = timetable.parse_ics_timetable(data + self.change)
        self.assertEqual(before["end_date"], "2026-01-05")
        self.assertEqual((after["end_date"], after["interval_weeks"]), ("2026-02-17", 2))
        cancel = self.change.split("DTSTART")[0] + "STATUS:CANCELLED\nEND:VEVENT"
        rows = timetable.parse_ics_timetable(data + cancel)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["end_date"], "2026-01-05")

    def test_unsafe_range_does_not_replace_saved_rows(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        wb = SimpleNamespace(lock=threading.Lock(), store=Mock())
        for data in [self.change, self.master + self.change * 2,
                     self.master.replace("COUNT=7", "COUNT=7;BYDAY=MO,WE") + self.change,
                     self.master + self.change.replace("20260119", "20260120"),
                     self.master + self.change.replace("THISANDFUTURE", "THISANDPRIOR")]:
            with self.assertRaisesRegex(ValueError, "timetable_ics_range_unsupported"):
                timetable.import_ics(wb, data, replace_ics=True)
        wb.store.set_setting.assert_not_called()


if __name__ == "__main__":
    unittest.main()
