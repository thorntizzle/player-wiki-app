  (() => {
    const liveRoot = document.querySelector("[data-combat-live-root]");
    if (!liveRoot || liveRoot.dataset.combatDmView !== "controls") {
      return;
    }

    const flashRoot = document.querySelector("[data-flash-stack-root]");
    const controlsRoot = document.querySelector("[data-combat-controls-root]");
    const clearConfirmationRoot = document.querySelector("[data-combat-clear-confirmation-root]");
    let pollUrl = liveRoot.dataset.combatLiveUrl || "";
    const uiStateTools = window.__playerWikiLiveUiTools || null;
    const presentationController = window.__playerWikiPresentationController || null;
    let combatStateToken = liveRoot.dataset.combatStateToken || "";
    let liveRevision = Number.parseInt(liveRoot.dataset.liveRevision || "0", 10);
    if (!Number.isFinite(liveRevision) || liveRevision < 0) {
      liveRevision = 0;
    }
    let liveViewToken = liveRoot.dataset.liveViewToken || "";
    const activeIntervalMs = Number.parseInt(liveRoot.dataset.liveActiveIntervalMs || "1000", 10) || 1000;
    const idleIntervalMs = Number.parseInt(liveRoot.dataset.liveIdleIntervalMs || String(activeIntervalMs), 10) || activeIntervalMs;
    const idleThresholdMs = Number.parseInt(liveRoot.dataset.liveIdleThresholdMs || "30000", 10) || 30000;
    const diagnosticsEnabled = liveRoot.dataset.liveDiagnosticsEnabled === "1";
    const diagnosticsTools = diagnosticsEnabled ? window.__playerWikiLiveDiagnosticsTools : null;
    const asyncPolicy = uiStateTools && typeof uiStateTools.createAsyncPolicy === "function"
      ? uiStateTools.createAsyncPolicy(liveRoot, {
        activeIntervalMs,
        idleIntervalMs,
        idleThresholdMs,
        readErrorMessage: "Live Combat updates are unavailable. Current content is still shown.",
        offlineMessage: "Live Combat updates are paused while you are offline.",
        updatedMessage: "Combat updated.",
      })
      : null;
    let monsterSearchAbortController = null;
    let monsterSearchTimerId = 0;
    let pollTimerId = 0;
    let pollInFlight = false;
    let requestInFlight = false;
    let pendingImmediateRefresh = false;
    const submitterByForm = new WeakMap();

    const isCombatAsyncForm = (form) => (
      form instanceof HTMLFormElement
      && form.matches("[data-combat-async], [data-destructive-confirmation-form]")
    );

    const initializePresentation = (root) => {
      if (
        (root instanceof Document || root instanceof Element)
        && presentationController
        && typeof presentationController.init === "function"
      ) {
        presentationController.init(root);
      }
    };

    const setDestructiveFormBusy = (form, isBusy) => {
      if (!(form instanceof HTMLFormElement) || !form.matches("[data-destructive-confirmation-form]")) {
        return;
      }
      form.setAttribute("aria-busy", isBusy ? "true" : "false");
    };

    const mutationRecoveryForForm = (form) => {
      const localRecovery = form instanceof Element
        ? form.querySelector("[data-combat-mutation-recovery]")
        : null;
      if (localRecovery instanceof HTMLElement) {
        return localRecovery;
      }
      const dialog = form instanceof Element
        ? form.closest("[data-destructive-confirmation-dialog]")
        : null;
      return dialog instanceof Element
        ? dialog.querySelector("[data-destructive-confirmation-recovery]")
        : null;
    };

    const hideDestructiveRecovery = (form) => {
      const recovery = mutationRecoveryForForm(form);
      if (recovery instanceof HTMLElement) {
        recovery.hidden = true;
      }
    };

    const showDestructiveRecovery = (form) => {
      const recovery = mutationRecoveryForForm(form);
      if (recovery instanceof HTMLElement) {
        recovery.hidden = false;
        recovery.focus({ preventScroll: true });
      }
    };

    const buildCombatFormData = (form, submitter) => {
      const formData = new FormData(form);
      if (
        (submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement) &&
        submitter.name
      ) {
        formData.append(submitter.name, submitter.value);
      }
      return formData;
    };

    const isSubmitterControl = (element) => {
      if (element instanceof HTMLButtonElement) {
        return element.type === "submit";
      }
      if (element instanceof HTMLInputElement) {
        const type = String(element.type || "").toLowerCase();
        return type === "submit" || type === "image";
      }
      return false;
    };

    const resolveCombatSubmitter = (form, submitter) => {
      if (isSubmitterControl(submitter) && submitter.form === form) {
        return submitter;
      }
      const storedSubmitter = submitterByForm.get(form);
      if (isSubmitterControl(storedSubmitter) && storedSubmitter.form === form) {
        return storedSubmitter;
      }
      const activeElement = document.activeElement;
      if (isSubmitterControl(activeElement) && activeElement.form === form) {
        return activeElement;
      }
      return null;
    };

    document.addEventListener(
      "click",
      (event) => {
        const submitter = event.target instanceof Element
          ? event.target.closest("button, input[type='submit'], input[type='image']")
          : null;
        if (!isSubmitterControl(submitter)) {
          return;
        }
        const form = submitter.form;
        if (!isCombatAsyncForm(form)) {
          return;
        }
        if (!liveRoot.contains(form)) {
          return;
        }
        submitterByForm.set(form, submitter);
      },
      true,
    );

    const buildFormStateKey = (form, index) => {
      const method = String(form.getAttribute("method") || "get").toLowerCase();
      const action = String(form.getAttribute("action") || "");
      return `${method}:${action}:${index}`;
    };

    const captureControlsFormState = () => {
      if (!(controlsRoot instanceof HTMLElement)) {
        return new Map();
      }
      const states = new Map();
      Array.from(controlsRoot.querySelectorAll("form")).forEach((form, index) => {
        if (!(form instanceof HTMLFormElement)) {
          return;
        }
        const values = {};
        for (const element of Array.from(form.elements)) {
          if (
            !(element instanceof HTMLInputElement)
            && !(element instanceof HTMLSelectElement)
            && !(element instanceof HTMLTextAreaElement)
          ) {
            continue;
          }
          if (!element.name || element.type === "file" || element.type === "submit" || element.type === "button") {
            continue;
          }
          if (element instanceof HTMLInputElement && (element.type === "checkbox" || element.type === "radio")) {
            if (!element.checked) {
              continue;
            }
          }
          values[element.name] = element.value;
        }
        states.set(buildFormStateKey(form, index), values);
      });
      return states;
    };

    const restoreControlsFormState = (states) => {
      if (!(controlsRoot instanceof HTMLElement) || !(states instanceof Map) || !states.size) {
        return;
      }
      Array.from(controlsRoot.querySelectorAll("form")).forEach((form, index) => {
        if (!(form instanceof HTMLFormElement)) {
          return;
        }
        const values = states.get(buildFormStateKey(form, index));
        if (!values) {
          return;
        }
        for (const [name, value] of Object.entries(values)) {
          const field = form.elements.namedItem(name);
          if (field instanceof RadioNodeList) {
            field.value = String(value);
            continue;
          }
          if (
            field instanceof HTMLInputElement
            || field instanceof HTMLSelectElement
            || field instanceof HTMLTextAreaElement
          ) {
            field.value = String(value);
          }
        }
      });
    };

    const captureControlsAddMode = () => {
      if (!(controlsRoot instanceof HTMLElement)) {
        return "";
      }
      const selectedMode = controlsRoot.querySelector('input[name="combat-add-mode"]:checked');
      return selectedMode instanceof HTMLInputElement ? selectedMode.id : "";
    };

    const restoreControlsAddMode = (selectedModeId) => {
      if (!(controlsRoot instanceof HTMLElement) || !selectedModeId) {
        return;
      }
      const modeInputs = Array.from(controlsRoot.querySelectorAll('input[name="combat-add-mode"]'));
      const selectedMode = modeInputs.find(
        (input) => input instanceof HTMLInputElement && input.id === selectedModeId,
      );
      if (selectedMode instanceof HTMLInputElement) {
        selectedMode.checked = true;
      }
    };

    const captureSystemsMonsterSearchState = () => {
      if (!(controlsRoot instanceof HTMLElement)) {
        return null;
      }
      const form = controlsRoot.querySelector("[data-systems-monster-search-form]");
      if (!(form instanceof HTMLFormElement)) {
        return null;
      }
      const searchInput = form.querySelector("[data-systems-monster-query]");
      const resultsSelect = form.querySelector("[data-systems-monster-results]");
      const status = form.querySelector("[data-systems-monster-status]");
      if (
        !(searchInput instanceof HTMLInputElement)
        || !(resultsSelect instanceof HTMLSelectElement)
        || !(status instanceof HTMLElement)
      ) {
        return null;
      }
      return {
        query: searchInput.value,
        selectedValue: resultsSelect.value,
        disabled: resultsSelect.disabled,
        statusText: status.textContent || "",
        options: Array.from(resultsSelect.options).map((option) => ({
          value: option.value,
          text: option.text,
        })),
      };
    };

    const markActivity = () => {
      if (asyncPolicy) {
        asyncPolicy.markActivity();
      }
    };

    const getNextPollDelay = () => {
      if (asyncPolicy) {
        return asyncPolicy.nextDelay();
      }
      return activeIntervalMs;
    };

    const isLiveRootHidden = () => liveRoot.hidden || Boolean(liveRoot.closest("[hidden]"));
    const isSafeReadPaused = () => document.hidden || isLiveRootHidden() || !navigator.onLine || !pollUrl;

    const clearPollTimer = () => {
      window.clearTimeout(pollTimerId);
      pollTimerId = 0;
    };

    const scheduleNextPoll = (delayMs = getNextPollDelay()) => {
      clearPollTimer();
      if (isSafeReadPaused()) {
        return;
      }
      pollTimerId = window.setTimeout(() => {
        pollTimerId = 0;
        refreshLiveState();
      }, delayMs);
    };

    const buildReadContextKey = (liveUrl = pollUrl) => JSON.stringify({
      surface: liveRoot.dataset.combatSubpage || "combat",
      dmView: liveRoot.dataset.combatDmView || "",
      combatant: liveRoot.dataset.selectedCombatantId || "",
      liveUrl: String(liveUrl || ""),
    });

    const syncLiveMetadata = (payload = {}, response = null) => {
      const payloadRevision = Number.parseInt(
        typeof payload.live_revision === "number" || typeof payload.live_revision === "string"
          ? String(payload.live_revision)
          : "",
        10,
      );
      if (Number.isFinite(payloadRevision) && payloadRevision >= 0) {
        liveRevision = payloadRevision;
      } else if (response instanceof Response) {
        const headerRevision = Number.parseInt(response.headers.get("X-Live-Revision") || "", 10);
        if (Number.isFinite(headerRevision) && headerRevision >= 0) {
          liveRevision = headerRevision;
        }
      }

      if (typeof payload.live_view_token === "string" && payload.live_view_token) {
        liveViewToken = payload.live_view_token;
      }

      liveRoot.dataset.liveRevision = String(liveRevision);
      liveRoot.dataset.liveViewToken = liveViewToken;
    };

    const buildLiveHeaders = ({ allowShortCircuit = true } = {}) => {
      const headers = { "X-Requested-With": "XMLHttpRequest" };
      if (allowShortCircuit) {
        headers["X-Live-Revision"] = String(liveRevision);
        if (liveViewToken) {
          headers["X-Live-View-Token"] = liveViewToken;
        }
      }
      return headers;
    };

    const logLiveDiagnostics = (viewName, response, payload = null) => {
      if (!diagnosticsEnabled || !(response instanceof Response) || typeof console === "undefined" || !console.debug) {
        return;
      }
      console.debug(`[live:${viewName}]`, {
        changed:
          typeof payload?.changed === "boolean"
            ? payload.changed
            : response.headers.get("X-Live-State-Changed"),
        revision: response.headers.get("X-Live-Revision") || liveRevision,
        payloadBytes: response.headers.get("X-Live-Payload-Bytes"),
        serverTiming: response.headers.get("Server-Timing"),
      });
    };

    const recordLiveMetric = (metric) => {
      if (!diagnosticsEnabled || !diagnosticsTools) {
        return metric;
      }
      return diagnosticsTools.recordMetric("combat", metric);
    };

    const buildLiveMetric = (response, payload, { mode, requestMs = 0, applyMs = 0 } = {}) => {
      const headerChanged = response.headers.get("X-Live-State-Changed");
      const queryCount = Number.parseInt(response.headers.get("X-Live-Query-Count") || "0", 10);
      const queryTimeMs = Number.parseFloat(response.headers.get("X-Live-Query-Time-Ms") || "0");
      const requestTimeMs = Number.parseFloat(response.headers.get("X-Live-Request-Time-Ms") || "0");
      const payloadBytes = Number.parseInt(response.headers.get("X-Live-Payload-Bytes") || "0", 10);
      return recordLiveMetric({
        mode,
        changed: typeof payload?.changed === "boolean" ? payload.changed : headerChanged === "true",
        requestMs: Number(requestMs.toFixed(2)),
        applyMs: Number(applyMs.toFixed(2)),
        liveRevision,
        liveViewToken,
        payloadBytes: Number.isFinite(payloadBytes) ? payloadBytes : 0,
        queryCount: Number.isFinite(queryCount) ? queryCount : 0,
        queryTimeMs: Number.isFinite(queryTimeMs) ? Number(queryTimeMs.toFixed(2)) : 0,
        requestTimeMs: Number.isFinite(requestTimeMs) ? Number(requestTimeMs.toFixed(2)) : 0,
        serverTiming: response.headers.get("Server-Timing") || "",
      });
    };



    const getPayloadSelectedCombatantId = (payload = {}) => {
      if (typeof payload.selected_combatant_id === "number") {
        return String(payload.selected_combatant_id);
      }
      if (typeof payload.selected_combatant_id === "string" && payload.selected_combatant_id.trim()) {
        return payload.selected_combatant_id.trim();
      }
      return "";
    };

    const syncClearConfirmationSelection = (payload = {}) => {
      if (!(clearConfirmationRoot instanceof HTMLElement)) {
        return;
      }
      const selectedCombatantId = getPayloadSelectedCombatantId(payload);
      for (const selectionRoot of clearConfirmationRoot.querySelectorAll(
        "[data-combat-clear-confirmation-selection]",
      )) {
        if (!(selectionRoot instanceof HTMLElement)) {
          continue;
        }
        selectionRoot.replaceChildren();
        if (!selectedCombatantId) {
          continue;
        }
        const selectionInput = document.createElement("input");
        selectionInput.type = "hidden";
        selectionInput.name = "combatant";
        selectionInput.value = selectedCombatantId;
        selectionRoot.append(selectionInput);
      }
    };

    const resetClearConfirmation = () => {
      if (!(clearConfirmationRoot instanceof HTMLElement)) {
        return;
      }
      for (const acknowledgement of clearConfirmationRoot.querySelectorAll(
        'input[name="destructive_acknowledgement"]',
      )) {
        if (acknowledgement instanceof HTMLInputElement) {
          acknowledgement.checked = false;
        }
      }
      const dialog = clearConfirmationRoot.querySelector("[data-destructive-confirmation-dialog]");
      if (!(dialog instanceof HTMLElement) || !dialog.hasAttribute("open")) {
        return;
      }
      if (presentationController && typeof presentationController.closeDialog === "function") {
        presentationController.closeDialog(dialog);
      } else if (dialog instanceof HTMLDialogElement && typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
    };

    const scrollToAnchor = (anchor) => {
      if (!anchor) {
        return;
      }
      const target = document.getElementById(anchor);
      if (target) {
        target.scrollIntoView({ block: "start" });
      }
    };

    const buildCanonicalPageUrl = (pageUrl) => {
      const nextUrl = new URL(pageUrl, window.location.origin);
      const current = new URL(window.location.href);
      for (const key of ["preset", "preset_mode", "preset_page"]) {
        if (current.searchParams.has(key)) {
          nextUrl.searchParams.set(key, current.searchParams.get(key));
        }
      }
      if (!nextUrl.hash) nextUrl.hash = current.hash;
      return `${nextUrl.pathname}${nextUrl.search}${nextUrl.hash}`;
    };

    const syncViewUrls = (payload = {}) => {
      if (typeof payload.live_url === "string" && payload.live_url) {
        pollUrl = payload.live_url;
        liveRoot.dataset.combatLiveUrl = pollUrl;
      }
      if (typeof payload.page_url !== "string" || !payload.page_url) {
        return;
      }
      const nextPageUrl = buildCanonicalPageUrl(payload.page_url);
      const currentPageUrl = `${window.location.pathname}${window.location.search}${window.location.hash}`;
      if (nextPageUrl !== currentPageUrl) {
        window.history.replaceState(null, "", nextPageUrl);
      }
    };

    const initializeSystemsMonsterSearch = (savedState = null) => {
      if (!controlsRoot) {
        return;
      }

      const form = controlsRoot.querySelector("[data-systems-monster-search-form]");
      if (!(form instanceof HTMLFormElement)) {
        return;
      }

      const searchInput = form.querySelector("[data-systems-monster-query]");
      const resultsSelect = form.querySelector("[data-systems-monster-results]");
      const status = form.querySelector("[data-systems-monster-status]");
      const submitButton = form.querySelector("[data-systems-monster-submit]");
      const searchUrl = form.dataset.systemsMonsterSearchUrl || "";

      if (
        !(searchInput instanceof HTMLInputElement)
        || !(resultsSelect instanceof HTMLSelectElement)
        || !searchUrl
      ) {
        return;
      }

      const setStatus = (message) => {
        if (status instanceof HTMLElement) {
          status.textContent = message;
        }
      };

      const syncSubmitState = () => {
        if (submitButton instanceof HTMLButtonElement) {
          submitButton.disabled = resultsSelect.disabled || !resultsSelect.value;
        }
      };

      const resetResults = (message) => {
        resultsSelect.innerHTML = "";
        const option = document.createElement("option");
        option.value = "";
        option.textContent = "Search to load matching monsters";
        resultsSelect.append(option);
        resultsSelect.disabled = true;
        setStatus(message);
        syncSubmitState();
      };

      const restoreSavedState = () => {
        if (!savedState || typeof savedState !== "object") {
          return false;
        }
        const savedQuery = typeof savedState.query === "string" ? savedState.query : "";
        const savedOptions = Array.isArray(savedState.options) ? savedState.options : [];
        if (!savedQuery && !savedOptions.length) {
          return false;
        }
        searchInput.value = savedQuery;
        resultsSelect.innerHTML = "";
        for (const optionState of savedOptions) {
          const option = document.createElement("option");
          option.value = String(optionState.value || "");
          option.textContent = String(optionState.text || "");
          resultsSelect.append(option);
        }
        if (!resultsSelect.options.length) {
          resetResults("Type at least 2 letters to search the Systems monster list.");
          return true;
        }
        resultsSelect.disabled = Boolean(savedState.disabled);
        resultsSelect.value = String(savedState.selectedValue || "");
        if (!resultsSelect.value && resultsSelect.options.length > 0) {
          resultsSelect.selectedIndex = 0;
        }
        setStatus(
          typeof savedState.statusText === "string" && savedState.statusText
            ? savedState.statusText
            : "Type at least 2 letters to search the Systems monster list."
        );
        syncSubmitState();
        return true;
      };

      const renderResults = (results, message) => {
        if (!Array.isArray(results) || !results.length) {
          resetResults(message || "No Systems monsters matched that search.");
          return;
        }

        resultsSelect.innerHTML = "";
        for (const result of results) {
          const option = document.createElement("option");
          option.value = String(result.entry_key || "");
          option.textContent = [
            String(result.title || ""),
            String(result.source_id || ""),
            String(result.subtitle || ""),
            `Init ${String(result.initiative_bonus || "0")}`,
          ].join(" - ");
          resultsSelect.append(option);
        }
        resultsSelect.disabled = false;
        resultsSelect.selectedIndex = 0;
        setStatus(message || `Found ${results.length} matching monsters.`);
        syncSubmitState();
      };

      const runSearch = async () => {
        const query = searchInput.value.trim();
        if (monsterSearchAbortController) {
          monsterSearchAbortController.abort();
        }
        if (query.length < 2) {
          resetResults("Type at least 2 letters to search the Systems monster list.");
          return;
        }

        setStatus("Searching Systems monsters...");
        monsterSearchAbortController = new AbortController();
        try {
          const response = await fetch(`${searchUrl}?q=${encodeURIComponent(query)}`, {
            headers: {
              "X-Requested-With": "XMLHttpRequest",
              "Accept": "application/json",
            },
            cache: "no-store",
            credentials: "same-origin",
            signal: monsterSearchAbortController.signal,
          });
          if (!response.ok) {
            resetResults("Could not search Systems monsters right now.");
            return;
          }

          const payload = await response.json();
          renderResults(payload.results, typeof payload.message === "string" ? payload.message : "");
        } catch (error) {
          if (error instanceof DOMException && error.name === "AbortError") {
            return;
          }
          resetResults("Could not search Systems monsters right now.");
        } finally {
          monsterSearchAbortController = null;
        }
      };

      resultsSelect.addEventListener("change", syncSubmitState);
      searchInput.addEventListener("input", () => {
        window.clearTimeout(monsterSearchTimerId);
        monsterSearchTimerId = window.setTimeout(runSearch, 250);
      });

      if (!restoreSavedState()) {
        resetResults("Type at least 2 letters to search the Systems monster list.");
      }
    };

    const createDeferredReplacementResult = (replacedRegions) => ({
      didReplace: replacedRegions.length > 0,
      resolveDidReplaceVisible: () => replacedRegions.some((region) => (
          region instanceof HTMLElement
          && !region.hidden
          && !region.closest("[hidden]")
          && region.getClientRects().length > 0
      )),
    });

    const fragmentGuard = uiStateTools?.createFragmentGuard(liveRoot, {
      canFlush: () => !isSafeReadPaused() && !requestInFlight && !pollInFlight,
    });

    const renderPayload = (payload, { force = false, forceFlash = false, acceptedForm = null } = {}) => {
      const replacedRegions = [];
      const nextToken = payload.combat_state_token ? String(payload.combat_state_token) : "";
      if (!force && nextToken === combatStateToken) {
        syncViewUrls(payload);
        if (forceFlash && flashRoot && typeof payload.flash_html === "string") {
          flashRoot.innerHTML = payload.flash_html;
        }
        scrollToAnchor(payload.anchor || "");
        return false;
      }
      const focusState = uiStateTools ? uiStateTools.captureFocus(liveRoot) : null;
      const viewportAnchor = uiStateTools ? uiStateTools.captureViewportAnchor(liveRoot) : null;
      const controlsFormState = captureControlsFormState();
      const controlsAddMode = captureControlsAddMode();
      const systemsMonsterSearchState = captureSystemsMonsterSearchState();

      if (controlsRoot && typeof payload.controls_html === "string") {
        const apply = () => {
          monsterSearchAbortController?.abort();
          window.clearTimeout(monsterSearchTimerId);
          controlsRoot.innerHTML = payload.controls_html;
          initializePresentation(controlsRoot);
          initializeSystemsMonsterSearch(systemsMonsterSearchState);
          restoreControlsAddMode(controlsAddMode);
          restoreControlsFormState(controlsFormState);
        };
        const replaced = fragmentGuard ? fragmentGuard.replace(controlsRoot, payload.controls_html, apply, {
          ignoreForms: acceptedForm ? [acceptedForm] : [],
        }) : (apply(), true);
        if (replaced) replacedRegions.push(controlsRoot);
      }
      if (forceFlash && flashRoot && typeof payload.flash_html === "string") {
        flashRoot.innerHTML = payload.flash_html;
      }

      combatStateToken = nextToken;
      liveRoot.dataset.combatStateToken = combatStateToken;
      liveRoot.dataset.selectedCombatantId = getPayloadSelectedCombatantId(payload);
      syncClearConfirmationSelection(payload);
      syncViewUrls(payload);
      if (uiStateTools) {
        uiStateTools.restoreFocus(liveRoot, focusState);
        uiStateTools.restoreViewportAnchor(liveRoot, viewportAnchor);
      }
      scrollToAnchor(payload.anchor || "");
      return createDeferredReplacementResult(replacedRegions);
    };

    const refreshLiveState = async ({
      allowShortCircuit = true,
      bypassGuards = false,
      reschedule = true,
      forceApply = false,
      forceFlash = false,
      mode = allowShortCircuit ? "steady" : "cold",
    } = {}) => {
      if (isSafeReadPaused()) {
        return;
      }
      if (!bypassGuards && (pollInFlight || requestInFlight || document.hidden)) {
        if (reschedule) {
          scheduleNextPoll();
        }
        return;
      }

      const readTicket = asyncPolicy ? asyncPolicy.beginRead(buildReadContextKey()) : null;
      if (asyncPolicy && !readTicket) {
        if (reschedule && !isSafeReadPaused()) {
          scheduleNextPoll();
        }
        return;
      }
      pollInFlight = true;
      let timeoutId = 0;
      let timedOut = false;
      try {
        if (readTicket) {
          timeoutId = window.setTimeout(() => {
            timedOut = true;
            readTicket.controller.abort();
          }, readTicket.timeoutMs);
        }
        const requestStartedAt = performance.now();
        const response = await fetch(pollUrl, {
          headers: buildLiveHeaders({ allowShortCircuit }),
          cache: "no-store",
          credentials: "same-origin",
          signal: readTicket ? readTicket.signal : undefined,
        });
        if (asyncPolicy && asyncPolicy.snapshot().currentReadId !== readTicket.id) {
          return asyncPolicy.settleRead(readTicket, "superseded-response");
        }
        if (!response.ok) {
          if ([401, 403, 404].includes(response.status)) fragmentGuard?.denyAuthority();
          if (asyncPolicy) {
            asyncPolicy.settleRead(readTicket, "poll-error", {
              message: [401, 403, 404].includes(response.status)
                ? "This Combat view is no longer available. Your draft is retained; refresh and compare before continuing."
                : "",
            });
          }
          return;
        }

        const payload = await response.json();
        if (asyncPolicy && asyncPolicy.snapshot().currentReadId !== readTicket.id) {
          return asyncPolicy.settleRead(readTicket, "superseded-response");
        }
        if (!payload || typeof payload !== "object" || typeof payload.changed !== "boolean") {
          if (asyncPolicy) {
            asyncPolicy.settleRead(readTicket, "poll-error");
          }
          return;
        }
        syncLiveMetadata(payload, response);
        logLiveDiagnostics("combat", response, payload);
        const requestMs = performance.now() - requestStartedAt;
        if (payload && payload.changed === false) {
          if (asyncPolicy) {
            asyncPolicy.settleRead(readTicket, "unchanged");
          }
          return buildLiveMetric(response, payload, { mode, requestMs, applyMs: 0 });
        }
        const applyStartedAt = performance.now();
        const replacement = renderPayload(payload, { force: forceApply, forceFlash });
        if (asyncPolicy) {
          asyncPolicy.settleRead(readTicket, "updated", replacement);
        }
        return buildLiveMetric(response, payload, {
          mode,
          requestMs,
          applyMs: performance.now() - applyStartedAt,
        });
      } catch (error) {
        if (asyncPolicy) {
          const outcome = error instanceof DOMException && error.name === "AbortError" && !timedOut
            ? "superseded-response"
            : "poll-error";
          asyncPolicy.settleRead(readTicket, outcome);
        }
        return;
      } finally {
        window.clearTimeout(timeoutId);
        pollInFlight = false;
        fragmentGuard?.flush();
        liveRoot.dataset.loading = "0";
        const shouldRefreshImmediately = pendingImmediateRefresh;
        pendingImmediateRefresh = false;
        if (shouldRefreshImmediately && !isSafeReadPaused()) {
          requestImmediateRefresh();
        } else if (reschedule) {
          scheduleNextPoll();
        }
      }
    };

    const requestImmediateRefresh = () => {
      clearPollTimer();
      if (isSafeReadPaused()) {
        return;
      }
      if (pollInFlight || requestInFlight) {
        pendingImmediateRefresh = true;
        return;
      }
      refreshLiveState();
    };

    const getMutationConflictOutcome = (response, payload = null) => {
      if (!(response instanceof Response)) {
        return "";
      }
      const explicitOutcome = response.headers.get("X-Live-Mutation-Outcome") || "";
      if (explicitOutcome === "combatant-revision-conflict" || explicitOutcome === "character-revision-conflict" || explicitOutcome === "publication-conflict") {
        return explicitOutcome;
      }
      if (response.status === 409 && payload?.error?.code === "publication_conflict") {
        return "publication-conflict";
      }
      if (response.status === 409 && payload?.error?.code === "state_conflict") {
        return "state_conflict";
      }
      return "";
    };

    document.addEventListener("submit", async (event) => {
      const form = event.target;
      if (!isCombatAsyncForm(form)) {
        return;
      }
      if (!liveRoot.contains(form)) {
        return;
      }

      event.preventDefault();
      const submitter = resolveCombatSubmitter(form, event.submitter);
      if (requestInFlight) {
        submitterByForm.delete(form);
        return;
      }

      const requestBody = buildCombatFormData(form, submitter);
      const buttons = Array.from(form.querySelectorAll("button, input[type='submit']"));
      const mutationTicket = asyncPolicy ? asyncPolicy.beginMutation(form) : { form };
      if (!mutationTicket) {
        submitterByForm.delete(form);
        return;
      }
      requestInFlight = true;
      try {
        fragmentGuard?.clearPending();
        markActivity();
        hideDestructiveRecovery(form);
        setDestructiveFormBusy(form, true);
        if (!form.matches("[data-destructive-confirmation-form]")) {
          form.setAttribute("aria-busy", "true");
        }
        for (const button of buttons) {
          button.disabled = true;
        }

        const response = await fetch(form.action, {
          method: (form.method || "POST").toUpperCase(),
          headers: {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json",
          },
          body: requestBody,
          credentials: "same-origin",
        });
        const explicitConflict = getMutationConflictOutcome(response);
        if (explicitConflict) {
          if (asyncPolicy) {
            asyncPolicy.settleMutation(form, "revision-conflict", {
              message: explicitConflict === "publication-conflict"
                ? "The Character update may have been saved. Inspect the current Character before submitting again."
                : "This view changed elsewhere. Refresh and review before repeating the action.",
            });
          }
          return;
        }
        if (!response.ok) {
          let errorPayload = null;
          try {
            errorPayload = await response.json();
          } catch (_) {
            errorPayload = null;
          }
          const errorConflict = getMutationConflictOutcome(response, errorPayload);
          if (errorConflict) {
            if (asyncPolicy) {
              asyncPolicy.settleMutation(form, "revision-conflict", {
                message: errorConflict === "publication-conflict"
                  ? "The Character update may have been saved. Inspect the current Character before submitting again."
                  : "This view changed elsewhere. Refresh and review before repeating the action.",
              });
            }
            return;
          }
          if (asyncPolicy) {
            asyncPolicy.settleMutation(form, "mutation-unknown");
          }
          showDestructiveRecovery(form);
          return;
        }

        const payload = await response.json();
        if (!payload || typeof payload !== "object" || typeof payload.ok !== "boolean") {
          if (asyncPolicy) {
            asyncPolicy.settleMutation(form, "mutation-unknown");
          }
          showDestructiveRecovery(form);
          return;
        }
        if (asyncPolicy) {
          asyncPolicy.settleMutation(form, payload.ok ? "success" : "validation");
        }
        syncLiveMetadata(payload, response);
        logLiveDiagnostics("combat-mutation", response, payload);
        renderPayload(payload, { force: true, forceFlash: true, acceptedForm: payload.ok ? form : null });
        if (
          payload.ok
          && form.closest("[data-combat-clear-confirmation-root]")
        ) {
          resetClearConfirmation();
        }
      } catch (_) {
        if (asyncPolicy) {
          asyncPolicy.settleMutation(form, "mutation-unknown");
        }
        showDestructiveRecovery(form);
        return;
      } finally {
        asyncPolicy?.endMutation(mutationTicket);
        requestInFlight = false;
        setDestructiveFormBusy(form, false);
        if (!form.matches("[data-destructive-confirmation-form]")) {
          form.removeAttribute("aria-busy");
        }
        submitterByForm.delete(form);
        for (const button of buttons) {
          button.disabled = false;
        }
        fragmentGuard?.flush();
        scheduleNextPoll(activeIntervalMs);
      }
    });

    liveRoot.addEventListener("click", (event) => {
      const retry = event.target instanceof Element
        ? event.target.closest("[data-live-safe-read-retry]")
        : null;
      if (retry instanceof HTMLButtonElement && liveRoot.contains(retry)) {
        event.preventDefault();
        markActivity();
        requestImmediateRefresh();
      }
    });

    ["pointerdown", "keydown", "input", "focusin"].forEach((eventName) => {
      liveRoot.addEventListener(eventName, markActivity, true);
    });

    const pauseSafeReads = (reason) => {
      pendingImmediateRefresh = false;
      clearPollTimer();
      if (asyncPolicy) {
        asyncPolicy.pause(reason);
      }
      liveRoot.dataset.loading = "0";
    };

    const resumeSafeReads = () => {
      if (isSafeReadPaused()) {
        return;
      }
      if (asyncPolicy && !asyncPolicy.resume()) {
        return;
      }
      markActivity();
      requestImmediateRefresh();
    };

    window.addEventListener("pageshow", resumeSafeReads);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        pauseSafeReads("document-hidden");
        return;
      }
      resumeSafeReads();
    });
    window.addEventListener("offline", () => pauseSafeReads("offline"));
    window.addEventListener("online", resumeSafeReads);

    const visibilityObserver = new MutationObserver(() => {
      if (isLiveRootHidden()) {
        pauseSafeReads("root-hidden");
        return;
      }
      resumeSafeReads();
    });
    let visibilityNode = liveRoot;
    while (visibilityNode instanceof HTMLElement) {
      visibilityObserver.observe(visibilityNode, { attributes: true, attributeFilter: ["hidden"] });
      visibilityNode = visibilityNode.parentElement;
    }

    initializeSystemsMonsterSearch();
    if (diagnosticsEnabled && diagnosticsTools) {
      diagnosticsTools.ensureMetricsStore();
      diagnosticsTools.registerSampler("combat", async (options = {}) => {
        const requestedMode = options && options.mode === "cold" ? "cold" : "steady";
        return refreshLiveState({
          allowShortCircuit: requestedMode !== "cold",
          bypassGuards: true,
          reschedule: false,
          forceApply: Boolean(options.forceApply),
          forceFlash: Boolean(options.forceFlash),
          mode: requestedMode,
        });
      });
    }
    scheduleNextPoll(activeIntervalMs);
  })();
