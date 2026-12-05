#!/usr/bin/env python3
"""小剧场字幕服务 —— 本机 HTTP 接口（离线、自包含、仅标准库）。

用法：
    python3 -B src/server.py [--host 127.0.0.1] [--port 8137] [--data data]

状态持久化在 <data>/state.json（原子写），重启后同一勘误的播放计划与
片段出处保持一致。
"""
import argparse
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import subtitle_core as core


class Store:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "state.json")
        self.lock = threading.Lock()
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as fh:
                self.state = json.load(fh)
        else:
            self.state = core.new_state()

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, ensure_ascii=False)
        os.replace(tmp, self.path)


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SubtitleService/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length == 0:
                return None
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise core.ApiError(400, "bad-json", "请求体不是合法 JSON")

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def _dispatch(self, method):
            try:
                with store.lock:
                    status, payload = self._route(method)
                    if method == "POST":
                        store.save()
                self._send(status, payload)
            except core.ApiError as exc:
                self._send(exc.status, {"error": {
                    "code": exc.code, "message": exc.message,
                    "details": exc.details}})
            except Exception as exc:  # noqa: BLE001
                import os, traceback
                if os.environ.get("SUBTITLE_DEBUG"):
                    traceback.print_exc()
                self._send(500, {"error": {
                    "code": "internal", "message": str(exc), "details": {}}})

        def _route(self, method):
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if method == "GET" and path == "/health":
                return 200, {"ok": True}
            routes = [
                ("POST", r"^/shows$",
                 lambda m: (201, core.create_show(store.state, self._body()))),
                ("GET", r"^/shows/([^/]+)$",
                 lambda m: (200, core.show_overview(
                     store.state, unquote(m.group(1))))),
                ("POST", r"^/shows/([^/]+)/reports$",
                 lambda m: (200, core.add_report(
                     store.state, unquote(m.group(1)), self._body()))),
                ("POST", r"^/shows/([^/]+)/errata$",
                 lambda m: core.submit_errata(
                     store.state, unquote(m.group(1)), self._body())),
                ("GET", r"^/shows/([^/]+)/errata/([^/]+)$",
                 lambda m: (200, core.errata_view(
                     store.state, unquote(m.group(1)), unquote(m.group(2))))),
                ("POST", r"^/shows/([^/]+)/errata/([^/]+)/bridges$",
                 lambda m: (201, core.add_bridges(
                     store.state, unquote(m.group(1)), unquote(m.group(2)),
                     self._body()))),
                ("GET", r"^/shows/([^/]+)/screens/([^/]+)/plan$",
                 lambda m: (200, core.plan_view(
                     store.state, unquote(m.group(1)), unquote(m.group(2))))),
                ("POST", r"^/shows/([^/]+)/screens/([^/]+)/next$",
                 lambda m: (200, core.serve_next(
                     store.state, unquote(m.group(1)), unquote(m.group(2))))),
            ]
            for mth, pat, fn in routes:
                if mth != method:
                    continue
                m = re.match(pat, path)
                if m:
                    return fn(m)
            raise core.ApiError(404, "not-found",
                                "接口不存在: %s %s" % (method, path))

    return Handler


def main():
    ap = argparse.ArgumentParser(description="小剧场字幕服务")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8137)
    ap.add_argument("--data", default="data")
    args = ap.parse_args()
    store = Store(args.data)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(store))
    print("subtitle service listening on http://%s:%d (data: %s)"
          % (args.host, args.port, os.path.abspath(args.data)), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
