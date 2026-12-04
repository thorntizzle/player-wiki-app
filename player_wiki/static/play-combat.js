(() => {
  const pane = document.querySelector('[data-play-combat-url]');
  if (!(pane instanceof HTMLElement)) return;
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
  const liveUi = window.__playerWikiLiveUiTools;
  const guard = liveUi?.createFragmentGuard(pane, { canFlush: () => !mutating });
  const ready = () => active && !mutating && !pane.hidden && !document.hidden && navigator.onLine;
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
  // Disabling a submit button can blur it. Only keep its claim while the user
  // has not moved on elsewhere, including when a draft defers the replacement.
  document.addEventListener("focusin", releaseActionFocus);
  document.addEventListener("pointerdown", releaseActionFocus, true);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Tab") releaseActionFocus();
  }, true);
  const mountBoard = (payload, acceptedForm = null) => {
    pane.querySelector("[data-play-combat-stale]")?.remove();
    if (payload.changed) {
      const apply = () => {
        const submittedControl = actionFocus?.form === acceptedForm ? actionFocus : null;
        const previousControl = focusedControl() || submittedControl;
        if (submittedControl) releaseActionFocus();
        const key = previousControl?.dataset.liveFocusKey;
        const rowId = previousControl?.closest("[data-play-combat-row]")?.id;
        pane.innerHTML = payload.html;
        showRecoveryStatus();
        // The fragment guard restores disclosures before a row's controls can
        // be focused. It also handles named fields and their text selection.
        if (key) queueMicrotask(() => restoreBoardFocus(key, rowId));
      };
      if (payload.can_manage === false && pane.querySelector("[data-play-combat-manager]")) {
        recovery = null;
        guard?.clearPending();
        apply();
      } else if (guard) {
        const recoveringForm = recovery?.form.isConnected ? recovery.form : null;
        guard.replace(pane, payload.html, apply, {
          ignoreForms: [acceptedForm, recoveringForm].filter(Boolean),
          retainInteractions: Boolean(recoveringForm),
          afterRetained: showRecoveryStatus,
        });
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
        pane.textContent = 'Combat is unavailable.';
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
