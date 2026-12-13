(() => {
  'use strict';

  const byId = (id) => document.getElementById(id);
  const controls = {
    main: byId('conversation'), welcome: byId('welcome'), opening: byId('opening'),
    thread: byId('thread'), title: byId('thread-title'), transcript: byId('transcript'),
    pendingMessage: byId('pending-message'), pendingText: byId('pending-text'),
    status: byId('consult-status'), statusCard: byId('status-card'), message: byId('message'),
    messageError: byId('message-error'), send: byId('send'), newChat: byId('new-chat'),
    stop: byId('stop-waiting'), check: byId('check-reply'), retry: byId('retry-reply'), reopen: byId('retry-open'),
    history: byId('history-dialog'), historyStatus: byId('history-status'), historyList: byId('history-list'),
    historyRetry: byId('history-retry'), language: byId('language-dialog'),
    deleteDialog: byId('delete-dialog'), deleteError: byId('delete-error'),
  };
  const idPattern = /^[a-f0-9]{32}$/;
  const workspaceKey = 'aiCoach.consultationTab.v1';
  const preferenceKey = 'aiCoach.consultationLanguage.v1';
  const releasedLanguages = new Set(['en']);
  const statuses = {
    clarify: 'Waiting for your input',
    directions: 'Choose a direction',
    review: 'Professional guidance recommended',
    limited: 'Limited guidance',
    out_of_scope: 'Outside this consultation',
    uncertain: 'Needs more information',
  };
  const errors = {
    coach_unavailable: 'The local model is unavailable. You can edit your message or try again.',
    coach_busy: 'The local model is busy. You can edit your message or try again in a moment.',
    coach_timeout: 'The local model took too long. You can edit your message or try again.',
    coach_boundary: 'AI Coach could not verify a reply. You can edit your message or try again.',
    coach_sources: 'AI Coach could not verify the sources for a reply. You can edit your message or try again.',
    coach_format: 'AI Coach could not prepare a usable reply. You can edit your message or try again.',
    coach_generation: 'The local model could not reply. You can edit your message or try again.',
    coach_context: 'This chat has too much context for the local model. Try a shorter question or start a new chat.',
    request_pending: 'The original request is still running. Check for its reply before retrying.',
    stale_revision: 'This chat changed in another tab. The latest saved messages are shown below.',
    idempotency_conflict: 'This request changed while being saved. Check the original reply before retrying.',
    direction_unavailable: 'That direction is no longer available. Choose a current direction or enter a message.',
    invalid_field: 'Check your message and try again.',
    invalid_input: 'Check your message and try again.',
    invalid_turn_input: 'Send one message or choose one direction.',
    unsupported_language: 'English is the available consultation language.',
    language_conflict: 'Start a new chat to change the consultation language.',
    chat_limit: 'This chat is full. Start a new chat to continue.',

  };

  // These server errors are returned before the turn is saved.
  const confirmedFailures = new Set([
    'direction_unavailable', 'invalid_field', 'invalid_input', 'invalid_turn_input',
    'unsupported_language', 'language_conflict', 'chat_limit',
    'coach_unavailable', 'coach_busy', 'coach_timeout', 'coach_boundary', 'coach_sources',
    'coach_format', 'coach_generation', 'coach_context',
  ]);

  function readTab() {
    try {
      const value = JSON.parse(sessionStorage.getItem(workspaceKey));
      if (value && value.drafts && value.requests) return value;
    } catch {
      // The page also works with temporary, in-memory drafts.
    }
    return { drafts: {}, requests: {} };
  }

  function saveTab() {
    try { sessionStorage.setItem(workspaceKey, JSON.stringify(tab)); }
    catch { /* Live controls still retain the current text. */ }
  }

  function getPreference() {
    try { return localStorage.getItem(preferenceKey) === 'auto' ? 'auto' : 'en'; }
    catch { return 'en'; }
  }

  function resolvedLanguage() {
    const languages = (navigator.languages?.length ? navigator.languages : [navigator.language])
      .map((language) => String(language || '').toLowerCase().split('-')[0]);
    const browserLanguage = languages.find((language) => releasedLanguages.has(language));
    return preference === 'auto' && browserLanguage
      ? { code: browserLanguage, detail: 'Using English from your browser language preferences.' }
      : { code: 'en', detail: preference === 'auto' ? 'Using English as the fallback.' : 'Using English.' };
  }

  function urlId() {
    const candidate = new URL(location.href).searchParams.get('consultation');
    return idPattern.test(candidate || '') ? candidate : '';
  }

  function setUrl(id) {
    const url = new URL(location.href);
    if (id) url.searchParams.set('consultation', id);
    else url.searchParams.delete('consultation');
    history.replaceState(null, '', url);
  }

  function newId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) => n.toString(16).padStart(2, '0')).join('');
  }

  class ApiError extends Error {
    constructor(code, status) {
      super(code);
      this.code = code;
      this.status = status;
    }
  }

  async function api(path = '', { method = 'GET', body, signal, timeout = 9000 } = {}) {
    const controller = new AbortController();
    const cancel = () => controller.abort();
    if (signal?.aborted) cancel();
    else signal?.addEventListener('abort', cancel, { once: true });
    const timer = window.setTimeout(cancel, timeout);
    try {
      const response = await fetch('/api/consultations' + path, {
        method,
        cache: 'no-store',
        signal: controller.signal,
        ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
      });
      const result = await response.json();
      if (!response.ok) throw new ApiError(result.code || 'request_failed', response.status);
      return result;
    } finally {
      window.clearTimeout(timer);
      signal?.removeEventListener('abort', cancel);
    }
  }

  async function lookup(id) {
    try {
      const { consultation: value } = await api('/' + id);
      if (value?.id !== id || !Array.isArray(value.turns) || !Number.isInteger(value.revision)) {
        throw new ApiError('invalid_response', 0);
      }
      return value;
    } catch (error) {
      if (error.status === 404) return null;
      throw error;
    }
  }

  function make(tag, className, value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value !== undefined) node.textContent = value;
    return node;
  }

  const tab = readTab();
  let preference = getPreference();
  let activeId = urlId();
  let current = null;
  let state = 'idle';
  let statusText = '';
  let sender = null;
  let navigation = 0;
  let historyVersion = 0;
  let deleteTarget = null;
  let deleting = false;

  const draftKey = () => activeId || 'new';
  const pending = () => tab.requests[activeId];
  const busy = () => ['opening', 'sending', 'checking'].includes(state);
  const lastDirections = () => current?.turns[current.turns.length - 1]?.result?.directions || [];

  function saveDraft() {
    const key = draftKey();
    if (controls.message.value) tab.drafts[key] = controls.message.value;
    else delete tab.drafts[key];
    saveTab();
  }

  function mark(nextState, message = '') {
    state = nextState;
    statusText = message;
    drawControls();
  }

  function drawControls() {
    const hasTurns = Boolean(current?.turns.length);
    const locked = busy() || state === 'opening-error';
    const original = pending();
    controls.welcome.hidden = hasTurns || state === 'opening' || state === 'opening-error' || Boolean(original);
    controls.opening.hidden = state !== 'opening';
    controls.thread.hidden = !hasTurns;
    controls.pendingMessage.hidden = !original || state === 'opening';
    if (original) {
      controls.pendingText.textContent = original.message ||
        lastDirections().find((option) => option.id === original.directionId)?.label ||
        'Selected a suggested direction.';
    }
    controls.message.disabled = locked;
    controls.send.disabled = locked || Boolean(original) || !controls.message.value.trim();
    controls.newChat.disabled = busy();
    controls.statusCard.hidden = !statusText;
    controls.statusCard.dataset.level = state === 'sending' || state === 'checking' ? 'waiting' : state;
    if (controls.status.textContent !== statusText) controls.status.textContent = statusText;
    if (state === 'sending') controls.statusCard.scrollIntoView({ block: 'nearest' });
    controls.stop.hidden = state !== 'sending';
    controls.check.hidden = !original || busy();
    controls.retry.hidden = !original || busy();
    controls.reopen.hidden = state !== 'opening-error';
    const directions = controls.transcript.querySelectorAll('[data-direction], [data-suggestion]');
    directions.forEach((button) => { button.disabled = locked || Boolean(original); });
  }

  function contextLine(state) {
    const goal = { strength: 'Strength', move: 'Easy movement', mobility: 'Mobility' }[state.goal];
    const equipment = state.equipment || {};
    const labels = [
      goal, { seated: 'Seated only', standing: 'Standing only' }[state.posture],
      state.smallSpace && 'Small space', state.noFloor && 'No floor work',
      state.equipmentFree ? 'No equipment' : equipment.band === false ? 'No band' :
        state.bandStyle === 'loop' ? 'Loop band' : equipment.band && 'Resistance band',
      equipment.dumbbell && 'Dumbbells', equipment.chair && 'Sturdy chair',
    ].filter(Boolean);
    const row = make('div', 'context-line');
    row.setAttribute('role', 'group');
    row.setAttribute('aria-label', 'Details used for these options');
    for (const label of labels) row.append(make('span', '', label));
    return row;
  }

  function answerFeedback(chatId, turn) {
    const group = make('section', 'feedback');
    group.setAttribute('aria-label', 'Optional answer feedback');
    group.append(make('p', '', 'Optional · Tap a selection again to remove it.'));
    const status = make('p');
    status.setAttribute('role', 'status');
    const buttons = [];
    const refresh = () => {
      for (const { button, key, value } of buttons) {
        button.setAttribute('aria-pressed', String(turn.feedback?.[key] === value));
      }
    };
    for (const [key, label] of [['helpful', 'Was this helpful?'], ['solved', 'Did this answer your question?']]) {
      const row = make('div', 'feedback-row');
      row.setAttribute('role', 'group');
      row.setAttribute('aria-label', label);
      row.append(make('span', '', label));
      for (const value of [true, false]) {
        const button = make('button', '', value ? 'Yes' : 'No');
        button.type = 'button';
        buttons.push({ button, key, value });
        button.addEventListener('click', async () => {
          const choice = turn.feedback?.[key] === value ? null : value;
          buttons.forEach((entry) => { entry.button.disabled = true; });
          status.textContent = 'Saving…';
          try {
            const result = await api('/' + chatId + '/feedback', {
              method: 'POST', body: { turnId: turn.id, [key]: choice },
            });
            turn.feedback = result.feedback;
            refresh();
            status.textContent = choice === null ? 'Selection removed.' :
              choice ? 'Saved with this answer.' : 'Saved. You can tell me what changed or ask a follow-up below.';
          } catch (error) {
            status.textContent = error.status === 404 ? 'This answer is no longer available.' :
              'Could not confirm your feedback. Refresh to check it or try again.';
          } finally {
            buttons.forEach((entry) => { entry.button.disabled = false; });
          }
        });
        row.append(button);
      }
      group.append(row);
    }
    group.append(status);
    refresh();
    return group;
  }

  function drawThread() {
    const oldTurnCount = controls.transcript.childElementCount;
    const turns = current?.turns || [];
    controls.title.textContent = current?.title || 'Consultation';
    controls.transcript.replaceChildren();
    let previousDirections = [];
    for (const [index, turn] of turns.entries()) {
      const item = make('li', 'turn');
      const user = make('article', 'bubble bubble-user');
      const direction = previousDirections.find((candidate) => candidate.id === turn.input?.directionId);
      const input = turn.input?.message || direction?.label || 'Selected a suggested direction.';
      user.append(make('p', 'bubble-label', 'You'), make('p', 'bubble-body', input));
      const reply = turn.result || {};
      const agent = make('article', 'bubble bubble-coach');
      agent.dataset.outcome = reply.kind || '';
      agent.append(make('p', 'bubble-label', 'AI Coach'));
      const directions = Array.isArray(reply.directions) ? reply.directions : [];
      const status = directions.length ? '' : statuses[reply.kind];
      if (status) agent.append(make('p', 'bubble-status', status));
      agent.append(make('p', 'bubble-body', reply.text || 'This saved reply could not be displayed.'));

      if (index === turns.length - 1 && directions.length) {
        const line = contextLine(reply.state || {});
        if (line.childElementCount) agent.append(line);
        const group = make('div', 'direction-group');
        for (const option of directions) {
          if (!option.id || !option.label) continue;
          const button = make('button', '', option.label);
          button.type = 'button';
          button.dataset.direction = option.id;
          if (option.description) button.append(make('small', '', option.description));
          group.append(button);
        }
        agent.append(group);
      } else if (index === turns.length - 1 && reply.kind === 'clarify') {
        const group = make('div', 'direction-group');
        const suggestions = {
          goal: [['Show me some options', 'I’m not sure. Show me options.'],
            ['Strength', 'I want to build strength.'], ['Easy movement', 'I just want to get moving.'],
            ['Mobility', 'I want to practice mobility.']],
          band_available: [['Yes, I have it', 'I have a resistance band.'], ['No band today', 'I don’t have a band.']],
          equipment_free: [['Yes, no equipment', 'Yes'], ['Keep my details', 'No']],
          chair: [['Yes, a sturdy chair without wheels', 'Yes'], ['No', 'No']],
          exercise_variant: [['Yes, on my knees', 'Yes']],
        };
        for (const [label, text] of suggestions[reply.missing?.[0]] || []) {
          const example = make('button', '', label);
          example.type = 'button';
          example.dataset.suggestion = text;
          group.append(example);
        }
        if (group.childElementCount) agent.append(group);
      }

      const sources = Array.isArray(reply.sources) ? reply.sources : [];
      if (sources.length) {
        const list = make('ul', 'source-list');
        list.setAttribute('aria-label', 'Sources');
        for (const source of sources) {
          const item = make('li');
          const label = source.title || source.id || 'Source';
          if (typeof source.url === 'string' && source.url.startsWith('https://')) {
            const link = make('a', '', label);
            link.href = source.url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.setAttribute('aria-label', label + ' (opens in a new tab)');
            item.append(link);
          } else item.textContent = label;
          list.append(item);
        }
        agent.append(list);
      }
      if (reply.mode === 'local-model' || reply.mode === 'rule-boundary') {
        const detail = make('details', 'response-details');
        detail.append(make('summary', '', 'Response details'), make('p', '',
          reply.mode === 'local-model' ? 'Local model' + (reply.model ? ' · ' + reply.model : '') : 'Consultation rules'));
        if (reply.knowledgeVersion) detail.append(make('p', '', 'Knowledge version: ' + reply.knowledgeVersion));
        agent.append(detail);
      }
      if (reply.kind === 'answer' && turn.id) agent.append(answerFeedback(current.id, turn));
      item.append(user, agent);
      controls.transcript.append(item);
      previousDirections = directions;
    }
    drawControls();
    if (turns.length > oldTurnCount && oldTurnCount) {
      controls.transcript.lastElementChild.lastElementChild.scrollIntoView({ block: 'nearest' });
    }
  }

  function fitMessage() {
    controls.message.style.height = 'auto';
    controls.message.style.height = Math.min(150, Math.max(46, controls.message.scrollHeight + 2)) + 'px';
  }

  function showFieldError(message = '') {
    controls.messageError.hidden = !message;
    controls.messageError.textContent = message;
    if (message) controls.message.setAttribute('aria-invalid', 'true');
    else controls.message.removeAttribute('aria-invalid');
  }

  function clearRequest(request, { accepted = false } = {}) {
    if (pending()?.requestId !== request.requestId) return;
    delete tab.requests[activeId];
    if (accepted && request.message && controls.message.value.trim() === request.message) {
      controls.message.value = '';
      fitMessage();
    }
    saveDraft();
  }

  function accept(value, request) {
    current = value;
    clearRequest(request, { accepted: true });
    mark('idle', 'Reply saved.');
    drawThread();
    if (current.turns.length === 1) {
      controls.transcript.lastElementChild.lastElementChild.scrollIntoView({ block: 'nearest' });
    }
  }

  function hasReply(value, request) {
    return value?.turns.some((turn) => turn.requestId === request.requestId);
  }

  async function openConversation(id) {
    const thisNavigation = ++navigation;
    activeId = id;
    current = null;
    controls.message.value = tab.drafts[draftKey()] || '';
    fitMessage();
    showFieldError();
    setUrl(id);
    mark(id ? 'opening' : 'idle');
    drawThread();
    if (!id) return;

    try {
      const conversation = await lookup(id);
      if (thisNavigation !== navigation) return;
      current = conversation;
      const request = pending();
      if (request && hasReply(conversation, request)) {
        accept(conversation, request);
        return;
      }
      if (request) {
        mark('uncertain', 'The original reply is not saved yet. Check for it or retry the same request.');
      } else if (!conversation) {
        const draft = controls.message.value;
        delete tab.drafts[id];
        await openConversation('');
        if (draft) {
          controls.message.value = draft;
          saveDraft();
          fitMessage();
        }
        mark('error', 'This consultation is no longer available. You can start a new chat.');
      } else {
        mark('idle');
      }
      drawThread();
    } catch {
      if (thisNavigation === navigation) mark('opening-error', 'Could not open this consultation. Try again to reload it.');
    }
  }

  function createRequest(input) {
    if (!activeId) {
      activeId = newId();
      delete tab.drafts.new;
      setUrl(activeId);
    }
    saveDraft();
    const request = {
      requestId: newId(), expectedRevision: current?.revision || 0, language: resolvedLanguage().code, ...input,
    };
    tab.requests[activeId] = request;
    saveTab();
    return request;
  }

  async function recover(request, retry = false) {
    const id = activeId;
    mark('checking', 'Checking the local server for the original reply…');
    try {
      const latest = await lookup(id);
      if (hasReply(latest, request)) {
        accept(latest, request);
        return;
      }
      current = latest;
      if (latest && latest.revision !== request.expectedRevision) {
        if (request.directionId && !lastDirections().some((option) => option.id === request.directionId)) {
          clearRequest(request);
          mark('error', errors.direction_unavailable);
        } else {
          // Contract: only a definite revision rejection lets this client rebase a request.
          if (request.rejectedRevision) {
            request.expectedRevision = latest.revision;
            delete request.rejectedRevision;
            saveTab();
            mark('uncertain', 'Newer replies were recovered. Review them, then retry the original request.');
          } else {
            mark('uncertain', 'Newer replies were recovered. The original request may still be processing. Check again shortly.');
          }
        }
        drawThread();
        return;
      }
      if (retry) {
        await sendRequest(request);
        return;
      }
      mark('uncertain', 'No reply is saved yet. Check again or retry the original request.');
      drawThread();
    } catch {
      mark('uncertain', 'The server could not be reached. Your draft is still here. Check again once reconnected.');
    }
  }

  async function sendRequest(request) {
    const controller = new AbortController();
    sender = controller;
    mark('sending', 'Waiting for AI Coach to reply…');
    try {
      const { rejectedRevision, ...body } = request;
      const result = await api('/' + activeId + '/turns', {
        method: 'POST', body, signal: controller.signal, timeout: 90000,
      });
      const value = result.consultation;
      if (value?.id !== activeId || !Array.isArray(value.turns) || !hasReply(value, request)) {
        throw new ApiError('invalid_response', 0);
      }
      accept(value, request);
    } catch (error) {
      if (controller.signal.aborted) {
        mark('uncertain', 'You stopped waiting. The server may still finish. Check for the reply before resending.');
      } else if (error.code === 'stale_revision') {
        request.rejectedRevision = true;
        saveTab();
        await recover(request);
      } else if (confirmedFailures.has(error.code)) {
        clearRequest(request);
        mark('error', errors[error.code]);
      } else if (error.code === 'not_found') {
        clearRequest(request);
        const draft = controls.message.value;
        await openConversation('');
        controls.message.value = draft;
        saveDraft();
        fitMessage();
        mark('error', 'This consultation was removed. Your message can be sent in a new chat.');
      } else {
        mark('uncertain', errors[error.code] || 'The reply status is unknown. Check for the original reply before resending.');
      }
    } finally {
      if (sender === controller) sender = null;
    }
  }

  function startInput(input) {
    if (busy() || pending() || state === 'opening-error') return;
    showFieldError();
    sendRequest(createRequest(input));
  }

  function showDate(value) {
    const time = new Date(value);
    return Number.isNaN(time.getTime()) ? '' : new Intl.DateTimeFormat('en', {
      dateStyle: 'medium', timeStyle: 'short',
    }).format(time);
  }

  async function loadHistory() {
    const version = ++historyVersion;
    controls.historyStatus.textContent = 'Loading history…';
    controls.historyRetry.hidden = true;
    controls.historyList.replaceChildren();
    try {
      const result = await api();
      if (version !== historyVersion) return;
      if (!Array.isArray(result.consultations)) throw new ApiError('invalid_response', 0);
      controls.historyStatus.textContent = result.consultations.length ? '' : 'No consultations saved yet.';
      for (const record of result.consultations) {
        if (!idPattern.test(record.id || '')) continue;
        const row = make('li');
        const title = record.title || 'Consultation';
        const open = make('button', '', title);
        open.type = 'button';
        open.dataset.openId = record.id;
        open.disabled = busy();
        if (record.id === activeId) open.setAttribute('aria-current', 'true');
        open.append(make('small', '', showDate(record.updatedAt)));
        const remove = make('button', '', 'Delete');
        remove.type = 'button';
        remove.dataset.deleteId = record.id;
        remove.dataset.title = title;
        remove.disabled = busy();
        remove.setAttribute('aria-label', 'Delete ' + title);
        row.append(open, remove);
        controls.historyList.append(row);
      }
    } catch {
      if (version !== historyVersion) return;
      controls.historyStatus.textContent = 'Could not load history. You can reload it.';
      controls.historyRetry.hidden = false;
    }
  }

  function showDelete(record) {
    deleteTarget = record;
    byId('delete-message').textContent = '“' + record.title + '” and its replies will be removed from this workspace.';
    controls.deleteError.hidden = true;
    controls.deleteDialog.showModal();
    byId('delete-cancel').focus();
  }

  async function removeConsultation() {
    if (!deleteTarget || deleting) return;
    const { id } = deleteTarget;
    deleting = true;
    const cancel = byId('delete-cancel');
    const confirm = byId('delete-confirm');
    cancel.disabled = true;
    confirm.disabled = true;
    confirm.textContent = 'Deleting…';
    controls.deleteError.hidden = true;
    try {
      const value = await api('/' + id, { method: 'DELETE' });
      if (value.deleted !== true) throw new ApiError('invalid_response', 0);
    } catch (error) {
      if (error.status !== 404) {
        controls.deleteError.textContent = 'Could not confirm deletion. You can try again.';
        controls.deleteError.hidden = false;
        return;
      }
    } finally {
      deleting = false;
      cancel.disabled = false;
      confirm.disabled = false;
      confirm.textContent = 'Delete permanently';
    }
    delete tab.drafts[id];
    delete tab.requests[id];
    saveTab();
    if (id === activeId) {
      await openConversation('');
      mark('idle', 'Consultation deleted.');
    }
    controls.deleteDialog.close();
    await loadHistory();
    controls.history.querySelector('.close-button').focus();
  }

  function showLanguage() {
    const language = resolvedLanguage();
    for (const option of controls.language.querySelectorAll('[name="language"]')) {
      option.checked = option.value === preference;
    }
    byId('language-result').textContent = language.detail;
    byId('language-open').setAttribute('aria-label', 'Language: ' + (preference === 'auto' ? 'Auto, English in use' : 'English'));
  }

  controls.message.addEventListener('input', () => {
    showFieldError();
    fitMessage();
    saveDraft();
    drawControls();
  });
  byId('ask-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const message = controls.message.value.trim();
    if (!message || message.length > 800) {
      showFieldError('Enter a message of up to 800 characters.');
      return;
    }
    startInput({ message });
  });
  function useSuggestion(button) {
    if (!button || controls.message.disabled || pending()) return;
    const suggestion = button.dataset.suggestion;
    const draft = controls.message.value.trim();
    if (draft && draft !== suggestion && !window.confirm('Replace your current draft with this example?')) {
      controls.message.focus();
      return;
    }
    controls.message.value = suggestion;
    controls.message.dispatchEvent(new Event('input'));
    controls.message.focus();
  }

  controls.welcome.addEventListener('click', (event) => useSuggestion(event.target.closest('[data-suggestion]')));
  controls.transcript.addEventListener('click', (event) => {
    const button = event.target.closest('[data-direction]');
    if (button) startInput({ directionId: button.dataset.direction });
    else useSuggestion(event.target.closest('[data-suggestion]'));
  });
  controls.newChat.addEventListener('click', async () => {
    await openConversation('');
    controls.message.focus();
  });
  controls.stop.addEventListener('click', () => sender?.abort());
  controls.check.addEventListener('click', () => { if (pending() && !busy()) recover(pending()); });
  controls.retry.addEventListener('click', () => { if (pending() && !busy()) recover(pending(), true); });
  controls.reopen.addEventListener('click', () => openConversation(activeId));

  byId('history-open').addEventListener('click', () => {
    controls.history.showModal();
    loadHistory();
  });
  controls.historyRetry.addEventListener('click', loadHistory);
  controls.historyList.addEventListener('click', async (event) => {
    const button = event.target.closest('button');
    if (!button || busy()) return;
    if (button.dataset.deleteId) {
      showDelete({ id: button.dataset.deleteId, title: button.dataset.title });
    } else if (button.dataset.openId) {
      controls.history.close();
      await openConversation(button.dataset.openId);
      controls.main.focus();
    }
  });
  byId('delete-cancel').addEventListener('click', () => controls.deleteDialog.close());
  byId('delete-confirm').addEventListener('click', removeConsultation);
  controls.deleteDialog.addEventListener('cancel', (event) => { if (deleting) event.preventDefault(); });

  byId('language-open').addEventListener('click', () => {
    showLanguage();
    controls.language.showModal();
  });
  controls.language.addEventListener('change', (event) => {
    if (event.target.name !== 'language') return;
    preference = event.target.value === 'auto' ? 'auto' : 'en';
    try { localStorage.setItem(preferenceKey, preference); }
    catch { /* This tab still uses the selected preference. */ }
    showLanguage();
  });
  window.addEventListener('languagechange', showLanguage);

  showLanguage();
  openConversation(activeId);
})();
