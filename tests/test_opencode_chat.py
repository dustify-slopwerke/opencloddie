"""Tier 3 opencode chat: SSE decoding, event normalization, contract, gating."""

from __future__ import annotations

import argparse
import http.server
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest

from tests.harness import ROOT, FakeUpstream, TestServer, WEB_HEADERS, wait_for

CLIENT_SCRIPT = str(ROOT / "opencloddie" / "client" / "opencloddie")
OPENAPI = ROOT / "tests" / "fixtures" / "opencode-2.4.3-openapi.json"


def load_client_module():
    loader = importlib.machinery.SourceFileLoader(
        "opencloddie_client_script_opencode", CLIENT_SCRIPT
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class SSEDecoderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.client = load_client_module()

    def test_split_chunks_and_crlf(self) -> None:
        decoder = self.client.OpencodeSSE()
        frames = decoder.feed(b'event: session.text.delta\r\ndata: {"a":')
        self.assertEqual(frames, [])
        frames = decoder.feed(b'1}\r\n\r\n')
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["event"], "session.text.delta")
        self.assertEqual(json.loads(frames[0]["data"]), {"a": 1})

    def test_multiline_data_and_comment(self) -> None:
        decoder = self.client.OpencodeSSE()
        frames = decoder.feed(
            b": keep-alive\n\n"
            b"event: session.idle\n"
            b"data: {\"type\": \"session.idle\",\n"
            b"data:  \"data\": {}}\n\n"
        )
        self.assertEqual(len(frames), 1)
        event = self.client.opencode_event_from_frame(frames[0])
        self.assertEqual(event["type"], "session.idle")
        self.assertEqual(event["data"], {})

    def test_double_encoded_data(self) -> None:
        inner = json.dumps({"id": "evt_1", "type": "session.idle", "data": {}})
        frame = {"event": "session.idle", "data": json.dumps(inner), "id": ""}
        event = self.client.opencode_event_from_frame(frame)
        self.assertIsNotNone(event)
        self.assertEqual(event["type"], "session.idle")

    def test_bad_json_is_ignored(self) -> None:
        frame = {"event": "x", "data": "not json", "id": ""}
        self.assertIsNone(self.client.opencode_event_from_frame(frame))


class NormalizationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.client = load_client_module()
        self.tmp = tempfile.mkdtemp(prefix="opencloddie-oc-norm-")
        launch_path = os.path.join(self.tmp, "launch.json")
        config_path = os.path.join(self.tmp, "config.json")
        self.launch = {
            "session_id": "sid_test",
            "cwd": self.tmp,
            "client": "opencode",
            "model": "deepseek-v4.1-flash",
            "client_session_id": "ses_test",
            "opencode_config": os.path.join(self.tmp, "opencode.json"),
            "socket": os.path.join(self.tmp, "chat.sock"),
            "token": os.path.join(self.tmp, "chat.token"),
            "jsonl": os.path.join(self.tmp, "chat.jsonl"),
            "log": os.path.join(self.tmp, "chat.log"),
            "started_marker": os.path.join(self.tmp, "started"),
        }
        with open(launch_path, "w", encoding="utf-8") as fh:
            json.dump(self.launch, fh)
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump({"api_key": "test-key"}, fh)
        args = argparse.Namespace(
            config=config_path,
            session_id="sid_test",
            launch=launch_path,
            log=self.launch["log"],
        )
        self.runner = self.client.OpenCodeChatRunner(args)
        self.runner.client_session_id = "ses_test"
        self.runner.claude_session_id = "ses_test"
        self.sent: list[dict] = []
        self.statuses: list[str] = []
        self.runner._send_agent = lambda obj: self.sent.append(obj) or True
        self.runner._set_status = (
            lambda status, force=False: self.statuses.append(status)
        )
        self._evt = 0

    def feed(self, etype: str, data: dict, *, seq: int | None = None) -> dict:
        self._evt += 1
        data = {"sessionID": "ses_test", **data}
        event = {"id": f"evt_{self._evt:04x}", "type": etype, "data": data}
        if seq is not None:
            event["durable"] = {
                "aggregateID": "ses_test",
                "seq": seq,
                "version": 1,
            }
        self.runner._on_opencode_event(event)
        return event

    def events(self, kind: str | None = None) -> list[dict]:
        rows = [frame for frame in self.sent if frame.get("t") == "event"]
        if kind is not None:
            rows = [row for row in rows if row.get("kind") == kind]
        return rows

    def deltas(self) -> list[dict]:
        return [frame for frame in self.sent if frame.get("t") == "delta"]

    def test_text_turn(self) -> None:
        self.feed("session.execution.started", {}, seq=1)
        self.feed(
            "session.step.started",
            {"assistantMessageID": "msg_1", "model": {"id": "m"}},
            seq=2,
        )
        self.feed(
            "session.text.started",
            {"assistantMessageID": "msg_1", "ordinal": 0},
            seq=3,
        )
        self.feed(
            "session.text.delta",
            {"assistantMessageID": "msg_1", "ordinal": 0, "delta": "Hel"},
        )
        self.feed(
            "session.text.delta",
            {"assistantMessageID": "msg_1", "ordinal": 0, "delta": "lo"},
        )
        self.feed(
            "session.text.ended",
            {
                "assistantMessageID": "msg_1",
                "ordinal": 0,
                "text": "Hello",
            },
            seq=4,
        )
        self.feed(
            "session.step.ended",
            {"assistantMessageID": "msg_1", "finish": "stop"},
            seq=5,
        )
        self.feed("session.execution.succeeded", {}, seq=6)
        self.feed("session.idle", {})

        blocks = self.events("assistant_block")
        self.assertEqual(len(blocks), 1)
        block = blocks[0]["payload"]
        self.assertEqual(block["block"], {"type": "text", "text": "Hello"})
        self.assertEqual(block["message_id"], "msg_1")
        self.assertTrue(blocks[0]["event_id"].startswith("oc:evt_"))
        self.assertEqual(
            "".join(
                frame["delta"].get("text", "") for frame in self.deltas()
            ),
            "Hello",
        )
        self.assertEqual(len(self.events("message_stop")), 1)
        results = self.events("result")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["payload"]["subtype"], "success")
        self.assertIn("thinking", self.statuses)
        self.assertIn("idle", self.statuses)

    def test_replayed_durable_event_is_ignored(self) -> None:
        data = {
            "assistantMessageID": "msg_1",
            "ordinal": 0,
            "text": "once",
        }
        self.feed("session.text.ended", dict(data), seq=7)
        # The same durable seq is replayed after an SSE reconnect.
        self.runner._on_opencode_event(
            {
                "id": "evt_replay",
                "type": "session.text.ended",
                "data": {"sessionID": "ses_test", **data},
                "durable": {"aggregateID": "ses_test", "seq": 7, "version": 1},
            }
        )
        self.assertEqual(len(self.events("assistant_block")), 1)

    def test_reasoning_and_text_indices_do_not_collide(self) -> None:
        self.feed(
            "session.reasoning.started",
            {"assistantMessageID": "msg_r", "ordinal": 0},
            seq=11,
        )
        self.feed(
            "session.reasoning.delta",
            {"assistantMessageID": "msg_r", "ordinal": 0, "delta": "think"},
        )
        self.feed(
            "session.reasoning.ended",
            {"assistantMessageID": "msg_r", "ordinal": 0, "text": "think"},
            seq=12,
        )
        self.feed(
            "session.text.ended",
            {"assistantMessageID": "msg_r", "ordinal": 0, "text": "answer"},
            seq=13,
        )
        blocks = self.events("assistant_block")
        self.assertEqual(len(blocks), 2)
        indices = {row["payload"]["block"]["type"]: row["payload"]["block_index"] for row in blocks}
        self.assertEqual(indices["thinking"], 1)
        self.assertEqual(indices["text"], 0)

    def test_tool_call_and_result(self) -> None:
        self.feed(
            "session.tool.input.started",
            {"assistantMessageID": "msg_t", "id": "tool_1", "name": "bash"},
        )
        self.feed(
            "session.tool.called",
            {
                "assistantMessageID": "msg_t",
                "id": "tool_1",
                "input": {"command": "echo hi"},
            },
            seq=21,
        )
        self.feed(
            "session.tool.success",
            {
                "assistantMessageID": "msg_t",
                "id": "tool_1",
                "content": [{"type": "text", "text": "hi"}],
            },
            seq=22,
        )
        blocks = self.events("assistant_block")
        self.assertEqual(len(blocks), 1)
        tool = blocks[0]["payload"]["block"]
        self.assertEqual(tool["type"], "tool_use")
        self.assertEqual(tool["name"], "Bash")
        self.assertEqual(tool["input"], {"command": "echo hi"})
        results = self.events("tool_result")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["payload"]["tool_use_id"], "tool_1")
        self.assertEqual(results[0]["payload"]["content"], "hi")
        self.assertFalse(results[0]["payload"]["is_error"])

    def test_tool_names_and_camelcase_inputs_are_normalized(self) -> None:
        self.feed(
            "session.tool.input.started",
            {"assistantMessageID": "msg_r", "id": "tool_r", "name": "read"},
        )
        self.feed(
            "session.tool.called",
            {
                "assistantMessageID": "msg_r",
                "id": "tool_r",
                "input": {"filePath": "/tmp/x", "limit": 10},
            },
            seq=23,
        )
        blocks = self.events("assistant_block")
        self.assertEqual(len(blocks), 1)
        tool = blocks[0]["payload"]["block"]
        self.assertEqual(tool["name"], "Read")
        self.assertEqual(tool["input"], {"file_path": "/tmp/x", "limit": 10})

    def test_permission_is_auto_approved_with_notice(self) -> None:
        self.feed("session.execution.started", {}, seq=31)
        self.feed(
            "permission.asked",
            {"id": "perm_1", "action": "bash", "resources": ["echo hi"]},
        )
        notices = self.events("notice")
        self.assertEqual(len(notices), 1)
        self.assertIn("Auto-approved", notices[0]["payload"]["message"])
        op, payload = self.runner._work.get_nowait()
        self.assertEqual(op, "permission")
        self.assertEqual(payload, {"id": "perm_1"})

    def test_form_is_cancelled(self) -> None:
        self.feed(
            "form.created",
            {"form": {"id": "frm_1", "title": "Pick one"}},
        )
        notices = self.events("notice")
        self.assertEqual(len(notices), 1)
        self.assertIn("cancelled", notices[0]["payload"]["message"])
        op, payload = self.runner._work.get_nowait()
        self.assertEqual(op, "form")
        self.assertEqual(payload, {"id": "frm_1"})

    def test_usage_is_ignored_in_v1(self) -> None:
        self.feed(
            "session.usage.updated",
            {
                "cost": 0.5,
                "tokens": {
                    "input": 1,
                    "output": 2,
                    "reasoning": 0,
                    "cache": {"read": 0, "write": 0},
                },
            },
        )
        self.assertEqual(self.events(), [])


class ContractTest(unittest.TestCase):
    def test_fixture_covers_the_routes_and_events_we_use(self) -> None:
        spec = json.loads(OPENAPI.read_text(encoding="utf-8"))
        paths = spec["paths"]
        for path in (
            "/api/info",
            "/api/session",
            "/api/session/{sessionID}/prompt",
            "/api/session/{sessionID}/message",
            "/api/event",
            "/api/session/{sessionID}/interrupt",
            "/api/session/{sessionID}/permission/{requestID}/reply",
            "/api/session/{sessionID}/form/{formID}",
            "/api/experimental/session/{sessionID}/log",
        ):
            self.assertIn(path, paths)
        schemas = spec["components"]["schemas"]
        union = {
            ref.get("$ref", "").split("/")[-1]
            for ref in schemas["V2Event"]["anyOf"]
        }
        for name in (
            "session.execution.started",
            "session.execution.succeeded",
            "session.execution.failed",
            "session.execution.interrupted",
            "session.step.started",
            "session.step.ended",
            "session.text.started",
            "session.text.delta",
            "session.text.ended",
            "session.reasoning.delta",
            "session.reasoning.ended",
            "session.tool.input.started",
            "session.tool.called",
            "session.tool.success",
            "session.tool.failed",
            "permission.asked",
            "permission.replied",
            "form.created",
            "session.idle",
            "session.retry.scheduled",
            "session.usage.updated",
        ):
            self.assertIn(name, union)
        self.assertEqual(schemas["Session.ID"]["pattern"], "^ses")
        self.assertEqual(
            schemas["Permission.Reply"]["enum"], ["once", "always", "reject"]
        )
        text_ended = schemas["session.text.ended"]["properties"]["data"]
        for field in ("sessionID", "assistantMessageID", "ordinal", "text"):
            self.assertIn(field, text_ended["required"])
        tool_success = schemas["session.tool.success"]["properties"]["data"]
        for field in ("sessionID", "assistantMessageID", "id", "content"):
            self.assertIn(field, tool_success["required"])


class ChatClientGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.upstream = FakeUpstream()
        self.server = TestServer(
            self.upstream.base_url,
            overrides={"chat": {"clients": ["claude", "opencode"]}},
        )
        self.token, self.key = self.server.create_user_key(username="alice")
        self.user = self.server.app.db.user_by_username("alice")

    def tearDown(self) -> None:
        self.server.stop()
        self.upstream.stop()

    def register(self, session_id: str, client: str, mode: str) -> None:
        self.server.app.db.upsert_session(
            session_id=session_id,
            user_id=self.user["id"],
            api_key_id=self.key["id"],
            name=session_id,
            hostname="host",
            cwd="/tmp",
            model="m",
            agent_id="a_" + session_id,
            metadata={"client": client, "client_version": "2.4.3"},
        )
        self.server.app.db.chat_state_upsert(
            session_id, mode=mode, status="idle"
        )

    def sessions(self) -> dict[str, dict]:
        status, _, data = self.server.web_json("GET", "/api/sessions")
        self.assertEqual(status, 200)
        return {row["id"]: row for row in data["sessions"]}

    def test_flag_on_advertises_opencode_chat(self) -> None:
        status, _, me = self.server.api_json("GET", "/client/me", self.token)
        self.assertEqual(status, 200)
        self.assertIn("opencode", me["features"]["chat_clients"])
        self.assertEqual(me["chat"]["min_opencode_version"], "2.4.3")

    def test_opencode_chat_is_advertised_only_in_chat_mode(self) -> None:
        self.register("s_oc_chat", "opencode", "chat")
        self.register("s_oc_tui", "opencode", "tui")
        rows = self.sessions()
        self.assertIsNotNone(rows["s_oc_chat"]["chat"])
        self.assertFalse(rows["s_oc_chat"]["chat"]["handoff"])
        self.assertIsNone(rows["s_oc_tui"]["chat"])

    def test_handoff_and_config_are_refused_for_opencode(self) -> None:
        self.register("s_oc_chat", "opencode", "chat")
        csrf = {"X-OpenCloddie-Client": "web"}
        for path, body in (
            ("/api/sessions/s_oc_chat/chat/mode", {"mode": "tui"}),
            ("/api/sessions/s_oc_chat/chat/config", {"permission_mode": "auto"}),
        ):
            status, _, _ = self.server.web_json(
                "POST", path, body=body, headers=csrf
            )
            self.assertEqual(status, 409, path)
        # The chat route itself passes the client gate; the agent is offline,
        # so the failure is "offline" rather than "chat_unavailable".
        status, _, body = self.server.web_json(
            "POST",
            "/api/sessions/s_oc_chat/chat/input",
            body={"content": "hi"},
            headers=csrf,
        )
        self.assertEqual(status, 409)
        self.assertNotIn("chat_unavailable", json.dumps(body))


class _SilentSSE(http.server.BaseHTTPRequestHandler):
    """Send one SSE event, then keep the connection open with no more data."""

    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(b'data: {"ok": true}\n\n')
            self.wfile.flush()
        except OSError:
            return
        time.sleep(5)

    def log_message(self, *args) -> None:  # noqa: D401, ANN002
        pass


class StreamShutdownTest(unittest.TestCase):
    """A silent SSE stream must not block runner teardown.

    The runner's reader thread blocks in `read1()` on the timeout-less stream.
    Closing the response from the shutdown path used to wait on the buffered
    reader's lock until the next heartbeat (forever with a silent stream); the
    fix shuts the socket down first.
    """

    def setUp(self) -> None:
        self.client = load_client_module()

    def test_shutdown_wakes_a_blocked_reader(self) -> None:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SilentSSE)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            oc = self.client.OpencodeClient(server.server_address[1], "pw")
            conn, resp, sock = oc.stream("/api/event")
            self.assertEqual(resp.status, 200)
            self.assertIsNotNone(sock, "stream() did not return the raw socket")

            chunks: list[bytes] = []
            reader_done = threading.Event()

            def reader() -> None:
                try:
                    chunks.append(resp.read1(8192))
                    resp.read1(8192)  # blocks until the socket is shut down
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    reader_done.set()

            reader_thread = threading.Thread(target=reader, daemon=True)
            reader_thread.start()
            self.assertTrue(
                wait_for(lambda: bool(chunks), timeout=3),
                "the first SSE chunk was not read",
            )

            started = time.time()
            closer = threading.Thread(
                target=self.client.shutdown_stream,
                args=(resp, conn, sock),
                daemon=True,
            )
            closer.start()
            closer.join(3)
            self.assertFalse(
                closer.is_alive(),
                "shutdown_stream blocked on a concurrent read1()",
            )
            self.assertLess(time.time() - started, 2.0)
            self.assertTrue(
                reader_done.wait(2), "the reader did not wake after shutdown"
            )
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
