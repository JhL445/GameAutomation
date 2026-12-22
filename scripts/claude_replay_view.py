"""Read-only, loopback-only view of one Claude supervisor or offline replay.

The desktop app owns the tab. Nothing here drives the UI, reads Claude's
transcripts, exposes the mailbox, or accepts decisions from the browser.
"""

import json
import re
import secrets
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Condition, Thread

from apps.growth import atomic, read

PAGE = Path(__file__).with_suffix(".html")


class _Reader(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No access log containing the private URL.

    def do_GET(self):
        view = self.server.view
        origin = "http://" + view.host
        if (
            self.headers.get("Host") != view.host
            or self.headers.get("Origin", origin) != origin
            or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")
        ):
            return self.send_error(403)
        if self.path == view.route:
            mime, body = "text/html", view.page
        elif self.path == view.route + "state":
            mime = "application/json"
            with view.changed:
                revision, data = view.snapshot
                seen = self.headers.get("If-None-Match")
                if seen == revision:
                    view.seen.setdefault(
                        revision, round(1000 * (time.perf_counter() - view.published))
                    )
                    view.changed.notify_all()
                body = None if seen == revision else data
        else:
            return self.send_error(404)
        self.send_response(304 if body is None else 200)
        if mime == "application/json":
            self.send_header("ETag", revision)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; img-src data:; connect-src 'self'; "
            "script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'",
        )
        self.send_header("Content-Type", mime + "; charset=utf-8")
        if body is not None:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body is not None:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass


class ReplayView:
    """Serve bounded snapshots in memory. A reader can never wake a model."""

    def __init__(self, folder, session, model, effort, *, mode="replay", control=False):
        if mode not in ("replay", "live") or mode == "live" and not control:
            raise ValueError("Only explicit control sessions may display live requests")
        self.mode, self.control = mode, control
        self.page = PAGE.read_bytes()
        cfg = folder / "viewer.json"
        if cfg.exists():
            saved = read(cfg)
            port, key = saved.get("port"), saved.get("key")
            if (
                saved.get("session_id") != session
                or not isinstance(port, int)
                or not 1024 <= port <= 65535
                or not isinstance(key, str)
                or not re.fullmatch("[0-9a-f]{32}", key)
            ):
                raise ValueError("Invalid viewer binding or different Claude session")
        else:
            port, key = 0, secrets.token_hex(16)
        self.changed = Condition()
        self.seen = {}
        self.entries = []
        self.model, self.effort = model, effort
        self.route = f"/replay/{key}/"
        self.publish("ready")
        self.server = ThreadingHTTPServer(("127.0.0.1", port), _Reader, bind_and_activate=False)
        try:
            self.server.allow_reuse_address = False
            self.server.server_bind()
            self.server.server_activate()
            self.server.view = self
            self.host = "127.0.0.1:" + str(self.server.server_port)
            if not port:
                atomic(cfg, dict(session_id=session, port=self.server.server_port, key=key))
        except BaseException:
            self.server.server_close()
            raise

    def __enter__(self):
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        print(f"Claude Code > Browser (private): http://{self.host}{self.route}", flush=True)
        return self

    def __exit__(self, kind, error, tb):
        try:
            if kind:
                self.publish("stopped")
            elif self.mode == "live":
                self.publish("ended")
            self.wait_seen(3)
        finally:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()

    def publish(self, status):
        body = json.dumps(
            dict(
                status=status,
                mode=self.mode,
                model=self.model,
                effort=self.effort,
                entries=self.entries,
            ),
            ensure_ascii=False,
        ).encode("utf-8")
        with self.changed:
            self.published = time.perf_counter()
            self.snapshot = ('"' + secrets.token_hex(10) + '"', body)
            return self.snapshot[0]

    def wait_seen(self, seconds):
        # Never block on the viewer while the game-side mailbox deadline is ticking.
        with self.changed:
            return self.changed.wait_for(lambda: self.snapshot[0] in self.seen, seconds)

    def request(self, req, packet):
        if req["mode"] != self.mode or (
            not self.control and (req["game"], req["kind"]) != ("starrail", "review")
        ):
            raise ValueError("Unexpected request for this view")
        content = json.loads(packet)["message"]["content"]
        self.entries[:] = self.entries[-1:]
        self.entries.append(
            dict(
                ref=req["id"][:12],
                phase=req.get("phase", "plan"),
                pending=req.get("pending", False),
                game=req["game"],
                kind=req["kind"],
                last=(req.get("control") or {}).get("last_intent") or req.get("local", ""),
                time=datetime.now().strftime("%H:%M:%S"),
                prompt=content[0]["text"],
                png=content[1]["source"]["data"] if len(content) > 1 else None,
            )
        )
        self.start = time.perf_counter()
        return self.publish("pending")

    def rejected(self):
        self.entries[-1]["rejected"] = True
        self.publish("stopped")

    def response(self, ref, answer):
        if self.entries[-1]["ref"] != ref or "answer" in self.entries[-1]:
            raise ValueError("Wrong viewer request")
        self.entries[-1].update(
            answer=dict(ref=ref, **answer), elapsed=round(time.perf_counter() - self.start, 3)
        )
        return self.publish("received")
