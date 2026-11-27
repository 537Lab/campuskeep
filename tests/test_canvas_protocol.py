"""Synthetic Canvas HTTP protocol edge cases; no live account is used."""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sync import API, Failure, Redirect


class Response(io.BytesIO):
    def __init__(self, data, link=""):
        super().__init__(json.dumps(data).encode())
        self.headers = {"Link": link}
    def __enter__(self):
        return self
    def __exit__(self, *arguments):
        self.close()


class ProtocolTests(unittest.TestCase):
    def test_redirect_never_forwards_canvas_token_to_another_origin(self):
        original = Request("https://canvas.example.edu/api/v1/files/1",
                           headers={"Authorization": "Bearer synthetic-token"})
        redirect = Redirect()
        external = redirect.redirect_request(original, None, 302, "Found", {},
                                             "https://files.example.org/download")
        self.assertIsNone(external.get_header("Authorization"))
        internal = redirect.redirect_request(original, None, 302, "Found", {},
                                             "https://canvas.example.edu/files/1")
        self.assertEqual(internal.get_header("Authorization"), "Bearer synthetic-token")
        with self.assertRaisesRegex(Failure, "unsafe_redirect"):
            redirect.redirect_request(original, None, 302, "Found", {},
                                      "http://files.example.org/download")

    def test_opaque_next_url_and_all_pages_are_consumed(self):
        client = API("https://canvas.example.edu", "synthetic-token")
        calls = []
        pages = [
            Response([{"id": 1}], '<https://canvas.example.edu/api/v1/courses?page=opaque%2Bcursor>; rel="next"'),
            Response([{"id": 2}]),
        ]
        def request(url, download=False):
            calls.append(url)
            return pages.pop(0)
        client.request = request
        self.assertEqual(client.get("courses"), [{"id": 1}, {"id": 2}])
        self.assertIn("page=opaque%2Bcursor", calls[1])

    def test_incomplete_second_page_never_returns_partial_list(self):
        client = API("https://canvas.example.edu", "synthetic-token")
        count = 0
        def request(url, download=False):
            nonlocal count
            count += 1
            if count == 1:
                return Response([{"id": 1}], '<https://canvas.example.edu/api/v1/courses?page=2>; rel="next"')
            raise Failure("network_error")
        client.request = request
        with self.assertRaisesRegex(Failure, "network_error"):
            client.get("courses")

    def test_cross_origin_pagination_is_rejected(self):
        client = API("https://canvas.example.edu", "synthetic-token")
        client.request = lambda url, download=False: Response([{"id": 1}], '<https://other.example/api/v1/courses?page=2>; rel="next"')
        with self.assertRaisesRegex(Failure, "pagination_cross_origin"):
            client.get("courses")

    def test_429_retry_after_then_success_and_401_is_not_retried(self):
        client = API("https://canvas.example.edu", "synthetic-token")
        calls = []
        class Opener:
            def open(self, request, timeout=30):
                calls.append(request.full_url)
                if len(calls) == 1:
                    raise HTTPError(request.full_url, 429, "limit", {"Retry-After": "1"}, io.BytesIO())
                return Response({"id": 1})
        client.opener = Opener()
        with patch("sync.time.sleep") as sleep:
            with client.request("https://canvas.example.edu/api/v1/users/self/profile") as result:
                self.assertEqual(json.load(result)["id"], 1)
        self.assertEqual(len(calls), 2)
        sleep.assert_called_once_with(1.0)
        calls.clear()
        class Unauthorized:
            def open(self, request, timeout=30):
                calls.append(request.full_url)
                raise HTTPError(request.full_url, 401, "unauthorized", {}, io.BytesIO())
        client.opener = Unauthorized()
        with self.assertRaisesRegex(Failure, "HTTP_401"):
            client.request("https://canvas.example.edu/api/v1/users/self/profile")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
