import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import ai_oauth
from desktop_files import DesktopDownload


PROVIDER = "openai_oauth"
ENDPOINT = "https://a.invalid/codex"


def token(account, revision):
    claims = {"sub": account, "jti": revision}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{payload}.signature"


class OAuthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        local = patch.object(ai_oauth, "_user_home", return_value=home)
        local.start()
        self.addCleanup(local.stop)
        self.manager = ai_oauth.OAuthManager(home / "data")
        self.pool = home / ".hermes" / "auth.json"
        self.pool.parent.mkdir()
        self.a = {"access_token": token("A", 1), "base_url": ENDPOINT, "label": "same"}

    def write_pool(self, entries):
        self.pool.write_text(json.dumps({"credential_pool": {"openai-codex": entries}}))

    def test_401_rejects_pool_switch_and_endpoint_change(self):
        for account, endpoint in [("B", "https://b.invalid"), ("B", ENDPOINT),
                                  ("A", "https://b.invalid"), ("A", ENDPOINT)]:
            with self.subTest(account=account, endpoint=endpoint):
                new = dict(self.a, access_token=token(account, 2), base_url=endpoint)
                self.write_pool([self.a, new])
                self.manager.import_local(PROVIDER)
                self.write_pool([self.a, dict(new, last_status="ok")])
                with patch.object(self.manager, "_call_codex_responses",
                                  side_effect=[ValueError("ai_auth_failed"), '{"ok": true}']) as send:
                    if account == "A" and endpoint == ENDPOINT:
                        self.assertEqual(self.manager.complete_json(PROVIDER, "", "", ""), {"ok": True})
                        self.assertEqual(send.call_args.args[:2], (new["access_token"], ENDPOINT))
                    else:
                        with self.assertRaisesRegex(ValueError, "ai_oauth_not_connected"):
                            self.manager.complete_json(PROVIDER, "", "", "")
                        self.assertEqual(send.call_count, 1)
                        self.assertEqual(self.manager._get_provider_record(PROVIDER)["access_token"],
                                         self.a["access_token"])
                    self.assertEqual(send.call_args_list[0].args[:2], (self.a["access_token"], ENDPOINT))

    def test_models_401_cannot_retry_with_replacement_account(self):
        self.manager._set_provider_record(PROVIDER, self.a)
        replacement = dict(self.a, access_token=token("B", 1), base_url="https://b.invalid")

        def unauthorized(url, **kwargs):
            self.manager._set_provider_record(PROVIDER, replacement)
            return 401, {}, b""

        with patch.object(ai_oauth, "_http_request", side_effect=unauthorized) as request, \
             patch.object(self.manager, "_call_codex_responses") as send:
            with self.assertRaisesRegex(ValueError, "ai_oauth_not_connected"):
                self.manager.test_connection(PROVIDER)
            self.assertEqual(request.call_count, 1)
            send.assert_not_called()
        self.assertEqual(self.manager._get_provider_record(PROVIDER), replacement)

    def test_disconnect_during_token_refresh(self):
        self.manager._set_provider_record(PROVIDER, dict(self.a, refresh_token="original"))

        def refresh(url, **kwargs):
            self.manager.disconnect(PROVIDER)
            return 200, {}, json.dumps({"access_token": token("A", 2)}).encode()

        with patch.object(ai_oauth, "_http_request", side_effect=refresh), \
             patch.object(self.manager, "_call_codex_responses", side_effect=ValueError("ai_auth_failed")) as send:
            with self.assertRaisesRegex(ValueError, "ai_oauth_not_connected"):
                self.manager.complete_json(PROVIDER, "", "", "")
            self.assertEqual(send.call_count, 1)
        self.assertIsNone(self.manager._get_provider_record(PROVIDER))

    def test_corrupt_store_blocks_save_and_disconnect(self):
        path = self.manager.store_path
        path.parent.mkdir()
        for raw in (b'{"qwen_oauth": {"access_token":"keep"},', b'[]', b'\xff'):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "ai_oauth_store"):
                    self.manager._set_provider_record(PROVIDER, self.a)
                with self.assertRaisesRegex(ValueError, "ai_oauth_store"):
                    self.manager.disconnect(PROVIDER)
                self.assertEqual(path.read_bytes(), raw)

    def test_read_error_blocks_overwrite(self):
        self.manager._set_provider_record("qwen_oauth", {"access_token": "keep"})
        before = self.manager.store_path.read_bytes()
        with patch.object(Path, "read_text", side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError, "ai_oauth_store"):
                self.manager.disconnect(PROVIDER)
        self.assertEqual(self.manager.store_path.read_bytes(), before)

    def test_late_model_list_cannot_restore_or_replace_credentials(self):
        for replacement in (None, dict(self.a, updated_at="new revision")):
            with self.subTest(replacement=replacement):
                self.manager._set_provider_record(PROVIDER, self.a)

                def fetch(*args):
                    self.manager.disconnect(PROVIDER)
                    if replacement:
                        self.manager._set_provider_record(PROVIDER, replacement)
                    return ["late-model"]

                with patch.object(self.manager, "_fetch_openai_models", side_effect=fetch), \
                     patch.object(self.manager, "_call_codex_responses", return_value="OK") as send:
                    with self.assertRaisesRegex(ValueError, "ai_oauth_not_connected"):
                        self.manager.test_connection(PROVIDER)
                    send.assert_not_called()
                self.assertEqual(self.manager._get_provider_record(PROVIDER), replacement)


class DownloadTests(unittest.TestCase):
    def test_batch_limit_reports_unprocessed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            desktop = SimpleNamespace(config={"canvas_url": "https://canvas.invalid"},
                                      state=lambda: {"course_scope": [1]})
            download = DesktopDownload(SimpleNamespace(root=Path(tmp)), desktop, SimpleNamespace(state=dict))
            entries = [dict(scope="course_1", key=str(i), name=str(i), status="MISSING")
                       for i in range(5003)]
            catalog = SimpleNamespace(status="READY", entries=entries)
            with patch("local_files.Catalog", return_value=catalog), patch("threading.Thread") as thread:
                response = download.start_batch({"consent": True})
                queued, = thread.call_args.kwargs["args"]
            self.assertEqual(len(queued), 5000)
            self.assertEqual(response["total"], 5000)
            self.assertEqual(download.state()["batch"]["total"], 5000)

            # Run the real batch loop without writing a progress snapshot every five files.
            save = download.save
            client = SimpleNamespace(used=0, get=lambda url: {"data": {"id": 1}}, close=lambda: None)
            with patch.object(download, "_download_single", return_value=("saved", 1)), \
                 patch.object(download, "save", lambda state: save(state) if state["status"] != "running" else None):
                download.run_batch(queued, client=client, transport=object())
            state = download.state()
            self.assertEqual(state["batch"]["done"], 5000)
            self.assertEqual(state["status"], "partial")
            self.assertEqual(response["remaining_count"], 3)
            self.assertEqual(state["batch"]["remaining_count"], 3)
            self.assertIn("3 份", state["message"])
            self.assertIn("继续", state["message"])
            self.assertNotIn("全部可离线打开", state["message"])
