  (() => {
    const liveRoot = document.querySelector("[data-combat-live-root]");
    if (!liveRoot) {
      return;
    }

    const flashRoot = document.querySelector("[data-flash-stack-root]");
    const summaryRoot = document.querySelector("[data-combat-summary-root]");
    const trackerRoot = document.querySelector("[data-combat-tracker-root]");
    const statusTrackerRoot = document.querySelector("[data-combat-status-tracker-root]");
    const trackerDetailRoot = document.querySelector("[data-combat-status-detail-root]");
    const trackerDetailContentRoot = document.querySelector("[data-combat-status-detail-content-root]");
    const statusAuthorityRoot = document.querySelector("[data-combat-status-authority-root]");
    const combatStatusSelectionLoadingRoot = document.querySelector("[data-combat-status-selection-loading]");
    const contextRoot = document.querySelector("[data-combat-context-root]");
    const controlsRoot = document.querySelector("[data-combat-controls-root]");
    const clearConfirmationRoot = document.querySelector("[data-combat-clear-confirmation-root]");
    let pollUrl = liveRoot.dataset.combatLiveUrl || "";
    const uiStateTools = window.__playerWikiLiveUiTools || null;
    const combatWorkspaceTools = window.__playerWikiCombatWorkspace || null;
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
    const isDmStatusLiveRoot = liveRoot.dataset.combatSubpage === "dm"
      && (liveRoot.dataset.combatDmView === "status" || !liveRoot.dataset.combatDmView);
    let selectedCombatantDetailStateToken = liveRoot.dataset.combatDetailStateToken || "";
    let monsterSearchAbortController = null;
    let monsterSearchTimerId = 0;
    let pollTimerId = 0;
    let handoffInProgress = false;
    let pollInFlight = false;
    let requestInFlight = false;
    let postMutationFocusKey = "";
    let pendingImmediateRefresh = false;
    let pendingDmStatusSelection = null;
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

    const setDmStatusSelectionLoading = (isLoading) => {
      if (!isDmStatusLiveRoot || !(combatStatusSelectionLoadingRoot instanceof HTMLElement)) {
        return;
      }
      combatStatusSelectionLoadingRoot.textContent = isLoading
        ? "Loading selected combatant..."
        : "";
      combatStatusSelectionLoadingRoot.hidden = !isLoading;
    };

    const getNextPollDelay = () => {
      if (asyncPolicy) {
        return asyncPolicy.nextDelay();
      }
      return activeIntervalMs;
    };

    const isLiveRootHidden = () => liveRoot.hidden || Boolean(liveRoot.closest("[hidden]"));
    const isSafeReadPaused = () => handoffInProgress || document.hidden || isLiveRootHidden() || !navigator.onLine || !pollUrl;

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

    const supersedeSafeRead = (reason = "context-changed") => {
      fragmentGuard?.clearPending();
      if (!asyncPolicy) {
        return;
      }
      asyncPolicy.pause(reason);
      if (!isSafeReadPaused()) {
        asyncPolicy.resume();
      }
    };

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
      const headers = {
        "X-Requested-With": "XMLHttpRequest",
        "X-Play-Combat-Handoff": "1",
      };
      if (liveRoot.dataset.combatPreparedStatus === "1" && liveRoot.dataset.combatDmView === "status") {
        headers["X-Combat-Prepared-Status"] = "1";
      }
      if (allowShortCircuit) {
        headers["X-Live-Revision"] = String(liveRevision);
        if (liveViewToken) {
          headers["X-Live-View-Token"] = liveViewToken;
        }
        if (selectedCombatantDetailStateToken) {
          headers["X-Live-Detail-State-Token"] = selectedCombatantDetailStateToken;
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



    const combatantCarouselsInitialized = new WeakSet();
    let combatantCarouselInitialDefaultsApplied = false;
    let combatantCarouselUserIntentObserved = false;

    const getCombatantCarouselFromTarget = (target) => {
      if (!(target instanceof HTMLElement)) {
        return null;
      }
      return target.closest("[data-combatant-carousel]");
    };

    const getCombatantCarouselTrack = (carousel) => {
      if (!(carousel instanceof HTMLElement)) {
        return null;
      }
      const track = carousel.querySelector("[data-combatant-carousel-track]");
      return track instanceof HTMLElement ? track : null;
    };

    const updateCombatantCarouselControls = (carousel) => {
      if (!(carousel instanceof HTMLElement)) {
        return;
      }
      const track = getCombatantCarouselTrack(carousel);
      if (!track) {
        return;
      }
      const prevButton = carousel.querySelector("[data-combatant-carousel-prev]");
      const nextButton = carousel.querySelector("[data-combatant-carousel-next]");
      if (!(prevButton instanceof HTMLButtonElement) || !(nextButton instanceof HTMLButtonElement)) {
        return;
      }

      const maxScrollLeft = Math.max(0, track.scrollWidth - track.clientWidth);
      if (maxScrollLeft <= 1) {
        prevButton.disabled = true;
        nextButton.disabled = true;
        return;
      }

      prevButton.disabled = track.scrollLeft <= 0;
      nextButton.disabled = track.scrollLeft >= maxScrollLeft - 1;
    };

    const initializeCombatantCarousel = (carousel) => {
      if (!(carousel instanceof HTMLElement) || combatantCarouselsInitialized.has(carousel)) {
        return;
      }
      const track = getCombatantCarouselTrack(carousel);
      if (!track) {
        return;
      }
      const onScroll = () => updateCombatantCarouselControls(carousel);
      track.addEventListener("scroll", onScroll, { passive: true });
      updateCombatantCarouselControls(carousel);
      combatantCarouselsInitialized.add(carousel);
    };

    const initializeCombatantCarousels = (scope = liveRoot) => {
      if (!(scope instanceof Document) && !(scope instanceof HTMLElement)) {
        return;
      }
      Array.from(scope.querySelectorAll("[data-combatant-carousel]")).forEach((carousel) => {
        initializeCombatantCarousel(carousel);
      });
    };

    const scrollCombatantCarouselByCard = (track, direction) => {
      if (!(track instanceof HTMLElement)) {
        return;
      }
      const cardWidth = Math.max(200, Math.min(280, track.clientWidth / 2));
      track.scrollBy({
        left: cardWidth * direction,
        behavior: "smooth",
      });
    };

    const focusCombatantCarouselCard = (card) => {
      if (!(card instanceof HTMLElement) || !card.matches("[data-combatant-carousel-card]")) {
        return;
      }
      card.scrollIntoView({ block: "nearest", inline: "nearest" });
    };

    const setCombatantCarouselCardSelectedState = (card, isSelected) => {
      if (!(card instanceof HTMLElement) || !card.matches("[data-combatant-carousel-card]")) {
        return;
      }
      card.dataset.combatantSelected = isSelected ? "true" : "false";
      card.setAttribute("aria-current", isSelected ? "true" : "false");
      card.classList.toggle("combat-turn-order-row--selected", isSelected);
      const selectedBadge = card.querySelector("[data-combatant-selected-badge]");
      if (selectedBadge instanceof HTMLElement) {
        selectedBadge.hidden = !isSelected;
      }
      const selectedSummary = card.querySelector("[data-combatant-selected-summary]");
      if (selectedSummary instanceof HTMLElement) {
        selectedSummary.hidden = !isSelected;
      }
    };

    const setCombatantCarouselSelectedById = (carousel, combatantId) => {
      if (!(carousel instanceof HTMLElement)) {
        return null;
      }
      const targetId = String(combatantId || "").trim();
      if (!targetId) {
        return null;
      }
      const cards = Array.from(carousel.querySelectorAll("[data-combatant-carousel-card]"));
      const selectedCard = cards.find((card) =>
        card instanceof HTMLElement && card.dataset.combatantId === targetId
      ) || null;
      if (!(selectedCard instanceof HTMLElement)) {
        return null;
      }
      cards.forEach((card) => {
        if (!(card instanceof HTMLElement)) {
          return;
        }
        setCombatantCarouselCardSelectedState(card, card === selectedCard);
      });
      return selectedCard;
    };

    const markCombatantCarouselUserIntent = () => {
      combatantCarouselUserIntentObserved = true;
    };

    const buildDmStatusCombatantLiveUrl = (combatantId) => {
      if (!pollUrl) {
        return "";
      }
      const normalizedCombatantId = String(combatantId || "").trim();
      if (!normalizedCombatantId) {
        return "";
      }
      const nextPollUrl = new URL(pollUrl, window.location.origin);
      nextPollUrl.searchParams.set("combatant", normalizedCombatantId);
      nextPollUrl.searchParams.delete("view");
      return `${nextPollUrl.pathname}${nextPollUrl.search}${nextPollUrl.hash}`;
    };

    const buildDmStatusPageUrl = (combatantId) => {
      const normalizedCombatantId = String(combatantId || "").trim();
      if (!normalizedCombatantId) {
        return "";
      }
      const nextPage = new URL(window.location.pathname, window.location.origin);
      nextPage.search = "";
      nextPage.searchParams.set("combatant", normalizedCombatantId);
      return `${nextPage.pathname}${nextPage.search}${nextPage.hash}`;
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

    const isStaleDmStatusPayload = (payload = {}) => {
      if (!isDmStatusLiveRoot) {
        return false;
      }
      const currentSelectedCombatantId = String(liveRoot.dataset.selectedCombatantId || "").trim();
      const payloadSelectedCombatantId = getPayloadSelectedCombatantId(payload);
      return Boolean(currentSelectedCombatantId && payloadSelectedCombatantId && currentSelectedCombatantId !== payloadSelectedCombatantId);
    };

    const fetchDmStatusCombatant = async (combatantId, { carousel = null } = {}) => {
      if (!isDmStatusLiveRoot) {
        return false;
      }
      const normalizedCombatantId = String(combatantId || "").trim();
      if (!normalizedCombatantId) {
        return false;
      }
      if (requestInFlight) {
        pendingDmStatusSelection = { combatantId: normalizedCombatantId, carousel };
        supersedeSafeRead("selected-combatant-changed");
        return false;
      }
      const nextPollUrl = buildDmStatusCombatantLiveUrl(normalizedCombatantId);
      const nextPageUrl = buildDmStatusPageUrl(normalizedCombatantId);
      if (!nextPollUrl) {
        if (nextPageUrl) {
          window.location.assign(nextPageUrl);
        }
        return false;
      }

      pollUrl = nextPollUrl;
      liveRoot.dataset.combatLiveUrl = pollUrl;
      liveRoot.dataset.selectedCombatantId = normalizedCombatantId;
      supersedeSafeRead("selected-combatant-changed");
      const readTicket = asyncPolicy ? asyncPolicy.beginRead(buildReadContextKey(nextPollUrl)) : null;
      if (asyncPolicy && !readTicket) {
        pendingDmStatusSelection = { combatantId: normalizedCombatantId, carousel };
        return false;
      }
      const controls = [];
      if (carousel instanceof HTMLElement) {
        const jumpSelect = carousel.closest("section")?.querySelector("[data-combatant-carousel-jump-select]");
        if (jumpSelect instanceof HTMLSelectElement) {
          controls.push(jumpSelect);
        }
        for (const button of Array.from(
          carousel.querySelectorAll("[data-combatant-carousel-prev], [data-combatant-carousel-next]"),
        )) {
          if (button instanceof HTMLButtonElement) {
            controls.push(button);
          }
        }
        const cards = Array.from(carousel.querySelectorAll("[data-combatant-carousel-card]"));
        controls.push(...cards);
      }

      requestInFlight = true;
      setDmStatusSelectionLoading(true);
      for (const control of controls) {
        if (control instanceof HTMLElement) {
          control.ariaBusy = "true";
          control.setAttribute("aria-disabled", "true");
        }
      }

      markActivity();
      let timeoutId = 0;
      let timedOut = false;
      try {
        if (readTicket) {
          timeoutId = window.setTimeout(() => {
            timedOut = true;
            readTicket.controller.abort();
          }, readTicket.timeoutMs);
        }
        const response = await fetch(nextPollUrl, {
          headers: buildLiveHeaders({ allowShortCircuit: false }),
          cache: "no-store",
          credentials: "same-origin",
          signal: readTicket ? readTicket.signal : undefined,
        });
        if (asyncPolicy && asyncPolicy.snapshot().currentReadId !== readTicket.id) {
          return asyncPolicy.settleRead(readTicket, "superseded-response");
        }
        if (!response.ok) {
          if (asyncPolicy) {
            asyncPolicy.settleRead(readTicket, "poll-error");
          }
          return false;
        }

        const payload = await response.json();
        if (asyncPolicy && asyncPolicy.snapshot().currentReadId !== readTicket.id) {
          return asyncPolicy.settleRead(readTicket, "superseded-response");
        }
        if (!payload || typeof payload !== "object" || typeof payload.changed !== "boolean") {
          if (asyncPolicy) {
            asyncPolicy.settleRead(readTicket, "poll-error");
          }
          return false;
        }
        syncLiveMetadata(payload, response);
        liveRoot.dataset.selectedCombatantId = getPayloadSelectedCombatantId(payload) || normalizedCombatantId;
        logLiveDiagnostics("combat-dm-status-navigation", response, payload);
        syncViewUrls(payload);
        const replacement = renderPayload(payload, { force: true });
        if (asyncPolicy) {
          asyncPolicy.settleRead(readTicket, "updated", replacement);
        }
        setDmStatusSelectionLoading(false);
        return true;
      } catch (error) {
        if (asyncPolicy) {
          const outcome = error instanceof DOMException && error.name === "AbortError" && !timedOut
            ? "superseded-response"
            : "poll-error";
          asyncPolicy.settleRead(readTicket, outcome);
        }
        return false;
      } finally {
        window.clearTimeout(timeoutId);
        requestInFlight = false;
        setDmStatusSelectionLoading(false);
        for (const control of controls) {
          if (control instanceof HTMLElement) {
            control.ariaBusy = "false";
            control.setAttribute("aria-disabled", "false");
          }
        }
        const queuedSelection = pendingDmStatusSelection;
        pendingDmStatusSelection = null;
        if (queuedSelection && queuedSelection.combatantId !== liveRoot.dataset.selectedCombatantId) {
          window.queueMicrotask(() => fetchDmStatusCombatant(queuedSelection.combatantId, {
            carousel: queuedSelection.carousel,
          }));
        } else {
          scheduleNextPoll(activeIntervalMs);
        }
      }
    };

    const getDefaultCombatantCarouselCard = (carousel) => {
      if (!(carousel instanceof HTMLElement)) {
        return null;
      }
      const cards = Array.from(carousel.querySelectorAll("[data-combatant-carousel-card]"));
      if (!cards.length) {
        return null;
      }
      const currentTurnCard = cards.find((card) => card.dataset.combatantCurrentTurn === "true");
      if (currentTurnCard instanceof HTMLElement) {
        return currentTurnCard;
      }
      const selectedCard = cards.find((card) => card.dataset.combatantSelected === "true");
      if (selectedCard instanceof HTMLElement) {
        return selectedCard;
      }
      return cards[0];
    };

    const scrollToDefaultCombatantCarouselCard = (carousel) => {
      if (!(carousel instanceof HTMLElement)) {
        return;
      }
      const defaultCard = getDefaultCombatantCarouselCard(carousel);
      if (!(defaultCard instanceof HTMLElement)) {
        return;
      }
      defaultCard.scrollIntoView({ block: "nearest", inline: "nearest" });
      defaultCard.setAttribute("data-combatant-initial-default", "1");
    };

    const scrollToCurrentTurnCombatantCarouselCard = (scope = liveRoot) => {
      if (combatantCarouselUserIntentObserved) {
        return;
      }
      if (!(scope instanceof Document) && !(scope instanceof HTMLElement)) {
        return;
      }
      Array.from(scope.querySelectorAll("[data-combatant-carousel]"))
        .forEach((carousel) => {
          if (!(carousel instanceof HTMLElement)) {
            return;
          }
          scrollToDefaultCombatantCarouselCard(carousel);
        });
    };

    const initializeCombatantCarouselDefaults = (scope = liveRoot) => {
      if (combatantCarouselInitialDefaultsApplied) {
        return;
      }
      if (!(scope instanceof Document) && !(scope instanceof HTMLElement)) {
        return;
      }
      Array.from(scope.querySelectorAll("[data-combatant-carousel]"))
        .forEach((carousel) => {
          if (!(carousel instanceof HTMLElement)) {
            return;
          }
          scrollToDefaultCombatantCarouselCard(carousel);
        });
      combatantCarouselInitialDefaultsApplied = true;
    };

    const captureCombatantCarouselState = (scope = liveRoot) => {
      if (!(scope instanceof Document) && !(scope instanceof HTMLElement)) {
        return [];
      }
      return Array.from(scope.querySelectorAll("[data-combatant-carousel]"))
        .map((carousel) => {
          if (!(carousel instanceof HTMLElement)) {
            return null;
          }
          const track = getCombatantCarouselTrack(carousel);
          const cards = Array.from(carousel.querySelectorAll("[data-combatant-carousel-card]"));
          const inspectedCard = cards.find((card) =>
            card instanceof HTMLElement && card.dataset.combatantSelected === "true"
          );
          return {
            scrollLeft: track instanceof HTMLElement ? track.scrollLeft : 0,
            inspectedCombatantId: inspectedCard instanceof HTMLElement
              ? String(inspectedCard.dataset.combatantId || "")
              : "",
          };
        })
        .filter((state) => state && Object.keys(state).length > 0);
    };

    const restoreCombatantCarouselState = (scope = liveRoot, carouselStates = []) => {
      if (!Array.isArray(carouselStates) || !(scope instanceof Document) && !(scope instanceof HTMLElement)) {
        return;
      }
      const carousels = Array.from(scope.querySelectorAll("[data-combatant-carousel]"));
      if (!carousels.length) {
        return;
      }
      carousels.forEach((carousel, index) => {
        if (!(carousel instanceof HTMLElement) || index >= carouselStates.length) {
          return;
        }
        const state = carouselStates[index];
        if (!state || typeof state !== "object") {
          return;
        }
        const track = getCombatantCarouselTrack(carousel);
        const targetCombatantId = typeof state.inspectedCombatantId === "string" ? state.inspectedCombatantId.trim() : "";
        if (targetCombatantId && track instanceof HTMLElement) {
          setCombatantCarouselSelectedById(carousel, targetCombatantId);
        }
        if (track instanceof HTMLElement) {
          const trackScrollLeft = Number(state.scrollLeft);
          if (Number.isFinite(trackScrollLeft) && trackScrollLeft >= 0) {
            const maxScrollLeft = Math.max(0, track.scrollWidth - track.clientWidth);
            const previousInlineScrollBehavior = track.style.scrollBehavior;
            track.style.scrollBehavior = "auto";
            track.scrollLeft = Math.min(maxScrollLeft, trackScrollLeft);
            track.style.scrollBehavior = previousInlineScrollBehavior;
          }
          updateCombatantCarouselControls(carousel);
        }
      });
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
      if (!nextUrl.hash && window.location.hash) {
        nextUrl.hash = window.location.hash;
      }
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

    const buildInlineFormState = (form) => {
      if (!(form instanceof HTMLFormElement)) {
        return "";
      }
      const params = new URLSearchParams();
      for (const [name, value] of new FormData(form).entries()) {
        params.append(name, typeof value === "string" ? value : "");
      }
      return params.toString();
    };

    const markInlineFormState = (root = liveRoot) => {
      if (!(root instanceof HTMLElement)) {
        return;
      }
      root.querySelectorAll("[data-combat-inline-autosubmit]").forEach((form) => {
        if (!(form instanceof HTMLFormElement)) {
          return;
        }
        form.dataset.combatInlineState = buildInlineFormState(form);
      });
    };

    const queueInlineSubmit = (form) => {
      if (!(form instanceof HTMLFormElement) || requestInFlight) {
        return;
      }
      if (buildInlineFormState(form) === String(form.dataset.combatInlineState || "")) {
        return;
      }
      if (typeof form.requestSubmit === "function") {
        form.requestSubmit();
        return;
      }
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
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

    const navigateToPlay = (payload, acceptedForm = null) => {
      if (typeof payload.navigation_url !== "string") return false;
      const destination = new URL(payload.navigation_url, window.location.href);
      const nativePoll = new URL(pollUrl, window.location.href);
      const expectedPath = nativePoll.pathname.replace(/\/combat\/live-state$/, "/play");
      const keys = Array.from(destination.searchParams.keys());
      const target = destination.searchParams.get("combatant");
      if (isDmStatusLiveRoot || destination.origin !== window.location.origin
          || destination.username || destination.password || expectedPath === nativePoll.pathname
          || destination.pathname !== expectedPath || destination.searchParams.getAll("view").length !== 1
          || destination.searchParams.get("view") !== "combat"
          || keys.some((key) => key !== "view" && key !== "combatant")
          || destination.searchParams.getAll("combatant").length > 1
          || (target !== null && !/^-?\d+$/.test(target))
          || destination.hash !== (target === null ? "" : `#combatant-${target}`)) {
        throw new Error("Invalid Play handoff");
      }
      const protectedDraft = !fragmentGuard || fragmentGuard.isProtected(liveRoot, {
        ignoreForms: acceptedForm ? [acceptedForm] : [], protectOpenDialogs: true,
      });
      if (protectedDraft) {
        let notice = liveRoot.querySelector("[data-play-combat-handoff]");
        if (!notice) {
          notice = document.createElement("p");
          notice.dataset.playCombatHandoff = "1";
          notice.setAttribute("role", "status");
          liveRoot.prepend(notice);
        }
        notice.textContent = payload.ok === true ? "Saved. Other local drafts are retained. " : "Your local draft is retained. ";
        const link = document.createElement("a");
        link.href = destination.href;
        link.textContent = "Open Play Combat when ready";
        notice.append(link);
        return true;
      }
      if (!handoffInProgress) {
        handoffInProgress = true;
        clearPollTimer();
        window.location.assign(destination.href);
      }
      return true;
    };

    const renderPayload = (payload, { force = false, forceFlash = false, acceptedForm = null } = {}) => {
      if (navigateToPlay(payload, acceptedForm)) return createDeferredReplacementResult([]);
      const replacedRegions = [];
      const nextToken = payload.combat_state_token ? String(payload.combat_state_token) : "";
      const nextDetailStateToken = payload.combatant_detail_state_token
        ? String(payload.combatant_detail_state_token)
        : selectedCombatantDetailStateToken;
      if (!force && isStaleDmStatusPayload(payload)) {
        return false;
      }
      if (!force && nextToken === combatStateToken) {
        if (typeof payload.combatant_detail_state_token === "string") {
          selectedCombatantDetailStateToken = String(payload.combatant_detail_state_token);
          liveRoot.dataset.combatDetailStateToken = selectedCombatantDetailStateToken;
        }
        syncViewUrls(payload);
        if (forceFlash && flashRoot && typeof payload.flash_html === "string") {
          flashRoot.innerHTML = payload.flash_html;
        }
        scrollToAnchor(payload.anchor || "");
        return false;
      }
      const replaceRegion = (region, html, apply = () => { region.innerHTML = html; }) => {
        const retainedSectionState = combatWorkspaceTools?.capture(liveRoot);
        const applyInitialized = () => {
          const sections = combatWorkspaceTools?.capture(liveRoot);
          const carousel = captureCombatantCarouselState(liveRoot);
          apply();
          combatWorkspaceTools?.restore(liveRoot, sections);
          markInlineFormState(region);
          initializeCombatantCarousels(liveRoot);
          if (combatantCarouselUserIntentObserved) restoreCombatantCarouselState(liveRoot, carousel);
        };
        const replaced = fragmentGuard ? fragmentGuard.replace(region, html, applyInitialized, {
          ignoreForms: acceptedForm ? [acceptedForm] : [],
          retainInteractions: region === (trackerDetailContentRoot || trackerDetailRoot),
          afterRetained: () => {
            initializePresentation(region);
            combatWorkspaceTools?.restore(liveRoot, retainedSectionState);
          },
        }) : (applyInitialized(), true);
        if (replaced) replacedRegions.push(region);
      };
      const postSubmitFocusKey = postMutationFocusKey;
      postMutationFocusKey = "";
      const focusState = uiStateTools ? uiStateTools.captureFocus(liveRoot) : null;
      const viewportAnchor = uiStateTools ? uiStateTools.captureViewportAnchor(liveRoot) : null;
      const workspaceSectionState = combatWorkspaceTools ? combatWorkspaceTools.capture(liveRoot) : "";
      const carouselState = captureCombatantCarouselState(liveRoot);
      const controlsFormState = captureControlsFormState();
      const controlsAddMode = captureControlsAddMode();
      const systemsMonsterSearchState = captureSystemsMonsterSearchState();

      if (summaryRoot && typeof payload.summary_html === "string") {
        replaceRegion(summaryRoot, payload.summary_html);
      }
      if (isDmStatusLiveRoot && statusTrackerRoot && typeof payload.tracker_html === "string") {
        replaceRegion(statusTrackerRoot, payload.tracker_html);
      } else if (trackerRoot && typeof payload.tracker_html === "string") {
        replaceRegion(trackerRoot, payload.tracker_html);
      }
      if (typeof payload.tracker_detail_html === "string") {
        const trackerDetailTarget = trackerDetailContentRoot || trackerDetailRoot;
        if (trackerDetailTarget) {
          replaceRegion(trackerDetailTarget, payload.tracker_detail_html);
        }
      }
      if (isDmStatusLiveRoot && statusAuthorityRoot && typeof payload.tracker_authority_html === "string") {
        replaceRegion(statusAuthorityRoot, payload.tracker_authority_html, () => {
          statusAuthorityRoot.innerHTML = payload.tracker_authority_html;
          initializePresentation(statusAuthorityRoot);
        });
      }
      if (contextRoot && typeof payload.context_html === "string") {
        replaceRegion(contextRoot, payload.context_html);
      }
      if (controlsRoot && typeof payload.controls_html === "string") {
        replaceRegion(controlsRoot, payload.controls_html, () => {
          if (monsterSearchAbortController) {
            monsterSearchAbortController.abort();
          }
          window.clearTimeout(monsterSearchTimerId);
          controlsRoot.innerHTML = payload.controls_html;
          initializePresentation(controlsRoot);
          initializeSystemsMonsterSearch(systemsMonsterSearchState);
          restoreControlsAddMode(controlsAddMode);
          restoreControlsFormState(controlsFormState);
        });
      }
      if (forceFlash && flashRoot && typeof payload.flash_html === "string") {
        flashRoot.innerHTML = payload.flash_html;
      }

      if (combatWorkspaceTools) {
        combatWorkspaceTools.restore(liveRoot, workspaceSectionState);
      }
      combatStateToken = nextToken;
      liveRoot.dataset.combatStateToken = combatStateToken;
      selectedCombatantDetailStateToken = nextDetailStateToken;
      liveRoot.dataset.combatDetailStateToken = selectedCombatantDetailStateToken;
      if (payload.selected_combatant_id) {
        liveRoot.dataset.selectedCombatantId = String(payload.selected_combatant_id);
      } else {
        liveRoot.dataset.selectedCombatantId = "";
      }
      syncClearConfirmationSelection(payload);
      syncViewUrls(payload);
      initializeCombatantCarousels(liveRoot);
      // Initial defaulting for carousel position is intentionally one-time and handled during page boot.
      if (combatantCarouselUserIntentObserved) {
        restoreCombatantCarouselState(liveRoot, carouselState);
      } else {
        scrollToCurrentTurnCombatantCarouselCard(liveRoot);
      }
      if (uiStateTools) {
        uiStateTools.restoreFocus(liveRoot, focusState);
        // Carousel restoration uses scrollIntoView for its horizontal position and can
        // also move the document. Restore the captured document viewport afterwards.
        uiStateTools.restoreViewportAnchor(liveRoot, viewportAnchor);
      }
      const restoredPostSubmitFocus = Boolean(
        postSubmitFocusKey
        && uiStateTools
        && typeof uiStateTools.restoreFocusKey === "function"
        && uiStateTools.restoreFocusKey(liveRoot, postSubmitFocusKey),
      );
      if (!restoredPostSubmitFocus) {
        scrollToAnchor(payload.anchor || "");
      }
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
        if (isStaleDmStatusPayload(payload)) {
          logLiveDiagnostics("combat-stale", response, payload);
          const requestMs = performance.now() - requestStartedAt;
          if (asyncPolicy) {
            asyncPolicy.settleRead(readTicket, "superseded-response");
          }
          return buildLiveMetric(response, payload, { mode: "stale", requestMs, applyMs: 0 });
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
      if (requestInFlight || handoffInProgress) {
        submitterByForm.delete(form);
        return;
      }

      const postSubmitFocusKey = String(form.dataset.postSubmitFocusKey || "").trim();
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
            "X-Play-Combat-Handoff": "1",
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
        postMutationFocusKey = postSubmitFocusKey;
        renderPayload(payload, { force: true, forceFlash: true, acceptedForm: payload.ok ? form : null });
        if (handoffInProgress) return;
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
        postMutationFocusKey = "";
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

    liveRoot.addEventListener(
      "focusout",
      (event) => {
        const target = event.target;
        if (!(target instanceof HTMLElement)) {
          return;
        }
        const form = target.closest("[data-combat-inline-autosubmit]");
        if (!(form instanceof HTMLFormElement)) {
          return;
        }
        const nextFocused = event.relatedTarget;
        if (nextFocused instanceof HTMLElement && form.contains(nextFocused)) {
          return;
        }
        queueInlineSubmit(form);
      },
      true,
    );

    liveRoot.addEventListener("click", (event) => {
      const retry = event.target instanceof Element
        ? event.target.closest("[data-live-safe-read-retry]")
        : null;
      if (retry instanceof HTMLButtonElement && liveRoot.contains(retry)) {
        event.preventDefault();
        markActivity();
        requestImmediateRefresh();
        return;
      }
      // Carousel prev/next controls are client-side navigation only; do not post mutations.
      const button = event.target instanceof HTMLElement
        ? event.target.closest("[data-combatant-carousel-prev], [data-combatant-carousel-next]")
        : null;
      if (!(button instanceof HTMLButtonElement)) {
        const card = event.target instanceof HTMLElement ? event.target.closest("[data-combatant-carousel-card]") : null;
        if (card instanceof HTMLElement && event.isTrusted) {
          markCombatantCarouselUserIntent();
          const carousel = getCombatantCarouselFromTarget(card);
          const selectedCombatantId = card instanceof HTMLElement
            ? String(card.dataset.combatantId || "").trim()
            : "";
          if (isDmStatusLiveRoot && selectedCombatantId) {
            event.preventDefault();
            setCombatantCarouselSelectedById(carousel, selectedCombatantId);
            if (selectedCombatantId !== String(liveRoot.dataset.selectedCombatantId || "")) {
              void fetchDmStatusCombatant(selectedCombatantId, { carousel });
            }
            return;
          }
        }
        return;
      }
      if (event.isTrusted) {
        markCombatantCarouselUserIntent();
      }
      const carousel = getCombatantCarouselFromTarget(button);
      if (!(carousel instanceof HTMLElement)) {
        return;
      }
      const track = getCombatantCarouselTrack(carousel);
      if (!track) {
        return;
      }
      const direction = button.matches("[data-combatant-carousel-prev]") ? -1 : 1;
      const previousFocusTarget = document.activeElement;
      event.preventDefault();
      scrollCombatantCarouselByCard(track, direction);
      if (previousFocusTarget instanceof HTMLElement && previousFocusTarget.closest("[data-combatant-carousel]")) {
        window.setTimeout(() => focusCombatantCarouselCard(previousFocusTarget), 150);
      }
      window.setTimeout(() => {
        updateCombatantCarouselControls(carousel);
      }, 200);
    });

    liveRoot.addEventListener("focusin", (event) => {
      const card = event.target instanceof HTMLElement ? event.target.closest("[data-combatant-carousel-card]") : null;
      if (!(card instanceof HTMLElement)) {
        return;
      }
      if (event.isTrusted) {
        markCombatantCarouselUserIntent();
      }
      focusCombatantCarouselCard(card);
    });

    liveRoot.addEventListener("keydown", (event) => {
      if (!(event instanceof KeyboardEvent) || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
        return;
      }
      const activeCard = document.activeElement instanceof HTMLElement
        ? document.activeElement.closest("[data-combatant-carousel-card]")
        : null;
      if (!(activeCard instanceof HTMLElement) || !liveRoot.contains(activeCard)) {
        return;
      }
      const carousel = getCombatantCarouselFromTarget(activeCard);
      if (!(carousel instanceof HTMLElement)) {
        return;
      }
      const cards = Array.from(carousel.querySelectorAll("[data-combatant-carousel-card]"));
      const activeIndex = cards.indexOf(activeCard);
      if (!cards.length || activeIndex === -1) {
        return;
      }
      if (event.isTrusted) {
        markCombatantCarouselUserIntent();
      }
      event.preventDefault();
      if (event.key === "Home") {
        cards[0].focus();
        return;
      }
      if (event.key === "End") {
        cards[cards.length - 1].focus();
        return;
      }
      const nextIndex = event.key === "ArrowLeft"
        ? activeIndex - 1
        : activeIndex + 1;
      const clampedIndex = Math.max(0, Math.min(nextIndex, cards.length - 1));
      cards[clampedIndex].focus();
      if (clampedIndex !== activeIndex) {
        focusCombatantCarouselCard(cards[clampedIndex]);
      }
    });

    liveRoot.addEventListener("change", async (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      if (target.matches("[data-combatant-carousel-jump-select]")) {
        const jumpSection = target.closest("section");
        const carousel = jumpSection instanceof HTMLElement
          ? jumpSection.querySelector("[data-combatant-carousel]")
          : null;
        // Inspection via jump-select is local to this Combat page interaction in this pass:
        // update visual inspected state only; do not mutate deep links or URL history.
        const selectedCombatantId = target.value;
        const selectedCard = setCombatantCarouselSelectedById(carousel, selectedCombatantId);
        if (event.isTrusted) {
          markCombatantCarouselUserIntent();
        }
        if (selectedCard instanceof HTMLElement) {
          selectedCard.focus({ preventScroll: true });
          focusCombatantCarouselCard(selectedCard);
        }
        if (isDmStatusLiveRoot && selectedCombatantId) {
          await fetchDmStatusCombatant(selectedCombatantId, { carousel });
          return;
        }
        return;
      }
      if (target.matches("[data-combat-navigation-select]")) {
        const form = target.closest("[data-combat-navigation-form]");
        if (!(form instanceof HTMLFormElement) || requestInFlight) {
          return;
        }
        const action = form.getAttribute("action") || window.location.pathname;
        const nextPage = new URL(action, window.location.origin);
        const params = new URLSearchParams();
        for (const [name, value] of new FormData(form).entries()) {
          if (typeof value === "string" && value) {
            params.append(name, value);
          }
        }
        nextPage.search = params.toString();
        const nextPageUrl = `${nextPage.pathname}${nextPage.search}${nextPage.hash}`;
        if (!pollUrl) {
          window.location.assign(nextPageUrl);
          return;
        }

        const nextPoll = new URL(pollUrl, window.location.origin);
        nextPoll.search = params.toString();
        const nextPollUrl = `${nextPoll.pathname}${nextPoll.search}${nextPoll.hash}`;
        const fields = Array.from(form.elements).filter(
          (field) =>
            field instanceof HTMLInputElement
            || field instanceof HTMLSelectElement
            || field instanceof HTMLTextAreaElement
            || field instanceof HTMLButtonElement,
        );

        supersedeSafeRead("combat-view-changed");
        const readTicket = asyncPolicy ? asyncPolicy.beginRead(buildReadContextKey(nextPollUrl)) : null;
        if (asyncPolicy && !readTicket) {
          return;
        }
        requestInFlight = true;
        for (const field of fields) {
          field.disabled = true;
        }
        markActivity();
        let timeoutId = 0;
        let timedOut = false;
        try {
          if (readTicket) {
            timeoutId = window.setTimeout(() => {
              timedOut = true;
              readTicket.controller.abort();
            }, readTicket.timeoutMs);
          }
          const response = await fetch(nextPollUrl, {
            headers: buildLiveHeaders({ allowShortCircuit: false }),
            cache: "no-store",
            credentials: "same-origin",
            signal: readTicket ? readTicket.signal : undefined,
          });
          if (asyncPolicy && asyncPolicy.snapshot().currentReadId !== readTicket.id) {
            return asyncPolicy.settleRead(readTicket, "superseded-response");
          }
          if (!response.ok) {
            if (asyncPolicy) {
              asyncPolicy.settleRead(readTicket, "poll-error");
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
          logLiveDiagnostics("combat-navigation", response, payload);
          pollUrl = nextPollUrl;
          liveRoot.dataset.combatLiveUrl = pollUrl;
          const replacement = renderPayload(payload, { force: true });
          if (handoffInProgress) return;
          if (asyncPolicy) {
            asyncPolicy.settleRead(readTicket, "updated", replacement);
          }
          window.history.replaceState(null, "", nextPageUrl);
        } catch (error) {
          if (asyncPolicy) {
            const outcome = error instanceof DOMException && error.name === "AbortError" && !timedOut
              ? "superseded-response"
              : "poll-error";
            asyncPolicy.settleRead(readTicket, outcome);
          }
        } finally {
          window.clearTimeout(timeoutId);
          requestInFlight = false;
          for (const field of fields) {
            field.disabled = false;
          }
          scheduleNextPoll(activeIntervalMs);
        }
        return;
      }
      const form = target.closest("[data-combat-inline-autosubmit]");
      if (!(form instanceof HTMLFormElement)) {
        return;
      }
      if (form.dataset.combatInlineSubmitOnChange === "1") {
        queueInlineSubmit(form);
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
    initializeCombatantCarousels(liveRoot);
    initializeCombatantCarouselDefaults(liveRoot);
    if (combatWorkspaceTools) {
      combatWorkspaceTools.restore(liveRoot);
    }
    markInlineFormState(liveRoot);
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
