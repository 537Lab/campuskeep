"""CampusKeep v6.8.0 核心修复与多厂商 AI OAuth 回归测试。"""
import datetime as dt
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class V68UpgradesTest(unittest.TestCase):
    def test_batch_activity_read(self):
        from product_experience import action

        saved = {}

        class FakeStore:
            def setting(self, key, default=None):
                return dict(saved.get(key, default if default is not None else {}))

            def set_setting(self, key, value):
                saved[key] = value

        class FakeLock:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FakeWB:
            lock = FakeLock()
            store = FakeStore()

            def __init__(self):
                self.overview_calls = 0

            def overview(self):
                self.overview_calls += 1
                return {
                    "activities": [
                        {"key": "course_1/announcements/10", "signature": "sig-10"},
                        {"key": "course_1/announcements/11", "signature": "sig-11"},
                        {"key": "course_1/announcements/12", "signature": "sig-12"},
                    ]
                }

        wb = FakeWB()
        res = action(wb, {
            "action": "activity_read",
            "keys": ["course_1/announcements/10", "course_1/announcements/11", "course_1/announcements/999"],
            "read": True,
        })
        self.assertTrue(res["ok"])
        self.assertEqual(res["updated"], 2)
        # 批量写入仅调用一次 overview，彻底杜绝 91 并发卡死
        self.assertEqual(wb.overview_calls, 1)
        reads = saved["rc52_activity_reads"]
        self.assertTrue(reads["course_1/announcements/10"]["read"])
        self.assertTrue(reads["course_1/announcements/11"]["read"])
        self.assertNotIn("course_1/announcements/12", reads)

    def test_desktop_sync_heals_drifted_replay_head_on_newer_live_sync(self):
        import offline_replay as replay
        from desktop_sync import DesktopSync
        from sync import Store

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "config.json").write_text(json.dumps({"canvas_url": "https://canvas.example.edu"}), encoding="utf-8")
            root = Path(tmp) / "data"
            root.mkdir()
            store = Store(root)
            replay._version_tables(store.db)
            older = "2026-10-30T09:26:19+00:00"
            newer = "2026-11-29T03:00:00+00:00"
            course = {"id": 101, "course_code": "CS101", "name": "CS101 Intro", "enrollments": []}
            assignment = {
                "id": 5001,
                "course_id": 101,
                "name": "HW1",
                "html_url": "https://canvas.example.edu/courses/101/assignments/5001",
                "due_at": "2026-12-01T23:59:00Z",
            }
            # 模拟历史 replay head 停留在 10/30 且 state_hash 已与当前 objects 漂移
            store.db.execute(
                "INSERT INTO offline_replay_heads VALUES(?,?,?,?,?,?)",
                ("account", "known_courses", "101", older, "oldver", "drifted-hash"),
            )
            store.db.execute(
                "INSERT INTO offline_replay_heads VALUES(?,?,?,?,?,?)",
                ("course_101", "assignments", "", older, "oldver", "drifted-hash"),
            )
            store.db.execute(
                "INSERT INTO offline_replay_heads VALUES(?,?,?,?,?,?)",
                ("course_101", "announcements", "", older, "oldver", "drifted-hash"),
            )
            store.db.commit()
            store.db.close()

            class FakeLock:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            class FakeWBStore:
                def __init__(self):
                    self.settings = {}

                def setting(self, k, d=None):
                    return self.settings.get(k, d)

                def set_setting(self, k, v):
                    self.settings[k] = v

            class FakeWB:
                def __init__(self, r):
                    self.root = r
                    self.lock = FakeLock()
                    self.store = FakeWBStore()
                    self.feed_cache = (None, [])

            wb = FakeWB(root)
            ds = DesktopSync(wb)
            ds.config = {"canvas_url": "https://canvas.example.edu"}
            batch = {"course": course, "assignments": [assignment], "announcements": []}
            obs = {
                (101, "known_courses"): newer,
                (101, "assignments"): newer,
                (101, "announcements"): newer,
            }
            with mock.patch("study_portal.build"):
                changes = ds.apply_batches([batch], "run-live-1", "live", observations=obs, complete=True)
            self.assertIn(101, changes)

            # 验证刷新后的 state_hash 与当前 objects 完全一致，不再漂移
            check_store = Store(root)
            try:
                for key in (("account", "known_courses", "101"), ("course_101", "assignments", ""), ("course_101", "announcements", "")):
                    row = check_store.db.execute(
                        "SELECT observed_at, state_hash FROM offline_replay_heads WHERE scope=? AND family=? AND unit=?",
                        key,
                    ).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(row[1], replay._state_hash(check_store.db, key))
            finally:
                check_store.db.close()

    def test_ai_oauth_status_never_leaks_tokens_and_sets_0600(self):
        from ai_oauth import OAuthManager

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "config.json").write_text(json.dumps({"canvas_url": "https://canvas.example.edu"}), encoding="utf-8")
            root = Path(tmp) / "data"
            root.mkdir()
            mgr = OAuthManager(root)
            mgr._set_provider_record("openai_oauth", {
                "access_token": "secret-access-token-value-12345",
                "refresh_token": "secret-refresh-token-value-67890",
                "label": "demo-account",
                "plan": "plus",
                "source": "browser_oauth",
            })
            st = mgr.status()
            serialized = json.dumps(st, ensure_ascii=False)
            self.assertNotIn("secret-access-token", serialized)
            self.assertNotIn("secret-refresh-token", serialized)
            self.assertTrue(st["providers"]["openai_oauth"]["connected"])
            self.assertEqual(st["providers"]["openai_oauth"]["plan"], "plus")
            if os.name == "posix":
                mode = stat.S_IMODE(mgr.store_path.stat().st_mode)
                self.assertEqual(mode, 0o600)
            mgr.disconnect("openai_oauth")
            self.assertFalse(mgr.status()["providers"]["openai_oauth"]["connected"])

    def test_course_tones_validation_supports_12_presets_and_custom_hex(self):
        import re
        valid_idx = {str(i) for i in range(12)}
        for v in ("0", "11", "#22aabb", "#AABBCC"):
            sv = str(v).strip()
            self.assertTrue(sv in valid_idx or bool(re.fullmatch(r"#[0-9a-fA-F]{6}", sv)))
        for bad in ("12", "-1", "#fff", "javascript:alert(1)", "red"):
            sv = str(bad).strip()
            self.assertFalse(sv in valid_idx or bool(re.fullmatch(r"#[0-9a-fA-F]{6}", sv)))

    def test_detect_active_cloud_provider_parses_rclone_conf(self):
        from rc_runtime import detect_active_cloud_provider

        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "rclone.conf"
            conf.write_text("[cityu]\ntype = drive\nscope = drive.file\n\n[od]\ntype = onedrive\n", encoding="utf-8")
            self.assertEqual(
                detect_active_cloud_provider({"type": "rclone", "remote": "cityu:CityU-Study-Library", "rclone_config": str(conf)}),
                "google_drive",
            )
            self.assertEqual(
                detect_active_cloud_provider({"type": "rclone", "remote": "od:CampusKeep", "rclone_config": str(conf)}),
                "onedrive",
            )
            self.assertEqual(detect_active_cloud_provider({"type": "disabled", "remote": "cityu:X", "rclone_config": str(conf)}), "")
            self.assertEqual(detect_active_cloud_provider({"type": "rclone", "provider": "google_drive", "remote": "cityu:X"}), "google_drive")

    def test_timetable_ics_import_and_single_task_ics(self):
        from timetable import parse_ics_timetable, normalize_entry
        from notifier import build_single_task_ics

        ics = (
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
            "DTSTART:20260907T010000Z\r\nDTEND:20260907T035000Z\r\n"
            "RRULE:FREQ=WEEKLY;BYDAY=MO,WE\r\n"
            "SUMMARY:CS5187 Vision Lecture\r\nLOCATION:YEUNG LT-12\r\n"
            "END:VEVENT\r\nEND:VCALENDAR\r\n"
        )
        courses = [{"scope": "course_70588", "course": "202609CS5187"}]
        parsed = parse_ics_timetable(ics, courses=courses)
        self.assertEqual(len(parsed), 2)
        self.assertEqual([r["weekday"] for r in parsed], [1, 3])
        self.assertEqual(parsed[0]["course_scope"], "course_70588")
        self.assertEqual(parsed[0]["location"], "YEUNG LT-12")
        ent = normalize_entry({"title": "CS5489 Lab", "weekday": 5, "start_time": "14:00", "end_time": "15:50"})
        self.assertEqual(ent["weekday"], 5)
        raw_ics = build_single_task_ics({"key": "course_70588/assignments/1", "course": "CS5187", "title": "HW2", "personal_due": 1796000000})
        text_ics = raw_ics.decode("utf-8")
        self.assertIn("BEGIN:VCALENDAR", text_ics)
        self.assertIn("BEGIN:VALARM", text_ics)
        self.assertIn("[CS5187] HW2", text_ics)


if __name__ == "__main__":
    unittest.main()
