/* Structured chat controller (window.ChatView).
 *
 * One WebSocket per visible chat session.  Events are rendered incrementally,
 * deduplicated by seq/event_id, and replayed from the last seen seq after a
 * reconnect.  Model output is only ever rendered through ChatRender.
 */
(() => {
  'use strict';

  const state = {
    inited: false,
    deps: null,
    cache: new Map(),
    sessionId: null,
    session: null,
    chat: null,
    pending: new Map(),
    permissionCards: new Map(),
    groups: new Map(),
    streams: new Map(),
    toolCards: new Map(),
    runningToolNames: new Map(),
    activeSubagents: new Map(),
    nestedContainers: new Map(),
    applied: new Set(),
    appliedIds: new Set(),
    optimistic: [],
    loading: false,
    loaded: false,
    visible: false,
    ws: null,
    wsGen: 0,
    connecting: false,
    connected: false,
    retries: 0,
    retryTimer: null,
    pingTimer: null,
    resyncSentAt: 0,
    readTimer: null,
    notifyTimer: null,
    tickTimer: null,
    lastSeq: 0,
    oldestSeq: 0,
    hasOlder: false,
    loadingOlder: false,
    replaying: false,
    lastMarkedRead: 0,
    pendingFetch: 0,
    resolvedPermissions: new Map(),
    userScrolled: false,
    streaming: false,
    pinned: true,
    scrollScheduled: false,
    programmaticScroll: false,
    programmaticTimer: null,
    composerScheduled: false,
    bound: false,
    lastErrorToast: 0,
    toolSeq: 0,
    runningTools: new Set(),
    attachments: [],
    attachSeq: 0,
    dragDepth: 0,
    suggestion: '',
    limits: { max_image_bytes: 5 * 1024 * 1024, max_input_images: 4 },
    search: {
      open: false, query: '', lastQuery: '', loading: false, results: null,
      error: '', hasMore: false, timer: null, token: 0,
      wrap: null, input: null, panel: null, head: null, note: null, list: null,
    },
    checkpoints: new Map(),
    lastUser: null,
    seqEls: new Map(),
    lastAssistantText: '',
    rewind: { busy: false, pending: false, timer: null, refreshTimer: null },
    macros: null,
    macrosLoading: null,
    macrosFailed: false,
    macroArmed: '',
  };

  const BUSY_STATUSES = new Set([
    'thinking', 'working', 'running', 'streaming', 'tool', 'tool_use',
    'compacting', 'retrying', 'busy', 'waiting', 'waiting_permission', 'starting',
  ]);
  const PERMISSION_MODES = ['', 'default', 'acceptEdits', 'plan', 'auto', 'dontAsk'];
  const PERMISSION_LABELS = { '': 'settings' };
  const CHAT_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp']);

  /* ---------------------------------------------------------------- shell */
  function init(deps) {
    state.deps = deps;
    if (window.ChatRender) window.ChatRender.init(deps);
    if (window.SubagentBoard) {
      window.SubagentBoard.init(Object.assign({}, deps, {
        onSubagentsChanged() {
          if (state.inited) renderHeader();
        },
      }));
    }
    if (deps && deps.chatConfig) applyChatLimits(deps.chatConfig);
    loadChatLimits();
    buildComposerExtras();
    buildSearchUI();
    bindOnce();
    state.inited = true;
  }

  function applyChatLimits(config) {
    if (!config || typeof config !== 'object') return;
    const perImage = Number(config.max_image_bytes);
    const count = Number(config.max_input_images);
    if (Number.isFinite(perImage) && perImage > 0) state.limits.max_image_bytes = perImage;
    if (Number.isFinite(count) && count >= 0) state.limits.max_input_images = Math.floor(count);
  }

  function loadChatLimits() {
    if (!state.deps) return;
    const configured = typeof state.deps.chatConfig === 'function'
      ? state.deps.chatConfig()
      : state.deps.chatConfig;
    if (configured) {
      applyChatLimits(configured);
      return;
    }
    if (typeof state.deps.api !== 'function') return;
    // The web listener's /api/me carries the configured image limits.
    state.deps.api('/api/me').then((data) => {
      applyChatLimits(data && data.chat);
    }).catch(() => { /* keep the documented defaults */ });
  }

  function node(id) {
    return document.getElementById(id);
  }

  function timeline() {
    return node('chat-timeline');
  }

  function isBusy() {
    if (state.streaming) return true;
    const status = (state.chat && state.chat.status) || '';
    return BUSY_STATUSES.has(status);
  }

  function uid() {
    try {
      if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return window.crypto.randomUUID();
      }
    } catch (_) { /* fall through */ }
    return `m_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
  }

  function modeOf(chat, session) {
    const value = chat || {};
    if (value.mode) return String(value.mode);
    if (session && session.chat && session.chat.mode) return String(session.chat.mode);
    return 'tui';
  }

  function normalizeChat(chat) {
    return Object.assign({}, chat && typeof chat === 'object' ? chat : {});
  }

  function setChat(next) {
    const previous = state.chat ? String(state.chat.mode || '') : '';
    state.chat = normalizeChat(next);
    const mode = String(state.chat.mode || '');
    if (previous && mode && previous !== mode && (mode === 'chat' || mode === 'tui')
      && state.sessionId && state.deps && typeof state.deps.onModeChange === 'function') {
      state.deps.onModeChange(state.sessionId, mode);
    }
  }

  /* --------------------------------------------------------------- public */
  function show(session) {
    if (!state.inited || !session || !session.id) return;
    const pane = node('chat-pane');
    if (pane) pane.hidden = false;
    state.visible = true;
    state.session = session;
    if (window.SubagentBoard) window.SubagentBoard.show(session.id, session);
    const same = state.sessionId === session.id;
    if (same) {
      renderHeader();
      syncComposer();
      if (!state.loaded && !state.loading) {
        loadSnapshot(session);
        return;
      }
      if (!state.loading && !state.ws && !state.connecting) connect(state.lastSeq);
      startTick();
      markReadSoon();
      return;
    }
    if (state.sessionId && state.loaded) saveSessionCache(state.sessionId);
    closeSocket();
    stopTimers();
    cancelRewind();
    resetAttachments();
    resetSearch();
    setSuggestion('');
    state.macroArmed = '';
    blankSessionState();
    state.sessionId = session.id;
    state.session = session;
    state.chat = session.chat ? normalizeChat(session.chat) : null;
    if (!restoreSessionCache(session)) {
      resetTimeline();
      renderHeader();
      syncComposer();
      loadSnapshot(session);
    }
  }

  function hide() {
    state.visible = false;
    if (window.SubagentBoard) window.SubagentBoard.hide();
    closeSocket();
    stopTick();
    if (state.readTimer) { clearTimeout(state.readTimer); state.readTimer = null; }
    if (state.notifyTimer) { clearTimeout(state.notifyTimer); state.notifyTimer = null; }
  }

  function destroy(sessionId) {
    if (state.sessionId !== sessionId) {
      const cached = state.cache.get(sessionId);
      if (cached) {
        disposeCached(cached);
        state.cache.delete(sessionId);
      }
      return;
    }
    state.cache.delete(sessionId);
    hide();
    cancelRewind();
    resetAttachments();
    resetSearch();
    setSuggestion('');
    resetTimeline();
    const emptyTimeline = timeline();
    if (emptyTimeline) state.deps.clear(emptyTimeline);
    if (window.SubagentBoard) window.SubagentBoard.destroy();
    state.sessionId = null;
    state.session = null;
    state.chat = null;
    state.lastSeq = 0;
    state.oldestSeq = 0;
    state.hasOlder = false;
    state.loadingOlder = false;
    state.lastMarkedRead = 0;
    state.optimistic = [];
    state.loading = false;
    const header = node('chat-status');
    if (header) state.deps.clear(header);
    syncComposer();
  }

  function clearHistory() {
    if (!state.sessionId || !state.deps) return;
    state.deps.confirmDialog(
      'Delete chat history?',
      'Removes opencloddie’s stored transcript for this session. Claude’s own transcript on the host is untouched.',
      { confirmLabel: 'Delete', danger: true },
    ).then((ok) => {
      if (!ok) return;
      const sessionId = state.sessionId;
      state.cache.delete(sessionId);
      state.deps.api(
        `/api/sessions/${encodeURIComponent(sessionId)}/chat/history`,
        { method: 'DELETE' },
      ).then(() => {
        if (window.SubagentBoard) window.SubagentBoard.reset();
        resetTimeline();
        state.lastSeq = 0;
        state.applied.clear();
        state.appliedIds.clear();
        state.checkpoints.clear();
        loadSnapshot(state.session);
      }).catch((error) => {
        if (state.deps.toast) {
          state.deps.toast(error && error.message ? error.message : 'Could not delete history', 'error');
        }
      });
    });
  }

  /* ---------------------------------------------------------------- macros */
  // Macros are per-user text snippets stored on the hub.  Inserting one only
  // fills the composer; nothing is sent until the reader presses Enter.  The
  // native /clear command is listed as a built-in because the runner handles
  // it as a command, not as a stored macro.
  const BUILTIN_MACRO = {
    name: 'clear',
    body: '/clear',
    description: 'Native /clear — starts a new conversation. Review, then send.',
  };

  function macroPreview(body) {
    const flat = String(body || '').replace(/\s+/g, ' ').trim();
    return flat.length > 90 ? `${flat.slice(0, 90)}…` : flat;
  }

  function loadMacros(force, quiet) {
    const deps = state.deps;
    if (!deps || typeof deps.api !== 'function') return Promise.resolve(null);
    if (!force && state.macros !== null) return Promise.resolve(state.macros);
    if (state.macrosLoading) return state.macrosLoading;
    const pending = deps.api('/api/macros')
      .then((data) => {
        state.macros = Array.isArray(data && data.macros) ? data.macros : [];
        state.macrosFailed = false;
        // The header carries a quick-send button per macro, so refresh it as
        // soon as the list arrives (or changes after an edit).
        renderHeader();
        return state.macros;
      })
      .catch((error) => {
        state.macrosFailed = true;
        if (!quiet && deps.toast) {
          deps.toast(error && error.message ? error.message : 'Could not load macros', 'error');
        }
        return null;
      });
    state.macrosLoading = pending;
    pending.then(() => {
      if (state.macrosLoading === pending) state.macrosLoading = null;
    });
    return pending;
  }

  function macroKey(macro) {
    return macro === BUILTIN_MACRO ? 'builtin:clear' : `id:${macro.id}`;
  }

  function setMacroArmed(key) {
    state.macroArmed = key || '';
    renderHeader();
  }

  function openMacros() {
    setMacroArmed('');
    loadMacros(true).then((macros) => {
      if (macros !== null) showMacrosModal(macros);
    });
  }

  // A quick-send button dispatches the macro body straight to the runner.  The
  // composer is deliberately left untouched: the first click only arms the
  // button, the second sends.
  function sendMacro(macro) {
    const body = String(macro.body || '');
    setMacroArmed('');
    if (!body.trim()) return;
    if (!canSendNow()) {
      notifyCannotSend();
      return;
    }
    setSuggestion('');
    dispatchContent(body, uid());
  }

  function insertMacro(body) {
    const input = node('chat-input');
    if (!input) return;
    const apply = () => {
      input.value = body;
      if (state.deps.closeModal) state.deps.closeModal();
      input.focus();
      autoResize();
      syncComposer();
    };
    if (input.value.trim() && input.value !== body) {
      state.deps.confirmDialog(
        'Replace the current draft?',
        'The macro will replace what you have already typed in the composer.',
        { confirmLabel: 'Replace' },
      ).then((ok) => { if (ok) apply(); });
      return;
    }
    apply();
  }

  function showMacrosModal(macros) {
    const deps = state.deps;
    const list = deps.h('div', { class: 'chat-macro-list' });
    const addRow = (macro, builtin) => {
      const name = builtin ? BUILTIN_MACRO.name : macro.name;
      const body = builtin ? BUILTIN_MACRO.body : macro.body;
      const description = builtin ? BUILTIN_MACRO.description : '';
      const actions = deps.h('div', { class: 'chat-macro-actions' },
        deps.h('button', {
          class: 'btn btn-ghost btn-sm',
          type: 'button',
          text: 'Insert',
          title: 'Fill the composer with this text',
          onclick: () => insertMacro(body),
        }));
      if (!builtin) {
        actions.append(
          deps.h('button', {
            class: 'btn btn-ghost btn-sm', type: 'button', text: 'Edit',
            onclick: () => showMacroEditor(macro, macros),
          }),
          deps.h('button', {
            class: 'btn btn-ghost btn-sm btn-danger-text', type: 'button', text: 'Delete',
            onclick: () => deleteMacro(macro, macros),
          }),
        );
      }
      list.append(deps.h('div', { class: 'chat-macro-row' },
        deps.h('div', { class: 'chat-macro-main' },
          deps.h('span', { class: 'chat-macro-name', text: `/${name}` }),
          deps.h('span', {
            class: 'chat-macro-preview',
            text: description || macroPreview(body),
            title: description || body,
          })),
        actions));
    };
    addRow(BUILTIN_MACRO, true);
    for (const macro of macros) addRow(macro, false);
    if (!macros.length) {
      list.append(deps.h('p', {
        class: 'chat-macro-note',
        text: 'No saved macros yet. Use “New macro” to add one.',
      }));
    }
    deps.openModal({
      title: 'Chat macros',
      body: deps.h('div', { class: 'chat-macro-wrap' },
        deps.h('p', {
          class: 'chat-macro-note',
          text: 'Macros fill the composer for review; nothing is sent until you press Enter.',
        }),
        list),
      dismissible: true,
      actions: [
        {
          label: 'New macro',
          class: 'btn-primary',
          onClick: () => { showMacroEditor(null, macros); return false; },
        },
        { label: 'Close', class: 'btn-ghost' },
      ],
    });
  }

  function showMacroEditor(macro, macros) {
    const deps = state.deps;
    const nameInput = deps.h('input', {
      class: 'input',
      type: 'text',
      value: macro ? macro.name : '',
      placeholder: 'handover',
      maxlength: '64',
      autocomplete: 'off',
      spellcheck: 'false',
    });
    const bodyInput = deps.h('textarea', {
      class: 'input chat-macro-input',
      rows: '6',
      maxlength: '20000',
      placeholder: 'Write the prompt to insert into the composer…',
      spellcheck: 'false',
    });
    bodyInput.value = macro ? macro.body : '';
    const error = deps.h('p', { class: 'chat-macro-error', hidden: true });
    const fail = (message) => {
      error.textContent = message;
      error.hidden = false;
    };
    const save = () => {
      const name = nameInput.value.trim();
      const body = bodyInput.value;
      error.hidden = true;
      if (!name) { fail('A name is required.'); return false; }
      if (!body.trim()) { fail('Prompt text is required.'); return false; }
      const request = macro
        ? deps.api(`/api/macros/${encodeURIComponent(macro.id)}`, {
          method: 'PATCH',
          body: { name, body },
        })
        : deps.api('/api/macros', { method: 'POST', body: { name, body } });
      request.then(() => {
        state.macros = null;
        loadMacros(true).then((fresh) => {
          if (fresh !== null) showMacrosModal(fresh);
        });
      }).catch((err) => {
        fail(err && err.message ? err.message : 'Could not save the macro');
      });
      return false;
    };
    deps.openModal({
      title: macro ? 'Edit macro' : 'New macro',
      body: deps.h('div', { class: 'chat-macro-form' },
        deps.h('label', { class: 'chat-macro-label' },
          deps.h('span', { text: 'Name' }), nameInput),
        deps.h('label', { class: 'chat-macro-label' },
          deps.h('span', { text: 'Prompt' }), bodyInput),
        error),
      dismissible: true,
      actions: [
        { label: 'Save', class: 'btn-primary', onClick: save },
        {
          label: 'Cancel',
          class: 'btn-ghost',
          onClick: () => { showMacrosModal(macros); return false; },
        },
      ],
    });
    nameInput.focus();
  }

  function deleteMacro(macro, macros) {
    const deps = state.deps;
    deps.confirmDialog(
      'Delete macro?',
      `Remove “/${macro.name}”?`,
      { confirmLabel: 'Delete', danger: true },
    ).then((ok) => {
      if (!ok) { showMacrosModal(macros); return; }
      deps.api(`/api/macros/${encodeURIComponent(macro.id)}`, { method: 'DELETE' })
        .then(() => {
          state.macros = null;
          loadMacros(true).then((fresh) => {
            if (fresh !== null) showMacrosModal(fresh);
          });
        })
        .catch((err) => {
          if (deps.toast) {
            deps.toast(err && err.message ? err.message : 'Could not delete the macro', 'error');
          }
        });
    });
  }

  function setPermissionMode(mode) {
    if (!state.sessionId) return;
    const previous = (state.chat && state.chat.permission_mode) || '';
    if (state.deps && state.deps.api) {
      state.deps.api(
        `/api/sessions/${encodeURIComponent(state.sessionId)}/chat/config`,
        { method: 'POST', body: { permission_mode: mode } },
      ).then(() => {
        if (state.chat) state.chat.permission_mode = mode;
        renderHeader();
      }).catch((error) => {
        if (state.deps.toast) {
          state.deps.toast(error && error.message ? error.message : 'Could not change permission mode', 'error');
        }
        if (state.chat) state.chat.permission_mode = previous;
        renderHeader();
      });
    }
  }

  function handoff(session, mode) {
    if (!session || !session.id) return Promise.resolve();
    const to = mode === 'chat' ? 'chat' : 'tui';
    const useSocket = state.sessionId === session.id
      && state.ws && state.ws.readyState === WebSocket.OPEN;
    if (useSocket) {
      state.ws.send(JSON.stringify({ t: 'handoff', to, force: true }));
      state.chat = Object.assign({}, state.chat || {}, { mode: 'handoff', status: 'handoff' });
      renderHeader();
      syncComposer();
      scheduleNotify();
      return Promise.resolve();
    }
    return state.deps.api(`/api/sessions/${encodeURIComponent(session.id)}/chat/mode`, {
      method: 'POST',
      body: { mode: to, force: true },
    }).then(() => {
      if (state.sessionId === session.id) {
        state.chat = Object.assign({}, state.chat || {}, { mode: 'handoff', status: 'handoff' });
        renderHeader();
        syncComposer();
        scheduleNotify();
      }
    });
  }

  function isExpiredPermission(permission) {
    if (!permission || !permission.expires_at) return false;
    const expires = Date.parse(permission.expires_at);
    return Number.isFinite(expires) && expires <= Date.now();
  }

  function pendingCount() {
    let local = 0;
    for (const permission of state.pending.values()) {
      if (!isExpiredPermission(permission)) local += 1;
    }
    // Once the snapshot is loaded, the local set is complete: it is seeded
    // from the server's pending list and kept current by permission frames.
    // Trusting a stale chat.pending_count here left "1 pending" showing after
    // an approval (or timeout) had already resolved, with nothing to click.
    if (state.loaded) return local;
    const server = state.chat ? Number(state.chat.pending_count) : 0;
    return Math.max(local, Number.isFinite(server) ? server : 0);
  }

  function focusPending() {
    for (const [id, card] of state.permissionCards) {
      if (!state.pending.has(id) || isExpiredPermission(state.pending.get(id))) continue;
      try { card.el.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch (_) { /* ignore */ }
      card.el.classList.add('is-flash');
      setTimeout(() => card.el.classList.remove('is-flash'), 1400);
      return true;
    }
    return false;
  }

  function firstPendingPermission() {
    for (const permission of state.pending.values()) {
      if (!isExpiredPermission(permission)) return permission;
    }
    return null;
  }

  function reviewPending() {
    // Always open the modal.  Scrolling to the inline card is not a reliable
    // way to answer on a phone: the card can be taller than the viewport,
    // already resolved, or simply off-screen, leaving only a flash outline
    // and no buttons.
    pendingModal();
    return true;
  }

  function showPermissionModal(p, queued) {
    const sessionId = state.sessionId;
    const deps = state.deps;
    if (!sessionId || !deps || !p) return;
    const decide = async (decision) => {
      const payload = {
        behavior: decision && decision.behavior === 'deny' ? 'deny' : 'allow',
      };
      if (decision && decision.updated_input !== undefined) {
        payload.updated_input = decision.updated_input;
      }
      if (decision && decision.updated_permissions) {
        payload.updated_permissions = decision.updated_permissions;
      }
      if (decision && decision.message) payload.message = decision.message;
      try {
        await deps.api(
          `/api/sessions/${encodeURIComponent(sessionId)}/chat/permissions/${encodeURIComponent(p.id)}`,
          { method: 'POST', body: payload },
        );
        resolvePermission(
          p.id,
          payload.behavior === 'deny' ? 'denied' : 'allowed',
          payload,
        );
        if (deps.closeModal) deps.closeModal();
        if (deps.toast) deps.toast(payload.behavior === 'allow' ? 'Approved' : 'Denied');
        return true;
      } catch (error) {
        if (deps.toast) {
          deps.toast(error && error.message ? error.message : 'Could not answer the request', 'error');
        }
        return false;
      }
    };
    // Reuse the full card: it renders the AskUserQuestion form, plan
    // approval, and the normal Allow/Deny controls in one place.
    const card = window.ChatRender.permissionCard(p, { decide });
    const wrap = deps.h('div', { class: 'chat-perm-modal-wrap' }, card.el);
    if (Number(queued) > 1) {
      wrap.append(deps.h('p', {
        class: 'chat-perm-modal-note',
        text: `${Number(queued) - 1} more approval(s) queued.`,
      }));
    }
    deps.openModal({
      title: 'Pending approval',
      body: wrap,
      dismissible: true,
      actions: [],
    });
  }

  function pendingModal() {
    const sessionId = state.sessionId;
    const deps = state.deps;
    if (!sessionId || !deps) return;
    // Always ask the server which requests are actually pending.  A local
    // card can be stale (resolved in another tab, or left over after a missed
    // frame), and showing that one instead of the live request is exactly how
    // the chip could flash a card with no working buttons.
    deps.api(`/api/sessions/${encodeURIComponent(sessionId)}/chat?limit=1`)
      .then((data) => {
        const pending = Array.isArray(data && data.pending) ? data.pending : [];
        if (!pending.length) {
          if (deps.toast) deps.toast('No pending approvals');
          return;
        }
        showPermissionModal(pending[0], pending.length);
      })
      .catch((error) => {
        // Offline: a local pending card is still better than nothing.
        const local = firstPendingPermission();
        if (local) {
          showPermissionModal(local, pendingCount());
          return;
        }
        if (deps.toast) {
          deps.toast(error && error.message ? error.message : 'Could not load pending approvals', 'error');
        }
      });
  }

  /* -------------------------------------------------------------- loading */
  function blankSessionState() {
    state.pending = new Map();
    state.permissionCards = new Map();
    state.resolvedPermissions = new Map();
    state.groups = new Map();
    state.streams = new Map();
    state.toolCards = new Map();
    state.runningToolNames = new Map();
    state.activeSubagents = new Map();
    state.runningTools = new Set();
    state.nestedContainers = new Map();
    state.applied = new Set();
    state.appliedIds = new Set();
    state.optimistic = [];
    state.checkpoints = new Map();
    state.seqEls = new Map();
    state.lastUser = null;
    state.lastAssistantText = '';
    state.lastSeq = 0;
    state.oldestSeq = 0;
    state.hasOlder = false;
    state.loadingOlder = false;
    state.lastMarkedRead = 0;
    state.pendingFetch = 0;
    state.userScrolled = false;
    state.streaming = false;
    state.pinned = true;
    state.loaded = false;
    state.loading = false;
    state.suggestion = '';
  }

  function disposeCached(entry) {
    if (!entry) return;
    for (const card of entry.permissionCards.values()) {
      try { card.dispose(); } catch (_) { /* ignore */ }
    }
  }

  // Keep a session's rendered timeline, maps and scroll position so switching
  // tabs does not reload only the newest page and lose earlier history.
  function saveSessionCache(sessionId) {
    if (!sessionId || !state.loaded) return;
    const tl = timeline();
    const nodes = tl ? Array.from(tl.childNodes) : [];
    if (tl) state.deps.clear(tl);
    state.cache.set(sessionId, {
      session: state.session,
      chat: state.chat,
      pending: state.pending,
      permissionCards: state.permissionCards,
      groups: state.groups,
      streams: state.streams,
      toolCards: state.toolCards,
      runningTools: state.runningTools,
      runningToolNames: state.runningToolNames,
      activeSubagents: state.activeSubagents,
      nestedContainers: state.nestedContainers,
      applied: state.applied,
      appliedIds: state.appliedIds,
      optimistic: state.optimistic,
      checkpoints: state.checkpoints,
      seqEls: state.seqEls,
      lastUser: state.lastUser,
      lastAssistantText: state.lastAssistantText,
      lastSeq: state.lastSeq,
      oldestSeq: state.oldestSeq,
      hasOlder: state.hasOlder,
      loadingOlder: state.loadingOlder,
      lastMarkedRead: state.lastMarkedRead,
      suggestion: state.suggestion,
      nodes,
      scrollTop: tl ? tl.scrollTop : 0,
    });
    const keys = Array.from(state.cache.keys());
    while (keys.length > 8) {
      const key = keys.shift();
      if (key === sessionId) { keys.push(key); continue; }
      const entry = state.cache.get(key);
      state.cache.delete(key);
      disposeCached(entry);
    }
  }

  function restoreSessionCache(session) {
    const entry = state.cache.get(session.id);
    if (!entry) return false;
    state.sessionId = session.id;
    state.session = session;
    state.chat = Object.assign({}, entry.chat || {}, normalizeChat(session.chat || {}));
    state.pending = entry.pending;
    state.permissionCards = entry.permissionCards;
    state.groups = entry.groups;
    state.streams = entry.streams;
    state.toolCards = entry.toolCards;
    state.runningTools = entry.runningTools;
    state.runningToolNames = entry.runningToolNames || new Map();
    state.activeSubagents = entry.activeSubagents || new Map();
    state.nestedContainers = entry.nestedContainers;
    state.applied = entry.applied;
    state.appliedIds = entry.appliedIds;
    state.optimistic = entry.optimistic;
    state.checkpoints = entry.checkpoints;
    state.seqEls = entry.seqEls;
    state.lastUser = entry.lastUser;
    state.lastAssistantText = entry.lastAssistantText || '';
    state.lastSeq = entry.lastSeq;
    state.oldestSeq = entry.oldestSeq;
    state.hasOlder = entry.hasOlder;
    state.loadingOlder = false;
    state.lastMarkedRead = entry.lastMarkedRead;
    state.suggestion = entry.suggestion || '';
    state.loaded = true;
    state.loading = false;
    state.streaming = false;
    state.pinned = true;
    const tl = timeline();
    if (tl) {
      state.deps.clear(tl);
      for (const node of entry.nodes) tl.append(node);
    }
    updateOlderControl();
    renderHeader();
    if (window.SubagentBoard) window.SubagentBoard.adopt();
    syncComposer();
    // Returning to a session should land at the newest message.
    scrollToBottom(true);
    if (state.visible) {
      connect(state.lastSeq);
      startTick();
      markReadSoon();
    }
    scheduleNotify();
    // The live view owns these maps/nodes now; save a fresh entry if the
    // session is left again.
    state.cache.delete(session.id);
    return true;
  }

  function resetTimeline() {
    for (const card of state.permissionCards.values()) {
      try { card.dispose(); } catch (_) { /* ignore */ }
    }
    blankSessionState();
    const tl = timeline();
    if (!tl) return;
    state.deps.clear(tl);
    const row = window.ChatRender.statusRow('Loading chat…', { kind: 'loading' });
    row.classList.add('chat-loading');
    tl.append(row);
  }

  // /clear in Claude Code starts a new conversation.  The server keeps the
  // old events stored but stops returning them; mirror that in the live view
  // without resetting lastSeq (the boundary itself is the newest seq we know).
  function handleConversationReset() {
    if (state.sessionId) state.cache.delete(state.sessionId);
    for (const card of state.permissionCards.values()) {
      try { card.dispose(); } catch (_) { /* ignore */ }
    }
    state.permissionCards.clear();
    state.pending.clear();
    if (window.SubagentBoard) window.SubagentBoard.reset();
    state.groups.clear();
    state.streams.clear();
    state.toolCards.clear();
    state.runningTools.clear();
    state.runningToolNames.clear();
    state.activeSubagents.clear();
    state.nestedContainers.clear();
    state.applied.clear();
    state.appliedIds.clear();
    state.optimistic = [];
    state.checkpoints.clear();
    state.lastUser = null;
    state.lastAssistantText = '';
    state.seqEls.clear();
    state.streaming = false;
    state.pinned = true;
    state.loaded = true;
    state.oldestSeq = 0;
    state.hasOlder = false;
    state.loadingOlder = false;
    if (state.chat) state.chat.pending_count = 0;
    const tl = timeline();
    if (tl) {
      state.deps.clear(tl);
      tl.append(window.ChatRender.emptyState(emptyMessage()));
    }
    syncCheckpointActions();
    renderHeader();
    syncComposer();
    scrollToBottom(true);
  }

  async function loadSnapshot(session) {
    if (!session || !session.id) return;
    state.loading = true;
    syncComposer();
    let data;
    try {
      data = await state.deps.api(`/api/sessions/${encodeURIComponent(session.id)}/chat?limit=500`);
    } catch (error) {
      if (state.sessionId !== session.id) return;
      state.loading = false;
      removeLoading();
      const tl = timeline();
      if (tl) {
        tl.append(window.ChatRender.errorRow(
          { message: error && error.message ? error.message : 'Could not load chat.' },
          {
            title: 'Chat unavailable',
            retry: () => { resetTimeline(); loadSnapshot(session); },
          },
        ));
      }
      renderHeader();
      syncComposer();
      if (state.deps.toast) state.deps.toast(error && error.message ? error.message : 'Could not load chat.', 'error');
      return;
    }
    if (state.sessionId !== session.id) return;
    state.loading = false;
    state.loaded = true;
    setChat(data.chat);
    if (window.SubagentBoard) {
      window.SubagentBoard.setChatState(data.chat);
    }
    clearActivity();
    const events = Array.isArray(data.events) ? data.events : [];
    // Snapshot events are history: render them, but do not run live-only side
    // effects (revealing old approvals, toast/suggestion/status mutations).
    // One unrenderable event must not abort the rest of the transcript and
    // leave the reader stranded at an old point.
    let renderErrors = 0;
    for (const event of events) {
      try {
        applyEvent(event, { historical: true });
      } catch (error) {
        renderErrors += 1;
        console.error(
          'opencloddie: failed to render chat event',
          event && event.seq,
          event && event.kind,
          error,
        );
      }
    }
    if (window.SubagentBoard) window.SubagentBoard.setChatState(data.chat);
    if (Array.isArray(data.pending)) reconcilePending(data.pending);
    state.lastSeq = Math.max(state.lastSeq, Number(data.last_seq) || 0);
    state.oldestSeq = oldestEventSeq(events);
    state.hasOlder = Boolean(data.has_more) && state.oldestSeq > 0;
    updateOlderControl();
    finalizeSnapshot();
    if (renderErrors) {
      const tl = timeline();
      if (tl) {
        tl.append(window.ChatRender.statusRow(
          `${renderErrors} chat event(s) could not be rendered on this browser.`,
          { kind: 'error' },
        ));
      }
    }
    updateJumpButton();
    renderHeader();
    syncComposer();
    if (window.SubagentBoard) {
      window.SubagentBoard.reload();
    }
    if (state.visible) {
      connect(state.lastSeq);
      startTick();
      markReadSoon();
    }
    scheduleNotify();
    syncPending();
  }

  function finalizeSnapshot() {
    removeLoading();
    removeEmpty();
    const tl = timeline();
    if (!tl) return;
    if (!tl.querySelector('.chat-msg, .chat-permission, .chat-row, .chat-tool')) {
      tl.append(window.ChatRender.emptyState(emptyMessage()));
    }
    scrollToBottom(true);
    // Browser scroll restoration and late layout can leave a reload at the
    // top of the loaded page.  Re-pin after the frame settles, but never if
    // the reader has deliberately scrolled away.
    setTimeout(() => { if (state.pinned && state.visible) scrollToBottom(true); }, 120);
    setTimeout(() => { if (state.pinned && state.visible) scrollToBottom(true); }, 600);
    updateJumpButton();
  }

  function emptyMessage() {
    const mode = modeOf(state.chat, state.session);
    if (mode === 'tui') return 'This session is in terminal mode. Switch to chat to send messages.';
    if (state.session && !state.session.online) return 'No chat history yet. Start the session on its host to chat.';
    return 'No messages yet. Send a message below to start.';
  }

  /* ------------------------------------------------------------- history */
  function oldestEventSeq(events) {
    let oldest = 0;
    for (const event of events) {
      const seq = Number(event && event.seq) || 0;
      if (seq && (!oldest || seq < oldest)) oldest = seq;
    }
    return oldest;
  }

  function updateOlderControl() {
    const tl = timeline();
    if (!tl) return;
    let row = tl.querySelector('.chat-older');
    if (!state.hasOlder) {
      if (row) row.remove();
      return;
    }
    if (row) return;
    const button = state.deps.h('button', {
      class: 'btn btn-sm',
      type: 'button',
      text: 'Load earlier messages',
    });
    button.addEventListener('click', () => { loadOlder(); });
    row = state.deps.h('div', { class: 'chat-older' }, button);
    tl.insertBefore(row, tl.firstChild);
  }

  // Events are loaded newest-first in pages.  The API pages backwards with
  // before_seq, so replay a page into the (temporarily) live timeline and then
  // move the nodes it produced above the previously oldest one.
  async function loadOlder() {
    if (!state.sessionId || !state.hasOlder || state.loadingOlder) return;
    const sessionId = state.sessionId;
    const before = state.oldestSeq;
    const tl = timeline();
    if (!before || !tl) return;
    state.loadingOlder = true;
    try {
      const data = await state.deps.api(
        `/api/sessions/${encodeURIComponent(sessionId)}/chat?before_seq=${before}&limit=500`
      );
      if (state.sessionId !== sessionId || state.oldestSeq !== before) return;
      // Measure after the await so live output that arrived meanwhile is not
      // mistaken for the prepended page.
      const previousHeight = tl.scrollHeight;
      const previousTop = tl.scrollTop;
      const events = Array.isArray(data.events) ? data.events : [];
      const control = tl.querySelector('.chat-older');
      const transient = (node) => Boolean(node && node.classList
        && (node.classList.contains('chat-empty') || node.classList.contains('chat-loading')));
      let anchor = control ? control.nextSibling : tl.firstChild;
      if (transient(anchor)) anchor = null;
      let fallback = anchor;
      if (!fallback) {
        let node = control ? control.nextSibling : tl.firstChild;
        while (node && transient(node)) node = node.nextSibling;
        fallback = node || null;
      }
      const existing = new Set(tl.childNodes);
      const lastUser = state.lastUser;
      const liveTools = new Set(state.runningTools);
      state.replaying = true;
      try {
        for (const event of events) {
          try {
            applyEvent(event, { historical: true });
          } catch (error) {
            console.error(
              'opencloddie: failed to render older chat event',
              event && event.seq,
              event && event.kind,
              error,
            );
          }
        }
      } finally {
        state.replaying = false;
      }
      state.lastUser = lastUser;
      // Historical tools without a result in this page are not still running.
      for (const id of Array.from(state.runningTools)) {
        if (liveTools.has(id)) continue;
        const card = state.toolCards.get(id);
        if (card && typeof card.setStatus === 'function') card.setStatus('done', 'ok');
        state.runningTools.delete(id);
      }
      // Older events are appended while they render; move every new node above
      // the previously oldest message.  If that anchor vanished (a concurrent
      // reset, or the control moved), fall back to the top instead of leaving
      // the older page appended at the bottom — which looked like the chat
      // "rolling back" to an old release turn.
      const added = Array.from(tl.childNodes).filter((node) => !existing.has(node));
      const fragment = document.createDocumentFragment();
      for (const node of added) fragment.append(node);
      let target = anchor && anchor.parentNode === tl ? anchor : null;
      if (!target && fallback && fallback.parentNode === tl) target = fallback;
      if (target) {
        tl.insertBefore(fragment, target);
      } else if (control && control.parentNode === tl) {
        control.after(fragment);
      } else {
        tl.insertBefore(fragment, tl.firstChild);
      }
      const oldest = oldestEventSeq(events);
      if (oldest && oldest < before) {
        state.oldestSeq = oldest;
        state.hasOlder = Boolean(data.has_more);
      } else {
        state.hasOlder = false;
      }
      updateOlderControl();
      tl.scrollTop = previousTop + (tl.scrollHeight - previousHeight);
    } catch (error) {
      if (state.deps.toast) {
        state.deps.toast(
          error && error.message ? error.message : 'Could not load earlier messages',
          'error',
        );
      }
    } finally {
      state.loadingOlder = false;
    }
  }

  /* ------------------------------------------------------------ websocket */
  function stopPing() {
    if (state.pingTimer) {
      clearInterval(state.pingTimer);
      state.pingTimer = null;
    }
  }

  function startPing() {
    stopPing();
    state.pingTimer = setInterval(() => {
      if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
      try { state.ws.send(JSON.stringify({ t: 'ping' })); } catch (_) { /* ignore */ }
    }, 25000);
  }

  function requestResync(afterSeq) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
    if (Date.now() - state.resyncSentAt < 2000) return;
    state.resyncSentAt = Date.now();
    try { state.ws.send(JSON.stringify({ t: 'resync', after_seq: Math.max(0, Number(afterSeq) || 0) })); } catch (_) { /* ignore */ }
  }

  function closeSocket() {
    state.wsGen += 1;
    state.connecting = false;
    state.connected = false;
    stopPing();
    if (state.retryTimer) { clearTimeout(state.retryTimer); state.retryTimer = null; }
    const socket = state.ws;
    state.ws = null;
    if (socket) {
      try { socket.close(); } catch (_) { /* ignore */ }
    }
  }

  function connect(afterSeq) {
    if (!state.visible || !state.sessionId || !state.inited) return;
    closeSocket();
    const generation = ++state.wsGen;
    state.connecting = true;
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const query = Math.max(0, Number(afterSeq) || 0);
    const url = `${protocol}//${window.location.host}/api/sessions/${encodeURIComponent(state.sessionId)}/chat/ws?after_seq=${query}`;
    let socket;
    try {
      socket = new WebSocket(url);
    } catch (_) {
      state.connecting = false;
      scheduleReconnect();
      return;
    }
    state.ws = socket;
    socket.onopen = () => {
      if (generation !== state.wsGen) return;
      state.connecting = false;
      state.connected = true;
      state.retries = 0;
      startPing();
      renderHeader();
      syncComposer();
      markReadSoon();
    };
    socket.onmessage = (event) => {
      if (generation !== state.wsGen) return;
      let frame;
      try { frame = JSON.parse(event.data); } catch (_) { return; }
      if (frame && typeof frame === 'object') handleFrame(frame);
    };
    socket.onerror = () => { /* onclose handles it */ };
    socket.onclose = () => {
      if (generation !== state.wsGen) return;
      state.ws = null;
      state.connected = false;
      state.connecting = false;
      stopPing();
      renderHeader();
      syncComposer();
      if (state.visible) scheduleReconnect();
    };
  }

  function scheduleReconnect() {
    if (!state.visible || !state.sessionId || state.retryTimer) return;
    state.retries += 1;
    const delay = Math.min(15000, 500 * Math.pow(1.7, state.retries - 1));
    state.retryTimer = setTimeout(() => {
      state.retryTimer = null;
      if (state.visible && state.sessionId) connect(state.lastSeq);
    }, delay);
  }

  /* --------------------------------------------------------------- frames */
  function handleFrame(frame) {
    switch (frame.t) {
      case 'hello': handleHello(frame); break;
      case 'event':
        try { applyEvent(frame); } catch (error) {
          console.error('opencloddie: failed to render live chat event',
            frame && frame.seq, frame && frame.kind, error);
        }
        markReadSoon();
        scheduleNotify();
        break;
      case 'delta':
        try { applyDelta(frame); } catch (error) {
          console.error('opencloddie: failed to render chat delta', error);
        }
        break;
      case 'state': {
        const next = normalizeChat(frame.chat);
        setChat(next);
        if (window.SubagentBoard) window.SubagentBoard.setChatState(next);
        if (next.status === 'idle' || next.status === 'offline' || next.status === 'error') {
          state.streaming = false;
          // The turn (or the runner) is done; the live status row is stale.
          clearLiveStatus();
          clearActivity();
        }
        renderHeader();
        syncComposer();
        scheduleNotify();
        if (frame.rewind && typeof frame.rewind === 'object') handleRewind(frame.rewind);
        break;
      }
      case 'permission':
        try { addPermission(frame.permission); } catch (error) {
          console.error('opencloddie: failed to render live permission', frame.permission, error);
        }
        break;
      case 'permission_resolved':
        try { resolvePermission(frame.id, frame.status, frame.decision); } catch (error) {
          console.error('opencloddie: failed to resolve permission', frame && frame.id, error);
        }
        break;
      case 'mode': handleMode(frame); break;
      case 'input': handleInputEcho(frame); break;
      case 'error': handleError(frame); break;
      case 'pong': break;
      default: break;
    }
  }

  function handleHello(frame) {
    if (frame.chat) setChat(frame.chat);
    if (window.SubagentBoard && frame.chat) window.SubagentBoard.setChatState(frame.chat);
    // A cached/restored live row belongs to a turn that may have finished
    // while this socket was away.
    const connectedStatus = String((state.chat && state.chat.status) || '');
    if (!connectedStatus || connectedStatus === 'idle' || connectedStatus === 'offline' || connectedStatus === 'error') {
      clearLiveStatus();
    }
    if (frame.session && state.session) {
      Object.assign(state.session, frame.session);
      if (frame.session.chat) {
        state.session.chat = Object.assign({}, state.session.chat || {}, frame.session.chat);
      }
    }
    const events = Array.isArray(frame.events) ? frame.events : [];
    // The snapshot already covers everything through state.lastSeq.  A hello
    // replay that includes an older page (seen after runner/socket restarts)
    // must not be appended below the newest messages, which made a refresh
    // look like it had rolled back to an old release turn.
    const loadedLast = state.lastSeq;
    for (const event of events) {
      const seq = Number(event && event.seq) || 0;
      if (state.loaded && seq && seq <= loadedLast) continue;
      try {
        applyEvent(event, { historical: true });
      } catch (error) {
        console.error(
          'opencloddie: failed to render replay event',
          event && event.seq,
          event && event.kind,
          error,
        );
      }
    }
    if (window.SubagentBoard && frame.chat) window.SubagentBoard.setChatState(frame.chat);
    if (Array.isArray(frame.pending)) reconcilePending(frame.pending);
    state.lastSeq = Math.max(state.lastSeq, Number(frame.last_seq) || 0);
    if (events.length && !state.oldestSeq) {
      state.oldestSeq = oldestEventSeq(events);
      state.hasOlder = Boolean(frame.has_more) && state.oldestSeq > 0;
      updateOlderControl();
    }
    finalizeSnapshot();
    updateJumpButton();
    syncPending();
    if (window.SubagentBoard) window.SubagentBoard.reload();
    renderHeader();
    syncComposer();
    scheduleNotify();
    markReadSoon();
  }

  function handleMode(frame) {
    const previous = state.chat ? String(state.chat.mode || '') : '';
    state.chat = Object.assign({}, state.chat || {},
      { mode: frame.mode || (state.chat && state.chat.mode) || 'chat', status: frame.status || 'idle' });
    if (frame.message) appendTimeline(window.ChatRender.statusRow(String(frame.message), { kind: 'handoff' }));
    if (frame.mode === 'tui') clearActivity();
    renderHeader();
    syncComposer();
    scheduleNotify();
    if (previous && frame.mode && previous !== frame.mode
      && (frame.mode === 'chat' || frame.mode === 'tui') && state.deps.onModeChange) {
      state.deps.onModeChange(state.sessionId, frame.mode);
    }
  }

  function handleInputEcho(frame) {
    const content = frame.content;
    const text = window.ChatRender.contentText(content);
    if (!text && !Array.isArray(content)) return;
    const el = window.ChatRender.userBubble(content);
    appendTimeline(el);
    state.lastUser = { el, uuid: '' };
    state.optimistic.push({ text: text.trim(), el, used: false, at: Date.now() });
    pruneOptimistic();
    markReadSoon();
  }

  function handleError(frame) {
    const message = frame && frame.message ? String(frame.message) : 'Chat error';
    clearLiveStatus();
    clearActivity();
    appendTimeline(window.ChatRender.errorRow({ message }));
    resetDecidingCards();
    state.streaming = false;
    if (frame && (frame.code === 'offline' || frame.code === 'chat_exit')) {
      state.chat = Object.assign({}, state.chat || {}, { status: 'offline' });
    }
    renderHeader();
    syncComposer();
    if (Date.now() - state.lastErrorToast > 4000) {
      state.lastErrorToast = Date.now();
      if (state.deps.toast) state.deps.toast(message, 'error');
    }
  }

  /* --------------------------------------------------------------- events */
  function applyEvent(event, opts) {
    if (!event || typeof event !== 'object') return;
    const historical = Boolean(opts && opts.historical);
    const seq = Number(event.seq) || 0;
    if (seq) {
      if (state.applied.has(seq)) return;
      state.applied.add(seq);
    }
    const eventId = event.event_id ? String(event.event_id) : '';
    if (eventId) {
      if (state.appliedIds.has(eventId)) return;
      state.appliedIds.add(eventId);
    }
    if (seq && state.loaded && !state.loading && state.lastSeq && seq > state.lastSeq + 1) {
      requestResync(state.lastSeq);
    }
    if (seq) state.lastSeq = Math.max(state.lastSeq, seq);
    removeLoading();
    removeEmpty();
    const payload = event.payload && typeof event.payload === 'object' ? event.payload : {};
    switch (event.kind) {
      case 'user_message': handleUserMessage(payload, historical); break;
      case 'assistant_block': handleAssistantBlock(payload); break;
      case 'message_start':
        if (!historical && payload.model) {
          state.chat = Object.assign({}, state.chat || {}, { model: String(payload.model) });
          renderHeader();
        }
        break;
      case 'message_stop': handleMessageStop(payload); break;
      case 'tool_result': handleToolResult(payload, historical); break;
      case 'result': handleResult(payload, historical); break;
      case 'error':
        clearLiveStatus();
        appendTimeline(window.ChatRender.errorRow(payload));
        break;
      case 'status': {
        const text = payload.status ? String(payload.status) : '';
        if (!text || text === 'idle' || text === 'offline' || text === 'error') {
          clearLiveStatus();
        } else if (!historical) {
          // Replayed status events are stale by definition: rendering them
          // would resurrect a pulsing "requesting" row from an old turn.
          showLiveStatus(text);
        }
        break;
      }
      case 'rate_limit': {
        const info = payload && typeof payload === 'object' ? payload : {};
        const text = info.message || info.status || info.rate_limit_type || 'Rate limited — retrying';
        appendTimeline(window.ChatRender.statusRow(String(text), { kind: 'notice' }));
        break;
      }
      case 'notice': {
        const info = payload && typeof payload === 'object' ? payload : {};
        appendTimeline(window.ChatRender.statusRow(
          String(info.message || 'Notice'),
          { kind: 'notice' },
        ));
        break;
      }
      case 'conversation_reset':
        if (!historical) handleConversationReset();
        break;
      case 'compact_boundary':
        appendTimeline(window.ChatRender.statusRow('Conversation compacted', { kind: 'notice' }));
        break;
      case 'prompt_suggestion':
        if (!historical) setSuggestion(payload && payload.suggestion);
        break;
      case 'permission':
        // Replayed history still needs its approval cards, but an old card
        // must never yank the timeline away from the newest messages.
        addPermission(payload, { reveal: !historical, track: !historical });
        break;
      case 'permission_resolved':
        resolvePermission(payload.permission_id || payload.id, payload.status, payload.decision);
        break;
      case 'handoff':
        appendTimeline(window.ChatRender.statusRow(
          `Handoff ${payload.from || ''} → ${payload.to || ''}`.replace(/\s+/g, ' ').trim(),
          { kind: 'handoff' },
        ));
        break;
      case 'system_init':
        if (!historical && (payload.model || payload.permission_mode)) {
          state.chat = Object.assign({}, state.chat || {}, {
            model: payload.model ? String(payload.model) : (state.chat && state.chat.model),
            permission_mode: payload.permission_mode ? String(payload.permission_mode) : (state.chat && state.chat.permission_mode),
          });
          renderHeader();
        }
        break;
      case 'checkpoint': handleCheckpoint(payload, seq); break;
      case 'rewind': handleRewind(payload); break;
      default: break;
    }
    if (window.SubagentBoard) {
      try { window.SubagentBoard.event(event, { historical }); } catch (error) {
        console.error('opencloddie: failed to update subagents', event && event.seq, error);
      }
    }
    // Remember which rendered element carries each seq so search results can
    // jump back to an event that is already in the timeline.
    if (seq) {
      const tl = timeline();
      const last = tl ? tl.lastElementChild : null;
      if (last) state.seqEls.set(seq, last);
    }
    scrollIfPinned();
  }

  const INTERNAL_CHAT_PREFIXES = [
    '[handback-send-enforce]',
    '[subagent-handback]',
    '[task-notification]',
  ];

  function isInternalChatContent(content) {
    const text = window.ChatRender && typeof window.ChatRender.contentText === 'function'
      ? window.ChatRender.contentText(content)
      : (typeof content === 'string' ? content : '');
    const trimmed = String(text || '').trim();
    return Boolean(trimmed)
      && INTERNAL_CHAT_PREFIXES.some((prefix) => trimmed.startsWith(prefix));
  }

  function handleUserMessage(payload, historical) {
    const content = payload.content;
    // Harness/subagent instructions can be injected into the model as user
    // turns.  They are not the reader's messages and must not appear in the
    // transcript (or become the "your last message" target).
    if (isInternalChatContent(content)) return;
    clearActivity();
    renderHeader();
    const text = window.ChatRender.contentText(content);
    const optimistic = historical ? null : takeOptimistic(text);
    let el = optimistic && optimistic.el ? optimistic.el : null;
    if (!el) {
      el = window.ChatRender.userBubble(content);
      appendTimeline(el);
    }
    state.lastUser = { el, uuid: payload.uuid ? String(payload.uuid) : '' };
    state.lastAssistantText = '';
  }

  // A final block can be delivered more than once (an old runner replaying the
  // same assistant event, or a reconnect replaying from an earlier seq).  Only
  // the first copy is rendered; otherwise the same paragraph is appended
  // beside the one the stream already produced.
  function claimFinalBlock(group, blockIndex, type, text) {
    if (!group.renderedBlocks) group.renderedBlocks = new Set();
    const fingerprint = `${blockIndex}|${type}|${text}`;
    if (group.renderedBlocks.has(fingerprint)) return false;
    group.renderedBlocks.add(fingerprint);
    return true;
  }

  // The final block can also arrive when its stream element was not consumed
  // (for example the runner reported a different index for the stream than for
  // the final block).  If the group already shows the same text, keep the
  // existing element instead of appending a second copy.
  function groupHasBlockText(group, selector, text) {
    const wanted = String(text || '').trim();
    if (!wanted) return false;
    for (const node of group.body.querySelectorAll(selector)) {
      if ((node.textContent || '').trim() === wanted) return true;
    }
    return false;
  }

  // A block that renders nothing (empty text/thinking, or a tool_use whose card
  // already exists) must not leave an empty article or orphan subagent shell in
  // the timeline.  On a phone the avatar is hidden, so that residue shows up as
  // a thin rounded strip with no content.
  function pruneGroup(group) {
    if (!group || !group.body || group.body.childNodes.length) return;
    const el = group.el;
    const parent = el ? el.parentNode : null;
    if (el && parent) el.remove();
    for (const [key, value] of Array.from(state.groups)) {
      if (value === group) state.groups.delete(key);
    }
    if (parent && parent.classList && parent.classList.contains('chat-nested')
        && parent.childNodes.length === 0) {
      if (parent.classList.contains('chat-nested-orphan')) {
        parent.remove();
        for (const [id, container] of Array.from(state.nestedContainers)) {
          if (container === parent) state.nestedContainers.delete(id);
        }
      } else {
        // A tool card's nested container that lost its only (empty) group
        // would otherwise leave a padded, bordered strip inside the card.
        parent.hidden = true;
      }
    }
  }

  function handleAssistantBlock(payload) {
    const block = payload.block && typeof payload.block === 'object' ? payload.block : {};
    const messageId = payload.message_id || '';
    const parent = payload.parent_tool_use_id || null;
    if (parent && noteSubagent(parent)) renderHeader();
    const blockIndex = Number(payload.block_index) || 0;
    const group = ensureGroup(parent, messageId);
    if (!group) return;
    group.finalBlocks.add(blockIndex);
    const type = block.type;
    try {
      if (type === 'text') {
        const text = block.text || '';
        if (!claimFinalBlock(group, blockIndex, type, text)) return;
        const streamed = takeStream(group.key, blockIndex, 'text');
        const rendered = String(text).trim() ? window.ChatRender.textBlock(String(text)) : null;
        if (streamed) {
          if (rendered) streamed.el.replaceWith(rendered);
          else streamed.el.remove();
        } else if (rendered && !groupHasBlockText(group, ':scope > .chat-text', text)) {
          group.body.append(rendered);
        }
        // Paging in older history must not replace the current turn's text, or
        // its "Turn complete" row would repeat an answer already on screen.
        if (text && !parent && !state.replaying) state.lastAssistantText = String(text);
        return;
      }
      if (type === 'thinking' || type === 'redacted_thinking') {
        const text = block.thinking || block.text || (type === 'redacted_thinking' ? '[redacted thinking]' : '');
        if (!claimFinalBlock(group, blockIndex, type, text)) return;
        const streamed = takeStream(group.key, blockIndex, 'thinking');
        const rendered = String(text).trim() ? window.ChatRender.thinkingBlock(String(text)) : null;
        if (streamed) {
          if (rendered) streamed.el.replaceWith(rendered);
          else streamed.el.remove();
        } else if (rendered && !groupHasBlockText(group, ':scope > .chat-thinking .chat-thinking-text', text)) {
          group.body.append(rendered);
        }
        return;
      }
      if (type === 'image') {
        group.body.append(window.ChatRender.imageBlock(block));
        return;
      }
      if (type === 'tool_use' || type === 'server_tool_use') {
        handleToolUse(block, group);
        return;
      }
      if (type) {
        group.body.append(window.ChatRender.statusRow(`Unsupported block: ${String(type)}`, { kind: 'notice' }));
      }
    } finally {
      pruneGroup(group);
    }
  }

  function handleMessageStop(payload) {
    const messageId = payload.message_id ? String(payload.message_id) : '';
    for (const group of state.groups.values()) {
      if (!messageId || group.messageId === messageId) {
        // Only finalize a group that rendered at least one final block.  The
        // stream-level message_stop can arrive before the durable assistant
        // blocks; finalizing then would prevent the stream group from being
        // migrated and the final text would be appended a second time.
        if (group.finalBlocks.size > 0) group.finalized = true;
      }
    }
    for (const entry of state.streams.values()) {
      const parts = entry.groupKey.split('|');
      if (messageId && parts[parts.length - 1] !== messageId) continue;
      // Keep the element.  It is the partial answer until its final block
      // replaces it (takeStream removes the entry), or forever if the turn was
      // interrupted.  Disposing here loses text when message_stop precedes the
      // assistant blocks.
      try { entry.controller.removeCursor(); } catch (_) { /* ignore */ }
    }
  }

  function handleToolResult(payload, historical) {
    const id = String(payload.tool_use_id || payload.id || '');
    const card = id ? state.toolCards.get(id) : null;
    if (id) {
      state.runningTools.delete(id);
      state.runningToolNames.delete(id);
      state.activeSubagents.delete(id);
    }
    if (payload.parent_tool_use_id) noteSubagent(payload.parent_tool_use_id);
    if (!historical) state.streaming = false;
    if (card) card.setResult(payload);
    else appendTimeline(window.ChatRender.orphanToolResult(payload));
    if (!historical) scheduleComposerSync();
    renderHeader();
  }

  function finishRunningTools() {
    for (const id of Array.from(state.runningTools)) {
      const card = state.toolCards.get(id);
      if (card && typeof card.setStatus === 'function') card.setStatus('done', 'ok');
      state.runningTools.delete(id);
      state.runningToolNames.delete(id);
      state.activeSubagents.delete(id);
    }
  }

  // The CLI's result payload repeats the final assistant message.  When the
  // transcript already shows exactly that text, the "Turn complete" row only
  // needs its title and cost/token metadata.
  function resultRepeatsAssistant(payload) {
    const text = typeof payload.result === 'string' ? payload.result.trim() : '';
    const last = String(state.lastAssistantText || '').trim();
    return Boolean(text && last && text === last);
  }

  function handleResult(payload, historical) {
    clearActivity();
    if (historical) {
      // Replayed history must not reset the live turn's status, cost or
      // running tools; only the row itself belongs in the transcript.
      if (payload.local_command !== 'clear') {
        appendTimeline(window.ChatRender.resultRow(payload, {
          omitText: !state.replaying && resultRepeatsAssistant(payload),
        }));
      }
      return;
    }
    state.streaming = false;
    clearLiveStatus();
    finishRunningTools();
    state.chat = Object.assign({}, state.chat || {}, { status: 'idle' });
    const cost = Number(payload.total_cost_usd);
    if (Number.isFinite(cost)) state.chat.cost_usd = cost;
    if (payload.usage && typeof payload.usage === 'object') {
      if (payload.usage.input_tokens != null) state.chat.tokens_in = Number(payload.usage.input_tokens) || 0;
      if (payload.usage.output_tokens != null) state.chat.tokens_out = Number(payload.usage.output_tokens) || 0;
    }
    // /clear starts a new conversation; a "Turn complete" row would be noise.
    if (payload.local_command !== 'clear') {
      appendTimeline(window.ChatRender.resultRow(payload, {
        omitText: resultRepeatsAssistant(payload),
      }));
    }
    renderHeader();
    syncComposer();
    scheduleNotify();
  }

  function subagentLabel(name, input) {
    const data = input && typeof input === 'object' ? input : {};
    const label = data.description || data.name || data.subagent_type
      || data.subagentType || data.agent_type || data.prompt || name;
    return String(label || 'subagent').replace(/\s+/g, ' ').trim().slice(0, 40);
  }

  function noteSubagent(parentId, label) {
    const id = String(parentId || '');
    if (!id) return false;
    const existing = state.activeSubagents.get(id);
    if (existing && (!label || existing.label === label)) return false;
    state.activeSubagents.set(id, {
      label: String(label || (existing && existing.label) || ''),
      started: existing ? existing.started : Date.now(),
    });
    return true;
  }

  function clearActivity() {
    state.activeSubagents.clear();
    state.runningToolNames.clear();
  }

  function handleToolUse(block, group) {
    const id = block.id || block.tool_use_id || `tool_${++state.toolSeq}`;
    if (state.toolCards.has(id)) return;
    const name = String(block.name || 'tool');
    const input = block.input && typeof block.input === 'object' ? block.input : {};
    state.runningToolNames.set(id, name);
    if (/^(Agent|Task)$/i.test(name)) {
      noteSubagent(id, subagentLabel(name, input));
      if (window.SubagentBoard) {
        window.SubagentBoard.registerToolUse(id, name, input, {
          parentId: group && group.parent ? group.parent : '',
        });
      }
    }
    const card = window.ChatRender.toolCard(name, input, id);
    state.toolCards.set(id, card);
    state.runningTools.add(id);
    if (/^(Agent|Task)$/i.test(name)) {
      const existing = state.nestedContainers.get(id);
      if (existing && existing !== card.nested) {
        while (existing.firstChild) card.nested.append(existing.firstChild);
        existing.remove();
      }
      if (window.SubagentBoard) {
        window.SubagentBoard.decorate(card.nested, id, {
          name,
          description: input.description,
          type: input.subagent_type || input.subagentType || input.agent_type,
          prompt: input.prompt,
        });
      }
      card.nested.hidden = !card.nested.firstChild;
      state.nestedContainers.set(id, card.nested);
    }
    group.body.append(card.el);
    renderHeader();
  }

  /* --------------------------------------------------------------- groups */
  function ensureGroup(parent, messageId) {
    const tl = timeline();
    if (!tl) return null;
    const parentKey = parent ? String(parent) : '';
    const messageKey = messageId ? String(messageId) : 'stream';
    let key = `${parentKey}|${messageKey}`;
    let group = state.groups.get(key);
    if (!group && messageId) {
      const streamKey = `${parentKey}|stream`;
      const streamed = state.groups.get(streamKey);
      // A stream-level message_stop can arrive before the final blocks, which
      // would mark the stream group finalized even though no block has consumed
      // it yet.  Still migrate such a group; otherwise the final block creates
      // a second group and the same text appears twice.
      if (streamed && (!streamed.finalized || streamed.finalBlocks.size === 0)) {
        state.groups.delete(streamKey);
        for (const [streamMapKey, entry] of Array.from(state.streams)) {
          if (entry.groupKey !== streamKey) continue;
          state.streams.delete(streamMapKey);
          const nextKey = key + streamMapKey.slice(streamKey.length);
          entry.groupKey = key;
          state.streams.set(nextKey, entry);
        }
        streamed.key = key;
        streamed.messageId = messageKey;
        streamed.finalized = false;
        state.groups.set(key, streamed);
        group = streamed;
      }
    }
    if (!group) {
      group = window.ChatRender.assistantGroup();
      group.key = key;
      group.parent = parentKey;
      group.messageId = messageKey;
      group.finalized = false;
      group.finalBlocks = new Set();
      state.groups.set(key, group);
      const container = containerForParent(parentKey);
      if (!container) return null;
      container.hidden = false;
      container.append(group.el);
    }
    return group;
  }

  function containerForParent(parentId) {
    if (!parentId) return timeline();
    let container = state.nestedContainers.get(parentId);
    if (!container) {
      container = state.deps.h('div', { class: 'chat-nested chat-nested-orphan' });
      const tl = timeline();
      if (tl) tl.append(container);
      state.nestedContainers.set(parentId, container);
    }
    if (window.SubagentBoard) window.SubagentBoard.decorate(container, parentId);
    container.hidden = false;
    return container;
  }

  function takeStream(groupKey, blockIndex, kind) {
    const exact = `${groupKey}|${blockIndex}|${kind}`;
    let key = state.streams.has(exact) ? exact : null;
    if (!key) {
      // The runner can report a final block with block_index 0 even when the
      // deltas used the real content index (thinking=0, text=1, tool=2).
      // Consume the oldest unconsumed stream of this kind for the message so
      // the final block replaces it instead of appending a duplicate.
      for (const [candidate, entry] of state.streams) {
        if (entry.groupKey === groupKey && candidate.endsWith(`|${kind}`)) {
          key = candidate;
          break;
        }
      }
    }
    if (!key) return null;
    const entry = state.streams.get(key);
    state.streams.delete(key);
    return entry.controller;
  }

  function deltaInfo(delta) {
    if (typeof delta === 'string') return { text: delta, kind: 'text' };
    if (!delta || typeof delta !== 'object') return null;
    if (delta.delta && typeof delta.delta === 'object') {
      const nested = deltaInfo(delta.delta);
      if (nested) return nested;
    }
    if (typeof delta.delta === 'string') return { text: delta.delta, kind: 'text' };
    if (typeof delta.text === 'string' && (!delta.type || delta.type === 'text_delta')) {
      return { text: delta.text, kind: 'text' };
    }
    if (delta.type === 'thinking_delta') return { text: String(delta.thinking || ''), kind: 'thinking' };
    if (delta.type === 'text_delta') return { text: String(delta.text || ''), kind: 'text' };
    if (delta.type === 'input_json_delta') return null;
    if (typeof delta.thinking === 'string') return { text: delta.thinking, kind: 'thinking' };
    return null;
  }

  function applyDelta(frame) {
    const info = deltaInfo(frame.delta);
    if (!info || !info.text) return;
    const group = ensureGroup(frame.parent_tool_use_id, frame.message_id);
    if (!group) return;
    const blockIndex = Number(frame.block_index) || 0;
    // The runner may flush buffered deltas after the final block event.
    // Ignore them so streaming text cannot duplicate the rendered block.
    if (group.finalized || group.finalBlocks.has(blockIndex)) return;
    const key = `${group.key}|${blockIndex}|${info.kind}`;
    let entry = state.streams.get(key);
    if (!entry) {
      const controller = info.kind === 'thinking'
        ? window.ChatRender.streamThinking()
        : window.ChatRender.streamText();
      entry = { controller, groupKey: group.key };
      state.streams.set(key, entry);
      group.body.append(controller.el);
    }
    entry.controller.append(info.text);
    state.streaming = true;
    removeEmpty();
    scheduleComposerSync();
    scrollIfPinned();
  }

  /* ----------------------------------------------------------- permissions */
  function reconcilePending(list, options) {
    if (!Array.isArray(list)) return;
    const opts = options && typeof options === 'object' ? options : {};
    const prune = opts.prune instanceof Set ? opts.prune : null;
    const ids = new Set();
    const incoming = [];
    for (const permission of list) {
      const id = String(permission && (permission.id || permission.permission_id) || '');
      if (!id) continue;
      ids.add(id);
      incoming.push(permission);
    }
    // The authoritative list can be shorter than our local set when another
    // tab approved/denied, or a request expired while this socket was down.
    // A REST fetch may have started before a new live request arrived; only
    // prune ids that were already local when the fetch began.
    for (const id of Array.from(state.pending.keys())) {
      if (prune && !prune.has(id)) continue;
      if (!ids.has(id)) resolvePermission(id, 'resolved', { message: 'No longer pending' });
    }
    for (const permission of incoming) {
      try {
        addPermission(permission, { reveal: false, track: true });
      } catch (error) {
        console.error('opencloddie: failed to reconcile permission', permission, error);
      }
    }
  }

  function addPermission(permission, options) {
    const perm = permission && typeof permission === 'object' ? permission : {};
    const id = String(perm.id || perm.permission_id || '');
    if (!id) return;
    const opts = options && typeof options === 'object' ? options : {};
    const track = opts.track !== false;
    const reveal = opts.reveal !== false;
    const normalized = Object.assign({}, perm, { id });
    // Only a live, unresolved request belongs in the pending set.  Historical
    // cards and requests resolved while a REST snapshot was in flight must not
    // inflate the pending badge or revive a dead card.
    const status = String(normalized.status || '').toLowerCase();
    const existing = state.permissionCards.get(id);
    const resolvedEntry = state.resolvedPermissions.get(id);
    const resolvedCard = Boolean(existing && existing.el
      && (existing.el.classList.contains('is-resolved')
        || existing.el.classList.contains('is-expired')));
    if (!resolvedEntry && !resolvedCard && track && (!status || status === 'pending')) {
      state.pending.set(id, normalized);
    } else {
      state.pending.delete(id);
    }
    if (existing) {
      if (perm.expires_at) existing.setExpiry(perm.expires_at);
      renderHeader();
      return;
    }
    const card = window.ChatRender.permissionCard(normalized, {
      decide: (decision) => decidePermission(id, decision),
    });
    state.permissionCards.set(id, card);
    if (resolvedEntry) {
      try { card.resolve(resolvedEntry.status || 'resolved', resolvedEntry.decision); } catch (_) {
        /* ignore */
      }
    }
    appendTimeline(card.el);
    renderHeader();
    syncComposer();
    scheduleNotify();
    // On mobile a newly arrived approval can land below the fold.  Reveal it,
    // but never for replayed history and never if it was resolved in the same
    // batch (which used to leave reloads scrolled far above the newest turn).
    if (reveal && track && state.visible && !document.hidden) {
      requestAnimationFrame(() => {
        if (!state.pending.has(id) || !state.visible || document.hidden) return;
        // Reveal the buttons, not the middle of a card that may be taller
        // than the phone viewport.
        const actions = card.el.querySelector(
          '.chat-perm-actions, .chat-question-actions, .chat-perm-deny',
        );
        try {
          (actions || card.el).scrollIntoView({ block: 'center', behavior: 'smooth' });
        } catch (_) { /* ignore */ }
        card.el.classList.add('is-flash');
        setTimeout(() => card.el.classList.remove('is-flash'), 1400);
      });
    }
  }

  function decidePermission(id, decision) {
    const sessionId = state.sessionId;
    const card = state.permissionCards.get(id);
    if (!sessionId) return Promise.reject(new Error('No active chat session'));
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      const message = { t: 'permission', permission_id: id, behavior: decision.behavior };
      if (decision.updated_input !== undefined) message.updated_input = decision.updated_input;
      if (decision.updated_permissions !== undefined) message.updated_permissions = decision.updated_permissions;
      if (decision.message !== undefined) message.message = decision.message;
      try {
        state.ws.send(JSON.stringify(message));
      } catch (error) {
        if (card) card.reset();
        return Promise.reject(error);
      }
      return Promise.resolve();
    }
    return state.deps.api(
      `/api/sessions/${encodeURIComponent(sessionId)}/chat/permissions/${encodeURIComponent(id)}`,
      { method: 'POST', body: decision },
    ).then((result) => {
      if (result && result.status) resolvePermission(id, result.status, decision);
    }).catch((error) => {
      if (card) card.reset();
      throw error;
    });
  }

  function resolvePermission(id, status, decision) {
    const key = String(id || '');
    if (!key) return;
    state.pending.delete(key);
    state.resolvedPermissions.set(key, { status: status || 'resolved', decision: decision || null });
    const card = state.permissionCards.get(key);
    if (card) card.resolve(status, decision);
    renderHeader();
    syncComposer();
    scheduleNotify();
  }

  function resetDecidingCards() {
    for (const card of state.permissionCards.values()) {
      try { card.reset(); } catch (_) { /* ignore */ }
    }
  }

  /* --------------------------------------------------------------- header */
  function humanStatus(status) {
    const value = String(status || '');
    const client = (state.session && state.session.client) || 'claude';
    const who = client === 'claude' ? 'Claude' : client;
    const labels = {
      thinking: `${who} is thinking…`,
      working: `${who} is working…`,
      running: 'Running…',
      streaming: 'Streaming…',
      tool: 'Running a tool…',
      tool_use: 'Running a tool…',
      compacting: 'Compacting context…',
      waiting_permission: 'Waiting for approval…',
      starting: 'Starting…',
      retrying: 'Retrying…',
      interrupting: 'Stopping…',
      handoff: 'Switching modes…',
      rewinding: 'Restoring files…',
      restarting: 'Restarting…',
      idle: 'idle',
      offline: 'offline',
      error: 'error',
    };
    return labels[value] || value || '—';
  }

  function activityBadge() {
    if (window.SubagentBoard && typeof window.SubagentBoard.summary === 'function') {
      const summary = window.SubagentBoard.summary();
      if (summary) return summary;
    }
    const agents = Array.from(state.activeSubagents.values());
    if (agents.length) {
      const labels = Array.from(new Set(agents.map((entry) => entry.label).filter(Boolean)));
      const text = agents.length === 1
        ? (labels[0] ? `subagent: ${labels[0]}` : '1 subagent')
        : `${agents.length} subagents`;
      const title = labels.length
        ? `Subagents running: ${labels.join(', ')}`
        : `${agents.length} subagent(s) running`;
      return { kind: 'is-agents', text, title };
    }
    const tools = Array.from(state.runningToolNames.values());
    if (tools.length) {
      const unique = Array.from(new Set(tools));
      const text = unique.length === 1 ? unique[0] : `${unique[0]} +${unique.length - 1}`;
      return { kind: 'is-tool', text: `tool: ${text}`, title: `Running: ${unique.join(', ')}` };
    }
    return null;
  }

  function renderHeader() {
    const root = node('chat-status');
    if (!root) return;
    const deps = state.deps;
    if (!deps) return;
    // Rebuilding the header closes a native <select> that is currently open
    // (notably on mobile).  Leave it alone while the user is interacting.
    const active = document.activeElement;
    if (active && root.contains(active) && /^(SELECT|INPUT|TEXTAREA)$/.test(active.tagName)) return;
    deps.clear(root);
    const chat = state.chat || {};
    const session = state.session || {};
    const client = session.client || 'claude';
    const mode = modeOf(chat, session);
    const status = chat.status || 'offline';
    const pending = pendingCount();
    const model = chat.model || session.model || '';
    const permissionMode = chat.permission_mode || '';

    let permControl = null;
    if (client !== 'claude') {
      // opencode has no Claude permission modes; approvals are auto-approved
      // by the runner and surfaced as notices.
      permControl = null;
    } else if (mode === 'chat' && !isBusy()) {
      permControl = deps.h(
        'select',
        {
          class: 'chat-perm-select',
          title: 'Claude permission mode (restarts the headless session)',
          'aria-label': 'Permission mode',
          onchange: (event) => setPermissionMode(event.target.value),
        },
        ...PERMISSION_MODES.map((value) => deps.h(
          'option',
          { value },
          PERMISSION_LABELS[value] || value,
        )),
      );
      permControl.value = permissionMode;
    } else {
      permControl = deps.h('span', {
        class: 'badge chat-perm-mode',
        title: 'Claude permission mode',
        text: `perm: ${permissionMode || 'settings'}`,
      });
    }

    const activity = activityBadge();
    let activityEl = null;
    if (activity && activity.clickable && window.SubagentBoard) {
      activityEl = deps.h('button', {
        class: `badge chat-activity chat-activity-button ${activity.kind}`,
        type: 'button',
        title: activity.title,
        text: activity.text,
        'aria-expanded': window.SubagentBoard.isOpen() ? 'true' : 'false',
        'aria-controls': 'chat-subagents',
        onclick: () => window.SubagentBoard.toggle(),
      });
    } else if (activity) {
      activityEl = deps.h('span', {
        class: `badge chat-activity ${activity.kind}`,
        title: activity.title,
        text: activity.text,
      });
    }
    const left = deps.h('div', { class: 'chat-head-left' },
      deps.h('span', {
        class: `badge chat-mode-badge ${mode === 'tui' ? 'is-tty' : mode === 'handoff' ? 'is-handoff' : 'is-chat'}`,
        text: mode === 'chat' ? 'chat' : mode === 'tui' ? 'terminal' : mode,
      }),
      model ? deps.h('code', { class: 'chat-model', text: model }) : null,
      activityEl,
      permControl);
    if (pending > 0 && mode === 'chat') {
      left.append(deps.h('button', {
        class: 'badge chat-pending-badge',
        type: 'button',
        title: `${pending} pending approval(s) — tap to review`,
        onclick: () => reviewPending(),
      }, deps.h('span', { text: String(pending) }), deps.h('span', { text: ' pending' })));
    }
    left.append(deps.h('span', {
      class: `chat-conn ${state.connected ? 'is-live' : state.connecting ? 'is-connecting' : 'is-down'}`,
      title: state.connected ? 'Live connection' : state.connecting ? 'Connecting' : 'Not connected',
      text: state.connected ? 'live' : state.connecting ? 'connecting' : 'offline',
    }));

    const right = deps.h('div', { class: 'chat-head-right' },
      deps.h('span', { class: `chat-state is-${String(status).replace(/[^a-z_]/g, '')}`, text: humanStatus(status) }));
    if (Number(chat.cost_usd)) {
      right.append(deps.h('span', {
        class: 'chat-metric',
        title: 'Estimated total cost for this session',
        text: window.ChatRender.fmtCost(chat.cost_usd),
      }));
    }
    if (Number(chat.tokens_in) || Number(chat.tokens_out)) {
      right.append(deps.h('span', {
        class: 'chat-metric',
        text: `${window.ChatRender.fmtTokens(chat.tokens_in)} in · ${window.ChatRender.fmtTokens(chat.tokens_out)} out`,
      }));
    }
    if (Number(chat.context_tokens)) {
      right.append(deps.h('span', { class: 'chat-metric', text: `${window.ChatRender.fmtTokens(chat.context_tokens)} ctx` }));
    }
    if (mode === 'chat' && state.sessionId) {
      if (state.macros === null && !state.macrosLoading && !state.macrosFailed
        && typeof deps.api === 'function') {
        loadMacros(false, true);
      }
      // One quick-send button per macro, ahead of the management link.  The
      // first click arms it, the second sends the body without touching the
      // composer.
      for (const macro of [BUILTIN_MACRO].concat(state.macros || [])) {
        const key = macroKey(macro);
        const armed = state.macroArmed === key;
        right.append(deps.h('button', {
          class: `chat-macro-quick${armed ? ' is-armed' : ''}`,
          type: 'button',
          'aria-pressed': armed ? 'true' : 'false',
          title: armed
            ? `Click again to send /${macro.name}`
            : `Send /${macro.name} — click twice`,
          text: macro.name,
          onclick: () => {
            if (state.macroArmed === key) sendMacro(macro);
            else setMacroArmed(key);
          },
        }));
      }
      right.append(deps.h('button', {
        class: 'chat-macros',
        type: 'button',
        title: 'Manage saved macros',
        text: 'Macros',
        onclick: openMacros,
      }));
    }
    if (mode === 'chat' && state.sessionId && client === 'claude') {
      right.append(deps.h('button', {
        class: 'chat-clear',
        type: 'button',
        title: 'Delete opencloddie chat history (Claude\'s transcript is untouched)',
        text: 'Clear history',
        onclick: clearHistory,
      }));
    }
    right.append(
      deps.h('button', {
        id: 'chat-jump-user',
        class: 'chat-jump-head',
        type: 'button',
        hidden: true,
        title: 'Jump to your last message',
        text: '↑ Last msg',
        onclick: jumpToLastUser,
      }),
      deps.h('button', {
        id: 'chat-jump-bottom',
        class: 'chat-jump-head',
        type: 'button',
        hidden: true,
        title: 'Jump to the newest message',
        text: '↓ Latest',
        onclick: jumpToBottom,
      }),
    );
    root.append(left, right);
    updateJumpButton();
    syncCheckpointActions();
    if (state.search.open) positionSearchPanel();
  }

  function isNearBottom() {
    const tl = timeline();
    if (!tl) return true;
    return tl.scrollHeight - tl.scrollTop - tl.clientHeight < 140;
  }

  /* ------------------------------------------------------------- composer */
  function canSendNow() {
    const mode = modeOf(state.chat, state.session);
    return Boolean(state.session && state.session.online) && mode === 'chat' && !state.loading;
  }

  function syncComposer() {
    const input = node('chat-input');
    const send = node('chat-send');
    const stop = node('chat-stop');
    const hint = node('chat-composer-hint');
    if (!input || !send || !stop) return;
    const online = Boolean(state.session && state.session.online);
    const mode = modeOf(state.chat, state.session);
    const busy = isBusy();
    const sendable = canSendNow();
    const hasAttachments = state.attachments.length > 0;
    const client = (state.session && state.session.client) || 'claude';
    const imagesAllowed = client === 'claude';
    input.disabled = !sendable;
    send.disabled = !sendable || (!input.value.trim() && !hasAttachments);
    stop.hidden = !busy;
    stop.disabled = !online || String((state.chat && state.chat.status) || '') === 'interrupting';
    const attach = node('chat-attach');
    if (attach) {
      // opencode chat is text-only (the runner rejects image blocks), so do
      // not offer an attachment control that can only produce an error.
      attach.hidden = !imagesAllowed;
      attach.disabled = !sendable;
    }
    const fileInput = node('chat-image-input');
    if (fileInput) fileInput.disabled = !sendable || !imagesAllowed;
    const searchInput = node('chat-search-input');
    if (searchInput) searchInput.disabled = !state.sessionId;
    const searchToggle = node('chat-search-toggle');
    if (searchToggle) searchToggle.disabled = !state.sessionId;
    let text = '';
    if (!state.session) text = '';
    else if (!online) text = 'Session offline — history is read-only';
    else if (mode === 'handoff') text = 'Switching modes…';
    else if (mode !== 'chat') text = 'Switch to chat to send messages';
    else if (state.loading) text = 'Loading chat…';
    else if (!state.connected) text = 'Reconnecting — messages use the REST fallback';
    else if (busy) {
      const client = (state.session && state.session.client) || 'claude';
      text = `${client === 'claude' ? 'Claude' : client} is working…`;
    }
    else text = 'Enter to send · Shift+Enter for newline';
    if (pendingCount()) text = `${pendingCount()} approval pending · ${text}`;
    if (hint) hint.textContent = text;
    const placeholder = sendable ? `Message ${client === 'claude' ? 'Claude' : client}…` : '…';
    if (input.placeholder !== placeholder) input.placeholder = placeholder;
  }

  function scheduleComposerSync() {
    if (state.composerScheduled) return;
    state.composerScheduled = true;
    const run = () => {
      state.composerScheduled = false;
      syncComposer();
    };
    if (window.requestAnimationFrame) window.requestAnimationFrame(run);
    else setTimeout(run, 16);
  }

  function autoResize() {
    const input = node('chat-input');
    if (!input) return;
    input.style.height = 'auto';
    const height = Math.min(160, Math.max(38, input.scrollHeight));
    input.style.height = `${height}px`;
    updateJumpButton();
  }

  function sendViaRest(content, clientMsgId) {
    const sessionId = state.sessionId;
    if (!sessionId) return;
    const el = window.ChatRender.userBubble(content);
    appendTimeline(el);
    state.lastUser = { el, uuid: '' };
    state.optimistic.push({
      text: window.ChatRender.contentText(content).trim(),
      el,
      used: false,
      at: Date.now(),
    });
    pruneOptimistic();
    state.deps.api(`/api/sessions/${encodeURIComponent(sessionId)}/chat/input`, {
      method: 'POST',
      body: { content, client_msg_id: clientMsgId },
    }).then(() => {
      state.streaming = true;
      scheduleComposerSync();
      markReadSoon();
    }).catch((error) => {
      if (state.deps.toast) state.deps.toast(error && error.message ? error.message : 'Message not sent', 'error');
    });
  }

  function buildOutgoingContent(text, attachments) {
    if (!attachments || !attachments.length) return text;
    const blocks = [];
    if (text) blocks.push({ type: 'text', text });
    for (const attachment of attachments) {
      blocks.push({
        type: 'image',
        source: {
          type: 'base64',
          media_type: attachment.media_type,
          data: attachment.data,
        },
      });
    }
    return blocks;
  }

  function setSuggestion(text) {
    state.suggestion = text ? String(text) : '';
    const el = node('chat-suggestion');
    if (!el) return;
    el.hidden = !state.suggestion;
    el.textContent = state.suggestion ? `Suggested: ${state.suggestion}` : '';
  }

  function useSuggestion() {
    const input = node('chat-input');
    if (!input || !state.suggestion) return;
    input.value = state.suggestion;
    input.focus();
    setSuggestion('');
    autoResize();
    syncComposer();
  }

  function dispatchContent(content, clientMsgId) {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      try {
        state.ws.send(JSON.stringify({ t: 'input', client_msg_id: clientMsgId, content }));
        state.streaming = true;
        scheduleComposerSync();
        return;
      } catch (_) { /* fall back to REST */ }
    }
    sendViaRest(content, clientMsgId);
  }

  function notifyCannotSend() {
    if (!state.deps) return;
    if (state.deps.toast) {
      const mode = modeOf(state.chat, state.session);
      if (!state.session || !state.session.online) state.deps.toast('Session is offline', 'warn');
      else if (mode !== 'chat') state.deps.toast('Switch to chat mode to send', 'warn');
      else state.deps.toast('Chat is not ready yet', 'warn');
    }
  }

  function sendMessage() {
    const input = node('chat-input');
    if (!input) return;
    const text = input.value.trim();
    const attachments = state.attachments.slice();
    if (!text && !attachments.length) return;
    if (!canSendNow()) {
      notifyCannotSend();
      return;
    }
    const content = buildOutgoingContent(text, attachments);
    const clientMsgId = uid();
    input.value = '';
    clearAttachments();
    setSuggestion('');
    setMacroArmed('');
    autoResize();
    syncComposer();
    dispatchContent(content, clientMsgId);
  }

  function stopTurn() {
    if (!isBusy()) return;
    const request = { t: 'interrupt', request_id: uid() };
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      try { state.ws.send(JSON.stringify(request)); } catch (_) { /* ignore */ }
    } else if (state.session && state.session.online && state.sessionId) {
      state.deps.api(`/api/sessions/${encodeURIComponent(state.sessionId)}/chat/interrupt`, { method: 'POST' })
        .catch((error) => { if (state.deps.toast) state.deps.toast(error.message, 'error'); });
    }
    state.streaming = false;
    state.chat = Object.assign({}, state.chat || {}, { status: 'interrupting' });
    renderHeader();
    syncComposer();
  }

  /* --------------------------------------------------------------- scroll */
  function scrollIfPinned() {
    if (state.replaying || !state.pinned || state.scrollScheduled) return;
    state.scrollScheduled = true;
    const run = () => {
      state.scrollScheduled = false;
      const tl = timeline();
      if (!tl || !state.pinned || state.replaying) return;
      // The scroll event fired by this assignment must not be mistaken for
      // the reader scrolling away, especially on mobile where content can
      // grow between the scroll and its event.
      state.programmaticScroll = true;
      if (state.programmaticTimer) clearTimeout(state.programmaticTimer);
      tl.scrollTop = tl.scrollHeight;
      state.programmaticTimer = setTimeout(() => {
        state.programmaticScroll = false;
        state.programmaticTimer = null;
      }, 120);
    };
    if (window.requestAnimationFrame) window.requestAnimationFrame(run);
    else setTimeout(run, 16);
  }

  function scrollToBottom(force) {
    if (force) state.pinned = true;
    scrollIfPinned();
  }

  function appendTimeline(child) {
    if (!child) return;
    removeLoading();
    removeEmpty();
    const tl = timeline();
    if (!tl) return;
    tl.append(child);
    scrollIfPinned();
  }

  function removeLoading() {
    const tl = timeline();
    if (!tl) return;
    for (const row of tl.querySelectorAll('.chat-loading')) row.remove();
  }

  function removeEmpty() {
    const tl = timeline();
    if (!tl) return;
    for (const empty of tl.querySelectorAll('.chat-empty')) empty.remove();
  }

  // CLI status messages ("requesting", "retrying", …) describe the current
  // moment, not history.  Keep exactly one live row at the bottom of the
  // transcript and drop it when the turn ends, so an old status cannot keep
  // pulsing after the request is complete.
  function showLiveStatus(text) {
    const tl = timeline();
    if (!tl) return;
    const label = String(text || '');
    let row = tl.querySelector('.chat-status-row.is-status.is-live');
    if (!row) {
      row = window.ChatRender.statusRow(label, { kind: 'status' });
      row.classList.add('is-live');
      appendTimeline(row);
      return;
    }
    const textEl = row.querySelector('.chat-row-text');
    if (textEl) textEl.textContent = label;
    // A later status belongs below any content that streamed since the row
    // was created.
    tl.append(row);
    scrollIfPinned();
  }

  function clearLiveStatus() {
    const tl = timeline();
    if (!tl) return;
    for (const row of tl.querySelectorAll('.chat-status-row.is-live')) row.remove();
  }

  /* ------------------------------------------------------- read + notify */
  function markReadSoon() {
    if (!state.visible || document.hidden || !state.sessionId) return;
    if (state.readTimer) clearTimeout(state.readTimer);
    state.readTimer = setTimeout(() => {
      state.readTimer = null;
      if (!state.visible || document.hidden) return;
      const seq = Math.max(0, Number(state.lastSeq) || 0);
      if (!seq || seq <= state.lastMarkedRead) return;
      state.lastMarkedRead = seq;
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        try { state.ws.send(JSON.stringify({ t: 'read', last_seq: seq })); } catch (_) { /* ignore */ }
      } else if (state.session && state.session.online) {
        state.deps.api(`/api/sessions/${encodeURIComponent(state.sessionId)}/chat/read`, {
          method: 'POST', body: { last_seq: seq },
        }).catch(() => { /* best effort */ });
      }
      if (state.session && state.session.chat) state.session.chat.unread = 0;
      scheduleNotify();
      if (typeof state.deps.onRead === 'function') state.deps.onRead(state.sessionId, seq);
    }, 400);
  }

  function scheduleNotify() {
    if (!state.deps || typeof state.deps.onChatUpdate !== 'function' || !state.sessionId) return;
    if (state.notifyTimer) return;
    state.notifyTimer = setTimeout(() => {
      state.notifyTimer = null;
      if (!state.sessionId) return;
      const chat = state.chat || {};
      const unread = state.visible && !document.hidden
        ? 0
        : Number(chat.unread != null ? chat.unread
          : (state.session && state.session.chat && state.session.chat.unread)) || 0;
      state.deps.onChatUpdate(state.sessionId, {
        mode: modeOf(chat, state.session),
        status: chat.status || 'offline',
        pending: pendingCount(),
        unread,
        last_seq: state.lastSeq,
      });
    }, 150);
  }

  function takeOptimistic(text) {
    const target = String(text || '').trim();
    if (!target) return null;
    const index = state.optimistic.findIndex((entry) => !entry.used && entry.text === target);
    if (index < 0) return null;
    state.optimistic[index].used = true;
    const entry = state.optimistic[index];
    pruneOptimistic();
    return entry;
  }

  function pruneOptimistic() {
    const cutoff = Date.now() - 300000;
    state.optimistic = state.optimistic.filter((entry) => !entry.used && entry.at > cutoff).slice(-50);
  }

  /* ------------------------------------------------------------ attachments */
  function imageMediaType(file) {
    const type = String((file && file.type) || '').toLowerCase();
    if (CHAT_IMAGE_TYPES.has(type)) return type;
    if (type === 'image/jpg') return 'image/jpeg';
    if (type) return '';
    const name = String((file && file.name) || '').toLowerCase();
    if (/\.png$/.test(name)) return 'image/png';
    if (/\.jpe?g$/.test(name)) return 'image/jpeg';
    if (/\.gif$/.test(name)) return 'image/gif';
    if (/\.webp$/.test(name)) return 'image/webp';
    return '';
  }

  function readImageFile(file, mediaType) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error(`Could not read ${file.name || 'image'}`));
      reader.onload = () => {
        const result = String(reader.result || '');
        const comma = result.indexOf(',');
        const header = comma > 0 ? result.slice(0, comma) : '';
        if (!/;base64$/i.test(header) || comma < 0) {
          reject(new Error(`${file.name || 'Image'} could not be encoded`));
          return;
        }
        const data = result.slice(comma + 1);
        if (!data) {
          reject(new Error(`${file.name || 'Image'} is empty`));
          return;
        }
        resolve({
          id: `att_${++state.attachSeq}`,
          name: String(file.name || 'image'),
          media_type: mediaType,
          data,
          bytes: Number(file.size) || 0,
        });
      };
      reader.readAsDataURL(file);
    });
  }

  function addImageFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    const client = (state.session && state.session.client) || 'claude';
    if (client !== 'claude') {
      // The runner rejects image blocks for opencode; drop them here so a
      // paste or drag does not look accepted and then fail the turn.
      if (state.deps && state.deps.toast) {
        state.deps.toast(`Image attachments are not supported for ${client}`, 'warn');
      }
      syncComposer();
      return;
    }
    const rawCount = Number(state.limits.max_input_images);
    const maxCount = Number.isFinite(rawCount) ? Math.max(0, Math.floor(rawCount)) : 4;
    const maxBytes = Math.max(1, Number(state.limits.max_image_bytes) || 5 * 1024 * 1024);
    if (maxCount <= 0) {
      if (state.deps && state.deps.toast) state.deps.toast('Image attachments are disabled', 'warn');
      syncComposer();
      return;
    }
    const accepted = [];
    for (const file of files) {
      if (!file) continue;
      const mediaType = imageMediaType(file);
      if (!mediaType) {
        if (state.deps && state.deps.toast) {
          state.deps.toast(`Unsupported file “${file.name || 'file'}” — use PNG, JPEG, GIF, or WebP`, 'warn');
        }
        continue;
      }
      if (Number(file.size) > maxBytes) {
        if (state.deps && state.deps.toast) {
          state.deps.toast(`“${file.name || 'image'}” is too large (max ${window.ChatRender.fmtBytes(maxBytes)})`, 'warn');
        }
        continue;
      }
      if (state.attachments.length + accepted.length >= maxCount) {
        if (state.deps && state.deps.toast) {
          state.deps.toast(`Up to ${maxCount} images per message`, 'warn');
        }
        break;
      }
      accepted.push({ file, mediaType });
    }
    if (!accepted.length) {
      syncComposer();
      return;
    }
    Promise.all(accepted.map((entry) => readImageFile(entry.file, entry.mediaType).catch((error) => {
      if (state.deps && state.deps.toast) {
        state.deps.toast(error && error.message ? error.message : 'Could not read image', 'error');
      }
      return null;
    }))).then((items) => {
      for (const item of items) {
        if (!item) continue;
        if (state.attachments.length >= maxCount) break;
        state.attachments.push(item);
      }
      renderAttachments();
      syncComposer();
    });
  }

  function renderAttachments() {
    const tray = node('chat-attachments');
    if (!tray || !state.deps) return;
    state.deps.clear(tray);
    tray.hidden = state.attachments.length === 0;
    for (const attachment of state.attachments) {
      const thumb = state.deps.h('img', {
        class: 'chat-attachment-thumb',
        src: `data:${attachment.media_type};base64,${attachment.data}`,
        alt: '',
        loading: 'lazy',
      });
      const remove = state.deps.h('button', {
        class: 'chat-attachment-remove',
        type: 'button',
        title: `Remove ${attachment.name}`,
        'aria-label': `Remove ${attachment.name}`,
        text: '×',
        onclick: () => removeAttachment(attachment.id),
      });
      tray.append(state.deps.h('div', {
        class: 'chat-attachment',
        'data-attachment-id': attachment.id,
        title: `${attachment.name} · ${window.ChatRender.fmtBytes(attachment.bytes)}`,
      }, thumb, state.deps.h('span', { class: 'chat-attachment-name', text: attachment.name }), remove));
    }
  }

  function removeAttachment(id) {
    state.attachments = state.attachments.filter((attachment) => attachment.id !== id);
    renderAttachments();
    syncComposer();
  }

  function clearAttachments() {
    state.attachments = [];
    renderAttachments();
    syncComposer();
  }

  function resetAttachments() {
    state.attachments = [];
    state.dragDepth = 0;
    const composer = node('chat-composer');
    if (composer) composer.classList.remove('is-drag-over');
    renderAttachments();
  }

  function hasFiles(event) {
    const data = event && event.dataTransfer;
    if (!data) return false;
    const types = data.types ? Array.from(data.types) : [];
    return types.indexOf('Files') >= 0;
  }

  function handlePasteImages(event) {
    const data = event.clipboardData;
    if (!data) return;
    const files = [];
    for (const item of Array.from(data.items || [])) {
      if (item.kind !== 'file') continue;
      if (!/^image\//i.test(String(item.type || ''))) continue;
      const file = item.getAsFile();
      if (file) files.push(file);
    }
    if (!files.length) return;
    event.preventDefault();
    addImageFiles(files);
  }

  function buildComposerExtras() {
    const deps = state.deps;
    const composer = node('chat-composer');
    if (!deps || !composer || node('chat-image-input')) return;
    const box = composer.querySelector('.chat-composer-box');
    if (box) {
      const suggestion = deps.h('button', {
        id: 'chat-suggestion',
        class: 'chat-suggestion',
        type: 'button',
        hidden: true,
        title: 'Insert this suggested prompt',
        onclick: useSuggestion,
      });
      box.insertBefore(suggestion, box.firstChild);
      const tray = deps.h('div', { id: 'chat-attachments', class: 'chat-attachments', hidden: true });
      box.insertBefore(tray, box.firstChild);
    }
    const fileInput = deps.h('input', {
      id: 'chat-image-input',
      class: 'chat-image-input',
      type: 'file',
      accept: 'image/png,image/jpeg,image/gif,image/webp',
      multiple: true,
      hidden: true,
      'aria-hidden': 'true',
    });
    fileInput.addEventListener('change', () => {
      // Snapshot the FileList before clearing the input: the live FileList
      // becomes empty when value is reset, which made mobile selections do
      // nothing.
      const files = Array.from(fileInput.files || []);
      fileInput.value = '';
      addImageFiles(files);
    });
    composer.append(fileInput);
    const attach = deps.h('button', {
      id: 'chat-attach',
      class: 'btn btn-ghost btn-sm chat-attach',
      type: 'button',
      title: 'Attach images (PNG, JPEG, GIF, WebP)',
      'aria-label': 'Attach images',
    },
    deps.h('span', { class: 'chat-attach-plus', 'aria-hidden': 'true', text: '+' }),
    deps.h('span', { class: 'chat-attach-label', text: 'Image' }));
    attach.addEventListener('click', () => {
      if (!attach.disabled) fileInput.click();
    });
    const bar = box ? box.querySelector('.chat-composer-bar') : null;
    if (bar) bar.insertBefore(attach, bar.firstChild);

    const input = node('chat-input');
    if (input) input.addEventListener('paste', handlePasteImages);

    const pane = node('chat-pane');
    if (pane) {
      let depth = 0;
      const setDragging = (on) => {
        if (on) composer.classList.add('is-drag-over');
        else composer.classList.remove('is-drag-over');
      };
      pane.addEventListener('dragenter', (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        depth += 1;
        state.dragDepth = depth;
        setDragging(true);
      });
      pane.addEventListener('dragover', (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
        setDragging(true);
      });
      pane.addEventListener('dragleave', () => {
        if (depth <= 0) return;
        depth -= 1;
        state.dragDepth = depth;
        if (!depth) setDragging(false);
      });
      pane.addEventListener('drop', (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        depth = 0;
        state.dragDepth = 0;
        setDragging(false);
        const files = event.dataTransfer ? event.dataTransfer.files : null;
        addImageFiles(files);
      });
    }
  }

  /* ---------------------------------------------------------------- search */
  function buildSearchUI() {
    const deps = state.deps;
    const pane = node('chat-pane');
    if (!deps || !pane || node('chat-search-wrap')) return;
    const input = deps.h('input', {
      id: 'chat-search-input',
      class: 'chat-search-input',
      type: 'search',
      placeholder: 'Search chat…',
      autocomplete: 'off',
      spellcheck: 'false',
      'aria-label': 'Search conversation',
    });
    const toggle = deps.h('button', {
      id: 'chat-search-toggle',
      class: 'icon-btn chat-search-toggle',
      type: 'button',
      title: 'Search conversation',
      'aria-label': 'Search conversation',
      'aria-controls': 'chat-search-panel',
      'aria-expanded': 'false',
    }, deps.h('span', { class: 'chat-search-glyph', 'aria-hidden': 'true', text: '⌕' }));
    const close = deps.h('button', {
      id: 'chat-search-close',
      class: 'icon-btn chat-search-close',
      type: 'button',
      title: 'Close search',
      'aria-label': 'Close search',
      text: '×',
    });
    const wrap = deps.h('div', { id: 'chat-search-wrap', class: 'chat-search-wrap', role: 'search' },
      toggle, input, close);
    const head = deps.h('div', { id: 'chat-search-head', class: 'chat-search-head', text: 'Search' });
    const note = deps.h('div', { id: 'chat-search-note', class: 'chat-search-note' });
    const list = deps.h('div', { id: 'chat-search-results', class: 'chat-search-results' });
    const panel = deps.h('div', { id: 'chat-search-panel', class: 'chat-search-panel', hidden: true },
      head, note, list);
    pane.append(wrap, panel);
    state.search.wrap = wrap;
    state.search.input = input;
    state.search.panel = panel;
    state.search.head = head;
    state.search.note = note;
    state.search.list = list;

    toggle.addEventListener('click', () => {
      if (state.search.open) closeSearch();
      else openSearch();
    });
    close.addEventListener('click', () => closeSearch());
    input.addEventListener('input', onSearchInput);
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeSearch();
        const chatInput = node('chat-input');
        if (chatInput) chatInput.focus();
      } else if (event.key === 'Enter') {
        event.preventDefault();
        if (state.search.timer) { clearTimeout(state.search.timer); state.search.timer = null; }
        const query = input.value.trim();
        if (query) runSearch(query);
      }
    });
    panel.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      closeSearch();
    });
    pane.addEventListener('click', (event) => {
      if (!state.search.open) return;
      const target = event.target;
      if (state.search.wrap.contains(target) || state.search.panel.contains(target)) return;
      closeSearch();
    });
  }

  function openSearch() {
    if (!state.search.wrap || !state.sessionId) return;
    state.search.open = true;
    state.search.wrap.classList.add('is-open');
    const toggle = node('chat-search-toggle');
    if (toggle) toggle.setAttribute('aria-expanded', 'true');
    const pane = node('chat-pane');
    if (pane) pane.classList.add('is-searching');
    state.search.panel.hidden = false;
    positionSearchPanel();
    renderSearchPanel();
    try { state.search.input.focus({ preventScroll: true }); } catch (_) { state.search.input.focus(); }
  }

  function closeSearch() {
    if (state.search.timer) {
      clearTimeout(state.search.timer);
      state.search.timer = null;
    }
    state.search.token += 1;
    state.search.open = false;
    state.search.query = '';
    state.search.lastQuery = '';
    state.search.loading = false;
    state.search.results = null;
    state.search.error = '';
    state.search.hasMore = false;
    if (state.search.wrap) state.search.wrap.classList.remove('is-open');
    const toggle = node('chat-search-toggle');
    if (toggle) toggle.setAttribute('aria-expanded', 'false');
    const pane = node('chat-pane');
    if (pane) pane.classList.remove('is-searching');
    if (state.search.panel) state.search.panel.hidden = true;
    if (state.search.input) state.search.input.value = '';
    if (state.search.head) state.search.head.textContent = 'Search';
    if (state.search.note) state.search.note.textContent = '';
    if (state.search.list && state.deps) state.deps.clear(state.search.list);
  }

  function resetSearch() {
    closeSearch();
  }

  function positionSearchPanel() {
    const panel = state.search.panel;
    if (!panel) return;
    const header = node('chat-status');
    const top = header ? header.offsetTop + header.offsetHeight + 4 : 52;
    panel.style.top = `${Math.max(44, top)}px`;
  }

  function onSearchInput() {
    const input = state.search.input;
    if (!input) return;
    state.search.query = input.value;
    if (state.search.timer) {
      clearTimeout(state.search.timer);
      state.search.timer = null;
    }
    const query = input.value.trim();
    if (!query) {
      state.search.token += 1;
      state.search.lastQuery = '';
      state.search.loading = false;
      state.search.results = null;
      state.search.error = '';
      state.search.hasMore = false;
      renderSearchPanel();
      return;
    }
    state.search.timer = setTimeout(() => {
      state.search.timer = null;
      runSearch(query);
    }, 300);
  }

  function runSearch(query) {
    const sessionId = state.sessionId;
    if (!sessionId || !state.deps || typeof state.deps.api !== 'function') return;
    const token = ++state.search.token;
    state.search.lastQuery = query;
    state.search.loading = true;
    state.search.error = '';
    state.search.results = null;
    state.search.hasMore = false;
    renderSearchPanel();
    state.deps.api(
      `/api/sessions/${encodeURIComponent(sessionId)}/chat/search?q=${encodeURIComponent(query)}&limit=50`,
    ).then((data) => {
      if (token !== state.search.token || state.sessionId !== sessionId) return;
      state.search.loading = false;
      state.search.results = Array.isArray(data && data.events) ? data.events : [];
      state.search.hasMore = Boolean(data && data.has_more);
      renderSearchPanel();
    }).catch((error) => {
      if (token !== state.search.token || state.sessionId !== sessionId) return;
      state.search.loading = false;
      state.search.error = error && error.message ? error.message : 'Search failed';
      renderSearchPanel();
    });
  }

  function renderSearchPanel() {
    const search = state.search;
    if (!search.open || !search.head || !search.note || !search.list || !state.deps) return;
    positionSearchPanel();
    state.deps.clear(search.list);
    const query = search.lastQuery || search.query.trim();
    if (!query) {
      search.head.textContent = 'Search';
      search.note.textContent = 'Type to search messages.';
      return;
    }
    if (search.loading) {
      search.head.textContent = 'Searching…';
      search.note.textContent = '';
      return;
    }
    if (search.error) {
      search.head.textContent = 'Search failed';
      search.note.textContent = search.error;
      return;
    }
    const events = Array.isArray(search.results) ? search.results : [];
    search.head.textContent = events.length
      ? `${events.length} match${events.length === 1 ? '' : 'es'}`
      : 'No matches';
    search.note.textContent = '';
    if (!events.length) {
      search.note.textContent = `No matches for “${query}”.`;
      return;
    }
    if (search.hasMore) search.note.textContent = 'Showing the first 50 matches.';
    for (const event of events) {
      const seq = Number(event && event.seq) || 0;
      const excerpt = window.ChatRender.eventExcerpt(event && event.payload, query) || '(no text)';
      const result = state.deps.h('button', {
        class: 'chat-search-result',
        type: 'button',
        'data-seq': String(seq),
        title: seq ? `Go to event #${seq}` : '',
      },
      state.deps.h('span', { class: 'chat-search-result-meta' },
        state.deps.h('span', { class: 'chat-search-result-seq', text: seq ? `#${seq}` : '?' }),
        state.deps.h('span', { class: 'chat-search-result-kind', text: String((event && event.kind) || 'event') }),
        state.deps.h('span', { class: 'chat-search-result-time', text: fmtWhen(event && event.created_at) })),
      state.deps.h('span', { class: 'chat-search-result-text', text: excerpt }));
      result.addEventListener('click', () => jumpToSeq(seq, result));
      search.list.append(result);
    }
  }

  function fmtWhen(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    const now = new Date();
    const sameDay = date.getFullYear() === now.getFullYear()
      && date.getMonth() === now.getMonth()
      && date.getDate() === now.getDate();
    const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    return sameDay ? time : `${date.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`;
  }

  function jumpToSeq(seq, resultEl) {
    const target = state.seqEls.get(Number(seq));
    if (target && target.isConnected) {
      state.userScrolled = true;
      state.pinned = false;
      try { target.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch (_) { target.scrollIntoView(); }
      target.classList.add('is-search-target');
      setTimeout(() => {
        try { target.classList.remove('is-search-target'); } catch (_) { /* ignore */ }
      }, 2400);
      if (resultEl) resultEl.classList.remove('is-missing');
      if (state.search.note) state.search.note.textContent = '';
      return;
    }
    if (resultEl) resultEl.classList.add('is-missing');
    if (state.search.note) {
      state.search.note.textContent = `Event #${seq} is not in the loaded timeline; the excerpt above is from the server search.`;
    }
  }

  /* ---------------------------------------------------------- checkpoints */
  function handleCheckpoint(payload, seq) {
    const data = payload && typeof payload === 'object' ? payload : {};
    if (isInternalChatContent(String(data.label || ''))) return;
    const uuid = String(data.uuid || data.checkpoint_uuid || '');
    if (!uuid) return;
    const rec = {
      uuid,
      label: String(data.label || ''),
      seq: Number(seq) || 0,
      el: state.lastUser && state.lastUser.el ? state.lastUser.el : null,
    };
    state.checkpoints.set(uuid, rec);
    syncCheckpointAction(rec);
  }

  function rewindBlocked() {
    const status = String((state.chat && state.chat.status) || '');
    return Boolean(state.rewind.busy) || isBusy()
      || status === 'restarting' || status === 'interrupting';
  }

  function syncCheckpointAction(rec) {
    if (!rec || !rec.el || !rec.el.isConnected || !state.deps) return;
    const actions = rec.el.actions || rec.el.querySelector('.chat-user-actions');
    if (!actions) return;
    const client = (state.session && state.session.client) || 'claude';
    const chatMode = modeOf(state.chat, state.session) === 'chat';
    let button = actions.querySelector('.chat-rewind-btn');
    if (!chatMode || client !== 'claude') {
      if (button) button.hidden = true;
      actions.hidden = true;
      return;
    }
    if (!button) {
      button = state.deps.h('button', {
        class: 'chat-rewind-btn',
        type: 'button',
      });
      button.addEventListener('click', () => requestRewind(rec));
      actions.append(button);
    }
    const blocked = rewindBlocked();
    actions.hidden = false;
    button.hidden = false;
    button.disabled = blocked;
    button.textContent = state.rewind.busy ? 'Restoring files…' : 'Restore files to here';
    button.title = blocked && !state.rewind.busy
      ? 'Wait for the current turn to finish before restoring files'
      : 'Restore files to this checkpoint (files only; the conversation is not rewound)';
  }

  function syncCheckpointActions() {
    for (const rec of state.checkpoints.values()) syncCheckpointAction(rec);
  }

  function requestRewind(rec) {
    if (!rec || !rec.uuid || !state.sessionId) return;
    if (modeOf(state.chat, state.session) !== 'chat') {
      if (state.deps.toast) state.deps.toast('Switch to chat mode to restore files', 'warn');
      return;
    }
    if (rewindBlocked()) {
      if (state.deps.toast) state.deps.toast('Wait for the current turn to finish', 'warn');
      return;
    }
    const run = () => {
      const sessionId = state.sessionId;
      state.rewind.busy = true;
      state.rewind.pending = true;
      if (state.rewind.timer) clearTimeout(state.rewind.timer);
      state.rewind.timer = setTimeout(() => {
        state.rewind.timer = null;
        state.rewind.busy = false;
        state.rewind.pending = false;
        syncCheckpointActions();
        if (state.deps.toast) state.deps.toast('Restoring files is taking longer than expected', 'warn');
      }, 45000);
      syncCheckpointActions();
      state.deps.api(`/api/sessions/${encodeURIComponent(sessionId)}/chat/rewind`, {
        method: 'POST',
        body: { checkpoint_uuid: rec.uuid },
      }).then((result) => {
        if (result && result.ok === false) {
          throw new Error(result.error && result.error.message ? result.error.message : 'Could not restore files');
        }
        if (state.deps.toast) state.deps.toast('Restoring files…');
      }).catch((error) => {
        if (state.rewind.timer) {
          clearTimeout(state.rewind.timer);
          state.rewind.timer = null;
        }
        state.rewind.busy = false;
        state.rewind.pending = false;
        syncCheckpointActions();
        const message = error && error.message ? error.message : 'Could not restore files';
        if (state.deps.toast) state.deps.toast(message, 'error');
        appendTimeline(window.ChatRender.errorRow({ message }, { title: 'Restore failed' }));
      });
    };
    if (typeof state.deps.confirmDialog === 'function') {
      state.deps.confirmDialog(
        'Restore files to this checkpoint?',
        'The files on the host will be restored to their state at this point. The conversation is not rewound, and the chat session restarts.',
        { confirmLabel: 'Restore files', danger: true },
      ).then((confirmed) => {
        if (confirmed) run();
      }).catch(() => { /* dismissed */ });
    } else {
      run();
    }
  }

  function cancelRewind() {
    if (state.rewind.timer) { clearTimeout(state.rewind.timer); state.rewind.timer = null; }
    if (state.rewind.refreshTimer) { clearTimeout(state.rewind.refreshTimer); state.rewind.refreshTimer = null; }
    state.rewind.busy = false;
    state.rewind.pending = false;
  }

  function handleRewind(payload) {
    const data = payload && typeof payload === 'object' ? payload : {};
    const ok = data.ok !== false;
    if (state.rewind.timer) { clearTimeout(state.rewind.timer); state.rewind.timer = null; }
    state.rewind.busy = false;
    // Only a rewind we just requested triggers a reload; replaying an old
    // rewind event from the snapshot just renders its status row.
    const shouldRefresh = ok && state.rewind.pending;
    state.rewind.pending = false;
    const message = String(data.message || (ok ? 'Files restored.' : 'Could not restore files.'));
    if (ok) {
      appendTimeline(window.ChatRender.statusRow(message, { kind: 'rewind' }));
      state.chat = Object.assign({}, state.chat || {}, { status: 'idle' });
      if (shouldRefresh) scheduleRewindRefresh();
    } else {
      appendTimeline(window.ChatRender.errorRow({ message }, { title: 'Restore failed' }));
    }
    syncCheckpointActions();
    if (state.deps.toast && (shouldRefresh || !ok)) {
      state.deps.toast(message, ok ? 'info' : 'error');
    }
    renderHeader();
    syncComposer();
  }

  function scheduleRewindRefresh() {
    if (state.rewind.refreshTimer) clearTimeout(state.rewind.refreshTimer);
    state.rewind.refreshTimer = setTimeout(() => {
      state.rewind.refreshTimer = null;
      refreshChat();
    }, 1200);
  }

  function refreshChat() {
    if (!state.sessionId || !state.session || state.loading) return;
    closeSocket();
    resetTimeline();
    loadSnapshot(state.session);
  }

  /* ---------------------------------------------------------------- timers */
  /* Reconcile approvals from the server when a live frame was missed.  The
     modal can always fetch them, but the transcript should show the inline
     card too. */
  function syncPending() {
    if (!state.visible || document.hidden || !state.loaded || !state.session) return;
    const sessionChat = state.session.chat;
    const fromSession = sessionChat && sessionChat.pending != null
      ? Number(sessionChat.pending)
      : NaN;
    const fromChat = Number(state.chat && state.chat.pending_count) || 0;
    // The session-list count is refreshed from the database every few seconds
    // and is the best signal that a request disappeared while our socket was
    // down.  Fall back to the chat state for older summaries.
    const want = Number.isFinite(fromSession) ? fromSession : Math.max(pendingCount(), fromChat);
    // Reconcile both directions: more requests than we know about, or fewer
    // (approved/denied in another tab, or expired).
    if (want === pendingCount()) return;
    if (state.pendingFetch && Date.now() - state.pendingFetch < 5000) return;
    state.pendingFetch = Date.now();
    const sessionId = state.sessionId;
    // Requests can arrive while this GET is in flight; their list is a snapshot
    // from the start of the request, so only prune ids we already had.
    const localBefore = new Set(state.pending.keys());
    state.deps.api(`/api/sessions/${encodeURIComponent(sessionId)}/chat?limit=1`)
      .then((data) => {
        if (state.sessionId !== sessionId) return;
        if (data && data.chat) {
          setChat(data.chat);
          if (state.session && state.session.chat) {
            state.session.chat.pending = Number(data.chat.pending_count) || 0;
          }
        }
        if (Array.isArray(data && data.pending)) {
          reconcilePending(data.pending, { prune: localBefore });
        }
        renderHeader();
        syncComposer();
        scheduleNotify();
        updateJumpButton();
      })
      .catch(() => { /* the modal and the next poll will retry */ });
  }

  function lastUserElement() {
    const timelineEl = timeline();
    if (timelineEl) {
      const users = timelineEl.querySelectorAll('.chat-msg.chat-user');
      if (users.length) return users[users.length - 1];
    }
    return state.lastUser && state.lastUser.el && state.lastUser.el.isConnected
      ? state.lastUser.el
      : null;
  }

  function updateJumpButton() {
    const userButton = node('chat-jump-user');
    const bottomButton = node('chat-jump-bottom');
    if (!userButton || !bottomButton) return;
    const timelineEl = timeline();
    const last = lastUserElement();
    let userOff = false;
    if (state.visible && last && timelineEl) {
      const rect = last.getBoundingClientRect();
      const area = timelineEl.getBoundingClientRect();
      userOff = rect.bottom < area.top || rect.top > area.bottom;
    }
    userButton.hidden = !(state.visible && userOff);
    bottomButton.hidden = !(state.visible && !state.pinned && timelineEl
      && timelineEl.scrollHeight > timelineEl.clientHeight + 4);
  }

  function jumpToLastUser() {
    const last = lastUserElement();
    if (!last) return;
    // This is an explicit navigation gesture; the resulting scroll events must
    // not be reclassified as restoration and re-pinned to the bottom.
    state.userScrolled = true;
    state.pinned = false;
    // Instant, not smooth: a long transcript can take too long to animate and
    // the reader can end up somewhere other than their message.
    try { last.scrollIntoView({ block: 'center', behavior: 'auto' }); } catch (_) {
      try { last.scrollIntoView(); } catch (_) { /* ignore */ }
    }
    updateJumpButton();
  }

  function jumpToBottom() {
    state.userScrolled = true;
    state.pinned = true;
    scrollToBottom(true);
    updateJumpButton();
  }

  function startTick() {
    stopTick();
    state.tickTimer = setInterval(() => {
      if (!state.visible || document.hidden) return;
      for (const [id, card] of state.permissionCards) {
        if (!state.pending.has(id)) continue;
        try { card.tick(); } catch (_) { /* ignore */ }
      }
      syncPending();
      updateJumpButton();
    }, 1000);
  }

  function stopTick() {
    if (state.tickTimer) {
      clearInterval(state.tickTimer);
      state.tickTimer = null;
    }
  }

  function stopTimers() {
    stopTick();
    if (state.readTimer) { clearTimeout(state.readTimer); state.readTimer = null; }
    if (state.notifyTimer) { clearTimeout(state.notifyTimer); state.notifyTimer = null; }
  }

  /* ------------------------------------------------------------------ bind */
  function bindOnce() {
    if (state.bound) return;
    state.bound = true;
    const input = node('chat-input');
    if (input) {
      input.addEventListener('input', () => { autoResize(); syncComposer(); });
      input.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
        event.preventDefault();
        sendMessage();
      });
    }
    const send = node('chat-send');
    if (send) send.addEventListener('click', sendMessage);
    const stop = node('chat-stop');
    if (stop) stop.addEventListener('click', stopTurn);
    const tl = timeline();
    if (tl) {
      tl.addEventListener('scroll', () => {
        // Before the reader has actually gestured, a scroll here is browser
        // scroll restoration or layout settling; keep treating it as pinned
        // so the delayed re-pin can land on the newest message.
        state.pinned = state.programmaticScroll
          ? true
          : (state.userScrolled ? isNearBottom() : true);
        // Pull older pages only after a real reader gesture.  A reload can
        // restore the scroll container to the top; auto-paging there used to
        // prepend an older 500-event page and make the view "roll back".
        if (state.userScrolled && tl.scrollTop < 120 && state.hasOlder
          && !state.loadingOlder && !state.loading) {
          loadOlder();
        }
        updateJumpButton();
      }, { passive: true });
      const markScrolled = () => { state.userScrolled = true; };
      tl.addEventListener('wheel', markScrolled, { passive: true });
      tl.addEventListener('touchmove', markScrolled, { passive: true });
      tl.addEventListener('pointerdown', markScrolled, { passive: true });
      tl.addEventListener('keydown', markScrolled);
      // Markdown, tool cards, images, fonts and the composer can all change
      // layout after the first scroll-to-bottom.  While the reader is pinned,
      // keep the newest message visible instead of stranding them above it.
      if (window.MutationObserver) {
        const observer = new MutationObserver(() => {
          if (state.pinned && state.visible) scrollIfPinned();
        });
        observer.observe(tl, { childList: true, subtree: true, characterData: true });
        state.timelineObserver = observer;
      }
      tl.addEventListener('load', () => {
        if (state.pinned && state.visible) scrollIfPinned();
      }, true);
      if (document.fonts && document.fonts.ready && typeof document.fonts.ready.then === 'function') {
        document.fonts.ready
          .then(() => { if (state.pinned && state.visible) scrollIfPinned(); })
          .catch(() => {});
      }
    }
    window.addEventListener('resize', () => {
      if (state.search.open) positionSearchPanel();
      // Mobile keyboards and rotating screens change the viewport after the
      // fact; restore the bottom if the reader was pinned there.
      setTimeout(() => { if (state.pinned) scrollIfPinned(); }, 80);
      updateJumpButton();
    }, { passive: true });
    window.addEventListener('pageshow', () => {
      if (!state.visible) return;
      setTimeout(() => {
        if (state.pinned) scrollToBottom(true);
        updateJumpButton();
      }, 0);
    });
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) { stopTick(); return; }
      if (!state.visible) return;
      startTick();
      if (!state.ws && !state.connecting && !state.loading) connect(state.lastSeq);
      markReadSoon();
      updateJumpButton();
    });
  }

  window.ChatView = { init, show, hide, destroy, handoff, focusPending, reviewPending };
})();
