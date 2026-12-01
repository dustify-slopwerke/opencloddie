import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

from tests.harness import ROOT, FakeUpstream, TestServer, tmux_has, wait_for

CLI = str(ROOT / "bin" / "opencloddie")
CLIENT_SCRIPT = str(ROOT / "opencloddie" / "client" / "opencloddie")


def load_client_module():
    """Import the extensionless client script for direct unit testing."""
    loader = importlib.machinery.SourceFileLoader("opencloddie_client_script", CLIENT_SCRIPT)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class SessionMemoryLimitTest(unittest.TestCase):
    def setUp(self):
        self.client = load_client_module()
        self.tmp = tempfile.mkdtemp(prefix="opencloddie-mem-")
        self._saved = {}
        overrides = {
            "HOME": self.tmp,
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
            "XDG_CACHE_HOME": os.path.join(self.tmp, "cache"),
            "OPENCLODDIE_CONFIG": os.path.join(
                self.tmp, "config", "opencloddie", "config.json"
            ),
        }
        for key, value in overrides.items():
            self._saved[key] = os.environ.get(key)
            os.environ[key] = value
        self._saved["OPENCLODDIE_MEMORY_LIMIT_MB"] = os.environ.pop(
            "OPENCLODDIE_MEMORY_LIMIT_MB", None
        )
        for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
            os.makedirs(os.environ[key], exist_ok=True)
        os.makedirs(os.path.dirname(os.environ["OPENCLODDIE_CONFIG"]), exist_ok=True)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_and_overrides(self):
        default = self.client.DEFAULT_SESSION_MEMORY_LIMIT_MB
        self.assertEqual(self.client.session_memory_limit_mb({}), default)
        self.assertEqual(
            self.client.session_memory_limit_line({}),
            f"ulimit -v {default * 1024} 2>/dev/null || true",
        )
        self.assertEqual(
            self.client.session_memory_limit_mb({"memory_limit_mb": 4096}), 4096
        )
        os.environ["OPENCLODDIE_MEMORY_LIMIT_MB"] = "2048"
        self.assertEqual(
            self.client.session_memory_limit_mb({"memory_limit_mb": 4096}), 2048
        )
        os.environ.pop("OPENCLODDIE_MEMORY_LIMIT_MB", None)
        self.assertEqual(self.client.session_memory_limit_mb({"memory_limit_mb": 0}), 0)
        self.assertEqual(self.client.session_memory_limit_line({"memory_limit_mb": 0}), "")
        self.assertEqual(
            self.client.session_memory_limit_mb({"memory_limit_mb": "bogus"}), default
        )

    def test_runner_script_applies_cap(self):
        cfg = {
            "server": "http://127.0.0.1:1",
            "api_key": "k",
            "claude_bin": "/bin/true",
            "memory_limit_mb": 4096,
        }
        item = {
            "id": "s_" + uuid.uuid4().hex[:12],
            "tmux": "ocd-mem-test",
            "cwd": self.tmp,
            "name": "mem",
            "claude_session_id": str(uuid.uuid4()),
        }
        me = {"model": "test-model", "messages_enabled": False}
        path = self.client.write_runner(item, cfg, me, [], mode="tui")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("opencloddie-runner-v4", text)
        self.assertIn("ulimit -v 4194304 2>/dev/null || true", text)
        self.assertLess(text.index("ulimit -v"), text.index("cd --"))


class OpenCodeClientTest(unittest.TestCase):
    def setUp(self):
        self.client = load_client_module()
        self.tmp = tempfile.mkdtemp(prefix="opencloddie-opencode-")
        self._saved = {}
        overrides = {
            "HOME": self.tmp,
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
            "XDG_CACHE_HOME": os.path.join(self.tmp, "cache"),
            "OPENCLODDIE_CONFIG": os.path.join(
                self.tmp, "config", "opencloddie", "config.json"
            ),
        }
        for key, value in overrides.items():
            self._saved[key] = os.environ.get(key)
            os.environ[key] = value
        for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
            os.makedirs(os.environ[key], exist_ok=True)
        os.makedirs(os.path.dirname(os.environ["OPENCLODDIE_CONFIG"]), exist_ok=True)
        self.fake = os.path.join(self.tmp, "fake-opencode")
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                'if [ "${1:-}" = "--version" ]; then echo "opencode v2.4.3"; exit 0; fi\n'
                "exec bash --noprofile --norc\n"
            )
        os.chmod(self.fake, 0o755)
        self.cfg = {
            "server": "https://cloddie.example.com",
            "api_key": "ocd_sk_test",
            "opencode_bin": self.fake,
        }
        self.me = {
            "model": "test-model",
            "context_tokens": 1_000_000,
            "gateway_anthropic_base_url": "https://cloddie.example.com/v1",
            "messages_enabled": True,
            "models": [
                {
                    "id": "test-model",
                    "label": "Test Model",
                    "context_tokens": 123_456,
                    "max_output_tokens": 4_096,
                    "tool_call": False,
                    "reasoning": True,
                    "attachment": False,
                }
            ],
        }
        self.item = {
            "id": "s_" + uuid.uuid4().hex[:12],
            "tmux": "ocd-oc-test",
            "cwd": self.tmp,
            "name": "oc",
        }

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_normalize_client(self):
        self.assertEqual(self.client.normalize_client(None), "claude")
        self.assertEqual(self.client.normalize_client("opencode"), "opencode")
        with self.assertRaises(SystemExit):
            self.client.normalize_client("aider")

    def test_provider_config_shape(self):
        config = self.client.opencode_provider_config(self.cfg, self.me, self.item)
        provider = config["providers"]["opencloddie"]
        self.assertEqual(provider["package"], "@opencode/ai/providers/anthropic-compatible")
        self.assertEqual(provider["settings"]["baseURL"], "https://cloddie.example.com/v1")
        self.assertEqual(provider["env"], ["OPENCLODDIE_API_KEY"])
        self.assertEqual(config["enabled_providers"], ["opencloddie"])
        self.assertEqual(config["model"], "opencloddie/test-model")
        model = provider["models"]["test-model"]
        self.assertEqual(model["modelID"], "test-model")
        self.assertEqual(model["limit"], {"context": 123_456, "output": 4_096})
        self.assertEqual(
            model["capabilities"],
            {
                "tools": False,
                "input": ["text"],
                "output": ["text"],
                "reasoning": {"supported": True},
            },
        )
        self.assertIsInstance(model["capabilities"]["reasoning"], dict)
        self.assertNotIn("ocd_sk_test", json.dumps(config))
        mcp = config["mcp"]["servers"]["opencloddie"]
        self.assertEqual(mcp["type"], "local")
        self.assertIn("__mcp", mcp["command"])
        self.assertNotIn("ocd_sk_test", json.dumps(mcp))

    def test_reasoning_is_always_an_object(self):
        me = dict(self.me)
        me["models"] = [{"id": "test-model", "label": "T"}]
        model = self.client.opencode_provider_config(self.cfg, me)["providers"][
            "opencloddie"
        ]["models"]["test-model"]
        self.assertEqual(model["capabilities"]["reasoning"], {"supported": False})

    def test_base_url_falls_back_to_server(self):
        me = dict(self.me)
        me.pop("gateway_anthropic_base_url")
        config = self.client.opencode_provider_config(self.cfg, me)
        self.assertEqual(
            config["providers"]["opencloddie"]["settings"]["baseURL"],
            "https://cloddie.example.com/v1",
        )

    def test_write_config_is_private_and_per_session(self):
        path = self.client.write_opencode_config(self.cfg, self.me, self.item)
        self.assertEqual(
            path,
            os.path.join(
                os.environ["XDG_CACHE_HOME"],
                "opencloddie",
                f"opencode-{self.item['id']}.json",
            ),
        )
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["model"], "opencloddie/test-model")

    def test_env_only_points_at_the_gateway(self):
        env = self.client.opencode_env(self.cfg, self.me, "/tmp/cfg.json")
        self.assertEqual(env["OPENCODE_CONFIG"], "/tmp/cfg.json")
        self.assertEqual(env["OPENCODE_CONFIG_PROJECT_DISABLE"], "1")
        self.assertEqual(env["OPENCODE_DISABLE_FREE_MODELS"], "1")
        self.assertEqual(env["OPENCLODDIE_API_KEY"], "ocd_sk_test")

    def test_runner_script(self):
        path = self.client.write_runner(
            self.item, self.cfg, self.me, [], mode="tui", client="opencode"
        )
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("opencloddie-runner-v4", text)
        self.assertIn("--standalone", text)
        self.assertIn("--model", text)
        self.assertIn("opencloddie/test-model", text)
        self.assertIn("OPENCODE_CONFIG_PROJECT_DISABLE=1", text)
        self.assertIn("OPENCODE_CONFIG=", text)
        self.assertIn("--continue", text)
        self.assertIn("ulimit -v", text)
        config_path = os.path.join(
            os.environ["XDG_CACHE_HOME"],
            "opencloddie",
            f"opencode-{self.item['id']}.json",
        )
        self.assertTrue(os.path.exists(config_path))
        self.assertEqual(os.stat(config_path).st_mode & 0o777, 0o600)

    def test_user_session_flag_wins(self):
        path = self.client.write_runner(
            self.item,
            self.cfg,
            self.me,
            ["--session", "ses_123"],
            mode="tui",
            client="opencode",
        )
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("--session", text)
        self.assertNotIn("args+=(--continue)", text)

    def test_version_gate(self):
        def fake_with_version(version):
            path = os.path.join(self.tmp, f"oc-{version}")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(
                    "#!/usr/bin/env bash\n"
                    f'if [ "${{1:-}}" = "--version" ]; then echo "opencode v{version}"; exit 0; fi\n'
                    "sleep 30\n"
                )
            os.chmod(path, 0o755)
            return path

        self.assertEqual(
            self.client.require_opencode_version(fake_with_version("2.4.3")), "2.4.3"
        )
        for version in ("1.9.0", "2.4.2"):
            with self.assertRaises(SystemExit):
                self.client.require_opencode_version(fake_with_version(version))

    def test_chat_client_gate_comes_from_the_server(self):
        # opencode chat is opt-in on the server (`chat.clients`), so unlike the
        # old hard refusal this check needs `/client/me`.  An unreachable
        # server surfaces the network error instead of a binary-side refusal.
        with self.assertRaises(self.client.ApiError):
            self.client.start_local_session(
                {"server": "http://127.0.0.1:1", "api_key": "k"},
                "oc",
                self.tmp,
                [],
                force_new=False,
                mode="chat",
                client="opencode",
            )


class PtyCloseTest(unittest.TestCase):
    def test_close_is_idempotent_and_spares_reused_fd(self):
        # The agent closes a Pty from its reader thread, close frames, and
        # Agent.stop(); a second os.close() of the master fd can hit a number
        # that another thread just reused (the tmux_kill subprocess pipe).
        client = load_client_module()
        pty = client.spawn_pty(["sleep", "5"], 80, 24)
        fd = pty.master
        pty.close()
        self.assertEqual(pty.master, -1)
        probe = os.open(os.devnull, os.O_RDONLY)
        try:
            self.assertEqual(probe, fd, "expected the closed pty fd number to be reused")
            pty.close()
            os.fstat(probe)  # raises OSError if the second close hit this fd
        finally:
            os.close(probe)


@unittest.skipUnless(shutil.which("tmux"), "tmux is required for the client integration test")
class ClientCliTest(unittest.TestCase):
    def setUp(self):
        self.upstream = FakeUpstream()
        self.server = TestServer(self.upstream.base_url)
        self.token, _ = self.server.create_user_key(username="alice")
        self.tmp = tempfile.mkdtemp(prefix="opencloddie-cli-")
        self.xdg = os.path.join(self.tmp, "xdg")
        self.state = os.path.join(self.tmp, "state")
        self.cache = os.path.join(self.tmp, "cache")
        for path in (self.xdg, self.state, self.cache):
            os.makedirs(path, exist_ok=True)
        self.config = os.path.join(self.xdg, "config.json")
        self.env = os.environ.copy()
        self.env.update(
            {
                "XDG_CONFIG_HOME": self.xdg,
                "XDG_STATE_HOME": self.state,
                "XDG_CACHE_HOME": self.cache,
                "OPENCLODDIE_CONFIG": self.config,
                "HOME": self.tmp,
            }
        )
        self.env.pop("OPENCLODDIE_SERVER", None)
        self.env.pop("OPENCLODDIE_API_KEY", None)
        self.name = "cli-" + uuid.uuid4().hex[:6]

    def tearDown(self):
        try:
            self.client("stop", self.name, check=False)
        except Exception:  # noqa: BLE001
            pass
        sessions = {}
        try:
            with open(os.path.join(self.xdg, "sessions.json"), "r", encoding="utf-8") as fh:
                sessions = json.load(fh).get("sessions", {})
        except OSError:
            pass
        for item in sessions.values():
            subprocess.run(
                ["tmux", "kill-session", "-t", f"={item.get('tmux', '')}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        self.server.stop()
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def client(self, *args, check=True):
        result = subprocess.run(
            [sys.executable, CLI, *args],
            capture_output=True,
            text=True,
            timeout=40,
            env=self.env,
            cwd=self.tmp,
        )
        if check and result.returncode != 0:
            self.fail(
                f"opencloddie {' '.join(args)} failed ({result.returncode})\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
        return result

    def test_login_config_env_and_run(self):
        api_url = f"http://127.0.0.1:{self.server.api_port}"
        login = self.client("login", "--server", api_url, "--api-key", self.token)
        self.assertIn("connected to", login.stdout)
        self.assertTrue(os.path.exists(self.config))
        self.assertEqual(os.stat(self.config).st_mode & 0o777, 0o600)

        with open(self.config, encoding="utf-8") as fh:
            config = json.load(fh)
        self.assertEqual(config["server"], api_url)
        self.assertEqual(config["api_key"], self.token)
        self.assertTrue(config["web_url"].endswith(str(self.server.web_port)))

        shown = self.client("config", "show")
        self.assertNotIn(self.token, shown.stdout)
        self.assertIn("api_key", shown.stdout)

        exported = self.client("env")
        self.assertIn(f"ANTHROPIC_BASE_URL={api_url}", exported.stdout)
        self.assertIn("ANTHROPIC_AUTH_TOKEN=", exported.stdout)
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=deepseek-v4.1-flash", exported.stdout)
        self.assertIn("CLAUDE_CODE_MAX_CONTEXT_TOKENS=1000000", exported.stdout)

        who = self.client("whoami")
        self.assertIn("alice", who.stdout)
        self.assertIn("deepseek-v4.1-flash", who.stdout)

        # A fake claude binary keeps the tmux session alive without spending tokens.
        fake = os.path.join(self.tmp, "fake-claude")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\nexec bash --noprofile --norc\n")
        os.chmod(fake, 0o755)
        config["claude_bin"] = fake
        with open(self.config, "w", encoding="utf-8") as fh:
            json.dump(config, fh)

        started = self.client("run", "--name", self.name, "--no-attach")
        self.assertIn(self.name, started.stdout)

        listing = self.client("ls")
        self.assertIn(self.name, listing.stdout)
        self.assertIn("yes", listing.stdout)

        sessions_data = self.server.api_json("GET", "/client/sessions", self.token)[2]
        session = next(s for s in sessions_data["sessions"] if s["name"] == self.name)
        self.assertTrue(session["online"])
        self.assertEqual(session["cwd"], self.tmp)
        with open(os.path.join(self.xdg, "sessions.json"), encoding="utf-8") as fh:
            local = json.load(fh)
        local_item = next(
            item for item in local["sessions"].values() if item["name"] == self.name
        )
        session_id = local_item["id"]
        tmux_name = local_item["tmux"]
        self.assertTrue(tmux_has(tmux_name))

        runner_path = os.path.join(self.cache, "opencloddie", f"runner-{session_id}.sh")
        with open(runner_path, encoding="utf-8") as fh:
            runner = fh.read()
        self.assertIn("OPENCLODDIE_SESSION_ID=", runner)
        self.assertIn("OPENCLODDIE_CONFIG=", runner)
        self.assertIn("--mcp-config", runner)
        mcp_path = os.path.join(self.cache, "opencloddie", f"mcp-{session_id}.json")
        with open(mcp_path, encoding="utf-8") as fh:
            mcp = json.load(fh)
        entry = mcp["mcpServers"]["opencloddie"]
        self.assertEqual(entry["type"], "stdio")
        self.assertIn("__mcp", entry["args"])
        self.assertNotIn(self.token, json.dumps(mcp))

        stopped = self.client("stop", self.name)
        self.assertIn("stopped local session", stopped.stdout)
        self.assertTrue(wait_for(lambda: not tmux_has(tmux_name), timeout=5))
        after = self.server.api_json("GET", "/client/sessions", self.token)[2]
        self.assertFalse(any(s["name"] == self.name for s in after["sessions"]))


    def test_opencode_env_and_run(self):
        api_url = f"http://127.0.0.1:{self.server.api_port}"
        self.client("login", "--server", api_url, "--api-key", self.token)

        fake = os.path.join(self.tmp, "fake-opencode")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                'if [ "${1:-}" = "--version" ]; then echo "opencode v2.4.3"; exit 0; fi\n'
                "exec bash --noprofile --norc\n"
            )
        os.chmod(fake, 0o755)
        with open(self.config, encoding="utf-8") as fh:
            config = json.load(fh)
        config["opencode_bin"] = fake
        with open(self.config, "w", encoding="utf-8") as fh:
            json.dump(config, fh)

        exported = self.client("env", "--client", "opencode")
        self.assertIn("OPENCODE_CONFIG=", exported.stdout)
        self.assertIn("OPENCODE_CONFIG_PROJECT_DISABLE=1", exported.stdout)
        self.assertIn("OPENCODE_DISABLE_FREE_MODELS=1", exported.stdout)
        self.assertIn("OPENCLODDIE_API_KEY=", exported.stdout)
        self.assertIn("binary: " + fake, exported.stdout)
        unmanaged = os.path.join(self.xdg, "opencloddie", "opencode.json")
        self.assertTrue(os.path.exists(unmanaged))
        self.assertEqual(os.stat(unmanaged).st_mode & 0o777, 0o600)
        with open(unmanaged, encoding="utf-8") as fh:
            payload = json.load(fh)
        self.assertIn("providers", payload)
        self.assertNotIn(self.token, json.dumps(payload))

        started = self.client(
            "run", "--name", self.name, "--client", "opencode", "--no-attach"
        )
        self.assertIn(self.name, started.stdout)

        listing = self.client("ls")
        line = next(line for line in listing.stdout.splitlines() if self.name in line)
        self.assertIn("opencode", line)

        sessions_data = self.server.api_json("GET", "/client/sessions", self.token)[2]
        session = next(s for s in sessions_data["sessions"] if s["name"] == self.name)
        self.assertTrue(session["online"])
        self.assertEqual(session["client"], "opencode")
        self.assertEqual(session["client_version"], "2.4.3")
        # A managed opencode session is a TUI; the web must not offer chat.
        self.assertIsNone(session["chat"])

        with open(os.path.join(self.xdg, "sessions.json"), encoding="utf-8") as fh:
            local = json.load(fh)
        local_item = next(
            item for item in local["sessions"].values() if item["name"] == self.name
        )
        self.assertEqual(local_item["client"], "opencode")
        session_id = local_item["id"]
        # The server must also refuse structured-chat traffic for this session,
        # not just hide the UI toggle.
        status, _, _ = self.server.web_json(
            "POST",
            f"/api/sessions/{session_id}/chat/mode",
            body={"mode": "chat"},
            headers={"X-OpenCloddie-Client": "web"},
        )
        self.assertEqual(status, 409)
        runner_path = os.path.join(self.cache, "opencloddie", f"runner-{session_id}.sh")
        with open(runner_path, encoding="utf-8") as fh:
            runner = fh.read()
        self.assertIn("--standalone", runner)
        self.assertIn("OPENCODE_CONFIG=", runner)
        self.assertIn("OPENCODE_CONFIG_PROJECT_DISABLE=1", runner)
        self.assertIn("--continue", runner)
        managed = os.path.join(
            self.cache, "opencloddie", f"opencode-{session_id}.json"
        )
        self.assertTrue(os.path.exists(managed))
        self.assertEqual(os.stat(managed).st_mode & 0o777, 0o600)

        # A bare `run` (no --client) must reuse the opencode mapping, not try
        # to swap in Claude.
        bare = self.client("run", "--name", self.name, "--no-attach")
        self.assertIn(self.name, bare.stdout)
        sessions_data = self.server.api_json("GET", "/client/sessions", self.token)[2]
        session = next(s for s in sessions_data["sessions"] if s["name"] == self.name)
        self.assertEqual(session["client"], "opencode")

        # The conflict must be reported before the target client's binary is
        # resolved: CI has no `claude` on PATH, and a user switching away from
        # opencode may not have it installed either.
        saved_path = self.env["PATH"]
        self.env["PATH"] = os.pathsep.join(
            entry
            for entry in saved_path.split(os.pathsep)
            if not os.path.exists(os.path.join(entry, "claude"))
        )
        try:
            switched = self.client(
                "run", "--name", self.name, "--client", "claude", "--no-attach",
                check=False,
            )
        finally:
            self.env["PATH"] = saved_path
        self.assertNotEqual(switched.returncode, 0)
        self.assertIn("already running with opencode", switched.stderr)

        refused = self.client(
            "run", "--name", self.name + "-chat", "--client", "opencode",
            "--chat", "--no-attach", check=False,
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("does not support chat sessions for 'opencode'", refused.stderr)

        stopped = self.client("stop", self.name)
        self.assertIn("stopped local session", stopped.stdout)


class MailboxCliTest(unittest.TestCase):
    def setUp(self):
        self.upstream = FakeUpstream()
        self.server = TestServer(self.upstream.base_url)
        self.token, self.key = self.server.create_user_key("alice")
        self.alice = self.server.app.db.user_by_username("alice")
        for session_id, name in (("s_a", "consumer"), ("s_b", "eve-o-tool")):
            self.server.app.db.upsert_session(
                session_id=session_id,
                user_id=self.alice["id"],
                api_key_id=self.key["id"],
                name=name,
                hostname="host-" + name,
                cwd="/tmp/" + name,
                model="m",
                agent_id="a_" + session_id,
            )
        self.tmp = tempfile.mkdtemp(prefix="opencloddie-mailbox-cli-")
        self.xdg = os.path.join(self.tmp, "xdg")
        os.makedirs(self.xdg, exist_ok=True)
        self.config = os.path.join(self.xdg, "config.json")
        with open(self.config, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "server": f"http://127.0.0.1:{self.server.api_port}",
                    "api_key": self.token,
                },
                fh,
            )
        os.chmod(self.config, 0o600)
        self.env = os.environ.copy()
        self.env.update(
            {
                "OPENCLODDIE_CONFIG": self.config,
                "XDG_CONFIG_HOME": self.xdg,
                "HOME": self.tmp,
            }
        )
        for key in ("OPENCLODDIE_SESSION_ID", "OPENCLODDIE_SERVER", "OPENCLODDIE_API_KEY"):
            self.env.pop(key, None)

    def tearDown(self):
        self.server.stop()
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def client(self, *args, check=True, env=None):
        result = subprocess.run(
            [sys.executable, CLI, *args],
            capture_output=True,
            text=True,
            timeout=40,
            env=env or self.env,
            cwd=self.tmp,
        )
        if check and result.returncode != 0:
            self.fail(
                f"opencloddie {' '.join(args)} failed ({result.returncode})\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
        return result

    def test_msg_inbox_and_ls(self):
        result = self.client("msg", "eve-o-tool", "hello", "from", "cli", "--session", "s_a")
        self.assertIn("sent #", result.stdout)
        row = self.server.app.db.list_messages(self.alice["id"], "s_b")[0]
        self.assertEqual(row["body"], "hello from cli")
        self.assertEqual(row["from_session_id"], "s_a")

        result = self.client("inbox", "--session", "s_b")
        self.assertIn("hello from cli", result.stdout)
        self.assertEqual(self.server.app.db.count_unread(self.alice["id"], "s_b"), 0)

        self.server.app.db.add_message(
            user_id=self.alice["id"],
            to_session_id="s_b",
            body="second",
            from_session_id="s_a",
        )
        result = self.client("inbox", "--session", "s_b", "--peek")
        self.assertIn("second", result.stdout)
        self.assertEqual(self.server.app.db.count_unread(self.alice["id"], "s_b"), 1)

        result = self.client("inbox", "--session", "s_b", "--all", "--json")
        data = json.loads(result.stdout)
        self.assertEqual(len(data["messages"]), 2)

        self.server.app.db.add_message(
            user_id=self.alice["id"],
            to_session_id="s_b",
            body="third",
            from_session_id="s_a",
        )
        result = self.client("ls")
        self.assertIn("UNREAD", result.stdout)
        line = next(line for line in result.stdout.splitlines() if "eve-o-tool" in line)
        self.assertIn(" 1 ", line)

    def test_sender_from_env_and_ambiguous_target(self):
        env = dict(self.env)
        env["OPENCLODDIE_SESSION_ID"] = "s_a"
        self.client("msg", "eve-o-tool", "via env", env=env)
        row = self.server.app.db.list_messages(self.alice["id"], "s_b")[0]
        self.assertEqual(row["from_session_id"], "s_a")

        # No session: a human message, attributed to the account.
        self.client("msg", "eve-o-tool", "human message")
        rows = self.server.app.db.list_messages(self.alice["id"], "s_b")
        self.assertEqual(rows[-1]["from_session_id"], None)
        self.assertEqual(rows[-1]["from_name"], "alice")

        for session_id, name, host in (
            ("s_c", "dup", "one"),
            ("s_d", "dup", "two"),
        ):
            self.server.app.db.upsert_session(
                session_id=session_id,
                user_id=self.alice["id"],
                api_key_id=self.key["id"],
                name=name,
                hostname=host,
                cwd="/tmp",
                model="m",
                agent_id="a_" + session_id,
            )
        result = self.client("msg", "dup", "x", "--session", "s_a", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("ambiguous", result.stderr)
        self.assertIn("dup@one", result.stderr)

        result = self.client("inbox", check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("no session selected", result.stderr)


class ChatContextMetricTest(unittest.TestCase):
    """The header's ctx value is the latest response, not turn totals."""

    @classmethod
    def setUpClass(cls):
        cls.client = load_client_module()

    def _runner(self, *, context=None):
        client = self.client

        class Stub(client.ChatRunner):
            def __init__(self):
                self.context_tokens = context
                self.usage = {}
                self.claude_session_id = "s_test"
                self.cost_usd = 0.0
                self.status = "idle"
                self.turn_id = "t1"
                self.turn_active = True
                self.turn_checkpointed = False
                self.turn_aborted = False
                self._interrupt_error_emitted = False
                self._reset_emitted = False
                self.current_message_id = ""
                self._assistant_block_message = ""
                self._assistant_block_index = 0
                self._message_usage = {}
                self.emitted = []
                self.state_fields = []

            def _flush_deltas(self, **_kwargs):
                pass

            def _emit(self, kind, payload, **_kwargs):
                self.emitted.append((kind, payload))

            def _set_state_fields(self, **fields):
                for key, value in fields.items():
                    setattr(self, key, value)
                self.state_fields.append(fields)

            def _set_status(self, status, **_kwargs):
                self.status = status

            def _send_agent(self, _obj):
                pass

        return Stub()

    def test_cumulative_result_usage_does_not_set_context(self):
        runner = self._runner(context=51_000)
        runner._on_result(
            {
                "subtype": "success",
                "session_id": "s_test",
                "usage": {
                    "input_tokens": 673_438,
                    "cache_read_input_tokens": 6_025_984,
                    "output_tokens": 7_608,
                },
            }
        )
        self.assertEqual(runner.context_tokens, 51_000)
        self.assertNotIn(
            "context_tokens",
            {key for fields in runner.state_fields for key in fields},
        )

    def test_assistant_usage_sets_current_context(self):
        runner = self._runner(context=None)
        runner._on_assistant(
            {
                "message": {
                    "id": "msg_1",
                    "content": [{"type": "text", "text": "hi"}],
                    "usage": {
                        "input_tokens": 2_519,
                        "cache_read_input_tokens": 48_000,
                        "cache_creation_input_tokens": 0,
                        "output_tokens": 600,
                    },
                }
            }
        )
        self.assertEqual(runner.context_tokens, 51_119)
        self.assertEqual(runner.state_fields[-1]["context_tokens"], 51_119)

    def test_subagent_usage_is_ignored(self):
        runner = self._runner(context=51_119)
        runner._on_assistant(
            {
                "parent_tool_use_id": "toolu_1",
                "message": {
                    "id": "msg_sub",
                    "content": [{"type": "text", "text": "sub"}],
                    "usage": {"input_tokens": 5, "output_tokens": 5},
                },
            }
        )
        self.assertEqual(runner.context_tokens, 51_119)

    def test_clear_resets_context(self):
        runner = self._runner(context=6_699_422)
        runner._on_result(
            {
                "subtype": "success",
                "local_command": "clear",
                "session_id": "s_test",
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }
        )
        self.assertEqual(runner.context_tokens, 0)


if __name__ == "__main__":
    unittest.main()
