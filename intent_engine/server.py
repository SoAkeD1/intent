"""Local HTTP server so the browser extension can use the engine.

Listens on 127.0.0.1 only. Requests are accepted only from browser extensions
(Origin chrome-extension:// or extension://), so ordinary web pages cannot use it.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import explain, llm
from .config import section

_ALLOWED_ORIGIN_PREFIXES = ("chrome-extension://", "extension://")


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):          # keep the console quiet
        pass

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin", "")
        return origin.startswith(_ALLOWED_ORIGIN_PREFIXES)

    def _send(self, code: int, body: dict):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if self._origin_ok():
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self._send(204 if self._origin_ok() else 403, {})

    def do_GET(self):
        if not self._origin_ok():
            return self._send(403, {"error": "forbidden origin"})
        if self.path == "/health":
            return self._send(200, {"ok": True, "gemini": llm.gemini_available(),
                                    "ollama": llm.ollama_available()})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._origin_ok():
            return self._send(403, {"error": "forbidden origin"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/explain":
                s = explain.start(body["text"], body.get("context", ""), body.get("source", ""),
                                  private=bool(body.get("private")))
                return self._send(200, s.public())
            if self.path == "/chat":
                s = explain.ask(body["id"], body["message"])
                return self._send(200, s.public())
            self._send(404, {"error": "not found"})
        except llm.LLMUnavailable as e:
            self._send(503, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": f"{type(e).__name__}: {e}"})


def serve_in_background() -> ThreadingHTTPServer:
    cfg = section("server")
    srv = ThreadingHTTPServer((cfg.get("host", "127.0.0.1"), cfg.get("port", 8765)), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
