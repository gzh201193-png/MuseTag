from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from musetag.http import HttpClient


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _reply(self, payload: dict):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        query = parse_qs(self.path.split("?", 1)[-1])
        self._reply({"q": query.get("q", [""])[0], "method": "GET"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8")
        query = parse_qs(body)
        self._reply({"q": query.get("q", [""])[0], "method": "POST"})


class HttpCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}/search"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_post_body_is_part_of_cache_key(self):
        client = HttpClient(timeout=5, retries=0)
        first = client.get_json(self.base, data={"q": "alpha"})
        second = client.get_json(self.base, data={"q": "beta"})
        self.assertEqual(first["q"], "alpha")
        self.assertEqual(second["q"], "beta")
        self.assertEqual(second["method"], "POST")

    def test_get_params_are_part_of_cache_key(self):
        client = HttpClient(timeout=5, retries=0)
        first = client.get_json(self.base, params={"q": "alpha"})
        second = client.get_json(self.base, params={"q": "beta"})
        self.assertEqual(first["q"], "alpha")
        self.assertEqual(second["q"], "beta")


if __name__ == "__main__":
    unittest.main()
