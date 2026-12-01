#!/usr/bin/env python3
"""A fake opencode 2.4.3 binary and private server for the test suite.

`--version` prints the pinned version.  `serve --hostname H --port P` runs an
HTTP+SSE server implementing just the v2 API surface Tier 3 uses.  The prompt
text selects a scenario:

  * "tool" or "permission" in the text -> a Bash tool call; "permission" also
    emits `permission.asked` and waits for the client's reply.
  * "form" -> emits `form.created`.
  * anything else -> a text-only turn.

Requests are appended as JSON lines to `$FAKE_OPENCODE_RECORD` when set, so
the test process can assert on prompts, permission decisions and form cancels.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "2.4.3"
MODEL = {"id": "deepseek-v4.1-flash", "providerID": "opencloddie"}


class FakeOpencode:
    def __init__(self, password: str, directory: str):
        self.password = password
        self.directory = directory
        self.lock = threading.RLock()
        self.subscribers: list[queue.Queue] = []
        self.sessions: dict[str, dict] = {}
        self.messages: dict[str, list[dict]] = {}
        self.evt = 0
        self.seq = 0
        self.message = 0
        self.permission_events: dict[str, threading.Event] = {}
        self.record_lock = threading.Lock()

    # ---------------------------------------------------------------- records
    def record(self, item: dict) -> None:
        # The runner's environment reaches the server, but the tmux server may
        # have started with a different environment; fall back to the session
        # working directory so tests can always find the log.
        path = os.environ.get("FAKE_OPENCODE_RECORD") or os.path.join(
            self.directory, ".fake-opencode-requests.jsonl"
        )
        with self.record_lock:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(item, separators=(",", ":")) + "\n")

    # ----------------------------------------------------------------- events
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=2000)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            try:
                self.subscribers.remove(q)
            except ValueError:
                pass

    def publish(self, envelope: dict) -> None:
        with self.lock:
            targets = list(self.subscribers)
        for target in targets:
            try:
                target.put_nowait(envelope)
            except queue.Full:
                pass

    def event(self, etype: str, data: dict, *, durable: bool = False) -> dict:
        with self.lock:
            self.evt += 1
            envelope = {
                "id": f"evt_{self.evt:08x}",
                "created": int(time.time() * 1000),
                "type": etype,
                "data": data,
            }
            if durable:
                self.seq += 1
                envelope["durable"] = {
                    "aggregateID": data.get("sessionID") or "",
                    "seq": self.seq,
                    "version": 1,
                }
        self.publish(envelope)
        return envelope

    def next_message_id(self) -> str:
        with self.lock:
            self.message += 1
            return f"msg_{self.message:08x}"

    # --------------------------------------------------------------- sessions
    def session_info(self, session_id: str) -> dict:
        now = int(time.time() * 1000)
        return {
            "id": session_id,
            "projectID": "prj_fake",
            "cost": 0,
            "tokens": {
                "input": 0,
                "output": 0,
                "reasoning": 0,
                "cache": {"read": 0, "write": 0},
            },
            "time": {"created": now, "updated": now},
            "location": {"directory": self.directory},
            "model": MODEL,
            "title": "fake session",
        }

    def create_session(self, body: dict) -> dict:
        session_id = str(body.get("id") or f"ses_{os.urandom(8).hex()}")
        self.record({"op": "session.create", "id": session_id, "body": body})
        with self.lock:
            self.sessions.setdefault(session_id, self.session_info(session_id))
            self.messages.setdefault(session_id, [])
            return self.sessions[session_id]

    # ------------------------------------------------------------------ turns
    def start_turn(self, session_id: str, text: str) -> None:
        threading.Thread(
            target=self._run_turn,
            args=(session_id, text),
            name="fake-opencode-turn",
            daemon=True,
        ).start()

    def _run_turn(self, session_id: str, text: str) -> None:
        lowered = text.lower()
        wants_tool = "tool" in lowered or "permission" in lowered
        wants_permission = "permission" in lowered
        wants_form = "form" in lowered
        message_id = self.next_message_id()
        tool_id = "tool_" + os.urandom(3).hex()
        self.record({"op": "prompt", "sessionID": session_id, "text": text})
        self.event(
            "session.inbox.enqueued",
            {
                "sessionID": session_id,
                "inboxID": self.next_message_id(),
                "item": {"type": "user", "payload": {"text": text}},
            },
        )
        self.event("session.execution.started", {"sessionID": session_id}, durable=True)
        self.event(
            "session.step.started",
            {
                "sessionID": session_id,
                "assistantMessageID": message_id,
                "agent": "build",
                "model": MODEL,
                "started": int(time.time() * 1000),
            },
            durable=True,
        )
        if wants_form:
            self.event(
                "form.created",
                {
                    "form": {
                        "id": "frm_fake",
                        "sessionID": session_id,
                        "title": "Pick one",
                        "fields": [],
                    }
                },
            )
        if wants_tool:
            self.event(
                "session.tool.input.started",
                {
                    "sessionID": session_id,
                    "assistantMessageID": message_id,
                    "id": tool_id,
                    "name": "bash",
                },
            )
            self.event(
                "session.tool.input.ended",
                {
                    "sessionID": session_id,
                    "assistantMessageID": message_id,
                    "id": tool_id,
                    "text": '{"command":"echo hi"}',
                },
            )
            if wants_permission:
                waiter = threading.Event()
                with self.lock:
                    self.permission_events["perm_fake"] = waiter
                self.event(
                    "permission.asked",
                    {
                        "id": "perm_fake",
                        "sessionID": session_id,
                        "action": "bash",
                        "resources": ["echo hi"],
                        "message": "Allow this command?",
                    },
                )
                waiter.wait(5.0)
                self.event(
                    "permission.replied",
                    {
                        "sessionID": session_id,
                        "requestID": "perm_fake",
                        "reply": "once",
                    },
                )
            self.event(
                "session.tool.called",
                {
                    "sessionID": session_id,
                    "assistantMessageID": message_id,
                    "id": tool_id,
                    "input": {"command": "echo hi"},
                    "executed": True,
                },
                durable=True,
            )
            self.event(
                "session.tool.success",
                {
                    "sessionID": session_id,
                    "assistantMessageID": message_id,
                    "id": tool_id,
                    "content": [{"type": "text", "text": "hi"}],
                    "executed": True,
                },
                durable=True,
            )
        final_text = "Hello from opencode"
        self.event(
            "session.text.started",
            {
                "sessionID": session_id,
                "assistantMessageID": message_id,
                "ordinal": 0,
            },
            durable=True,
        )
        for chunk in ("Hello", " from", " opencode"):
            self.event(
                "session.text.delta",
                {
                    "sessionID": session_id,
                    "assistantMessageID": message_id,
                    "ordinal": 0,
                    "delta": chunk,
                },
            )
            time.sleep(0.01)
        self.event(
            "session.text.ended",
            {
                "sessionID": session_id,
                "assistantMessageID": message_id,
                "ordinal": 0,
                "text": final_text,
            },
            durable=True,
        )
        self.event(
            "session.step.ended",
            {
                "sessionID": session_id,
                "assistantMessageID": message_id,
                "finish": "stop",
                "cost": 0,
                "tokens": {
                    "input": 10,
                    "output": 3,
                    "reasoning": 0,
                    "cache": {"read": 0, "write": 0},
                },
            },
            durable=True,
        )
        self.event(
            "session.usage.updated",
            {
                "sessionID": session_id,
                "cost": 0,
                "tokens": {
                    "input": 10,
                    "output": 3,
                    "reasoning": 0,
                    "cache": {"read": 0, "write": 0},
                },
            },
        )
        self.event("session.execution.succeeded", {"sessionID": session_id}, durable=True)
        self.event("session.idle", {"sessionID": session_id})
        with self.lock:
            self.messages.setdefault(session_id, []).insert(
                0,
                {
                    "id": message_id,
                    "type": "assistant",
                    "content": [{"type": "text", "text": final_text}],
                },
            )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "fake-opencode/2.4.3"

    @property
    def fake(self) -> FakeOpencode:
        return self.server.fake  # type: ignore[attr-defined]

    def log_message(self, *_args) -> None:
        return

    # ---------------------------------------------------------------- helpers
    def _authorized(self) -> bool:
        expected = "Basic " + base64.b64encode(
            f"opencode:{self.fake.password}".encode("utf-8")
        ).decode("ascii")
        if self.headers.get("Authorization") == expected:
            return True
        self._json(401, {"_tag": "UnauthorizedError", "message": "Authentication required"})
        return False

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length))
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _parts(path: str) -> list[str]:
        return [part for part in path.split("/") if part]

    # ---------------------------------------------------------------- routing
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            self._json(404, {"message": "not found"})
            return
        if not self._authorized():
            return
        parts = self._parts(path)
        if path == "/api/info":
            return self._json(
                200,
                {
                    "version": VERSION,
                    "pid": os.getpid(),
                    "urls": [f"http://127.0.0.1:{self.server.server_address[1]}"],
                    "paths": {"tmp": "/tmp"},
                },
            )
        if path == "/api/event":
            return self._sse()
        if len(parts) == 3 and parts[1] == "session":
            info = self.fake.sessions.get(parts[2])
            if info is None:
                return self._json(404, {"_tag": "SessionNotFoundError"})
            return self._json(200, {"data": info})
        if len(parts) == 4 and parts[1] == "session" and parts[3] == "form":
            return self._json(200, {"data": []})
        if len(parts) == 4 and parts[1] == "session" and parts[3] == "message":
            with self.fake.lock:
                rows = list(self.fake.messages.get(parts[2]) or [])
            return self._json(200, {"data": rows, "cursor": {"previous": None, "next": None}})
        if (
            len(parts) == 5
            and parts[1] == "experimental"
            and parts[2] == "session"
            and parts[4] == "log"
        ):
            return self._sse(
                [
                    {
                        "id": "evt_log",
                        "created": int(time.time() * 1000),
                        "type": "log.synced",
                        "data": {"sessionID": parts[3]},
                    }
                ]
            )
        return self._json(404, {"message": "not found"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        parts = self._parts(path)
        if not self._authorized():
            return
        if path == "/api/session":
            info = self.fake.create_session(self._body())
            return self._json(200, {"data": info})
        if len(parts) == 4 and parts[1] == "session" and parts[3] == "prompt":
            session_id = parts[2]
            if session_id not in self.fake.sessions:
                return self._json(404, {"_tag": "SessionNotFoundError"})
            body = self._body()
            self.fake.start_turn(session_id, str(body.get("text") or ""))
            return self._json(
                200,
                {
                    "data": {
                        "id": str(body.get("id") or self.fake.next_message_id()),
                        "sessionID": session_id,
                        "time": {"created": int(time.time() * 1000)},
                        "type": "user",
                        "payload": {"text": str(body.get("text") or "")},
                        "delivery": {"type": "immediate"},
                    }
                },
            )
        if len(parts) == 6 and parts[3] == "permission" and parts[5] == "reply":
            body = self._body()
            self.fake.record(
                {
                    "op": "permission.reply",
                    "sessionID": parts[2],
                    "id": parts[4],
                    "decision": body.get("decision"),
                }
            )
            with self.fake.lock:
                waiter = self.fake.permission_events.pop(parts[4], None)
            if waiter is not None:
                waiter.set()
            return self._json(200, {"data": {"ok": True}})
        if len(parts) == 4 and parts[1] == "session" and parts[3] == "interrupt":
            self.fake.record({"op": "interrupt", "sessionID": parts[2]})
            return self._json(200, {"interrupted": True})
        return self._json(404, {"message": "not found"})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        parts = self._parts(parsed.path)
        if not self._authorized():
            return
        if len(parts) == 5 and parts[1] == "session" and parts[3] == "form":
            self.fake.record(
                {"op": "form.cancel", "sessionID": parts[2], "id": parts[4]}
            )
            return self._json(200, {"data": {"ok": True}})
        return self._json(404, {"message": "not found"})

    # ------------------------------------------------------------------- SSE
    def _sse(self, initial: list[dict] | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(
                b"event: server.connected\ndata: "
                + json.dumps(
                    {
                        "id": "evt_connected",
                        "created": int(time.time() * 1000),
                        "type": "server.connected",
                        "data": {},
                    },
                    separators=(",", ":"),
                ).encode("utf-8")
                + b"\n\n"
            )
            self.wfile.flush()
            for envelope in initial or []:
                self._write_frame(envelope)
            if initial is not None:
                return
            subscriber = self.fake.subscribe()
            try:
                while True:
                    try:
                        envelope = subscriber.get(timeout=0.25)
                    except queue.Empty:
                        continue
                    self._write_frame(envelope)
            finally:
                self.fake.unsubscribe(subscriber)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _write_frame(self, envelope: dict) -> None:
        payload = json.dumps(envelope, separators=(",", ":")).encode("utf-8")
        etype = str(envelope.get("type") or "message")
        self.wfile.write(
            f"event: {etype}\nid: {envelope.get('id', '')}\ndata: ".encode("utf-8")
            + payload
            + b"\n\n"
        )
        self.wfile.flush()


class FakeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, password: str, directory: str):
        super().__init__(address, Handler)
        self.fake = FakeOpencode(password, directory)


def main(argv: list[str]) -> int:
    if argv and argv[0] in ("--version", "-v", "--VERSION"):
        print(f"opencode v{VERSION}")
        return 0
    if not argv or argv[0] != "serve":
        print("fake-opencode: only `serve` and `--version` are supported", file=sys.stderr)
        return 2
    hostname = "127.0.0.1"
    port = 0
    index = 1
    while index < len(argv):
        if argv[index] == "--hostname" and index + 1 < len(argv):
            hostname = argv[index + 1]
            index += 2
        elif argv[index] == "--port" and index + 1 < len(argv):
            port = int(argv[index + 1])
            index += 2
        else:
            index += 1
    password = os.environ.get("OPENCODE_PASSWORD", "")
    server = FakeServer((hostname, port), password, os.getcwd())
    print(
        f"server listening on http://{hostname}:{server.server_address[1]}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
