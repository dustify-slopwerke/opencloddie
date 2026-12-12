"""Tests for the derived subagent index and its browser API."""

import unittest

from tests.harness import TestServer

from opencloddie.auth import ApiIdentity


class FakeWS:
    def __init__(self):
        self.sent = []
        self.closed = False

    def send_text(self, text):
        self.sent.append(text)

    def close(self):
        self.closed = True


class SubagentProjectionTest(unittest.TestCase):
    def setUp(self):
        self.server = TestServer()
        self.app = self.server.app
        self.db = self.app.db
        self.broker = self.app.chat
        self.alice = self.db.ensure_user("alice", groups=["users", "god"])
        self.bob = self.db.ensure_user("bob")
        self.uid = self.alice["id"]
        self.sid = "s_subagents"
        self.db.upsert_session(
            session_id=self.sid,
            user_id=self.uid,
            api_key_id="",
            name="work",
            hostname="laptop",
            cwd="/tmp/project",
            model="deepseek-v4.1-flash",
            agent_id="a_subagents",
        )
        self.identity = ApiIdentity(
            user_id=self.uid,
            username="alice",
            key_id="k_alice",
            key_name="test",
            model="deepseek-v4.1-flash",
            opencode_key_enc="",
        )
        self.agent_ws = FakeWS()
        self.conn = self.app.hub.attach(
            self.agent_ws,
            self.identity,
            {
                "agent_id": "a_subagents",
                "hostname": "laptop",
                "version": "0.6.0",
                "platform": "linux",
                "session": {"id": self.sid, "name": "work", "cwd": "/tmp/project"},
                "features": {"chat": True, "chat_version": 1},
            },
        )

    def tearDown(self):
        self.server.stop()

    def event(self, event_id, kind, payload, turn_id="t1"):
        self.db.chat_state_upsert(self.sid)
        seq, _ = self.db.append_chat_event(
            self.sid, self.uid, event_id, kind, payload, turn_id=turn_id
        )
        return seq

    def task(
        self,
        event_id,
        subagent_id,
        *,
        parent="",
        name="Task",
        description="Explore auth",
        sub_type="Explore",
        prompt="Find the auth middleware",
    ):
        return self.event(
            event_id,
            "assistant_block",
            {
                "message_id": f"m_{event_id}",
                "block": {
                    "type": "tool_use",
                    "id": subagent_id,
                    "name": name,
                    "input": {
                        "description": description,
                        "subagent_type": sub_type,
                        "prompt": prompt,
                    },
                },
                "parent_tool_use_id": parent,
            },
        )

    def child(self, event_id, parent, text="working"):
        return self.event(
            event_id,
            "assistant_block",
            {
                "message_id": f"m_{event_id}",
                "block": {"type": "text", "text": text},
                "parent_tool_use_id": parent,
            },
        )

    def result(self, event_id, subagent_id, *, parent="", is_error=False, content="ok"):
        return self.event(
            event_id,
            "tool_result",
            {
                "tool_use_id": subagent_id,
                "parent_tool_use_id": parent,
                "is_error": is_error,
                "content": content,
            },
        )

    def web_json(self, method, path, user="alice"):
        headers = {}
        if user != "alice":
            headers["Remote-User"] = user
        return self.server.web_json(method, path, headers=headers)

    def test_projection_names_nested_transcripts_and_status(self):
        self.db.chat_state_upsert(self.sid, mode="chat", status="thinking")
        self.task("e_task_a", "toolu_a")
        self.child("e_child_a", "toolu_a", "Looking at middleware")
        self.task(
            "e_task_b",
            "toolu_b",
            parent="toolu_a",
            name="Agent",
            description="Run the test suite",
            sub_type="general-purpose",
            prompt="Run pytest",
        )
        self.child("e_child_b", "toolu_b", "tests are running")
        self.result("e_result_b", "toolu_b", parent="toolu_a", is_error=True, content="boom")
        self.result("e_result_a", "toolu_a")

        data = self.broker.list_subagents(self.sid, self.uid)
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["active_count"], 0)
        by_id = {item["id"]: item for item in data["subagents"]}
        self.assertEqual(by_id["toolu_a"]["name"], "Explore auth")
        self.assertEqual(by_id["toolu_a"]["type"], "Explore")
        self.assertEqual(by_id["toolu_a"]["status"], "done")
        self.assertEqual(by_id["toolu_a"]["parent_id"], "")
        self.assertNotIn("prompt", by_id["toolu_a"])
        self.assertEqual(by_id["toolu_b"]["name"], "Run the test suite")
        self.assertEqual(by_id["toolu_b"]["parent_id"], "toolu_a")
        self.assertEqual(by_id["toolu_b"]["status"], "error")
        self.assertEqual(by_id["toolu_b"]["error"], "boom")

        detail_a = self.broker.subagent_detail(self.sid, self.uid, "toolu_a")
        self.assertEqual(detail_a["subagent"]["prompt"], "Find the auth middleware")
        self.assertEqual(
            [event["event_id"] for event in detail_a["events"]],
            ["e_child_a", "e_task_b", "e_result_b"],
        )
        detail_b = self.broker.subagent_detail(self.sid, self.uid, "toolu_b")
        self.assertEqual(detail_b["subagent"]["prompt"], "Run pytest")
        self.assertEqual(
            [event["event_id"] for event in detail_b["events"]],
            ["e_child_b"],
        )

    def test_running_turns_interrupted_when_the_session_goes_idle(self):
        self.task("e_task", "toolu_a")
        self.db.chat_state_upsert(self.sid, mode="chat", status="thinking")
        running = self.broker.list_subagents(self.sid, self.uid)
        self.assertEqual(running["subagents"][0]["status"], "running")
        self.assertEqual(running["active_count"], 1)

        self.db.chat_state_upsert(self.sid, mode="chat", status="idle")
        stopped = self.broker.list_subagents(self.sid, self.uid)
        self.assertEqual(stopped["subagents"][0]["status"], "interrupted")
        self.assertEqual(stopped["active_count"], 0)

    def test_a_previous_turns_unfinished_subagent_is_interrupted(self):
        self.task("e_task", "toolu_a", prompt="old")
        self.db.chat_state_upsert(
            self.sid, mode="chat", status="thinking", turn_id="t2"
        )
        data = self.broker.list_subagents(self.sid, self.uid)
        self.assertEqual(data["subagents"][0]["status"], "interrupted")
        self.assertEqual(data["active_count"], 0)

    def test_conversation_reset_hides_earlier_subagents(self):
        self.task("e_old", "toolu_old")
        self.event("e_reset", "conversation_reset", {})
        self.task("e_new", "toolu_new", description="New task")
        data = self.broker.list_subagents(self.sid, self.uid)
        self.assertEqual([item["id"] for item in data["subagents"]], ["toolu_new"])

    def test_detail_paginates_oldest_first(self):
        self.task("e_task", "toolu_a")
        self.child("e_child_1", "toolu_a", "one")
        self.child("e_child_2", "toolu_a", "two")
        self.child("e_child_3", "toolu_a", "three")
        page = self.broker.subagent_detail(
            self.sid, self.uid, "toolu_a", limit=2
        )
        self.assertEqual(
            [item["event_id"] for item in page["events"]],
            ["e_child_2", "e_child_3"],
        )
        self.assertTrue(page["has_more"])
        older = self.broker.subagent_detail(
            self.sid,
            self.uid,
            "toolu_a",
            before_seq=page["oldest_seq"],
            limit=2,
        )
        self.assertEqual([item["event_id"] for item in older["events"]], ["e_child_1"])
        self.assertFalse(older["has_more"])

    def test_http_list_detail_and_ownership(self):
        self.task("e_task", "toolu_a")
        status, _, data = self.web_json(
            "GET", f"/api/sessions/{self.sid}/chat/subagents"
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["total"], 1)

        status, _, data = self.web_json(
            "GET", f"/api/sessions/{self.sid}/chat/subagents/toolu_a"
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["subagent"]["id"], "toolu_a")
        self.assertIn("prompt", data["subagent"])

        # Another user must not be able to list or read the projection.
        status, _, _ = self.web_json(
            "GET", f"/api/sessions/{self.sid}/chat/subagents", user="bob"
        )
        self.assertEqual(status, 404)
        status, _, _ = self.web_json(
            "GET", f"/api/sessions/{self.sid}/chat/subagents/toolu_a", user="bob"
        )
        self.assertEqual(status, 404)

        status, _, _ = self.web_json(
            "GET", f"/api/sessions/{self.sid}/chat/subagents/missing"
        )
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
