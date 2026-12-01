"""End-to-end Tier 3: real client + fake opencode serve + hub + chat WebSocket."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from tests.harness import ROOT, FakeUpstream, TestServer, tmux_has, wait_for

CLIENT = ROOT / "bin" / "opencloddie"
FAKE_SERVE = ROOT / "tests" / "fake_opencode_serve.py"
TMUX = shutil.which("tmux")

from opencloddie.websocket import OP_TEXT, WebSocketClient  # noqa: E402


@unittest.skipUnless(TMUX, "tmux is required for the opencode chat end-to-end test")
class OpenCodeChatEndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        self.upstream = FakeUpstream()
        self.server = TestServer(
            self.upstream.base_url,
            overrides={"chat": {"clients": ["claude", "opencode"]}},
        )
        self.token, _ = self.server.create_user_key(username="alice")
        self.tmp = tempfile.mkdtemp(prefix="opencloddie-oc-e2e-")
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.work)
        self.name = "oc-chat-" + uuid.uuid4().hex[:6]
        self.xdg_config = os.path.join(self.tmp, "config")
        self.xdg_state = os.path.join(self.tmp, "state")
        self.xdg_cache = os.path.join(self.tmp, "cache")
        for path in (self.xdg_config, self.xdg_state, self.xdg_cache):
            os.makedirs(path, mode=0o700)
        self.record = os.path.join(self.work, ".fake-opencode-requests.jsonl")
        fake = os.path.join(self.tmp, "fake-opencode")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                f'exec {shlex.quote(sys.executable)} -I {shlex.quote(str(FAKE_SERVE))} "$@"\n'
            )
        os.chmod(fake, 0o755)
        cfg_dir = os.path.join(self.xdg_config, "opencloddie")
        os.makedirs(cfg_dir, mode=0o700)
        with open(os.path.join(cfg_dir, "config.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "server": f"http://127.0.0.1:{self.server.api_port}",
                    "api_key": self.token,
                    "web_url": f"http://127.0.0.1:{self.server.web_port}",
                    "opencode_bin": fake,
                },
                fh,
            )
        self.env = dict(os.environ)
        for key in (
            "OPENCLODDIE_CONFIG",
            "OPENCLODDIE_SESSION_ID",
            "OPENCLODDIE_SERVER",
            "OPENCLODDIE_API_KEY",
            "OPENCODE_PASSWORD",
        ):
            self.env.pop(key, None)
        self.env.update(
            {
                "HOME": self.tmp,
                "XDG_CONFIG_HOME": self.xdg_config,
                "XDG_STATE_HOME": self.xdg_state,
                "XDG_CACHE_HOME": self.xdg_cache,
            }
        )
        self.session_id: str | None = None
        self.tmux_name: str | None = None
        self.ws: WebSocketClient | None = None

    def tearDown(self) -> None:
        try:
            if self.ws is not None:
                self.ws.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.tmux_name:
                subprocess.run(
                    [TMUX, "kill-session", "-t", f"={self.tmux_name}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:  # noqa: BLE001
            pass
        try:
            self.server.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.upstream.stop()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------ helpers
    def client(self, *args: str, timeout: float = 40) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLIENT), *args],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def _session(self) -> dict | None:
        status, _, data = self.server.api_json("GET", "/client/sessions", self.token)
        if status != 200:
            return None
        for session in data.get("sessions", []):
            if session.get("name") == self.name:
                return session
        return None

    def _wait_session(self) -> dict:
        session = wait_for(self._session, timeout=30)
        self.assertIsNotNone(session, "opencode chat session did not register")
        assert session is not None
        self.session_id = session["id"]
        with open(
            os.path.join(self.xdg_config, "opencloddie", "sessions.json"),
            encoding="utf-8",
        ) as fh:
            local = json.load(fh)["sessions"]
        item = next(iter(local.values()))
        self.tmux_name = item.get("tmux")
        return session

    def _chat_state(self) -> dict:
        status, _, data = self.server.web_json(
            "GET", f"/api/sessions/{self.session_id}/chat"
        )
        self.assertEqual(status, 200)
        return data

    def _wait_idle(self, timeout: float = 40) -> None:
        ready = wait_for(
            lambda: (self._chat_state().get("chat") or {}).get("status") == "idle",
            timeout=timeout,
        )
        self.assertTrue(ready, f"opencode chat never became idle: {self._chat_state()}")

    def _connect_chat(self) -> WebSocketClient:
        url = (
            f"ws://127.0.0.1:{self.server.web_port}"
            f"/api/sessions/{self.session_id}/chat/ws"
        )
        ws = WebSocketClient.connect(
            url,
            headers={
                "Remote-User": "alice",
                "Origin": f"http://127.0.0.1:{self.server.web_port}",
            },
            timeout=30,
        )
        opcode, payload = ws.recv()
        self.assertEqual(opcode, OP_TEXT)
        hello = json.loads(payload)
        self.assertEqual(hello["t"], "hello")
        self.ws = ws
        return ws

    def _send(self, ws: WebSocketClient, text: str):
        """Send one input and collect frames until the turn's result event."""
        ws.send_text(
            json.dumps(
                {"t": "input", "client_msg_id": uuid.uuid4().hex, "content": text}
            )
        )
        events: list[dict] = []
        deadline = time.time() + 40
        while time.time() < deadline:
            op, raw = ws.recv()
            if op != OP_TEXT:
                continue
            frame = json.loads(raw)
            if frame.get("t") != "event":
                continue
            events.append(frame)
            if frame.get("kind") == "result":
                return events
        self.fail(f"no result for {text!r}; frames={events[-8:]}")
        return events  # pragma: no cover

    def _records(self) -> list[dict]:
        if not os.path.exists(self.record):
            return []
        with open(self.record, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    @staticmethod
    def _blocks(events: list[dict], block_type: str) -> list[dict]:
        rows = []
        for event in events:
            if event.get("kind") != "assistant_block":
                continue
            block = event.get("payload", {}).get("block") or {}
            if isinstance(block, dict) and block.get("type") == block_type:
                rows.append(block)
        return rows

    # --------------------------------------------------------------------- test
    def test_opencode_chat_turn_and_gates(self) -> None:
        started = self.client(
            "run", "--chat", "--client", "opencode",
            "-n", self.name, "-C", self.work, "--no-attach",
        )
        self.assertEqual(started.returncode, 0, started.stderr)
        session = self._wait_session()
        self.assertTrue(session["online"])
        self.assertEqual(session["client"], "opencode")
        self.assertIsNotNone(session["chat"])
        self.assertEqual(session["chat"]["mode"], "chat")
        self.assertFalse(session["chat"]["handoff"])
        self._wait_idle()

        ws = self._connect_chat()

        # Text and reasoning-free turn.
        events = self._send(ws, "hello")
        texts = self._blocks(events, "text")
        self.assertTrue(
            any("Hello from opencode" in block.get("text", "") for block in texts),
            f"no assistant text: {events[-8:]}",
        )
        results = [event for event in events if event.get("kind") == "result"]
        self.assertEqual(results[-1]["payload"].get("subtype"), "success")
        # Approvals are auto-approved, never rendered as permission cards.
        self.assertFalse(
            [event for event in events if event.get("kind") == "permission"]
        )

        # Tool card + result.
        events = self._send(ws, "use a tool")
        tools = self._blocks(events, "tool_use")
        self.assertTrue(tools, f"no tool card: {events[-8:]}")
        self.assertEqual(tools[0].get("name"), "Bash")
        tool_results = [
            event for event in events if event.get("kind") == "tool_result"
        ]
        self.assertTrue(tool_results, f"no tool result: {events[-8:]}")
        self.assertIn("hi", str(tool_results[0]["payload"].get("content")))

        # Permission asks are auto-approved and recorded as a notice.
        events = self._send(ws, "permission please")
        notices = [event for event in events if event.get("kind") == "notice"]
        self.assertTrue(
            any("Auto-approved" in (event["payload"].get("message") or "") for event in notices),
            f"no auto-approve notice: {events[-8:]}",
        )
        self.assertTrue(
            wait_for(
                lambda: any(
                    row.get("op") == "permission.reply"
                    and row.get("decision") == "once"
                    for row in self._records()
                ),
                timeout=10,
            ),
            self._records(),
        )

        # /clear starts a new opencode session without calling the model.
        ws.send_text(json.dumps({"t": "input", "content": "/clear"}))
        reset = None
        deadline = time.time() + 20
        while time.time() < deadline and reset is None:
            op, raw = ws.recv()
            if op != OP_TEXT:
                continue
            frame = json.loads(raw)
            if frame.get("t") == "event" and frame.get("kind") == "conversation_reset":
                reset = frame
        self.assertIsNotNone(reset, "no conversation_reset for /clear")
        self._wait_idle()
        events = self._send(ws, "after clear")
        results = [event for event in events if event.get("kind") == "result"]
        self.assertEqual(results[-1]["payload"].get("subtype"), "success")

        # One-way: handoff is refused by the server.
        status, _, _ = self.server.web_json(
            "POST",
            f"/api/sessions/{self.session_id}/chat/mode",
            body={"mode": "tui"},
            headers={"X-OpenCloddie-Client": "web"},
        )
        self.assertEqual(status, 409)

        # The supervisor routes chat through __chat and records the client.
        runner_path = os.path.join(
            self.xdg_cache, "opencloddie", f"runner-{self.session_id}.sh"
        )
        with open(runner_path, encoding="utf-8") as fh:
            runner = fh.read()
        self.assertIn("__chat", runner)
        self.assertIn("--standalone", runner)  # the TUI branch still exists
        launch_path = os.path.join(
            self.xdg_state, "opencloddie", f"chat-launch-{self.session_id}.json"
        )
        with open(launch_path, encoding="utf-8") as fh:
            launch = json.load(fh)
        self.assertEqual(launch["client"], "opencode")
        self.assertTrue(launch.get("client_session_id", "").startswith("ses"))

        stopped = self.client("stop", self.name)
        self.assertIn("stopped local session", stopped.stdout)


if __name__ == "__main__":
    unittest.main()
