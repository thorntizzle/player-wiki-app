(() => {
  const pane = document.querySelector('[data-play-combat-url]');
  if (!(pane instanceof HTMLElement)) return;
  const turnStatus = document.querySelector("[data-play-combat-turn-status]");
  const activePollIntervalMs = 1000;
  const idlePollIntervalMs = 3000;
  const pollInterval = () => pane.querySelector("[data-play-combat-current]")
    ? activePollIntervalMs : idlePollIntervalMs;
  const staleAfterMs = 5000;
  const pollDeadlineMs = 15000;
  const actionDeadlineMs = 15000;
  let active = false, timer = 0, generation = 0, request = null;
  let revision = '', token = '';
  let mutating = false, recovery = null, actionFocus = null;
  let draftBoard = null;
  const turnAction = "[data-play-combat-turn-action]";
  const liveUi = window.__playerWikiLiveUiTools;
  const guard = liveUi?.createFragmentGuard(pane, { canFlush: () => !mutating });
  const ready = () => active && !mutating && !pane.hidden && !document.hidden && navigator.onLine;
  const desktopEditor = window.matchMedia("(min-width: 70rem) and (min-height: 36rem)");
  const openEditor = ".play-combat-editor[open]";
  const editorFields = ".play-combat-editor-fields";
  let editorFrame = 0;
  pane.dataset.playCombatSideReady = "";

  // Keep the editor inside its card in the DOM so the live guard can retain
  // focused controls and drafts while it updates initiative beside them.
  const positionEditor = () => {
    if (!desktopEditor.matches || pane.hidden || !pane.querySelector(openEditor)) return;
    const workspace = pane.querySelector(".play-combat-workspace").getBoundingClientRect();
    const header = pane.querySelector(".play-combat-header").getBoundingClientRect();
    const top = Math.min(Math.max(workspace.top, header.bottom + 12), workspace.bottom - 224);
    const height = Math.min(workspace.bottom, document.documentElement.clientHeight - 12) - top;
    pane.style.setProperty("--play-combat-panel-offset", `${Math.max(0, top - workspace.top)}px`);
    pane.style.setProperty("--play-combat-panel-height", `${Math.max(0, height)}px`);
  };
  const scheduleEditorPosition = () => {
    if (editorFrame || !desktopEditor.matches || pane.hidden || !pane.querySelector(openEditor)) return;
    editorFrame = window.requestAnimationFrame(() => {
      editorFrame = 0;
      positionEditor();
    });
  };
  const setDesktopEditor = (selected) => {
    if (!desktopEditor.matches || !selected) return;
    for (const editor of pane.querySelectorAll(openEditor)) {
      if (editor !== selected) editor.open = false;
    }
    positionEditor();
  };
  desktopEditor.addEventListener("change", () => {
    const focused = document.activeElement?.closest(openEditor);
    setDesktopEditor(focused || pane.querySelector(openEditor));
  });
  window.addEventListener("scroll", scheduleEditorPosition, { passive: true });
  window.addEventListener("resize", scheduleEditorPosition);
  if (window.ResizeObserver) new ResizeObserver(scheduleEditorPosition).observe(pane);
  pane.addEventListener("toggle", (event) => {
    if (event.target.matches(openEditor)) setDesktopEditor(event.target);
  }, true);

  const closeEditor = (editor) => {
    editor.open = false;
    editor.querySelector("summary").focus({ preventScroll: true });
  };
  pane.addEventListener("click", (event) => {
    const button = event.target.closest("[data-play-combat-close-editor]");
    const opened = button?.closest(openEditor);
    if (opened) closeEditor(opened);
    const editor = event.target.closest(".play-combat-editor > summary")?.parentElement;
    if (!desktopEditor.matches || !editor || editor.open) return;
    window.requestAnimationFrame(() => {
      if (!pane.contains(editor) || !editor.open || pane.hidden) return;
      const header = pane.querySelector(".play-combat-header");
      const headerTop = header.getBoundingClientRect().top;
      if (headerTop > 120) window.scrollBy({ top: headerTop - 8, behavior: "instant" });
      positionEditor();
    });
  });
  pane.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !desktopEditor.matches || !event.target.closest(editorFields)) return;
    const editor = event.target.closest(openEditor);
    if (!editor) return;
    event.preventDefault();
    closeEditor(editor);
  });
  const rememberEditorScroll = () => {
    const editor = desktopEditor.matches ? pane.querySelector(openEditor) : null;
    const scrollTop = editor?.querySelector(editorFields).scrollTop;
    return () => queueMicrotask(() => {
      positionEditor();
      if (scrollTop) pane.querySelector(`#${CSS.escape(editor.id)}[open] ${editorFields}`)?.scrollTo(0, scrollTop);
    });
  };
  const npcReturnHash = window.location.hash;
  if (!pane.hidden && /^#combatant-\d+-npc$/.test(npcReturnHash)) {
    const root = document.documentElement;
    const loadingObserver = new MutationObserver(focusNpcReturn);
    function focusNpcReturn() {
      if (root.classList.contains("app-loading") || root.classList.contains("app-loading-closing")) return;
      loadingObserver.disconnect();
      if (pane.hidden || window.location.hash !== npcReturnHash) return;
      const origin = pane.querySelector(npcReturnHash);
      const target = origin || pane.querySelector("[data-play-combat-heading]");
      if (target && (document.activeElement === document.body || document.activeElement === target)) {
        target.focus({ preventScroll: true });
        target.scrollIntoView({ block: origin ? "start" : "nearest" });
      }
    }
    loadingObserver.observe(root, { attributes: true, attributeFilter: ["class"] });
    focusNpcReturn();
  }
  const readTurn = () => {
    const board = pane.querySelector("[data-play-combat-reference]");
    if (!board) return null;
    const summary = board.querySelector("[data-play-combat-current-summary]");
    return {
      actor: summary?.dataset.turnActor,
      round: summary?.dataset.turnRound,
      name: summary?.querySelector("strong")?.textContent.trim(),
    };
  };
  let renderedTurn = readTurn();
  const clearTurnStatus = () => {
    if (turnStatus?.textContent) turnStatus.textContent = "";
  };
  const announceTurnChange = () => {
    if (!turnStatus || !active || pane.hidden || document.hidden) return;
    const previous = renderedTurn;
    const next = readTurn();
    renderedTurn = next;
    if (!previous || !next || (previous.actor === next.actor && previous.round === next.round)) return;
    turnStatus.textContent = next.actor
      ? `${next.name}’s turn, round ${next.round}.`
      : "No current turn.";
  };
  const releaseActionFocus = () => { actionFocus = null; };
  const stop = () => {
    generation += 1;
    releaseActionFocus();
    window.clearTimeout(timer); timer = 0;
    request?.abort(); request = null;
  };
  const showStaleBoard = () => {
    if (pane.querySelector("[data-play-combat-stale]")) return;
    const status = document.createElement("p");
    status.dataset.playCombatStale = "";
    status.className = "meta";
    status.setAttribute("role", "status");
    status.textContent = pane.querySelector("[data-play-combat-reference]")
      ? "Combat is taking longer than usual. Showing the last update."
      : "Combat is taking longer than usual.";
    pane.prepend(status);
  };
  const hasBoardPayload = (payload) => Number.isSafeInteger(payload?.live_revision)
    && payload.live_revision >= 0 && typeof payload.live_view_token === "string"
    && typeof payload.changed === "boolean" && (!payload.changed || typeof payload.html === "string");
  const showActionStatus = (message) => {
    const status = pane.querySelector("[data-play-combat-action-status]");
    if (status) status.textContent = message;
  };
  const showRecoveryStatus = () => {
    if (!recovery) return;
    if (recovery.form.isConnected) {
      showActionStatus("Combat could not confirm the save. Waiting for the current board.");
      return;
    }
    showActionStatus([
      "Review the current board to see whether the save took effect.",
      ...recovery.values,
    ].join(" "));
  };
  const focusedControl = () => {
    const control = document.activeElement;
    return control instanceof HTMLElement && pane.contains(control) && control.dataset.liveFocusKey
      ? control : null;
  };
  const restoreBoardFocus = (key, rowId) => {
    if (!active || pane.hidden || document.hidden || document.activeElement !== document.body) return;
    liveUi?.restoreFocusKey(pane, key);
    if (document.activeElement !== document.body) return;
    if (rowId) {
      pane.querySelector(`#${CSS.escape(rowId)} > details > summary`)?.focus({ preventScroll: true });
    }
    if (document.activeElement === document.body) {
      pane.querySelector("[data-play-combat-heading]")?.focus({ preventScroll: true });
    }
  };
  const rememberBoardFocus = (acceptedForm) => {
    const submittedControl = actionFocus?.form === acceptedForm ? actionFocus : null;
    const previousControl = focusedControl() || submittedControl;
    const key = previousControl?.dataset.liveFocusKey;
    const rowId = previousControl?.closest("[data-play-combat-row]")?.id;
    return () => {
      if (submittedControl) releaseActionFocus();
      if (key) queueMicrotask(() => restoreBoardFocus(key, rowId));
    };
  };
  const showDraftControls = () => {
    if (!draftBoard) return;
    const { deferred, ignoreForms } = draftBoard;
    const status = pane.querySelector("[data-play-combat-draft-status]");
    const draftControls = pane.querySelector("[data-play-combat-draft-controls]");
    if (!status || !draftControls) return;
    const dirty = guard.isProtected(pane, { ignoreForms, protectFocus: false });
    const message = !deferred ? "" : dirty
      ? "New Combat update. Save or discard your edits to refresh the board."
      : "New Combat update. Leave the active field to refresh the board.";
    if (status.textContent !== message) status.textContent = message;
    draftControls.hidden = !dirty;
    if (!deferred) return;
    for (const button of pane.querySelectorAll(`${turnAction} button[type=submit]`)) {
      button.setAttribute("aria-disabled", "true");
      button.setAttribute("aria-describedby", status.id);
    }
  };
  for (const eventName of ["input", "reset"]) {
    pane.addEventListener(eventName, () => {
      if (draftBoard) queueMicrotask(showDraftControls);
    });
  }
  pane.addEventListener("click", (event) => {
    if (!event.target.closest("[data-play-combat-discard]") || mutating) return;
    pane.querySelector("[data-play-combat-heading]")?.focus({ preventScroll: true });
    for (const form of pane.querySelectorAll("form[data-play-combat-action]")) form.reset();
    guard?.flush();
  });
  // A pending save may blur its button. Keep its focus claim until the
  // replacement unless the user moves on first.
  document.addEventListener("focusin", releaseActionFocus);
  document.addEventListener("pointerdown", releaseActionFocus, true);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Tab") releaseActionFocus();
  }, true);
  const mountBoard = (payload, acceptedForm = null) => {
    pane.querySelector("[data-play-combat-stale]")?.remove();
    if (payload.changed) {
      const apply = () => {
        const restoreFocus = rememberBoardFocus(acceptedForm);
        const restoreEditorScroll = rememberEditorScroll();
        pane.innerHTML = payload.html;
        announceTurnChange();
        draftBoard = null;
        showRecoveryStatus();
        // The fragment guard restores disclosures before a row's controls can
        // be focused. It also handles named fields and their text selection.
        restoreEditorScroll();
        restoreFocus();
      };
      if (payload.can_manage === false && pane.querySelector("[data-play-combat-manager]")) {
        recovery = null;
        guard?.clearPending();
        apply();
      } else if (guard) {
        const recoveringForm = recovery?.form.isConnected ? recovery.form : null;
        const ignoreForms = [acceptedForm, recoveringForm].filter(Boolean);
        const restoreFocus = rememberBoardFocus(acceptedForm);
        const restoreEditorScroll = rememberEditorScroll();
        const applied = guard.replace(pane, payload.html, apply, {
          ignoreForms,
          retainInteractions: true,
          afterRetained: () => {
            const board = pane.querySelector("[data-play-combat-reference]");
            board.dataset.liveRevision = String(payload.live_revision);
            board.dataset.liveViewToken = payload.live_view_token;
            announceTurnChange();
            draftBoard = { deferred: false, ignoreForms };
            showDraftControls();
            showRecoveryStatus();
            restoreEditorScroll();
            restoreFocus();
          },
        });
        if (!applied) {
          const anchor = liveUi.captureViewportAnchor(pane);
          draftBoard = { deferred: true, ignoreForms };
          showDraftControls();
          liveUi.restoreViewportAnchor(pane, anchor);
        }
      } else {
        apply();
      }
    }
    revision = String(payload.live_revision); token = payload.live_view_token;
  };
  const refresh = async () => {
    if (!ready() || request) return;
    const ownGeneration = generation;
    const controller = new AbortController(); request = controller;
    const startedAt = performance.now();
    const staleTimer = window.setTimeout(() => {
      if (ready() && ownGeneration === generation) showStaleBoard();
    }, staleAfterMs);
    const deadline = window.setTimeout(() => {
      controller.abort();
    }, pollDeadlineMs);
    let accessLost = false;
    let completed = false;
    try {
      const headers = {'X-Requested-With': 'XMLHttpRequest'};
      if (revision && token) {
        headers['X-Live-Revision'] = revision;
        headers['X-Live-View-Token'] = token;
      }
      const response = await fetch(pane.dataset.playCombatUrl, {
        headers, credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      });
      accessLost = response.redirected || [401, 403, 404].includes(response.status);
      if (!response.ok || accessLost) throw new Error('Combat read unavailable');
      const payload = await response.json();
      if (!ready() || ownGeneration !== generation || controller.signal.aborted) return;
      if (!hasBoardPayload(payload)) throw new Error("Invalid Combat response");
      mountBoard(payload);
      completed = true;
    } catch {
      if (!ready() || ownGeneration !== generation) return;
      if (accessLost) {
        recovery = null;
        guard?.clearPending();
        draftBoard = null;
        pane.textContent = 'Combat is unavailable.';
        renderedTurn = null;
        clearTurnStatus();
        revision = ''; token = '';
      } else {
        showStaleBoard();
      }
    } finally {
      // Early status or redirect rejection can leave a body streaming.
      controller.abort();
      window.clearTimeout(staleTimer);
      window.clearTimeout(deadline);
      if (request === controller) request = null;
      if (ready() && ownGeneration === generation) {
        const interval = pollInterval();
        const elapsed = completed && interval === activePollIntervalMs ? performance.now() - startedAt : 0;
        timer = window.setTimeout(refresh, Math.max(0, Math.ceil(interval - elapsed)));
      }
    }
  };
  pane.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.matches("[data-play-combat-action]")) return;
    event.preventDefault();
    if (!ready() || form.dataset.playCombatLocked || recovery?.form.isConnected) return;
    if (draftBoard?.deferred && form.matches(turnAction)) return;
    recovery = null;
    showActionStatus("");
    stop();
    const ownGeneration = generation;
    const body = new FormData(form);
    const buttons = form.querySelectorAll("button[type=submit]:not([disabled]), button:not([type]):not([disabled])");
    const fields = form.querySelectorAll("input:not([type=hidden]):not([readonly]), textarea:not([readonly])");
    const controller = new AbortController();
    const deadline = window.setTimeout(() => controller.abort(), actionDeadlineMs);
    let needsFreshBoard = false;
    let accepted = false;
    const control = focusedControl();
    if (control?.form === form) actionFocus = control;
    mutating = true;
    form.setAttribute("aria-busy", "true");
    for (const button of buttons) button.disabled = true;
    for (const field of fields) field.readOnly = true;
    try {
      const response = await fetch(form.action, {
        method: "POST", body, credentials: "same-origin", signal: controller.signal,
        headers: { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" },
      });
      if (response.redirected || (!response.ok && response.status !== 409)) throw new Error("Combat action unavailable");
      const payload = await response.json();
      if (!hasBoardPayload(payload) || typeof payload.ok !== "boolean") throw new Error("Invalid Combat action response");
      accepted = payload.ok;
      if (!accepted || !payload.changed) releaseActionFocus();
      if (ownGeneration !== generation) {
        needsFreshBoard = true;
        return;
      }
      mountBoard(payload, payload.ok ? form : null);
      const flash = document.querySelector("[data-flash-stack-root]");
      if (flash && typeof payload.flash_html === "string") flash.innerHTML = payload.flash_html;
      else if (!payload.ok) showActionStatus("Review the current Combat values before trying again.");
    } catch {
      releaseActionFocus();
      needsFreshBoard = true;
      guard?.clearPending();
      recovery = {
        form,
        values: Array.from(fields)
          .filter((field) => field.value !== field.defaultValue)
          .map((field) => {
            const label = field.labels?.[0]?.textContent.trim() || field.name;
            return `${label} ${field.value || "(empty)"}`;
          }),
      };
      showRecoveryStatus();
    } finally {
      controller.abort();
      window.clearTimeout(deadline);
      if (form.isConnected && (accepted || recovery?.form === form)) {
        // Keep this old form unavailable while a draft delays the new board.
        form.dataset.playCombatLocked = "1";
        if (accepted) {
          for (const field of fields) field.defaultValue = field.value;
        }
      } else {
        if (!form.dataset.liveAuthorityUnavailable) {
          for (const button of buttons) button.disabled = false;
        }
        for (const field of fields) field.readOnly = false;
      }
      form.removeAttribute("aria-busy");
      mutating = false;
      guard?.flush();
      if (needsFreshBoard) {
        revision = ''; token = '';
        if (ready()) refresh();
      } else if (ready()) {
        timer = window.setTimeout(refresh, pollInterval());
      }
    }
  });
  window.__playerWikiPlayCombat = {
    activate(value) {
      stop(); active = value;
      if (!active) clearTurnStatus();
      announceTurnChange();
      if (ready()) refresh();
    },
  };
  document.addEventListener('visibilitychange', () => {
    stop(); if (ready()) refresh();
  });
  window.addEventListener('offline', stop);
  window.addEventListener('online', () => { stop(); if (ready()) refresh(); });
  window.addEventListener('pagehide', stop);
  window.addEventListener('pageshow', (event) => {
    if (!event.persisted) return; // Initial navigation already activated this view.
    stop(); if (ready()) refresh();
  });
})();
