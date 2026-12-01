# OpenCode CLI compatibility — spec and implementation notes

Status: **Tier 1 + 2 released** (0.6.19/0.6.20); **Tier 3 v1 released**
(0.6.21) behind the disabled-by-default `chat.clients` flag.
Written 2026-11-30 against `opencloddie` 0.6.18 and **opencode 2.4.3**
(`~/.opencode/bin/opencode`, not on `PATH`); Tier 3 updated 2026-12-01.

Implementation summary (Tier 1 + 2): `--client claude|opencode` on `run`,
`env` and `exec`; a verified 2.4.3 provider-config writer (`providers`,
`capabilities.reasoning` object, `limit`, only the key model, optional
`mcp.servers`); managed TUI runner with `--standalone`, `--continue` and the
`OPENCODE_*` isolation env; client discovery (`PATH`, then
`~/.opencode/bin/opencode`, then `opencode_bin`); client persistence and
fingerprint; agent `client`/`client_version` metadata; server
`features.clients`/`chat_clients` and `gateway_anthropic_base_url`; `ls`
CLIENT column and a web tab badge.  The test suite covers config shape, the
version gate, runner generation, `env`, the CLI end-to-end path, and the server
session metadata.

Implementation summary (Tier 3 v1, 2026-12-01): a new `OpenCodeChatRunner`
behind the existing `__chat` dispatcher starts a private
`opencode serve` on loopback (random password, per-session XDG dirs), creates
or resumes a `ses_...` session, consumes `/api/event` SSE and normalizes text,
reasoning and tool events into the existing `chat_events` contract.  Text-only
input, streaming text/reasoning, tool cards/results, `/clear`, interrupt and
notices are supported.  `permission.asked` is auto-approved `once` with a
durable notice; forms are cancelled.  There are no approval/forms/images/
usage/rewind/handoff features yet.  The vendored 2.4.3 `/openapi.json` lives at
`tests/fixtures/opencode-2.4.3-openapi.json`.

**Scope decisions (locked 2026-11-30):**

- Implement **all three tiers** (gateway-only, managed TUI relay, native
  structured chat).
- Target **opencode 2.x only**.  opencode 1.x is out of scope.
- Tier 2 may use **`--continue`** semantics (per-directory resume); precise
  session-id resume is not required for the TUI.

> Naming: "OpenCode Go" below means the **upstream inference subscription** at
> `opencode.ai/inference/go/anthropic`.  "opencode CLI" means the
> **sst/opencode terminal agent**.  They are different products; the docs must
> never call both "OpenCode".

> Evidence: every "verified" claim below was exercised on 2026-11-30 against
> opencode 2.4.3 and, where noted, the production gateway
> `https://oc.dustify.com`.  The full contract is in the server's own
> `/openapi.json` (520 KB, OpenAPI 3.1.0, title `opencode HttpApi`), which must
> be pinned in the repo as a test fixture.

## 1. Summary

opencloddie currently assumes two different roles:

1. **Relay client** — always Claude Code (`claude`), launched in tmux by
   `opencloddie/client/opencloddie`.
2. **Inference upstream** — always OpenCode Go, reached through the
   Anthropic-compatible gateway.

The upstream side is already compatible with opencode's Anthropic client.  The
relay side is hard-wired to Claude Code: binary lookup, runner script, model
env vars, resume flags, MCP config format, and structured-chat mode all assume
`claude`.

The work spans three tiers:

| Tier | What it gives the user | Remaining size |
| --- | --- | --- |
| **1. Gateway-only** | Point an unmanaged `opencode` 2.x at `/v1/messages` with a generated provider config.  No web session. | 0.5–1 day |
| **2. Managed TUI relay** | `opencloddie run --client opencode`: tmux + agent + web terminal + mailbox MCP, exactly like Claude sessions. | 3–5 days |
| **3. Native structured chat** | opencode 2.x private server + `/api/event` SSE adapted into the web chat UI.  No local TUI. | 15–25 days |

Tier 1 and Tier 2 ship together.  Tier 3 is a second broker and should ship
behind a feature flag after the TUI path is stable.

## 2. Why this is feasible

The gateway is a pass-through for Anthropic-shaped requests.  Relevant code:

- Auth accepts `Authorization: Bearer`, `x-api-key`, and `api-key`
  (`opencloddie/auth.py:75-93`).  opencode sends `x-api-key` (verified).
- `/v1/messages` **and** `/v1/messages/count_tokens` share one handler
  (`opencloddie/httpd.py:1481`).
- The requested model is replaced with the API key's model
  (`opencloddie/gateway.py:402-405`), so opencode's model identifier is
  cosmetic.
- Request headers are forwarded, with a session-affinity header derived from
  `X-Claude-Code-Session-Id` / `x-opencode-session` / the API key
  (`opencloddie/gateway.py:409-431`).  opencode sets `x-opencode-session`
  automatically (verified).
- SSE is relayed incrementally, including gzip decode
  (`opencloddie/gateway.py:488-560+`).
- Errors use the Anthropic error envelope (`gateway.py:78`).

The tmux agent is client-agnostic: it runs `tmux attach` and forwards bytes
(`opencloddie/sessions.py`, `opencloddie/client/opencloddie:2224+`).  It does not
know what is running in the pane.

## 3. Phase 0 findings (verified 2026-11-30)

### 3.1 Binary and version

```bash
$ command -v opencode            # not found
$ ~/.opencode/bin/opencode --version
opencode v2.4.3
```

The client must default to `opencode` on `PATH`, then
`~/.opencode/bin/opencode`, and allow `opencode_bin` in the client config.
`opencode --help` confirms the relevant global flags: `--standalone`,
`--server`, `--continue/-c`, `--session/-s`, `--prompt`, `--model/-m`,
`--agent`, `--auto`.  `opencode serve` takes `--hostname`, `--port`,
`--cors`, `--service`, `--stdio`.

### 3.2 Config shape (2.4.3)

The current key is `providers` (plural); `provider` is deprecated.  This is the
verified working shape, including the capability fields that are easy to get
wrong:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "model": "opencloddie/deepseek-v4.1-flash",
  "update": "disable",
  "share": "disabled",
  "enabled_providers": ["opencloddie"],
  "providers": {
    "opencloddie": {
      "name": "opencloddie",
      "env": ["OPENCLODDIE_API_KEY"],
      "package": "@opencode/ai/providers/anthropic-compatible",
      "headers": {
        "x-opencloddie-client": "opencode"
      },
      "settings": {
        "baseURL": "https://cloddie.example.com/v1"
      },
      "models": {
        "deepseek-v4.1-flash": {
          "modelID": "deepseek-v4.1-flash",
          "name": "DeepSeek V4.1 Flash",
          "capabilities": {
            "tools": true,
            "input": ["text", "image"],
            "output": ["text"],
            "reasoning": { "supported": false }
          },
          "limit": { "context": 1000000, "output": 32000 }
        }
      }
    }
  }
}
```

Verified details:

- `settings.baseURL` must include `/v1`; opencode posts to `POST /v1/messages`.
- `env` is an ordered list of environment variables that may supply the
  credential.  The value is sent as `x-api-key` (verified).
- `capabilities.reasoning` **must be an object**
  (`{"supported": false}` or `{"supported": true, ...}`), not a boolean.
  Passing `false` makes opencode log
  `configuration normalization diagnostic ... path=$.providers.<id> kind=invalid`
  and the model becomes `Model unavailable`.
- `capabilities.tools: true` exposes the built-in tools; `input`/`output` set
  modalities.  `limit` is required for sane compaction and `max_tokens`
  (opencode sent `max_tokens: 32000` from it).
- `enabled_providers: ["opencloddie"]` plus
  `OPENCODE_DISABLE_FREE_MODELS=1` makes `opencode models` list **only** the
  gateway model.  Without it, opencode also offers its own `opencode/*-free`
  models, which would bypass the gateway.
- `update: "disable"` and `share: "disabled"` are accepted.  `small_model` is
  deprecated; opencode used the main model for title generation.
- The custom provider package is bundled: the run worked with
  `OPENCODE_DISABLE_MODELS_FETCH=1` and no network install.

### 3.3 Config injection and precedence

`OPENCODE_CONFIG=/path/config.json` is the injection mechanism that works.
`OPENCODE_CONFIG_CONTENT`, used by the 1.x SDK, was **not** recognized by
2.4.3 (no config source was added).

Verified source order in `opencode debug config`:

```
global config dir  ->  OPENCODE_CONFIG file  ->  project opencode.json
```

A project `opencode.json` therefore outranks the injected file.  Set
`OPENCODE_CONFIG_PROJECT_DISABLE=1` (or `OPENCODE_DISABLE_PROJECT_CONFIG=1`)
to remove project config from the list.  Both were verified.  Do this for
managed sessions so a repo cannot redirect the provider or the key.

Also set for deterministic managed sessions:

```bash
OPENCODE_DISABLE_MODELS_FETCH=1
OPENCODE_DISABLE_FREE_MODELS=1
OPENCODE_DISABLE_AUTOUPDATE=1
```

`OPENCODE_CONFIG` merges with the user's global config, so user MCP servers,
plugins, instructions and skills still apply.

### 3.4 Request shape

Captured from opencode 2.4.3 against a local Anthropic-shaped server:

```
POST /v1/messages
x-api-key: <opencloddie key>
anthropic-version: 2023-06-01
anthropic-beta: interleaved-thinking-2025-05-14
user-agent: opencode/latest/2.4.3/cli
content-type: application/json
x-opencode-session: ses_...
x-opencloddie-client: opencode        # only if configured in provider headers
```

Body keys: `max_tokens`, `messages`, `model`, `stream`, `system`, `tools`.
`system` was a list; `stream` was true; 12 built-in tools were sent; user text
carried `cache_control: {"type": "ephemeral"}`.  opencode sends **two**
requests for one user turn: a title-generation request ("Reply with only the
title.") and the real turn, both with the same model unless a small model is
configured.

Provider-level `headers` are applied, but opencode overwrites
`x-opencode-session` with the real session id — which is desirable, because the
gateway uses it for affinity.  `x-opencloddie-*` headers are stripped by the
gateway before reaching upstream (`gateway.py:180`), so they are safe markers.

### 3.5 Live gateway/upstream validation

A minimal prompt through opencode 2.4.3 →

```
settings.baseURL = https://oc.dustify.com/v1
```

→ opencloddie gateway → OpenCode Go returned exactly `gateway-ok`, with usage
`input 7645 / output 18 / cache read 384`.  The `anthropic-beta` header and
opencode's User-Agent were accepted by the upstream.

### 3.6 TUI under tmux and the memory cap

`opencode --standalone` renders correctly inside tmux under the existing
`ulimit -v 16777216` (16 GiB) cap.  The pane process is `opencode
--standalone`, which spawns `opencode serve --stdio --port 0`; RSS at startup
was ~311 MB.  `tmux kill-session` reaped the child as well.  `--standalone`
avoids the user's shared background service; do not pass `--standalone` to
`opencode serve` (it is rejected: `Unrecognized flag`).

`--continue` was verified to reuse the same `ses_...` id across two `run`
invocations.

### 3.7 Mailbox MCP

This config loads and works:

```jsonc
"mcp": {
  "servers": {
    "opencloddie": {
      "type": "local",
      "command": [
        "python3", "/path/to/opencloddie", "__mcp",
        "--config", "/path/to/config.json",
        "--session-id", "s_...", "--name", "session-name"
      ],
      "environment": {
        "OPENCLODDIE_CONFIG": "/path/to/config.json",
        "OPENCLODDIE_SESSION_ID": "s_..."
      }
    }
  }
}
```

The existing `__mcp` shim answered `initialize` (protocol `2025-06-18`) and
`tools/list` (`list_sessions`, `send_session_message`, `check_mailbox`).
opencode 2.4.3 surfaced those tools through its code-mode `execute` tool
(`tools.opencloddie.list_sessions({})`) and the call returned the real session
list.  No shim change is needed; only the config writer is new.

`opencode mcp list` and `GET /api/mcp` returned no servers in the isolated
probe even though the config was loaded and tool calls worked.  Treat MCP
listing as lazy/UI-only; the run/TUI path is what matters.  Follow up during
implementation if the web UI needs to show MCP status.

### 3.8 Tier 3 server contract

`opencode serve --hostname 127.0.0.1 --port N` with `OPENCODE_PASSWORD=<pw>`
uses **HTTP Basic** auth: username `opencode`, password `<pw>`.  The server
exposes `/api/info` and the full `/openapi.json`.

Verified routes and shapes:

| Purpose | Route |
| --- | --- |
| Info/URLs | `GET /api/info` |
| Create session | `POST /api/session` `{id?, parentID?, title?, agent?, model?, location?, metadata?}` → `{data: Session.Info}` |
| Prompt | `POST /api/session/{id}/prompt` `{id?, text, files?, agents?, skills?, metadata?, delivery?, resume?}` → `{data: Session.Inbox.User}` |
| Messages | `GET /api/session/{id}/message` → `{data: [Session.Message.Info], cursor}` |
| Events | `GET /api/event` (SSE, optional `types=` filter) |
| Durable log | `GET /api/experimental/session/{id}/log?after=&follow=` (SSE; emits `log.synced`, but replays nothing under `serve` — see 3.9) |
| Interrupt | `POST /api/session/{id}/interrupt?resume=true\|false` |
| Permissions | `GET /api/session/{id}/permission`; `POST /api/session/{id}/permission/{requestID}/reply` `{decision: "once"\|"always"\|"reject", message?}` |
| Saved rules | `GET /api/permission/saved`; `PATCH/DELETE /api/permission/saved/{id}` |
| Forms | `GET/POST /api/session/{id}/form`; `POST /api/session/{id}/form/{formID}/reply` |
| Revert | `POST /api/session/{id}/revert/stage` `{messageID, files?}`; `POST .../revert/commit`; `DELETE .../revert` |
| Usage | `GET /api/experimental/session/stats`; `session.usage.updated` events |

A verified text-only turn emitted this sequence on `/api/event`:
`server.connected`, `session.created`, `session.inbox.enqueued`,
`session.execution.started`, `session.inbox.delivered`, `session.step.started`,
`session.step.first-token`, `session.text.started`, `session.text.delta`,
`session.text.ended`, `session.step.streamed`, `session.step.ended`,
`session.usage.updated`, `session.execution.succeeded`, then `session.idle`.

Message shapes returned by `GET .../message` (newest first):

```jsonc
{"type":"idle","outcome":"succeeded","time":{"created":...},"id":"msg_..."}
{"type":"assistant","content":[{"type":"text","text":"hi"}],...}
{"type":"user","text":"say hi","id":"msg_..."}
```

Key event payloads (from `/openapi.json`):

- `session.text.delta`: `data.sessionID`, `data.assistantMessageID`,
  `data.ordinal`, `data.delta`.
- `session.tool.called/success/failed`: `data.id`, `data.input`,
  `data.content`, `data.metadata`, `data.native`; durable events also carry
  `durable.seq`.
- `permission.asked`: `data.id`, `data.sessionID`, `data.action`,
  `data.resources`, `data.save`, `data.metadata`, `data.source`,
  `data.message`.
- `permission.replied`: `data.requestID`, `data.reply`.
- `session.execution.*`: `data.sessionID`.
- `session.usage.updated`: `data.cost`, `data.tokens`.
- `session.status`: `data.status` (`idle` | `busy` | `retry`).

Durable events have `durable: {aggregateID, seq, version}`; streaming deltas
do not.  The experimental durable log is **not usable with `opencode serve`**
in 2.4.3 (see 3.9 item 2), so subscribe to `/api/event` for live streaming and
fall back to `GET /api/session/{id}/message` for history/catch-up.

**Raw SSE shape (verified 2026-12-01 on 2.4.3):** `/api/event` frames carry
only a `data:` line with a plain JSON object (no `event:` line) and periodic
`: heartbeat` comments.  Dispatchers must use the object's `type` field, skip
comments, and tolerate a double-encoded `Encoded` string.  `POST /api/session`
accepts `{"id": "ses_...", "model": {"providerID": "opencloddie", "id":
"<model>"}}`; re-sending the same id returns the same session unchanged, and
`GET /api/session/{id}` works.  Per-session `XDG_*` overrides are honoured
(`opencode debug paths`).

### 3.9 Remaining unknowns

These do not block Tier 1/2; they are Tier 3 or test-matrix items:

1. Live approval round-trip: **exercised 2026-12-01** against 2.4.3.  A
   generated-config `permission` ask rule (`bash`/`shell: ask`) produced a real
   `permission.asked`; the runner replied `once`, emitted the durable
   “Auto-approved …” notice, and the tool continued and succeeded.  2.4.3's
   defaults allow shell/write without asking, so the rule was required to
   exercise the path.  A live form/cancel was exercised on 2026-12-01: a real
   form created through the private `opencode serve` API produced the
   “not supported yet; cancelled” durable notice, and the runner's DELETE
   emptied the form list.  A live interrupt (`sleep 90` during a turn) made
   opencode report “Command interrupted by the user” and left no shell process.
2. `GET /api/experimental/session/{id}/log` replay/gap recovery: **resolved
   2026-12-01 — the endpoint cannot replay events under `opencode serve`.**
   The documented semantics (source: `packages/core/src/bus.ts` and
   `packages/core/test/session-log.test.ts` at `v2.4.3`) are: replay durable
   events with `seq > after` from the event database, emit one `log.synced`
   marker carrying the aggregate watermark (which can exceed the last emitted
   seq because other durable events share the sequence space), then continue
   live when `follow=true`; `follow=false` is a finite read.  However, the CLI
   starts the server with event persistence off (`events.persist` is unset;
   only embedded server modes such as workerd pass `{persist: true}`), so
   `EventTable` stays empty while `EventSequenceTable` advances.  Consequence:
   `log.synced` reports the real watermark but no events are replayed or
   followed.  Verified against 2.4.3: after durable `session.renamed` /
   `session.inbox.enqueued` events reached seq 1–3 on `/api/event`,
   `log?follow=false` with no `after`, `after=0`, `after=1` and `after=999`
   each returned only `log.synced`, and `follow=true` delivered no live events
   as new durable events were committed.  There is no CLI flag or env var to
   enable persistence.  Tier 3 therefore keeps using `/api/event` (with SSE
   reconnect) and must treat events missed during a disconnect as needing
   reconciliation from `GET /api/session/{id}/message`; durable-log gap replay
   is not viable in 2.4.x.
3. Long-session memory under the 16 GiB cap: a 10-turn live chat soak
   (including large tool payloads) held `opencode serve` at ~6.3 GiB VSZ
   (9.8 GiB peak) and ~0.3 GB RSS; the runner and agent stayed at ~36 MB RSS.
   The TUI has only been startup-verified.
4. Exact minimum 2.4.x version.  Pin **2.4.3** for the first release.
5. Image input, reasoning-capable models, and the code-mode `execute` bridge
   for MCP need product-level acceptance tests.
6. `OPENCODE_CONFIG_CONTENT`/`OPENCODE_CLI_CONFIG_CONTENT` are not needed; do
   not rely on them.
7. Idle-shutdown SSE close **was** able to hang: the private stream is opened
   with `timeout=None`, so `_close_sse()`'s `resp.close()` waited on the
   buffered reader's lock while the reader was blocked in `read1(8192)` —
   until the next heartbeat (~35s against real 2.4.3), and forever for a
   silent server (the fake E2E leaked a `__chat` + fake `opencode serve` + pty
   tree per run).  Fixed: `OpencodeClient.stream()` returns the raw socket and
   `shutdown_stream()` shuts it down before closing;
   `StreamShutdownTest` is the regression test.  Two consecutive E2E runs now
   leave zero child processes.

## 4. Tier 1 — gateway-only configuration

Generate the §3.2 config from `GET /client/me` and the local API key.  The user
supplies an opencloddie API key, never the OpenCode Go key.

- `baseURL` = `<gateway origin>/v1`.
- Expose **only the key's model** so the picker cannot imply a switch the
  gateway will not honour.
- `limit.context` from the model catalogue; `limit.output` from a new optional
  `max_output_tokens` (default 32000).
- Fill `capabilities` from new optional catalogue fields (`tool_call`,
  `reasoning`, `attachment`).
- `share: "disabled"`, `update: "disable"`,
  `enabled_providers: ["opencloddie"]`.
- Header marker `x-opencloddie-client: opencode` (optional but useful for
  gateway logs/metrics).

Tier 1 is a `docs/CLIENT.md` section plus `opencloddie env --client opencode`
and a config writer.  No server change is required, but the server catalogue
should grow the optional capability fields (§6).

## 5. Tier 2 — managed TUI relay

### 5.1 UX

```bash
opencloddie run --client opencode          # start in tmux, attach
opencloddie run --client opencode --no-attach
opencloddie attach NAME                    # unchanged
opencloddie stop NAME                      # unchanged
opencloddie ls                             # new CLIENT column
opencloddie exec --client opencode -- ...  # one-off opencode via gateway
opencloddie env --client opencode          # prints the config/env it would use
```

Default remains `claude`.  Persist `client` in
`~/.config/opencloddie/sessions.json`; `ls` and `whoami` show it.  Running
`opencloddie run` against an existing opencode session must either re-use it as
opencode or refuse with a clear "stop and recreate with --client" message; do
not silently swap binaries inside one session.

Prerequisite check: `opencode` on `PATH` or `~/.opencode/bin/opencode`, or
`opencode_bin` in config.  `command -v opencode` alone is insufficient.

### 5.2 Generated opencode config

Build the §3.2 config plus:

- `mcp.servers.opencloddie` (§3.7) when messaging is enabled.
- `env: ["OPENCLODDIE_API_KEY"]`; the runner exports the key.  Do not put the
  key inline in the JSON.
- Only the key's model.
- `OPENCODE_CONFIG_PROJECT_DISABLE=1`,
  `OPENCODE_DISABLE_MODELS_FETCH=1`, `OPENCODE_DISABLE_FREE_MODELS=1`,
  `OPENCODE_DISABLE_AUTOUPDATE=1`.
- Write the config to `~/.cache/opencloddie/opencode-<sid>.json` (0600) and
  point `OPENCODE_CONFIG` at it.  This mirrors the Claude runner script and
  avoids environment-size limits.

### 5.3 Runner changes

`write_runner` (`client/opencloddie:838-1007`) is a Claude-specific supervisor.
Refactor into:

- `write_claude_runner(...)` — current supervisor, unchanged.
- `write_opencode_runner(...)` — verified command shape:
  ```bash
  opencode --standalone --model opencloddie/<model>              # first run
  opencode --standalone --model opencloddie/<model> --continue   # restart
  ```
  User arguments after `--` are appended; a user-supplied
  `--continue`/`--session` wins, mirroring the Claude rule at
  `client/opencloddie:915-926`.
- Shared preamble: `cd`, `ulimit`, env/unset, mode-file handling.

`--standalone` is mandatory in the TUI runner so the session has a private
server and tmux remains the lifecycle boundary.  Do not pass `--standalone`
to `serve`.

In Tier 2 alone, the mode supervisor and `__chat` are Claude-only and the mode
file is always `tui`, so `--chat --client opencode` fails.  Tier 3 (§7.0)
adds the chat branch to this supervisor; the mode is chosen at creation and is
never handed off in place.

The runner marker is `v4` for both the Claude supervisor and the opencode
supervisor; Tier 3 did not bump it, so existing sessions do not upgrade
unless they are recreated.

### 5.4 Client code inventory

| Area | Location | Change |
| --- | --- | --- |
| Binary lookup | `find_claude_bin` `:429-439` | `resolve_client_bin(cfg, client)`; add `opencode_bin`; search `PATH`, then `~/.opencode/bin/opencode`. |
| Gateway env | `gateway_env` `:678-690` | Keep for Claude; add `opencode_config(cfg, me, item)` and `opencode_env(...)`. |
| Runner | `write_runner` `:838-1007` | Split as §5.3; include `client` in the launch JSON. |
| MCP config | `write_mcp_config` `:693-727` | Add the `mcp.servers` writer; reuse `__mcp`. |
| Session start | `start_local_session` `:1021+` | Persist `client`; prerequisite check; fingerprint includes client; chat guard. |
| Agent | `ensure_agent` `:1139-1196`, `Agent` `:2224+` | Pass `--client`; hello includes `client` / `client_version`; features only what applies. |
| CLI | parser `:5331-5436` | Add `--client` / `--opencode`, `exec --client`, `env --client`; update help. |
| Commands | `cmd_run` `:1260+`, `cmd_exec` `:1529+`, `cmd_env` `:1511+`, `cmd_whoami` `:1572+`, `cmd_ls` `:1336+` | Client-aware output and validation. |
| Mode | `_resolve_mode` `:1251-1257` | `chat` only for `claude` in Tier 2. |
| Memory cap | `session_memory_limit_mb` `:812-827` | Keep 16 GiB; verified opencode starts under it.  Allow the existing override. |

### 5.5 Resume / conversation semantics

opencode owns its own session store.  Tier 2 uses `--continue` (most recent
session in the project; verified to reuse the same `ses_...` id) and documents
that it is per-directory, like `claude --continue`.  Precise resume is
available by passing opencode's own `--session` after `--`.  No
`claude_session_id` is generated for opencode sessions.

## 6. Server changes (Tier 2)

Small and backward-compatible.

1. **`/client/me`** (`httpd.py:1492-1534`)
   - Add `features.clients: ["claude", "opencode"]` and
     `features.chat_clients: ["claude"]` (Tier 3 adds `"opencode"`).
   - Add `gateway_anthropic_base_url` (origin + `/v1`).
   - Add optional per-model catalogue fields: `tool_call` (default true),
     `reasoning`, `attachment`, `max_output_tokens` (default 32000).  These
     feed opencode `capabilities`/`limit`; old clients ignore them.
2. **Agent hello** (`sessions.py:251-300`)
   - Whitelist `client` and `client_version`.
   - Store `{"client": ..., "client_version": ..., "version": ...}` in
     `sessions.metadata`.
   - Preserve `client` in `_update_meta` (`sessions.py:192-214`), which today
     overwrites metadata with only `version`.
3. **Session serializer** (`httpd.py:1121-1148`)
   - Parse `metadata` and expose `client` (default `"claude"`) and
     `client_version`.
4. **Web UI**
   - Tab/toolbar badge: `claude` / `opencode`.
   - Hide the Chat toggle and chat-only metrics for opencode until Tier 3.
   - Copy: "Claude exited" → "[client] exited"; troubleshooting for both.
5. **DB**
   - No migration: `sessions.metadata` is already JSON.
6. **Metrics (optional)**
   - Log the client when `x-opencloddie-client` is present.  opencode's title
     generation means one user turn produces two upstream requests; note this
     in cost/usage tooltips.

## 7. Tier 3 — native structured chat (opencode 2.x)

### 7.0 v1 implementation status (2026-12-01)

`OpenCodeChatRunner` (in the single-file client) is selected by the existing
`__chat` command when the launch file says `client: opencode`; the opencode
pane supervisor runs that branch for chat mode and the normal
`opencode --standalone` loop for TUI mode.  Enabled by adding `"opencode"` to
`chat.clients` on the server (default `["claude"]`).

Implemented: text/reasoning streaming and blocks, tool input/called/success/
failed cards, `notice` events, permission auto-approve (`once`) with a notice,
form cancellation, `/clear` (new opencode session), interrupt, SSE reconnect
with stable `oc:<event-id>` ids, loopback-only Basic auth, per-session
`XDG_*` isolation, and process-group cleanup.  Deferred: approvals UI, forms
UI, images, usage/cost/ctx, rewind, chat↔TUI handoff, and durable-log gap
replay (not viable under `opencode serve`; see 3.9 item 2).
The conversation id is stored as the existing `claude_session_id` column value
and exposed as `client_session_id`; no schema migration was needed.

### 7.1 Transport

| Concern | Claude today | opencode 2.4.3 |
| --- | --- | --- |
| Process | child `claude -p` | private `opencode serve` per session |
| Auth | inherited API key | HTTP Basic `opencode:<OPENCODE_PASSWORD>`, loopback only |
| Create session | implicit / `--session-id` | `POST /api/session` |
| Send input | JSONL to stdin | `POST /api/session/{id}/prompt` |
| Completion | `result` line | `session.execution.*` / `session.idle`; `.../wait` |
| Interrupt | SIGINT + `--resume` | `POST /api/session/{id}/interrupt` |
| Events | stream-json | `GET /api/event` SSE; durable log endpoint |
| History | replay + SQLite | `GET /api/session/{id}/message` |
| Permissions | MCP `approval_prompt` | `permission.asked`; reply endpoint |
| Saved rules | `.claude/settings.local.json` | `/api/permission/saved` |
| Forms | AskUserQuestion | `/api/session/{id}/form` |
| Revert | `--rewind-files` | `.../revert/stage|commit`; semantics differ |
| Cost/tokens | `model_usage_since_last_result` | `session.usage.updated` / stats |

### 7.2 Event mapping

Normalize into the existing durable `chat_events` kinds so
`opencloddie/chat.py` and the web UI can be reused.  Do not store raw deltas.

- `session.execution.*` → turn status.
- `session.text.started|delta|ended` → assistant text (`ordinal` joins deltas).
- `session.reasoning.*` → reasoning blocks.
- `session.tool.input.*` + `session.tool.called|progress|success|failed` →
  tool cards/diffs.
- `permission.asked|replied` → approval cards.
- `session.status` / `session.idle` → state transitions.
- `session.compaction.*`, `session.revert.*`, `session.usage.updated` →
  notices/usage.
- `form.created|replied|cancelled` → question cards.
- `filesystem.changed` → optional refresh.

Use `/api/event` for live streaming.  Do **not** rely on
`GET /api/experimental/session/{id}/log` for replay/gap recovery: `opencode
serve` runs with event persistence off, so it only emits `log.synced`
(see 3.9 item 2).  After a reconnect, reconcile from
`GET /api/session/{id}/message`.

### 7.3 Implementation shape

- New `__opencode_chat` supervisor mirroring `__chat`: start a private
  `opencode serve` on loopback with a generated password, create/attach the
  session, subscribe to `/api/event`, post prompts, service
  permissions/forms, and write normalized events to the existing unix socket
  for `__agent`.
- The hub stays the only WebSocket client; `__agent` only relays the new chat
  frames.
- Store the opencode session id in `chat_state` (rename/reuse
  `claude_session_id` as a generic `client_session_id`, or add a column in a
  schema bump).
- Mode handoff (chat ↔ TUI) is **not** offered across clients.  For opencode,
  the web toggle either stays on Chat or is one-way; document it.  Never claim
  the same conversation can move between the opencode TUI and the web chat
  unless the adapter preserves the opencode session id in both.
- Checkpoints use opencode's revert semantics; if they cannot be faithful,
  ship without rewind.
- Usage/cost uses opencode's accounting; do not reuse Claude's price table.
- Kill/restart must terminate the private server and children; verify with
  `tmux kill-session` and process-tree checks.

### 7.4 Why this is the risky tier

The API is explicitly experimental (`opencode HttpApi`, version `0.0.1`),
though real and introspectable.  Pin the 2.4.3 `/openapi.json` as a fixture;
generate typed clients or contract tests from it.  Keep the feature flag off
until Tier 2 has been stable for a release.

## 8. Security and privacy

- The opencloddie API key is the only credential on the client.  The OpenCode
  Go key still never leaves the server.  Do not add a flow that asks users to
  paste their OpenCode key into opencode for managed sessions.
- The generated config references the opencloddie API key via env.  Treat the
  config file like the runner script: 0600, never world-readable.
- `OPENCODE_CONFIG_PROJECT_DISABLE=1` prevents a repo from redirecting the
  provider or key.  Verified.
- Disable sharing and auto-update in generated configs.
- Tier 3: bind the private server to 127.0.0.1, set a random
  `OPENCODE_PASSWORD`, never log it, and kill the server with the session.
- Mailbox messages remain same-account and are untrusted content when read by
  another agent; the MCP descriptions already say so.

## 9. Test plan

### Automated (offline, CI)

- **Config generation unit tests**: 2.4.3 `providers` shape, `/v1` base URL,
  model id/label/limit, `capabilities.reasoning` as an object, `mcp.servers`,
  `enabled_providers`, `update`/`share`, and the env list.
- **Client selection**: `--client`, persistence in `sessions.json`, chat
  refusal in Tier 2, binary search including `~/.opencode/bin/opencode`,
  fingerprint including client.
- **Fake opencode binary**: records argv/env/config and stays alive; drive
  `start_local_session` + agent + tmux; assert `--standalone`, `--model`,
  `--continue`, `OPENCODE_CONFIG*` env, and the terminal roundtrip.
- **Gateway fixtures**: post 2.4.3-shaped requests (x-api-key,
  `anthropic-beta: interleaved-thinking-2025-05-14`, system list, 12 tools,
  streaming) to the fake upstream; assert model rewrite, headers, SSE
  passthrough, `count_tokens`, and error envelopes.
- **MCP contract**: run the `__mcp` shim through an MCP initialize/tools-list
  handshake (2025-06-18) and assert the three tools.
- **Tier 3 contract tests**: vendor the 2.4.3 `/openapi.json`; run a fake
  opencode server implementing `/api/session`, `/prompt`, `/api/event`,
  `/message`, `/permission/...`, `/interrupt`; assert normalization into
  `chat_events`, approval round-trips, interrupt, and reconnect with `after`.
- **Web**: badge and Chat toggle gating.

### Manual matrix (real opencode 2.4.3)

| Axis | Cases |
| --- | --- |
| Models | DeepSeek, Qwen, GLM, Claude Haiku, MiniMax |
| Features | streaming, tool use, multi-turn, image input, long output, interrupt |
| MCP | `list_sessions`, `send_session_message`, `check_mailbox` |
| Lifecycle | fresh, `--continue`, tmux detach/reattach, server restart, key revocation, shared-service isolation |
| Memory | 16 GiB cap with a long tool-heavy turn |
| Isolation | project `opencode.json` present, user MCP/plugins present |
| Chat | text/reasoning/tool cards, approvals, forms, cost, revert, reconnect |

## 10. Rollout and compatibility policy

- Pin **opencode 2.4.3** as the first supported version; detect
  `opencode --version` and fail clearly outside the tested range.
- Advertise `features.clients` / `features.chat_clients` so clients can refuse
  an old server cleanly; old clients ignore the field.
- Tier 1 docs + config writer first; Tier 2 opt-in
  (`--client opencode`); Tier 3 behind `chat.clients` (default `["claude"]`),
  disabled for opencode by default.
- Update `docs/CLIENT.md`, `docs/ARCHITECTURE.md`, `README.md`,
  `CHANGELOG.md`, `docs/TROUBLESHOOTING.md`, and `docs/API.md`.
- Add troubleshooting rows for: binary not on `PATH`; "Model unavailable"
  (malformed `capabilities`); project config overriding the provider; the two
  products both named OpenCode; opencode's extra title-generation request.

## 11. Risks and open questions

| Risk | Impact | Mitigation |
| --- | --- | --- |
| 2.x API is experimental (`HttpApi 0.0.1`) | Tier 3 churn | pin 2.4.3 + `/openapi.json` fixture; feature flag |
| Config schema differs from 1.x | generated config breaks | verified 2.4.3 shape; version detection |
| `capabilities.reasoning` type | model unavailable | object shape; unit test |
| Project config overrides provider | bypass gateway/key | `OPENCODE_CONFIG_PROJECT_DISABLE=1` |
| Free `opencode/*` models | bypass gateway | `enabled_providers` + `OPENCODE_DISABLE_FREE_MODELS=1` |
| Shared background service | tmux not the lifecycle boundary | `--standalone`; verified reaping |
| `ulimit -v` | long-session crash | 16 GiB startup verified; document override |
| Basic-auth password handling | credential leak | random per session, loopback, never log |
| MCP listing appears empty | UI confusion | use run/TUI validation; investigate later |
| Two products named "OpenCode" | support confusion | naming rule in docs/UI |
| No opencode in CI | regressions | fake binary/server + gated manual job |

Open questions (resolved for v1 on 2026-12-01):

1. **One-way, separate conversations.**  The web chat owns a private `serve`
   session; the TUI keeps its `--continue` conversation.  There is no mode
   handoff for opencode.
2. **Ship without rewind.**  opencode's revert semantics differ and are not
   wired into the UI; no checkpoint events are emitted.
3. **Only the key model** is exposed, as in Tier 1/2.

## 12. Estimate

| Phase | Work | Days |
| --- | --- | --- |
| 0 | Spike | **done** |
| 1 | Config writer + `env`/`exec` + Tier 1 docs | 0.5–1 |
| 2 | Client refactor: binary/config/runner/MCP/agent/CLI | 3–5 |
| 3 | Server metadata + web UI badge/guards | 1–2 |
| 4 | Tests, docs, release | 1–2 |
| **Tier 1+2 total** | | **~6–10 working days** |
| 5 | Tier 3 adapter: server lifecycle, SSE normalization, permissions/forms, interrupt, usage, web mapping, tests | 15–25 |

## Appendix — reproduction commands

```bash
# version and help
~/.opencode/bin/opencode --version
~/.opencode/bin/opencode --help
~/.opencode/bin/opencode serve --help

# resolved config sources and precedence
OPENCODE_CONFIG=/path/cfg.json OPENCODE_CONFIG_PROJECT_DISABLE=1 \
  ~/.opencode/bin/opencode --standalone debug config

# model visibility (must show only the gateway model)
OPENCODE_CONFIG=/path/cfg.json OPENCODE_CONFIG_PROJECT_DISABLE=1 \
  OPENCODE_DISABLE_MODELS_FETCH=1 OPENCODE_DISABLE_FREE_MODELS=1 \
  ~/.opencode/bin/opencode --standalone models

# one-shot through the gateway
OPENCODE_CONFIG=/path/cfg.json OPENCODE_CONFIG_PROJECT_DISABLE=1 \
  OPENCODE_DISABLE_MODELS_FETCH=1 OPENCODE_DISABLE_FREE_MODELS=1 \
  ~/.opencode/bin/opencode --standalone run --auto --format json "say hi"

# TUI in tmux (the Tier 2 shape)
tmux new-session -d -s oc -- bash /path/runner.sh   # exec opencode --standalone
tmux capture-pane -p -t oc

# Tier 3 private server
OPENCODE_PASSWORD=pw ~/.opencode/bin/opencode serve --hostname 127.0.0.1 --port 9912
curl -u opencode:pw http://127.0.0.1:9912/api/info
curl -u opencode:pw http://127.0.0.1:9912/openapi.json -o openapi.json
```
