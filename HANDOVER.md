# opencloddie handover — 2026-11-30

This is the working handover for the current chat session. Read this before
clearing context. It records the current deployment, what was built and fixed,
the traps we hit, and the next steps.

## Current state

- **Production**: https://oc.dustify.com, container `opencloddie-opencloddie-1`,
  image `r.dustify.com/opencloddie:latest` (the 0.6.18 image
  `56ee0deb`), healthy (`/healthz` → `{"ok":true,"version":"0.6.18","mode":"web"}`).
- **Source**: `~/src/opencloddie`, branch `main` (release commit `382e40f`,
  `release: opencloddie 0.6.18`; docs follow-ups on top), tag `v0.6.18` on both
  remotes (`origin` Gitea and `github`).
- **Working tree**: clean.
- **Release**: GitHub Release `v0.6.18` published with client, wheel and sdist;
  GHCR multi-arch (amd64/arm64) image published; Release, CI and CodeQL green.
- **Compose**: `~/compose/opencloddie/compose.yml` is pinned to
  `r.dustify.com/opencloddie:latest`. Deploys retag `:latest` to the newly built
  image and recreate; the compose file does not need editing per release.
- **Local client**: `~/.local/bin/opencloddie` is 0.6.18. The running chat
  runner is still the 0.6.15 process until it restarts; the 0.6.18 changes are
  web-only and live already, while the 0.6.17 per-turn cost and `ctx` fixes
  still need a runner restart for this session.
- **Session**: the current chat session; cwd `~/src/opencloddie`. Current mode
  is **chat**; chat history is preserved in the hub and permission mode is
  `auto`.

## 0.6.17 — 2026-11-30

Two chat fixes were released in 0.6.17 and deployed. They touch:

- `opencloddie/web/chat.js`
- `opencloddie/web/chat.css`
- `opencloddie/web/chat-render.js`
- `opencloddie/client/opencloddie`
- `docs/CHAT-PROTOCOL.md` (result payload)
- `CHANGELOG.md` (Unreleased → Fixed)

### 1. CLI status rows are a live-only indicator

The symptom was a dashed `requesting` pill whose dot kept pulsing after the
turn finished, and old copies of it remained in the transcript (and returned
pulsing after reload).

Root cause: the CLI's `system/status` message is forwarded as a durable
`status` event and persisted in the JSONL log; the web appended every
non-`idle` status as a new row, and `.chat-status-row.is-status` has an
infinite `chat-pulse` animation. Nothing removed the row on completion.

Fix:

- `showLiveStatus()` keeps exactly one `.chat-status-row.is-status.is-live`
  row, updates its text in place, and moves it to the bottom.
- `clearLiveStatus()` removes it on `result`, `error`, a terminal
  (`idle`/`offline`/`error`) `state` frame, and `hello` when the turn already
  finished.
- Historical/replayed `status` events are skipped, so old pulsing rows do not
  come back.
- Durable informational rows (rate limit, compaction boundary, unsupported
  block) now use `kind: 'notice'`; their dot does not pulse. Handoff/rewind
  rows are unchanged.

### 2. “Turn complete” cost is the turn's cost, not the session total

The screenshot showed `$23.40 · 2,838 in · 1,791 out`. The token counts were
per-turn, but the cost was the CLI's cumulative session estimate.

Confirmed from the Claude Code 2.1.332 binary's embedded schema:

- `result.total_cost_usd` — *"Cumulative estimated cost in USD for this
  query() call … cumulative across turns in streaming-input sessions"*.
- `result.usage` — per-turn, main-agent-loop only.
- `result.model_usage_since_last_result` — per-result delta, keyed by model,
  each entry has `costUSD`. This is the correct per-turn cost.

Fix:

- `ChatRunner._on_result` forwards `model_usage_since_last_result`.
- `resultRow()` sums the entries' `costUSD` and uses that for the $ meta.
- Old stored events without the field show no turn cost rather than the
  session total.
- The header still shows the cumulative session cost, now with the tooltip
  “Estimated total cost for this session”.
- Caveat: for non-Anthropic gateway model IDs (`deepseek-v4.1-flash`,
  `qwen3.8-flash`, `glm-5.3-flash`, …) the CLI has no price row
  (`costBasis: "unknown"`) and guesses a default rate, so even per-turn costs
  are estimates there.

### Verification / state

- Full suite: **152 passed, 2 skipped** (94s) after these changes.
- `python3 -m py_compile opencloddie/client/opencloddie` passes.
- No node/deno/bun runtime in this environment, so the JS/UI behaviour was
  **not browser-tested**.
- Working tree was committed as `655b623`, tagged `v0.6.17`, pushed to both
  remotes, and deployed; production reports **0.6.17**.

## 0.6.18 — 2026-11-30

Release commit `382e40f`, tag `v0.6.18`; web-only changes:

- **Header activity badge** next to the model shows active subagent
  count/labels (including subagent output whose parent Task card is outside the
  loaded page) or the running tool (`tool: Bash`).  It clears on tool/turn
  completion, error, idle, new turn, handover and `/clear`, and survives session
  tab switches.
- **Timeline rows keep their height**: `.chat-timeline > * { flex: 0 0 auto; }`
  stops tall subagent/nested blocks from squeezing overflow-hidden cards into
  thin strips.
- **Orphan tool results** (subagent output whose parent tool card is outside the
  page) are real `<details open>` cards with a working summary, not unclickable
  thin divs.

Verification: 152 tests; production 0.6.18 healthy; the live session snapshot at
390×844 showed the activity badge, an orphan result as a 85 px open details row,
zero thin timeline children, no header/page overflow and no page errors.  The
release, CI and CodeQL workflows are green; GitHub Release and GHCR multi-arch
assets are published.

## Important: the “handover” mix-up

“Handover” was interpreted as the project's chat↔TUI mode handoff, and a
detached job ran:

```
POST /api/sessions/<session-id>/chat/mode
{"mode":"tui","force":true}
```

That switched the session from chat to the terminal at 19:43 UTC. It was then
switched back to chat. Nothing was lost: the same Claude conversation was
resumed throughout. The intended meaning was this written handover document.
Log: `/tmp/oc-handover-tui.log`. This document was included in the 0.6.13
release and refreshed through 0.6.18 on `main`.

If you want the web chat back, use the **Chat** toggle in the web UI, or call
the same endpoint with `{"mode":"chat","force":true}` (headers:
`Remote-User: <user>` and `X-OpenCloddie-Client: web`). Do not repeat the
chat→TUI call unless you actually want the terminal.

## What shipped in 0.6.6 – 0.6.18

The work in this session was the native web chat UI and its reliability.

- **0.6.6** — Reload no longer scrolls to an old resolved approval; pending
  badge clears on resolve/expiry; default `chat.permission_timeout_seconds`
  raised 300 → 3600 (hub and client fallback).
- **0.6.7** — The “N pending” chip always opens the approval modal (Allow
  once / Deny, AskUserQuestion and plan forms), instead of only flashing the
  inline card; live permissions reveal their action row.
- **0.6.8** — Refresh rollback fixed. The chat WebSocket `hello` replay was
  sending an older page of events, which the client appended below the newest
  messages. Replay events with `seq <= snapshot.last_seq` are now ignored;
  snapshot rendering catches per-event failures; `loadOlder` prepends via a
  DocumentFragment; auto-paging requires a real reader gesture; reload/scroll
  restoration re-pins. Inline approvals are reconciled over REST. Added the
  “↑ Your last message” jump.
- **0.6.9** — Duplicate/lost streamed text fixed for the CLI's real order
  (stream-level `message_stop` arrives before the durable assistant blocks):
  the stream group stays migratable and only groups with final blocks are
  finalized; interrupted turns keep their partial text. Search/scroll jumps
  set `userScrolled`.
- **0.6.10** — REST pending reconciliation is bounded to ids captured before
  the request, so a live approval created during the fetch is not killed; a
  resolved-id map keeps dead cards from reviving or counting as pending.
- **0.6.11** — Internal harness/subagent instructions (for example
  `[handback-send-enforce] ...`, `[subagent-handback]`, `[task-notification]`)
  are filtered out of user bubbles, checkpoints, the last-user target and the
  jump; the client runner also stops persisting them. Real user messages that
  merely quote the prefix are not filtered (only leading prefixes match).
- **0.6.12** — Jump controls moved from the floating layer into the chat
  header's right side, after status/metrics/“Clear history”: **↑ Last msg** and
  **↓ Latest**. They keep conditional visibility and cannot overlap the
  composer.
- **0.6.13** — Duplicate assistant text fixed for the CLI reporting final
  blocks with `block_index: 0` while deltas use the real content index: the
  UI consumes the oldest unconsumed stream of the same kind, and the runner
  tracks per-message block indices. Mobile image attachments fixed by
  snapshotting the selected `FileList` before clearing the input (it was
  live and became empty).
- **0.6.14** — Flaky kill E2E fixed: `Pty.close()` closed the PTY master twice
  and could close an fd reused by the concurrent `tmux kill-session`
  subprocess (EBADF), so the agent exited while tmux survived. Close is now
  idempotent with fd locking, and `tmux_kill` retries and verifies. Duplicate
  assistant text is suppressed on three paths (repeated final block, visible
  duplicate stream, and the “Turn complete” row repeating the final message).
  Empty assistant groups and orphan subagent containers are pruned, which
  removes the thin empty strip left after a result when subagent output's
  parent Agent card is outside the loaded history. Chat code is collapsed by
  default behind an expandable “language · N lines” header.
- **0.6.15** — Per-session memory cap. The generated pane runner sets
  `ulimit -v` (default 16384 MiB, `memory_limit_mb` /
  `OPENCLODDIE_MEMORY_LIMIT_MB`, `0` disables) so Claude and every tool it
  spawns fail with `MemoryError` instead of exhausting the host. Motivated by
  a 2026-11-28 host OOM in another session: a subagent Python `walk()` without a visited set
  grew to ~118 GB and the kernel OOM tore down the whole `tmux-spawn` scope.
  The runner marker is v3; existing sessions upgrade once on the next
  `opencloddie run` (the session is recreated and Claude resumes).
- **0.6.16** — Permission and metric defaults. `chat.permission_mode` now
  defaults to `auto` (empty still defers to Claude Code's
  `permissions.defaultMode`). The chat header's `ctx` metric now uses the latest
  main-agent per-response usage instead of the cumulative `result.usage` that
  could show millions of tokens; subagent responses are ignored and `/clear`
  resets it. Client-side, so a runner restart is needed to pick it up.
- **0.6.17** — Chat status rows are a live-only indicator: one row updated in
  place, cleared on `result`/`error`/idle; replayed statuses do not resurrect
  old pulsing rows; informational rows (rate limits, compaction, unsupported
  blocks) no longer pulse. “Turn complete” now shows the turn's own cost summed
  from the CLI's per-result `model_usage_since_last_result` instead of the
  cumulative session `total_cost_usd`; the header session total is labelled as
  such. The runner forwards the new field, so a runner restart is needed for
  the cost change; the status-row change is web-only and live immediately.
- **0.6.18** — Header activity badge (active subagent count/labels or running
  tool) next to the model; transcript rows no longer flex-shrink into thin
  strips when tall subagent/nested blocks are present; orphan tool results are
  expandable `<details open>` cards instead of unclickable thin divs.  Web-only,
  so live without a runner restart.

## Key files

- `opencloddie/web/chat.js` — ChatView controller: event application, scroll
  pinning, approvals, pending reconciliation, jump controls, session cache.
- `opencloddie/web/chat-render.js` — Markdown, tool cards, permission cards,
  question forms, diffs.
- `opencloddie/web/app.js` — app shell, tabs, topbar, session list, modals.
- `opencloddie/web/index.html`, `chat.css`, `style.css`.
- `opencloddie/chat.py` — hub chat broker: event seq/dedupe, permissions,
  approvals, mode handoff, retention.
- `opencloddie/httpd.py` — web/API listeners, auth/CSRF, chat routes.
- `opencloddie/client/opencloddie` — tmux runner, `__chat`, `__agent`, mode
  supervisor, permission MCP shim, internal-message filter.
- `opencloddie/db.py` — schema v4 (`chat_events`, `chat_permissions`,
  `chat_state`, `chat_inputs`, ...).
- `tests/` — `test_chat_db.py`, `test_chat_broker.py`, `test_chat_web.py`,
  `test_chat_client_e2e.py`, `test_agent_e2e.py`, `fake_chat_claude.py`,
  `harness.py`.

## How to run / verify

```
cd ~/src/opencloddie
./scripts/test.sh              # 152 tests, 2 skipped; ~95s
# known flaky: test_terminal_roundtrip_and_kill (tmux teardown); rerun first
```

Production deploy (web change):

```
cd ~/src/opencloddie
docker build -f deploy/Dockerfile \
  -t r.dustify.com/opencloddie:latest \
  -t r.dustify.com/opencloddie:<version> .
# compose pins :latest, so no compose edit; recreate to pick up the new image
docker compose -f ~/compose/opencloddie/compose.yml up -d --force-recreate
curl -s http://<container-ip>:8787/healthz
curl -fsSL -H 'Remote-User: <user>' \
  http://<container-ip>:8787/install/opencloddie \
  -o ~/.local/bin/opencloddie && chmod +x ~/.local/bin/opencloddie
```

The compose pin is `:latest`; each deploy must retag `:latest` to the image
just built (and keep the version tag), then recreate. Do not pin compose to a
version or commit id.

Release: bump `opencloddie/__init__.py` and the client `VERSION`, add a
CHANGELOG entry, run the tests, commit, tag `vX.Y.Z`, push to both remotes. The
GitHub Release workflow runs on the tag and publishes GHCR + assets. See
`docs/RELEASE.md`.

## Known issues / next steps

- **Remote sessions after a container recreation**: sessions whose agents run on
  other hosts may be absent from the hub until those agents reconnect or are
  restarted.  Their stored histories and Claude transcripts are unaffected;
  check the live session list rather than treating absence as data loss.
- **Runner restart pending**: production and the local client are 0.6.18, but
  this session's chat runner is still the 0.6.15 process.  The 0.6.18 UI changes
  are live already; restart it with the controlled upgrade (delete both
  `~/.cache/opencloddie/runner-<sid>.sh` and
  `~/.local/state/opencloddie/runner-<sid>.sh`, then `opencloddie run --name ...
  --chat --no-attach`) to also gain the 0.6.17 `model_usage_since_last_result`
  and `ctx` fixes.  The session hosting this chat cannot restart itself
  in-turn; use a detached job or wait for the next natural restart.
- **Cost estimate for gateway models**: the CLI's price table covers Anthropic
  models. Custom gateway model IDs are priced as `costBasis: "unknown"` (a
  guess), so treat per-turn $ as indicative for those models.
- **Client versions**: the local client binary is 0.6.18 and production serves
  0.6.18, but the running chat runner is still the 0.6.15 process until it
  restarts, so the `ctx` and per-turn cost fixes are not visible in this session
  yet.  The 0.6.18 web fixes are live regardless.  Restart the session with
  `opencloddie run` to pick up the client-side 0.6.17 fixes; other sessions are
  out of scope for this handover.
- **Session memory cap**: default 16384 MiB, set `memory_limit_mb` in the
  client config or `OPENCLODDIE_MEMORY_LIMIT_MB`, `0` disables. Existing
  sessions pick it up on the next `opencloddie run` (runner v3 upgrade recreates
  the session and resumes Claude). `opencloddie exec` is not capped.
- **Host OOM hardening not applied**: a 2026-11-28 host OOM in another session
  was caused by a subagent Python script (no visited set) inside a `tmux-spawn-*.scope` with
  systemd's default `OOMPolicy=stop`. opencloddie was collateral. Setting
  `DefaultOOMPolicy=continue`/`MemoryMax` on the host scope was explicitly
  deferred; see `docs/TROUBLESHOOTING.md` § Host memory / runaway sessions.
- **Kill E2E**: the former flake (`test_terminal_roundtrip_and_kill`, tmux
  surviving the API kill) is fixed in 0.6.14: `Pty.close()` is idempotent and
  `tmux_kill` verifies with a retry. Re-run the loop if it ever flakes again.
- **Old internal message rows**: the UI hides internal instructions, but rows
  such as seq 43121 remain in the DB. Clearing chat history (in chat mode) or
  the `/clear` boundary removes them from the visible transcript.
- **Mode**: the current session is in **chat**. To use the TUI, use the
  Terminal toggle or `POST /chat/mode` with `{"mode":"tui","force":true}`.
- **Permissions**: chat is in `auto` mode. The TUI may use its own Claude
  permission settings.

## Where else to look

- `~/.claude/projects/-home-user-src-opencloddie/memory/MEMORY.md`
- `~/.claude/projects/-home-user-src-opencloddie/memory/opencloddie-production.md`
  (deploy history, release tags, current production notes)
- `CHANGELOG.md` (0.6.0–0.6.18 plus the Unreleased section)
- `docs/ARCHITECTURE.md`, `docs/API.md`, `docs/CLIENT.md`,
  `docs/CHAT-PROTOCOL.md`, `docs/TROUBLESHOOTING.md`, `docs/RELEASE.md`

## Verification snapshot

- Production `0.6.18` healthy (`/healthz` → `{"ok":true,"version":"0.6.18",
  "mode":"web"}`); served `chat.js` contains the activity tracking
  (`activeSubagents`/`chat-activity`), `chat.css` contains the non-shrinking
  timeline rule, `chat-render.js` renders orphan tool results as details, and
  `/install/opencloddie` serves a 0.6.18 client.
- Full suite: 152 passed, 2 skipped. Release, CI and CodeQL green for
  `v0.6.18`; GitHub Release has client, wheel and sdist; GHCR multi-arch
  (amd64/arm64) image published.
- Browser-verified with the deployed 0.6.18 assets at 390×844 against the live
  session snapshot: activity badge present, orphan tool result rendered as an
  85 px open details row, no thin timeline children, no header/page overflow,
  no page errors.  (The session's 16 GiB memory cap makes in-process Chromium
  trap, so QA ran through a transient user service.)
- Kill E2E: `test_terminal_roundtrip_and_kill` passed 60 consecutive local
  runs after the 0.6.14 fix (it used to fail within 2–6).
- Memory cap: generated runner is `bash -n` clean and contains
  `ulimit -v 16777216`; a 3 GB allocation under a 2 GB cap fails with
  `MemoryError`; Claude Code 2.1.332 runs under the 16 GB default.
- Container health (2026-11-30): `{"ok":true,"version":"0.6.18","mode":"web"}`;
  local client `~/.local/bin/opencloddie` is 0.6.18. The running chat runner is
  still the 0.6.15 process until it restarts.
