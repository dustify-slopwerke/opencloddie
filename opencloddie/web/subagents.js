/* Subagent board for the structured chat view.
 *
 * The hub projects subagents from the durable event stream; this module owns
 * the presentation: a main conversation plus a rail of subagent boxes on
 * desktop, and a list/detail sheet at narrow widths.  Each box lazily loads
 * its own transcript so concurrent subagents stay independent.
 */
(() => {
  'use strict';

  const STORAGE_OPEN = 'opencloddie.subagents.open';
  const MAX_LIVE_TILES = 4;
  const INTERNAL_PREFIXES = [
    '[handback-send-enforce]',
    '[subagent-handback]',
    '[task-notification]',
  ];
  const BUSY_STATUSES = new Set([
    'thinking', 'working', 'running', 'streaming', 'tool', 'tool_use',
    'compacting', 'retrying', 'busy', 'waiting', 'waiting_permission',
    'starting', 'restarting', 'interrupting',
  ]);

  const state = {
    inited: false,
    deps: null,
    sessionId: null,
    session: null,
    chat: null,
    records: new Map(),
    tiles: new Map(),
    inline: new Map(),
    selectedId: '',
    focusedId: '',
    mobileDetail: false,
    narrow: false,
    open: false,
    openPref: true,
    loaded: false,
    loading: false,
    error: '',
    requestSeq: 0,
    tick: null,
    reloadTimer: null,
    panel: null,
    head: null,
    list: null,
    empty: null,
    back: null,
    close: null,
    title: null,
    count: null,
  };

  function safeGet(key) {
    try { return window.localStorage.getItem(key); } catch (_) { return null; }
  }

  function safeSet(key, value) {
    try { window.localStorage.setItem(key, value); } catch (_) { /* ignore */ }
  }

  function short(value, limit) {
    const text = String(value || '').replace(/\s+/g, ' ').trim();
    const max = Number(limit) || 48;
    return text.length > max ? `${text.slice(0, max - 1)}…` : text;
  }

  function isTaskTool(name) {
    return /^(Agent|Task)$/i.test(String(name || ''));
  }

  function isBusyStatus(status) {
    return BUSY_STATUSES.has(String(status || ''));
  }

  function elapsedText(record) {
    const start = Date.parse(record && record.started_at);
    if (!Number.isFinite(start)) return '';
    const end = record.finished_at ? Date.parse(record.finished_at) : Date.now();
    const seconds = Math.max(0, Math.floor(((Number.isFinite(end) ? end : Date.now()) - start) / 1000));
    if (seconds < 60) return `${seconds}s`;
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes}m ${String(seconds % 60).padStart(2, '0')}s`;
    return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`;
  }

  function statusLabel(status) {
    return {
      running: 'running',
      done: 'done',
      error: 'error',
      interrupted: 'stopped',
    }[status] || status || 'subagent';
  }

  function recordName(data, type, tool, id) {
    return short(
      data.description || data.name || type || tool || `Subagent ${String(id || '').slice(-8)}`,
      80,
    );
  }

  function normalizeServerRecord(raw) {
    const data = raw && typeof raw === 'object' ? raw : {};
    const id = String(data.id || '');
    if (!id) return null;
    return {
      id,
      parent_id: String(data.parent_id || ''),
      name: short(data.name || data.type || `Subagent ${id.slice(-8)}`, 80),
      type: String(data.type || 'subagent'),
      tool: String(data.tool || ''),
      prompt: String(data.prompt || ''),
      status: String(data.status || 'running'),
      active: Boolean(data.active || data.status === 'running'),
      started_seq: Number(data.started_seq) || 0,
      started_at: String(data.started_at || ''),
      last_seq: Number(data.last_seq) || 0,
      last_at: String(data.last_at || ''),
      finished_seq: Number(data.finished_seq) || 0,
      finished_at: String(data.finished_at || ''),
      event_count: Number(data.event_count) || 0,
      turn_id: String(data.turn_id || ''),
      error: String(data.error || ''),
      localStartedAt: 0,
    };
  }

  function ensurePanel() {
    if (state.panel) return true;
    const panel = document.getElementById('chat-subagents');
    if (!panel) return false;
    state.panel = panel;
    state.back = state.deps.h('button', {
      class: 'chat-subagents-back',
      type: 'button',
      text: '‹',
      title: 'Back to subagents',
      'aria-label': 'Back to subagents',
      hidden: true,
      onclick: () => {
        state.mobileDetail = false;
        state.selectedId = '';
        render();
      },
    });
    state.title = state.deps.h('span', { class: 'chat-subagents-title', text: 'Subagents' });
    state.count = state.deps.h('span', { class: 'chat-subagents-count' });
    state.close = state.deps.h('button', {
      class: 'chat-subagents-close',
      type: 'button',
      text: '×',
      title: 'Close subagents',
      'aria-label': 'Close subagents',
      onclick: () => setOpen(false, true),
    });
    state.head = state.deps.h('div', { class: 'chat-subagents-head' },
      state.back,
      state.title,
      state.count,
      state.close);
    state.list = state.deps.h('div', { class: 'chat-subagents-list' });
    state.empty = state.deps.h('div', { class: 'chat-subagents-empty' });
    panel.append(state.head, state.list, state.empty);
    panel.dataset.ready = '1';
    panel.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        if (state.narrow && state.mobileDetail) {
          state.mobileDetail = false;
          state.selectedId = '';
          render();
        } else if (state.open) {
          setOpen(false, true);
        }
      }
    });
    return true;
  }

  function updateNarrow() {
    const media = window.matchMedia ? window.matchMedia('(max-width: 980px)') : null;
    const narrow = Boolean(media && media.matches);
    if (narrow === state.narrow) return;
    state.narrow = narrow;
    if (narrow) {
      state.focusedId = '';
      state.mobileDetail = false;
    }
    render();
  }

  function init(deps) {
    if (state.inited) return;
    if (!deps || typeof deps.h !== 'function' || typeof deps.api !== 'function') return;
    state.deps = deps;
    state.openPref = safeGet(STORAGE_OPEN) !== '0';
    updateNarrow();
    ensurePanel();
    if (window.matchMedia) {
      const media = window.matchMedia('(max-width: 980px)');
      if (typeof media.addEventListener === 'function') {
        media.addEventListener('change', updateNarrow);
      } else if (typeof media.addListener === 'function') {
        media.addListener(updateNarrow);
      }
    }
    state.inited = true;
  }

  /* ------------------------------------------------------------- lifecycle */
  function reset(keepSession) {
    state.requestSeq += 1;
    for (const tile of state.tiles.values()) tile.dispose();
    state.tiles.clear();
    state.records.clear();
    state.inline.clear();
    state.selectedId = '';
    state.focusedId = '';
    state.mobileDetail = false;
    state.loaded = false;
    state.loading = false;
    state.error = '';
    if (state.list) state.deps.clear(state.list);
    if (!keepSession) {
      state.sessionId = null;
      state.session = null;
      state.chat = null;
      state.open = false;
    }
    applyPanelVisibility();
    notify();
  }

  function resetForConversation() {
    reset(true);
    if (state.sessionId) loadList();
  }

  function show(sessionId, session) {
    if (!state.inited || !sessionId) return;
    const changed = state.sessionId !== sessionId;
    state.session = session || null;
    state.chat = session && session.chat ? session.chat : null;
    if (changed) {
      reset(true);
      state.sessionId = sessionId;
      loadList();
      return;
    }
    if (!state.loaded && !state.loading) loadList();
    applyPanelVisibility();
    if (state.loaded) render();
  }

  function hide() {
    if (state.panel) state.panel.hidden = true;
    if (state.tick) {
      clearInterval(state.tick);
      state.tick = null;
    }
  }

  function destroy() {
    reset(false);
    applyPanelVisibility();
  }

  /* --------------------------------------------------------------- network */
  function loadList() {
    if (!state.sessionId || !state.deps || typeof state.deps.api !== 'function') return;
    const sessionId = state.sessionId;
    const token = ++state.requestSeq;
    state.loading = true;
    state.error = '';
    state.deps.api(`/api/sessions/${encodeURIComponent(sessionId)}/chat/subagents`)
      .then((data) => {
        if (token !== state.requestSeq || state.sessionId !== sessionId) return;
        state.loading = false;
        state.loaded = true;
        mergeServerRecords(Array.isArray(data && data.subagents) ? data.subagents : []);
        notify();
      })
      .catch((error) => {
        if (token !== state.requestSeq || state.sessionId !== sessionId) return;
        state.loading = false;
        state.loaded = true;
        state.error = error && error.message ? String(error.message) : 'Could not load subagents';
        notify();
      });
  }

  function scheduleReload() {
    if (state.reloadTimer) return;
    state.reloadTimer = setTimeout(() => {
      state.reloadTimer = null;
      if (state.sessionId) loadList();
    }, 450);
  }

  function mergeServerRecords(list) {
    const incoming = new Map();
    for (const raw of list) {
      const record = normalizeServerRecord(raw);
      if (!record) continue;
      const local = state.records.get(record.id);
      if (local) {
        record.prompt = record.prompt || local.prompt || '';
        record.localStartedAt = local.localStartedAt || 0;
      }
      incoming.set(record.id, record);
    }
    // A live event can arrive between the snapshot and this request.  Keep a
    // just-started local record until the next projection includes it.
    const now = Date.now();
    for (const [id, local] of state.records) {
      if (incoming.has(id)) continue;
      if (local.status === 'running' && local.localStartedAt
        && now - local.localStartedAt < 15000) {
        incoming.set(id, local);
      }
    }
    for (const [id, tile] of Array.from(state.tiles)) {
      if (!incoming.has(id)) {
        tile.dispose();
        state.tiles.delete(id);
      }
    }
    state.records = incoming;
    if (state.selectedId && !state.records.has(state.selectedId)) {
      state.selectedId = '';
      state.mobileDetail = false;
    }
    if (state.focusedId && !state.records.has(state.focusedId)) {
      state.focusedId = '';
    }
    updateAllInline();
  }

  /* ---------------------------------------------------------------- records */
  function touch(id, event) {
    const record = state.records.get(id);
    if (!record) return;
    const seq = Number(event && event.seq) || 0;
    if (seq >= (Number(record.last_seq) || 0)) {
      record.last_seq = seq;
      record.last_at = (event && event.created_at) || record.last_at || '';
    }
    record.event_count = (Number(record.event_count) || 0) + 1;
    const tile = state.tiles.get(id);
    if (tile) tile.updateMeta(record);
  }

  function ensurePlaceholder(id, event) {
    const key = String(id || '');
    if (!key) return null;
    const existing = state.records.get(key);
    if (existing) return existing;
    const record = {
      id: key,
      parent_id: '',
      name: `Subagent ${key.slice(-8)}`,
      type: 'subagent',
      tool: '',
      prompt: '',
      status: 'running',
      active: true,
      started_seq: Number(event && event.seq) || 0,
      started_at: (event && event.created_at) || new Date().toISOString(),
      last_seq: Number(event && event.seq) || 0,
      last_at: (event && event.created_at) || '',
      finished_seq: 0,
      finished_at: '',
      event_count: 0,
      turn_id: '',
      error: '',
      localStartedAt: Date.now(),
    };
    state.records.set(key, record);
    scheduleReload();
    notify();
    return record;
  }

  function registerToolUse(id, name, input, options) {
    const key = String(id || '');
    if (!key) return null;
    const data = input && typeof input === 'object' ? input : {};
    const opts = options && typeof options === 'object' ? options : {};
    const type = String(data.subagent_type || data.subagentType
      || data.agent_type || data.agentType || name || 'subagent');
    const prompt = String(data.prompt || data.message || '');
    let record = state.records.get(key);
    if (!record) {
      record = {
        id: key,
        parent_id: String(opts.parentId || ''),
        name: recordName(data, type, name, key),
        type,
        tool: String(name || ''),
        prompt,
        status: 'running',
        active: true,
        started_seq: Number(opts.seq) || 0,
        started_at: String(opts.createdAt || '') || new Date().toISOString(),
        last_seq: Number(opts.seq) || 0,
        last_at: String(opts.createdAt || ''),
        finished_seq: 0,
        finished_at: '',
        event_count: 0,
        turn_id: String(opts.turnId || ''),
        error: '',
        localStartedAt: Date.now(),
      };
      state.records.set(key, record);
    } else {
      if (prompt) record.prompt = prompt;
      if (data.description || data.name || type) {
        record.name = recordName(data, type, name, key);
      }
      record.type = type || record.type;
      record.tool = String(name || record.tool || '');
      if (opts.parentId) record.parent_id = String(opts.parentId);
      record.localStartedAt = record.localStartedAt || Date.now();
    }
    const tile = state.tiles.get(key);
    if (tile) tile.update(record);
    updateInline(key);
    notify();
    scheduleReload();
    return record;
  }

  function setStatus(id, status, event) {
    const record = state.records.get(String(id || ''));
    if (!record) return false;
    if (record.status === status && status !== 'running') return false;
    record.status = status;
    record.active = status === 'running';
    if (status !== 'running') {
      record.finished_seq = Number(event && event.seq) || record.last_seq || 0;
      record.finished_at = (event && event.created_at) || new Date().toISOString();
    }
    const tile = state.tiles.get(record.id);
    if (tile) tile.update(record);
    updateInline(record.id);
    notify();
    return true;
  }

  function markTurnEnded() {
    let changed = false;
    for (const record of state.records.values()) {
      if (record.status !== 'running') continue;
      record.status = 'interrupted';
      record.active = false;
      record.finished_seq = record.last_seq || 0;
      record.finished_at = record.last_at || new Date().toISOString();
      const tile = state.tiles.get(record.id);
      if (tile) tile.update(record);
      updateInline(record.id);
      changed = true;
    }
    if (changed) notify();
  }

  function setChatState(chat) {
    state.chat = chat && typeof chat === 'object' ? chat : null;
    if (!state.chat) return;
    if (!isBusyStatus(state.chat.status)) markTurnEnded();
  }

  function event(event, opts) {
    if (!event || typeof event !== 'object' || !state.sessionId) return;
    const historical = Boolean(opts && opts.historical);
    const kind = String(event.kind || '');
    const payload = event.payload && typeof event.payload === 'object' ? event.payload : {};

    if (kind === 'conversation_reset') {
      // Snapshot replay can include an old boundary; the server already hides
      // pre-boundary events, so only a live reset should clear the board.
      if (!historical) resetForConversation();
      return;
    }

    const parentId = String(payload.parent_tool_use_id || '');
    const block = payload.block && typeof payload.block === 'object' ? payload.block : null;

    if (kind === 'assistant_block' && block
      && (block.type === 'tool_use' || block.type === 'server_tool_use')
      && isTaskTool(block.name)) {
      registerToolUse(block.id, block.name, block.input, {
        parentId,
        seq: event.seq,
        createdAt: event.created_at,
        turnId: event.turn_id,
      });
    }

    if (kind === 'tool_result') {
      const resultId = String(payload.tool_use_id || payload.id || '');
      if (resultId && state.records.has(resultId)) {
        setStatus(resultId, payload.is_error ? 'error' : 'done', event);
      }
    }

    if (parentId) {
      ensurePlaceholder(parentId, event);
      touch(parentId, event);
      const tile = state.tiles.get(parentId);
      if (tile) tile.applyEvent(event);
    }

    if (!historical && (kind === 'result' || kind === 'error')) {
      markTurnEnded();
    }
  }

  /* ---------------------------------------------------------------- inline */
  function inlineHeader(container, id) {
    let header = container.querySelector(':scope > .chat-subagent-inline');
    if (!header) {
      header = state.deps.h('div', { class: 'chat-subagent-inline' });
      header.dataset.subagentId = id;
      container.insertBefore(header, container.firstChild);
    }
    let set = state.inline.get(id);
    if (!set) {
      set = new Set();
      state.inline.set(id, set);
    }
    set.add(header);
    return header;
  }

  function renderInline(header, record) {
    if (!header || !record) return;
    state.deps.clear(header);
    const button = state.deps.h('button', {
      class: 'chat-subagent-open',
      type: 'button',
      text: 'Open',
      title: 'Open this subagent',
      onclick: (event) => {
        event.stopPropagation();
        openPanel(record.id);
      },
    });
    header.dataset.status = record.status || 'running';
    header.append(
      state.deps.h('span', {
        class: `chat-subagent-dot is-${record.status || 'running'}`,
      }),
      state.deps.h('span', { class: 'chat-subagent-inline-name', text: record.name || 'Subagent' }),
      state.deps.h('span', { class: 'chat-subagent-type', text: record.type || 'subagent' }),
      state.deps.h('span', { class: 'chat-subagent-inline-status', text: statusLabel(record.status) }),
      button,
    );
  }

  function updateInline(id) {
    const record = state.records.get(String(id || ''));
    const set = state.inline.get(String(id || ''));
    if (!record || !set) return;
    for (const header of Array.from(set)) {
      if (!header.isConnected) {
        set.delete(header);
        continue;
      }
      renderInline(header, record);
    }
    if (!set.size) state.inline.delete(String(id || ''));
  }

  function updateAllInline() {
    for (const id of Array.from(state.inline.keys())) updateInline(id);
  }

  // A session switch keeps the rendered timeline in ChatView's cache.  The
  // inline headers came back with that DOM, but the board's registry did not;
  // re-adopt them so names/status keep updating.
  function adoptInlineHeaders() {
    const tl = document.getElementById('chat-timeline');
    if (!tl) return;
    for (const header of tl.querySelectorAll('.chat-subagent-inline[data-subagent-id]')) {
      const id = String(header.dataset.subagentId || '');
      if (!id) continue;
      let set = state.inline.get(id);
      if (!set) {
        set = new Set();
        state.inline.set(id, set);
      }
      set.add(header);
      const record = state.records.get(id);
      if (record) renderInline(header, record);
    }
  }

  function decorate(container, id, hint) {
    if (!container || !id) return;
    let record = state.records.get(String(id));
    if (!record && hint) {
      record = registerToolUse(id, hint.name || 'Agent', {
        description: hint.description || hint.name || '',
        subagent_type: hint.type || '',
        prompt: hint.prompt || '',
      }, { parentId: hint.parentId || '' });
    }
    if (!record) record = ensurePlaceholder(id, { seq: 0, created_at: new Date().toISOString() });
    if (record) renderInline(inlineHeader(container, String(id)), record);
  }

  /* ------------------------------------------------------------------ tiles */
  function orderedRecords() {
    const values = Array.from(state.records.values());
    const active = values.filter((record) => record.status === 'running')
      .sort((a, b) => (a.started_seq || 0) - (b.started_seq || 0));
    const finished = values.filter((record) => record.status !== 'running')
      .sort((a, b) => {
        const left = a.finished_seq || a.started_seq || 0;
        const right = b.finished_seq || b.started_seq || 0;
        return left - right;
      });
    return active.concat(finished);
  }

  function createTile(record) {
    const id = record.id;
    const dot = state.deps.h('span', { class: 'chat-subagent-dot' });
    const name = state.deps.h('span', { class: 'chat-subagent-name' });
    const type = state.deps.h('span', { class: 'chat-subagent-type' });
    const meta = state.deps.h('span', { class: 'chat-subagent-meta' });
    const focus = state.deps.h('button', {
      class: 'chat-subagent-focus',
      type: 'button',
      text: '⤢',
      title: 'Focus this subagent',
      'aria-label': 'Focus this subagent',
      onclick: (event) => {
        event.stopPropagation();
        focusTile(id);
      },
    });
    const head = state.deps.h('div', {
      class: 'chat-subagent-head',
      role: 'button',
      tabindex: '0',
      'aria-expanded': 'false',
    }, dot, name, type, meta, focus);
    head.addEventListener('click', () => toggleTile(id));
    head.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        toggleTile(id);
      }
    });
    const promptHost = state.deps.h('div', { class: 'chat-subagent-prompt' });
    const olderHost = state.deps.h('div', { class: 'chat-subagent-older' });
    const content = state.deps.h('div', { class: 'chat-subagent-transcript' });
    const body = state.deps.h('div', { class: 'chat-subagent-body' },
      promptHost, olderHost, content);
    const el = state.deps.h('article', {
      class: 'chat-subagent-tile',
      'data-subagent-id': id,
    }, head, body);
    const tile = {
      id,
      record,
      el,
      head,
      dot,
      name,
      type,
      meta,
      focus,
      body,
      promptHost,
      olderHost,
      content,
      expanded: false,
      manual: false,
      transcript: null,
      update(next) {
        tile.record = next;
        if (tile.transcript) tile.transcript.record = next;
        el.dataset.status = next.status || 'running';
        el.classList.toggle('is-active', next.status === 'running');
        el.classList.toggle('is-done', next.status === 'done');
        el.classList.toggle('is-error', next.status === 'error');
        el.classList.toggle('is-stopped', next.status === 'interrupted');
        dot.className = `chat-subagent-dot is-${next.status || 'running'}`;
        name.textContent = next.name || 'Subagent';
        name.title = next.name || '';
        type.textContent = next.type || 'subagent';
        type.title = next.type || '';
        head.setAttribute('aria-label', `${next.name || 'Subagent'} — ${statusLabel(next.status)}`);
        tile.updateMeta(next);
        if (next.prompt && tile.transcript) tile.transcript.setPrompt(next.prompt);
      },
      updateMeta(next) {
        const parts = [statusLabel(next.status), elapsedText(next)];
        if (Number(next.event_count)) parts.push(`${next.event_count} events`);
        meta.textContent = parts.filter(Boolean).join(' · ');
        meta.title = next.error || '';
      },
      applyEvent(ev) {
        if (!tile.transcript) tile.transcript = createTranscript(tile);
        tile.transcript.entry(ev);
      },
      setExpanded(value) {
        tile.expanded = Boolean(value);
        const visible = state.narrow
          ? Boolean(state.mobileDetail && state.selectedId === id)
          : Boolean(!state.focusedId || state.focusedId === id) && tile.expanded;
        body.hidden = !visible;
        head.setAttribute('aria-expanded', visible ? 'true' : 'false');
        el.classList.toggle('is-expanded', visible);
        if (visible && tile.transcript && !tile.transcript.detailLoaded) {
          tile.transcript.ensureDetail();
        }
      },
      dispose() {
        if (tile.transcript) tile.transcript.dispose();
        el.remove();
      },
    };
    tile.transcript = createTranscript(tile);
    return tile;
  }

  function ensureTile(record) {
    let tile = state.tiles.get(record.id);
    if (!tile) {
      tile = createTile(record);
      state.tiles.set(record.id, tile);
    }
    tile.update(record);
    return tile;
  }

  function toggleTile(id) {
    if (state.narrow) {
      openPanel(id);
      return;
    }
    const tile = state.tiles.get(id);
    if (!tile) return;
    tile.manual = true;
    if (state.focusedId === id) {
      state.focusedId = '';
    }
    tile.expanded = !tile.expanded;
    render();
  }

  function focusTile(id) {
    if (state.narrow) {
      openPanel(id);
      return;
    }
    state.focusedId = state.focusedId === id ? '' : id;
    const tile = state.tiles.get(id);
    if (tile && state.focusedId) {
      tile.manual = true;
      tile.expanded = true;
      state.selectedId = id;
    }
    render();
  }

  /* --------------------------------------------------------------- panel */
  function applyPanelVisibility() {
    if (!state.panel) return;
    state.panel.hidden = !state.open;
    const pane = document.getElementById('chat-pane');
    if (pane) pane.classList.toggle('subagents-open', Boolean(state.open));
  }

  function setOpen(open, persist) {
    state.open = Boolean(open);
    if (!state.open) {
      state.focusedId = '';
      state.mobileDetail = false;
    }
    if (persist) {
      state.openPref = state.open;
      safeSet(STORAGE_OPEN, state.open ? '1' : '0');
    }
    applyPanelVisibility();
    if (state.open) render();
  }

  function openPanel(id) {
    if (!id || !state.records.has(String(id))) return;
    state.selectedId = String(id);
    if (state.narrow) state.mobileDetail = true;
    if (!state.open) {
      state.openPref = true;
      safeSet(STORAGE_OPEN, '1');
    }
    state.open = true;
    const tile = state.tiles.get(String(id));
    if (tile && !state.narrow) {
      tile.manual = true;
      tile.expanded = true;
    }
    applyPanelVisibility();
    render();
    const opened = state.tiles.get(String(id));
    if (opened && !state.narrow) {
      opened.manual = true;
      opened.expanded = true;
      render();
    }
    requestAnimationFrame(() => {
      const tile = state.tiles.get(String(id));
      if (!tile) return;
      try { tile.el.scrollIntoView({ block: 'nearest' }); } catch (_) { /* ignore */ }
      tile.body.scrollTop = tile.body.scrollHeight;
    });
  }

  function togglePanel() {
    if (!state.records.size) return;
    setOpen(!state.open, true);
  }

  function countText() {
    const total = state.records.size;
    const active = Array.from(state.records.values()).filter((record) => record.status === 'running').length;
    if (!total) return '';
    if (active) return `${active} active · ${total} total`;
    return `${total} finished`;
  }

  function render() {
    if (!ensurePanel()) return;
    if (state.selectedId && !state.records.has(state.selectedId)) {
      state.selectedId = '';
      state.mobileDetail = false;
    }
    if (state.focusedId && !state.records.has(state.focusedId)) state.focusedId = '';
    if (!state.open && state.openPref && !state.narrow && state.records.size) state.open = true;
    if (state.open && !state.records.size && !state.loading) state.open = false;
    applyPanelVisibility();

    state.panel.classList.toggle('is-narrow', state.narrow);
    state.panel.classList.toggle('is-detail', Boolean(
      state.narrow && state.mobileDetail && state.selectedId
    ));
    state.panel.classList.toggle('is-focused', Boolean(state.focusedId && !state.narrow));
    state.back.hidden = !(state.narrow && state.mobileDetail);
    state.title.textContent = state.narrow && state.mobileDetail && state.selectedId
      ? 'Subagent'
      : 'Subagents';
    state.count.textContent = countText();
    state.empty.hidden = state.records.size > 0;
    if (!state.records.size) {
      state.empty.textContent = state.loading
        ? 'Loading subagents…'
        : (state.error || 'No subagents in this conversation yet.');
    }
    state.list.hidden = !state.records.size;

    const ordered = orderedRecords();
    // Top-level subagents own permanent boxes.  A nested subagent lives as an
    // inline row inside its parent and only gets a box when the reader opens
    // or focuses it.
    const visible = ordered.filter((record) => !record.parent_id
      || record.id === state.selectedId
      || record.id === state.focusedId);
    const visibleIds = new Set(visible.map((record) => record.id));
    for (const [id, tile] of Array.from(state.tiles)) {
      if (!visibleIds.has(id)) {
        tile.dispose();
        state.tiles.delete(id);
      }
    }
    let activeIndex = 0;
    for (const record of visible) {
      const tile = ensureTile(record);
      const isActive = record.status === 'running';
      const thisActiveIndex = isActive ? activeIndex++ : -1;
      if (!tile.manual) {
        tile.expanded = isActive && thisActiveIndex < MAX_LIVE_TILES;
      }
      state.list.append(tile.el);
      tile.el.classList.toggle('is-nested', Boolean(record.parent_id));
      tile.el.classList.toggle('is-selected', state.selectedId === record.id);
      tile.el.classList.toggle('is-focused', state.focusedId === record.id);
      tile.focus.textContent = state.focusedId === record.id ? '⤡' : '⤢';
      tile.focus.title = state.focusedId === record.id ? 'Leave focus' : 'Focus this subagent';
      tile.setExpanded(tile.expanded);
    }
    updateTick();
    updateAllInline();
  }

  function updateTick() {
    const active = Array.from(state.records.values()).some((record) => record.status === 'running');
    if (active && !state.tick) {
      state.tick = setInterval(() => {
        for (const record of state.records.values()) {
          if (record.status !== 'running') continue;
          const tile = state.tiles.get(record.id);
          if (tile) tile.updateMeta(record);
        }
      }, 1000);
    } else if (!active && state.tick) {
      clearInterval(state.tick);
      state.tick = null;
    }
  }

  function summary() {
    if (!state.sessionId || !state.records.size) return null;
    const all = Array.from(state.records.values());
    const active = all.filter((record) => record.status === 'running');
    if (active.length) {
      const names = active.map((record) => record.name).filter(Boolean);
      const text = active.length === 1
        ? (names[0] ? `subagent: ${short(names[0], 28)}` : '1 subagent')
        : `${active.length} subagents`;
      return {
        kind: 'is-agents',
        text,
        title: `Subagents running: ${names.join(', ') || `${active.length}`} — open the board`,
        clickable: true,
      };
    }
    return {
      kind: 'is-subagents',
      text: all.length === 1 ? '1 subagent' : `${all.length} subagents`,
      title: 'Open the subagent board',
      clickable: true,
    };
  }

  /* ------------------------------------------------------------- transcript */
  function internalContent(content) {
    const text = window.ChatRender && typeof window.ChatRender.contentText === 'function'
      ? window.ChatRender.contentText(content)
      : (typeof content === 'string' ? content : '');
    const trimmed = String(text || '').trim();
    return Boolean(trimmed) && INTERNAL_PREFIXES.some((prefix) => trimmed.startsWith(prefix));
  }

  function createTranscript(tile) {
    const transcript = {
      record: tile.record,
      entries: [],
      applied: new Set(),
      groups: new Map(),
      toolCards: new Map(),
      detailLoaded: false,
      loading: false,
      loadingOlder: false,
      hasMore: false,
      oldestSeq: 0,
      token: 0,
      promptShown: false,
      setPrompt(prompt) {
        const text = String(prompt || '');
        if (!text) return;
        if (transcript.record) transcript.record.prompt = text;
        state.deps.clear(tile.promptHost);
        const bubble = window.ChatRender.userBubble(text);
        bubble.classList.add('chat-subagent-prompt-bubble');
        tile.promptHost.append(bubble);
        tile.promptHost.hidden = false;
        transcript.promptShown = true;
      },
      entry(event) {
        if (!event || typeof event !== 'object') return;
        const seq = Number(event.seq) || 0;
        const eventId = event.event_id ? String(event.event_id) : '';
        if (seq && transcript.applied.has(`s:${seq}`)) return;
        if (eventId && transcript.applied.has(`e:${eventId}`)) return;
        if (seq) transcript.applied.add(`s:${seq}`);
        if (eventId) transcript.applied.add(`e:${eventId}`);
        transcript.entries.push(event);
        if (transcript.detailLoaded) {
          transcript.renderEvent(event);
          transcript.scrollIfPinned();
        } else if (tile.expanded) {
          transcript.ensureDetail();
        }
      },
      ensureDetail() {
        if (transcript.detailLoaded || transcript.loading || !state.sessionId) return;
        const sessionId = state.sessionId;
        const id = tile.record.id;
        const token = ++transcript.token;
        transcript.loading = true;
        if (!tile.content.childNodes.length) {
          tile.content.append(window.ChatRender.statusRow('Loading subagent…', { kind: 'loading' }));
        }
        state.deps.api(
          `/api/sessions/${encodeURIComponent(sessionId)}/chat/subagents/${encodeURIComponent(id)}?limit=500`,
        ).then((data) => {
          if (token !== transcript.token || state.sessionId !== sessionId) return;
          transcript.loading = false;
          transcript.detailLoaded = true;
          const sub = data && data.subagent && typeof data.subagent === 'object' ? data.subagent : null;
          if (sub) {
            Object.assign(transcript.record, normalizeServerRecord(sub) || {});
            if (sub.prompt) transcript.record.prompt = String(sub.prompt);
            tile.update(transcript.record);
            if (sub.prompt) transcript.setPrompt(sub.prompt);
          }
          const incoming = Array.isArray(data && data.events) ? data.events : [];
          transcript.mergeEntries(incoming);
          transcript.hasMore = Boolean(data && data.has_more);
          transcript.oldestSeq = Number(data && data.oldest_seq) || transcript.oldestSeq;
          transcript.renderAll(true);
          notify();
        }).catch((error) => {
          if (token !== transcript.token || state.sessionId !== sessionId) return;
          transcript.loading = false;
          state.deps.clear(tile.content);
          tile.content.append(window.ChatRender.errorRow({
            message: error && error.message ? error.message : 'Could not load subagent.',
          }, { title: 'Subagent transcript' }));
        });
      },
      mergeEntries(events) {
        const bySeq = new Map();
        for (const event of transcript.entries.concat(events)) {
          const seq = Number(event && event.seq) || 0;
          const key = seq ? `s:${seq}` : `e:${event && event.event_id}`;
          if (!key || key === 'e:undefined') continue;
          bySeq.set(key, event);
        }
        transcript.entries = Array.from(bySeq.values()).sort(
          (left, right) => (Number(left.seq) || 0) - (Number(right.seq) || 0),
        );
      },
      renderAll(initial) {
        const body = tile.body;
        const previousHeight = body.scrollHeight;
        const previousTop = body.scrollTop;
        state.deps.clear(tile.content);
        transcript.groups.clear();
        transcript.toolCards.clear();
        if (transcript.record.prompt) {
          transcript.setPrompt(transcript.record.prompt);
        } else {
          state.deps.clear(tile.promptHost);
          tile.promptHost.hidden = true;
          transcript.promptShown = false;
        }
        for (const event of transcript.entries) transcript.renderEvent(event);
        transcript.renderOlder();
        if (!transcript.entries.length && !transcript.loading) {
          tile.content.append(window.ChatRender.statusRow('No subagent output yet.', { kind: 'notice' }));
        }
        if (initial) {
          if (transcript.record.status === 'running') body.scrollTop = body.scrollHeight;
          else body.scrollTop = 0;
        } else {
          body.scrollTop = body.scrollHeight - previousHeight + previousTop;
        }
      },
      renderEvent(event) {
        if (!event || typeof event !== 'object') return;
        const payload = event.payload && typeof event.payload === 'object' ? event.payload : {};
        if (String(payload.parent_tool_use_id || '') !== String(tile.record.id)) return;
        const kind = String(event.kind || '');
        if (kind === 'assistant_block') {
          const block = payload.block && typeof payload.block === 'object' ? payload.block : null;
          if (!block) return;
          if (block.type === 'text') {
            const text = String(block.text || '');
            if (text) transcript.group(payload).body.append(window.ChatRender.textBlock(text));
            return;
          }
          if (block.type === 'thinking' || block.type === 'redacted_thinking') {
            const text = block.thinking || block.text
              || (block.type === 'redacted_thinking' ? '[redacted thinking]' : '');
            if (text) transcript.group(payload).body.append(window.ChatRender.thinkingBlock(String(text)));
            return;
          }
          if (block.type === 'image') {
            transcript.group(payload).body.append(window.ChatRender.imageBlock(block));
            return;
          }
          if (block.type === 'tool_use' || block.type === 'server_tool_use') {
            const id = String(block.id || block.tool_use_id || '');
            if (!id || transcript.toolCards.has(id)) return;
            const card = window.ChatRender.toolCard(block.name, block.input, id);
            transcript.toolCards.set(id, card);
            transcript.group(payload).body.append(card.el);
            if (isTaskTool(block.name)) {
              decorate(card.nested, id, {
                name: block.name,
                description: block.input && block.input.description,
                type: block.input && block.input.subagent_type,
                prompt: block.input && block.input.prompt,
                parentId: tile.record.id,
              });
              card.nested.hidden = false;
            }
            return;
          }
          return;
        }
        if (kind === 'user_message') {
          if (internalContent(payload.content)) return;
          const text = window.ChatRender.contentText(payload.content);
          if (!text) return;
          if (transcript.record.prompt && text.trim() === transcript.record.prompt.trim()) return;
          if (!transcript.record.prompt) {
            transcript.record.prompt = text;
            transcript.setPrompt(text);
            return;
          }
          tile.content.append(window.ChatRender.userBubble(text));
          return;
        }
        if (kind === 'tool_result') {
          const id = String(payload.tool_use_id || payload.id || '');
          const card = id ? transcript.toolCards.get(id) : null;
          if (card) card.setResult(payload);
          else tile.content.append(window.ChatRender.orphanToolResult(payload));
          return;
        }
        if (kind === 'error') {
          tile.content.append(window.ChatRender.errorRow(payload));
        }
      },
      group(payload) {
        const key = String(payload.message_id || payload.uuid || 'subagent');
        let group = transcript.groups.get(key);
        if (!group) {
          group = window.ChatRender.assistantGroup();
          transcript.groups.set(key, group);
          tile.content.append(group.el);
        }
        return group;
      },
      renderOlder() {
        state.deps.clear(tile.olderHost);
        if (!transcript.hasMore) return;
        const button = state.deps.h('button', {
          class: 'btn btn-ghost btn-sm',
          type: 'button',
          text: 'Load earlier',
          onclick: () => transcript.loadOlder(),
        });
        tile.olderHost.append(button);
      },
      loadOlder() {
        if (transcript.loadingOlder || !transcript.hasMore || !state.sessionId) return;
        const sessionId = state.sessionId;
        const id = tile.record.id;
        const before = transcript.oldestSeq;
        if (!before) return;
        transcript.loadingOlder = true;
        state.deps.api(
          `/api/sessions/${encodeURIComponent(sessionId)}/chat/subagents/${encodeURIComponent(id)}`
          + `?limit=500&before_seq=${before}`,
        ).then((data) => {
          if (state.sessionId !== sessionId) return;
          transcript.mergeEntries(Array.isArray(data && data.events) ? data.events : []);
          transcript.hasMore = Boolean(data && data.has_more);
          transcript.oldestSeq = Number(data && data.oldest_seq) || transcript.oldestSeq;
          transcript.renderAll(false);
        }).catch((error) => {
          if (state.deps.toast) {
            state.deps.toast(error && error.message ? error.message : 'Could not load earlier output', 'error');
          }
        }).finally(() => {
          transcript.loadingOlder = false;
        });
      },
      scrollIfPinned() {
        const body = tile.body;
        if (body.hidden) return;
        const near = body.scrollHeight - body.scrollTop - body.clientHeight < 120;
        if (near) body.scrollTop = body.scrollHeight;
      },
      dispose() {
        transcript.token += 1;
        transcript.entries = [];
        transcript.applied.clear();
        transcript.groups.clear();
        transcript.toolCards.clear();
      },
    };
    return transcript;
  }

  /* --------------------------------------------------------------- notify */
  function notify() {
    if (!state.inited) return;
    // Record/status changes must materialise a tile immediately; child text
    // events only call the lighter tile update path.
    render();
    if (state.deps && typeof state.deps.onSubagentsChanged === 'function') {
      state.deps.onSubagentsChanged();
    }
  }

  window.SubagentBoard = {
    init,
    show,
    hide,
    destroy,
    reset: resetForConversation,
    reload: loadList,
    event,
    setChatState,
    registerToolUse,
    decorate,
    adopt: adoptInlineHeaders,
    summary,
    isOpen: () => Boolean(state.open),
    toggle: togglePanel,
    open: openPanel,
    close: () => setOpen(false, true),
  };
})();
