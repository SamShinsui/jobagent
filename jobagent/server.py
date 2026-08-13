"""A localhost companion for the queue.

Opening queue.html as a file:// page means the browser can't write to the
database, so marking a job applied needs a copied CLI command. Served over
http://127.0.0.1 instead, the same page can POST straight back — the copy-paste
step disappears and the queue is always rendered live from the DB.

Binds to loopback only. Nothing is reachable from outside this machine.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import dashboard, db
from .config import SETTINGS

VALID_STATUS = {"applied", "skipped", "queued", "new", "closed"}


class Handler(BaseHTTPRequestHandler):
    server_version = "jobagent"

    def log_message(self, fmt, *args):  # quieter than the default access log
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload).encode(), "application/json")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html", "/queue.html"):
            # Re-render on every load so the page can never drift from the DB.
            rows = db.queue(SETTINGS.min_score)
            html_path = dashboard.render(rows, db.stats(), live=True)
            with open(html_path, "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/api/stats":
            self._json(200, db.stats())
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/mark":
            self._send(404, b"not found", "text/plain")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            job_id, status = payload.get("id"), payload.get("status")
        except (ValueError, json.JSONDecodeError):
            self._json(400, {"error": "malformed request"})
            return

        if not job_id or status not in VALID_STATUS:
            self._json(400, {"error": f"status must be one of {sorted(VALID_STATUS)}"})
            return

        db.set_status(job_id, status)
        self._json(200, {"ok": True, "id": job_id, "status": status, "stats": db.stats()})


def serve(port: int | None = None, *, open_browser: bool = False) -> None:
    port = port or SETTINGS.server_port
    db.init()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"queue live at {url}  (ctrl-c to stop)")
    if open_browser:
        threading.Timer(0.4, lambda: __import__("webbrowser").open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
