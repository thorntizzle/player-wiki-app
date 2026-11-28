  (() => {
    const controllers = new WeakMap();
    const controllerSet = new Set();

    const initSessionLiveRoot = (liveRoot, { autoStart = true } = {}) => {
      if (!(liveRoot instanceof HTMLElement)) {
        return null;
      }
      if (controllers.has(liveRoot)) {
        return controllers.get(liveRoot);
      }

      const flashRoot = document.querySelector("[data-flash-stack-root]");
      let statusCard = liveRoot.querySelector("[data-session-status-card]");
      let chatCard = liveRoot.querySelector("[data-session-chat-card]");
      let composerRoot = liveRoot.querySelector("[data-session-composer-root]");
      let controlsRoot = liveRoot.querySelector("[data-session-controls-root]");
      let stagedRoot = liveRoot.querySelector("[data-session-staged-root]");
      let revealedRoot = liveRoot.querySelector("[data-session-revealed-root]");
      let articleStoreRoot = liveRoot.querySelector("[data-session-article-store-root]");
      let logsRoot = liveRoot.querySelector("[data-session-logs-root]");
      const pollUrl = liveRoot.dataset.sessionLiveUrl;
      const chatUrl = liveRoot.dataset.sessionChatUrl;
      let chatCursor = "";
      let cursorChatHtml = "";
      let leanReads = 0;
      let nativeOnlySession = "";
      const liveViewName = liveRoot.dataset.sessionLiveView || "session";
      const metricName = liveViewName === "dm" ? "session-dm" : "session";
      let activeSessionId = liveRoot.dataset.activeSessionId || "";
      let managerStateToken = liveRoot.dataset.sessionManagerStateToken || "";
      let liveRevision = Number.parseInt(liveRoot.dataset.liveRevision || "0", 10);
      if (!Number.isFinite(liveRevision) || liveRevision < 0) {
        liveRevision = 0;
      }
      let liveViewToken = liveRoot.dataset.liveViewToken || "";
      const activeIntervalMs = Number.parseInt(liveRoot.dataset.liveActiveIntervalMs || "3000", 10) || 3000;
      const idleIntervalMs = Number.parseInt(liveRoot.dataset.liveIdleIntervalMs || String(activeIntervalMs), 10) || activeIntervalMs;
      const idleThresholdMs = Number.parseInt(liveRoot.dataset.liveIdleThresholdMs || "30000", 10) || 30000;
      const diagnosticsEnabled = liveRoot.dataset.liveDiagnosticsEnabled === "1";
      const diagnosticsTools = diagnosticsEnabled ? window.__playerWikiLiveDiagnosticsTools : null;
      const uiStateTools = window.__playerWikiLiveUiTools || null;
      const asyncPolicy = uiStateTools && typeof uiStateTools.createAsyncPolicy === "function"
        ? uiStateTools.createAsyncPolicy(liveRoot, {
          activeIntervalMs,
          idleIntervalMs,
          idleThresholdMs,
        })
        : null;
      const presentationController = window.__playerWikiPresentationController || null;
      const sessionArticleSourceSearchResetters = new WeakMap();
      let pollTimerId = 0;
      let pollInFlight = false;
      let pendingImmediateRefresh = false;
      let requestInFlight = false;
      let paused = false;
      let lastActivityAt = Date.now();

      const enclosingPane = () => liveRoot.closest("[data-session-shell-pane]");
      const isPaneHidden = () => {
        const pane = enclosingPane();
        return pane instanceof HTMLElement ? pane.hidden : false;
      };
      const isPaused = () => (
        paused
        || isPaneHidden()
        || !pollUrl
        || document.hidden
        || !navigator.onLine
      );

      const isHiddenDmRegion = (region) => {
        if (!(region instanceof HTMLElement)) {
          return false;
        }
        const pane = region.closest("[data-session-dm-pane]");
        return pane instanceof HTMLElement && pane.hidden;
      };

      const fragmentGuard = uiStateTools?.createFragmentGuard(liveRoot, {
        canFlush: () => !isPaused() && !requestInFlight && !pollInFlight,
        interactionViewport: liveViewName === "session",
      });

      const rebindRegions = () => {
        statusCard = liveRoot.querySelector("[data-session-status-card]");
        chatCard = liveRoot.querySelector("[data-session-chat-card]");
        composerRoot = liveRoot.querySelector("[data-session-composer-root]");
        controlsRoot = liveRoot.querySelector("[data-session-controls-root]");
        stagedRoot = liveRoot.querySelector("[data-session-staged-root]");
        revealedRoot = liveRoot.querySelector("[data-session-revealed-root]");
        articleStoreRoot = liveRoot.querySelector("[data-session-article-store-root]");
        logsRoot = liveRoot.querySelector("[data-session-logs-root]");
        initializeFileFields(stagedRoot || liveRoot);
        initializeFileFields(articleStoreRoot || liveRoot);
        initializeSessionArticleSourceSearch(articleStoreRoot || liveRoot);
      };

      const isSessionAsyncForm = (form) => (
        form instanceof HTMLFormElement
        && form.matches("[data-session-async], [data-destructive-confirmation-form]")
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

      const openArticleConfirmationDialogs = (region) => Array.from(
        region.querySelectorAll("details[data-session-article-id] dialog[data-destructive-confirmation-dialog][open]"),
      );

      const markOpenArticleConfirmationStale = (region, html, expectedStatus) => {
        const openDialogs = openArticleConfirmationDialogs(region);
        if (!openDialogs.length) return;
        const incoming = document.createElement("template");
        incoming.innerHTML = html;
        for (const dialog of openDialogs) {
          const detail = dialog.closest("details[data-session-article-id]");
          const form = dialog.querySelector("form[data-destructive-confirmation-form]");
          const articleId = detail?.dataset.sessionArticleId || "";
          const nextDetails = Array.from(incoming.content.querySelectorAll("details[data-session-article-id]"))
            .filter((candidate) => candidate.dataset.sessionArticleId === articleId);
          const nextDialogs = nextDetails.length === 1
            ? Array.from(nextDetails[0].querySelectorAll("dialog[data-destructive-confirmation-dialog]"))
              .filter((candidate) => candidate.id === dialog.id)
            : [];
          const nextForms = nextDialogs.length === 1
            ? Array.from(nextDialogs[0].querySelectorAll("form[data-destructive-confirmation-form]"))
            : [];
          const nextForm = nextForms.length === 1 ? nextForms[0] : null;
          const baselineValue = (candidate, name) => {
            if (!(candidate instanceof HTMLFormElement)) return "";
            const fields = candidate.querySelectorAll(`input[type="hidden"][name="${name}"]`);
            return fields.length === 1 ? fields[0].value : "";
          };
          const sameBaseline = articleId && nextForm && form?.getAttribute("action")
            && form.getAttribute("action") === nextForm.getAttribute("action")
            && ["article_id", "expected_status", "base_token"].every((name) => {
              const currentValue = baselineValue(form, name);
              return Boolean(currentValue.trim()) && currentValue === baselineValue(nextForm, name);
            })
            && baselineValue(form, "article_id") === articleId
            && baselineValue(form, "expected_status") === expectedStatus;
          if (sameBaseline) continue;
          if (form instanceof HTMLFormElement) form.dataset.liveAuthorityUnavailable = "1";
          for (const submit of dialog.querySelectorAll("button[type=submit], input[type=submit]")) submit.disabled = true;
          const guidance = dialog.querySelector("[data-destructive-confirmation-recovery]");
          if (guidance instanceof HTMLElement) {
            guidance.textContent = "This article changed or was deleted. Cancel, then refresh and compare before deleting.";
            guidance.setAttribute("role", "status");
            guidance.hidden = false;
          }
        }
      };

      const markOpenSessionCloseConfirmationStale = (region, html) => {
        const dialog = region.querySelector("[data-session-close-confirmation-dialog][open]");
        if (!(dialog instanceof HTMLDialogElement)) return false;
        const form = dialog.querySelector("form[data-session-close-form]");
        const currentId = form?.querySelector('input[name="expected_session_id"]')?.value || "";
        const incoming = document.createElement("template");
        incoming.innerHTML = html;
        const nextForms = incoming.content.querySelectorAll("form[data-session-close-form]");
        const nextForm = nextForms.length === 1 ? nextForms[0] : null;
        const nextIds = nextForm?.querySelectorAll('input[name="expected_session_id"]');
        if (currentId && nextForm && nextIds?.length === 1
          && nextIds[0].value === currentId
          && nextForm.getAttribute("action") === form?.getAttribute("action")) return true;
        if (form instanceof HTMLFormElement) form.dataset.liveAuthorityUnavailable = "1";
        for (const submit of dialog.querySelectorAll("button[type=submit], input[type=submit]")) submit.disabled = true;
        const recovery = dialog.querySelector("[data-session-close-recovery]");
        if (recovery instanceof HTMLElement) {
          recovery.textContent = "The active session changed. Cancel, then review the current session before closing.";
          recovery.setAttribute("role", "status");
          recovery.hidden = false;
        }
        return true;
      };

      const setDestructiveFormBusy = (form, isBusy) => {
        if (!(form instanceof HTMLFormElement) || !form.matches("[data-destructive-confirmation-form]")) {
          return;
        }
        form.setAttribute("aria-busy", isBusy ? "true" : "false");
      };

      const hideDestructiveRecovery = (form) => {
        const dialog = form instanceof Element
          ? form.closest("[data-destructive-confirmation-dialog]")
          : null;
        const recovery = dialog instanceof Element
          ? dialog.querySelector("[data-destructive-confirmation-recovery]")
          : null;
        if (recovery instanceof HTMLElement) {
          recovery.hidden = true;
        }
      };

      const showDestructiveRecovery = (form) => {
        const dialog = form instanceof Element
          ? form.closest("[data-destructive-confirmation-dialog]")
          : null;
        const recovery = dialog instanceof Element
          ? dialog.querySelector("[data-destructive-confirmation-recovery]")
          : null;
        if (recovery instanceof HTMLElement) {
          recovery.hidden = false;
          recovery.focus({ preventScroll: true });
        }
      };

      const hideArticleMutationRecovery = (form) => {
        const recovery = form instanceof Element
          ? form.querySelector("[data-session-article-mutation-recovery]")
          : null;
        if (recovery instanceof HTMLElement) {
          recovery.hidden = true;
        }
      };

      const showArticleMutationRecovery = (form) => {
        const recovery = form instanceof Element
          ? form.querySelector("[data-session-article-mutation-recovery]")
          : null;
        if (recovery instanceof HTMLElement) {
          recovery.hidden = false;
          recovery.focus({ preventScroll: true });
        }
      };

      const showMutationRecovery = (form) => {
        if (form instanceof HTMLFormElement && form.matches("[data-session-article-form]")) {
          showArticleMutationRecovery(form);
          return;
        }
        if (form?.matches(".session-article-edit-form")) {
          let message = form.querySelector("[data-session-article-mutation-recovery]");
          if (!message) {
            message = document.createElement("p");
            message.dataset.sessionArticleMutationRecovery = "1";
            message.setAttribute("role", "alert");
            form.append(message);
          }
          message.textContent = "The save result is uncertain. Your draft is retained. Refresh and compare with the current article before saving again.";
          return;
        }
        showDestructiveRecovery(form);
      };

      const markActivity = () => {
        lastActivityAt = Date.now();
        if (asyncPolicy) {
          asyncPolicy.markActivity();
        }
      };

      const getNextPollDelay = () => {
        if (asyncPolicy) {
          return asyncPolicy.nextDelay();
        }
        if (document.hidden) {
          return idleIntervalMs;
        }
        return Date.now() - lastActivityAt >= idleThresholdMs ? idleIntervalMs : activeIntervalMs;
      };

      const scheduleNextPoll = (delayMs = getNextPollDelay()) => {
        window.clearTimeout(pollTimerId);
        if (isPaused()) {
          pollTimerId = 0;
          return;
        }
        pollTimerId = window.setTimeout(() => {
          pollTimerId = 0;
          refreshLiveState();
        }, delayMs);
      };

      const syncLiveMetadata = (payload = {}, response = null) => {
        // Native refreshes and mutation responses can replace the feed while
        // the last lean cursor still describes an earlier visible snapshot.
        if (typeof payload.chat_html === "string" && payload.chat_html !== cursorChatHtml) {
          chatCursor = "";
          cursorChatHtml = "";
        }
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

      const buildLiveHeaders = () => {
        const headers = {
          "X-Requested-With": "XMLHttpRequest",
        };
        headers["X-Live-Revision"] = String(liveRevision);
        if (liveViewToken) {
          headers["X-Live-View-Token"] = liveViewToken;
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
        return diagnosticsTools.recordMetric(metricName, metric);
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



      const updateFileFieldName = (field) => {
        const input = field.querySelector("[data-session-file-input]");
        const fileName = field.querySelector("[data-session-file-name]");
        if (!input || !fileName) {
          return;
        }
        const selectedFile = input.files && input.files.length ? input.files[0] : null;
        fileName.textContent = selectedFile ? selectedFile.name : "No file selected.";
      };

      const initializeFileField = (field) => {
        if (field.dataset.sessionFileInitialized === "1") {
          updateFileFieldName(field);
          return;
        }

        const input = field.querySelector("[data-session-file-input]");
        const dropzone = field.querySelector("[data-session-file-dropzone]");
        if (!input || !dropzone) {
          return;
        }

        const clearDragging = () => {
          dropzone.classList.remove("is-dragging");
        };

        dropzone.addEventListener("keydown", (event) => {
          if (event.key !== "Enter" && event.key !== " ") {
            return;
          }
          event.preventDefault();
          input.click();
        });
        dropzone.addEventListener("dragenter", (event) => {
          event.preventDefault();
          dropzone.classList.add("is-dragging");
        });
        dropzone.addEventListener("dragover", (event) => {
          event.preventDefault();
          dropzone.classList.add("is-dragging");
        });
        dropzone.addEventListener("dragleave", (event) => {
          if (dropzone.contains(event.relatedTarget)) {
            return;
          }
          clearDragging();
        });
        dropzone.addEventListener("drop", (event) => {
          event.preventDefault();
          clearDragging();
          const droppedFiles = event.dataTransfer && event.dataTransfer.files;
          if (!droppedFiles || !droppedFiles.length) {
            return;
          }
          const transfer = new DataTransfer();
          transfer.items.add(droppedFiles[0]);
          input.files = transfer.files;
          input.dispatchEvent(new Event("change", { bubbles: true }));
        });

        input.addEventListener("change", () => updateFileFieldName(field));
        field.dataset.sessionFileInitialized = "1";
        updateFileFieldName(field);
      };

      const initializeFileFields = (root = liveRoot) => {
        const fileFields = Array.from(root.querySelectorAll(".session-file-field"));
        for (const field of fileFields) {
          initializeFileField(field);
        }
      };

      const resetSessionArticleSourceSearch = (form) => {
        const resetter = sessionArticleSourceSearchResetters.get(form);
        if (typeof resetter === "function") {
          resetter();
        }
      };

      const initializeSessionArticleSourceSearch = (root = liveRoot) => {
        const forms = root instanceof HTMLFormElement
          ? [root]
          : Array.from(root.querySelectorAll("[data-session-article-form]"));

        for (const form of forms) {
          if (!(form instanceof HTMLFormElement)) {
            continue;
          }

          const searchInput = form.querySelector("[data-session-article-source-query]");
          const resultsSelect = form.querySelector("[data-session-article-source-results]");
          const status = form.querySelector("[data-session-article-source-status]");
          const searchUrl = form.dataset.sessionArticleSourceSearchUrl || "";
          const defaultMessage = "Type at least 2 letters to search published wiki pages and Systems entries.";

          if (
            !(searchInput instanceof HTMLInputElement)
            || !(resultsSelect instanceof HTMLSelectElement)
            || !(status instanceof HTMLElement)
            || !searchUrl
          ) {
            continue;
          }

          if (form.dataset.sessionArticleSourceSearchInitialized === "1") {
            continue;
          }

          let searchAbortController = null;
          let searchTimerId = 0;
          let searchRequestGeneration = 0;

          const setStatus = (message) => {
            status.textContent = message;
          };

          const resetResults = (message = defaultMessage) => {
            resultsSelect.innerHTML = "";
            const option = document.createElement("option");
            option.value = "";
            option.textContent = "Search to load matching articles";
            resultsSelect.append(option);
            resultsSelect.disabled = true;
            setStatus(message);
          };

          const renderResults = (results, message) => {
            if (!Array.isArray(results) || !results.length) {
              resetResults(message || "No published wiki or Systems articles matched that search.");
              return;
            }

            resultsSelect.innerHTML = "";
            for (const result of results) {
              const option = document.createElement("option");
              option.value = String(result.source_ref || "");
              option.textContent = String(result.select_label || result.title || "");
              resultsSelect.append(option);
            }
            resultsSelect.disabled = false;
            resultsSelect.selectedIndex = 0;
            setStatus(message || `Found ${results.length} matching articles.`);
          };

          const runSearch = async (requestGeneration) => {
            if (requestGeneration !== searchRequestGeneration) {
              return;
            }
            const query = searchInput.value.trim();
            if (query.length < 2) {
              resetResults(defaultMessage);
              return;
            }

            setStatus("Searching published wiki pages and Systems entries...");
            const requestController = new AbortController();
            searchAbortController = requestController;
            try {
              const response = await fetch(`${searchUrl}?q=${encodeURIComponent(query)}`, {
                headers: {
                  "X-Requested-With": "XMLHttpRequest",
                  "Accept": "application/json",
                },
                cache: "no-store",
                credentials: "same-origin",
                signal: requestController.signal,
              });
              if (
                requestGeneration !== searchRequestGeneration
                || searchAbortController !== requestController
              ) {
                return;
              }
              if (!response.ok) {
                resetResults("Could not search article sources right now.");
                return;
              }

              const payload = await response.json();
              if (
                requestGeneration !== searchRequestGeneration
                || searchAbortController !== requestController
              ) {
                return;
              }
              renderResults(payload.results, typeof payload.message === "string" ? payload.message : "");
            } catch (error) {
              if (error instanceof DOMException && error.name === "AbortError") {
                return;
              }
              if (
                requestGeneration === searchRequestGeneration
                && searchAbortController === requestController
              ) {
                resetResults("Could not search article sources right now.");
              }
            } finally {
              if (searchAbortController === requestController) {
                searchAbortController = null;
              }
            }
          };

          searchInput.addEventListener("keydown", (event) => {
            if (event.key === "Enter") {
              event.preventDefault();
            }
          });
          searchInput.addEventListener("input", () => {
            window.clearTimeout(searchTimerId);
            searchRequestGeneration += 1;
            const queuedGeneration = searchRequestGeneration;
            if (searchAbortController) {
              searchAbortController.abort();
              searchAbortController = null;
            }
            if (searchInput.value.trim().length < 2) {
              resetResults(defaultMessage);
              return;
            }
            searchTimerId = window.setTimeout(() => runSearch(queuedGeneration), 250);
          });

          sessionArticleSourceSearchResetters.set(form, () => {
            searchRequestGeneration += 1;
            if (searchAbortController) {
              searchAbortController.abort();
              searchAbortController = null;
            }
            window.clearTimeout(searchTimerId);
            searchInput.value = "";
            resetResults(defaultMessage);
          });
          form.dataset.sessionArticleSourceSearchInitialized = "1";
          resetResults(defaultMessage);
        }
      };

      const clearSessionArticleForm = (form) => {
        const selectedMode = form.querySelector('input[name="article_mode"]:checked')?.value || "manual";
        form.reset();
        const selectedRadio = form.querySelector(`input[name="article_mode"][value="${selectedMode}"]`);
        if (selectedRadio) {
          selectedRadio.checked = true;
        }
        initializeFileFields(form);
        resetSessionArticleSourceSearch(form);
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

      const collectOpenSessionArticleIds = (root) => {
        if (!(root instanceof HTMLElement)) {
          return [];
        }
        return Array.from(root.querySelectorAll("details[data-session-article-id][open]"))
          .map((detail) => detail.dataset.sessionArticleId || "")
          .filter(Boolean);
      };

      const restoreOpenSessionArticleIds = (root, openIds) => {
        if (!(root instanceof HTMLElement) || !openIds.size) {
          return;
        }
        for (const detail of root.querySelectorAll("details[data-session-article-id]")) {
          const articleId = detail.dataset.sessionArticleId || "";
          if (openIds.has(articleId)) {
            detail.open = true;
          }
        }
      };

      const renderSessionFormFeedback = (form, feedbackHtml) => {
        if (!(form instanceof HTMLFormElement) || typeof feedbackHtml !== "string") {
          return;
        }
        const feedbackRoot = form.querySelector("[data-session-form-feedback]");
        if (!(feedbackRoot instanceof HTMLElement)) {
          return;
        }
        feedbackRoot.innerHTML = feedbackHtml;
        for (const feedback of feedbackRoot.querySelectorAll("[data-feedback]")) {
          feedback.dataset.feedbackPlacement = "persistent";
          feedback.classList.remove("feedback--transient");
          feedback.classList.add("feedback--persistent");
        }
        form.setAttribute("aria-invalid", "true");
      };

      const restoreComposerFocus = () => {
        if (!(composerRoot instanceof HTMLElement)) {
          return;
        }
        const nextComposerField = composerRoot.querySelector(
          "[data-session-composer-form] textarea[name='body']",
        );
        if (nextComposerField instanceof HTMLElement) {
          nextComposerField.focus({ preventScroll: true });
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

      const renderPayload = (payload, {
        forceManager = false,
        forceComposer = false,
        preserveComposer = false,
        forceFlash = false,
        sessionFeedbackForm = null,
        suppressAnchor = false,
        ignoreDirtyStagedArticleIds = [],
        acceptedForm = null,
        replaceSubmittedDialog = false,
      } = {}) => {
        const replacedRegions = [];
        const replaceRegion = (region, html, apply = () => { region.innerHTML = html; }, options = {}) => {
          const replaced = fragmentGuard ? fragmentGuard.replace(region, html, apply, {
            ignoreForms: acceptedForm ? [acceptedForm] : [],
            ...options,
          }) : (apply(), true);
          if (replaced) replacedRegions.push(region);
        };
        const focusState = uiStateTools ? uiStateTools.captureFocus(liveRoot) : null;
        const viewportAnchor = uiStateTools
          ? uiStateTools.captureViewportAnchor(liveRoot, { interaction: !sessionFeedbackForm && liveViewName === "session" })
          : null;
        const openSessionArticleIds = new Set();

        if (statusCard && !isHiddenDmRegion(statusCard) && typeof payload.status_html === "string") {
          replaceRegion(statusCard, payload.status_html);
        }
        if (chatCard && typeof payload.chat_html === "string") {
          replaceRegion(chatCard, payload.chat_html);
        }

        const nextActiveSessionId = payload.active_session_id ? String(payload.active_session_id) : "";
        const nextManagerStateToken = payload.manager_state_token ? String(payload.manager_state_token) : "";
        const sessionChanged = nextActiveSessionId !== activeSessionId;
        const managerChanged = nextManagerStateToken !== managerStateToken;

        if (
          !preserveComposer
          && (sessionChanged || forceComposer)
          && composerRoot
          && !isHiddenDmRegion(composerRoot)
          && typeof payload.composer_html === "string"
        ) {
          replaceRegion(composerRoot, payload.composer_html);
        }
        if ((sessionChanged || managerChanged || forceManager) && controlsRoot && !isHiddenDmRegion(controlsRoot) && typeof payload.controls_html === "string") {
          const closeDialogOpen = markOpenSessionCloseConfirmationStale(controlsRoot, payload.controls_html);
          replaceRegion(controlsRoot, payload.controls_html, () => {
            const focusedCloseTrigger = document.activeElement instanceof HTMLElement
              && document.activeElement.matches("[data-session-close-trigger-id]")
              && controlsRoot.contains(document.activeElement)
              ? document.activeElement : null;
            const focusedSessionId = focusedCloseTrigger?.dataset.sessionCloseTriggerId || "";
            controlsRoot.innerHTML = payload.controls_html;
            statusCard = liveRoot.querySelector("[data-session-status-card]");
            initializePresentation(controlsRoot);
            if (focusedCloseTrigger && !controlsRoot.querySelector(`[data-session-close-trigger-id="${focusedSessionId}"]`)) {
              const stable = controlsRoot.querySelector(".session-status-controls-card") || controlsRoot;
              stable.setAttribute("tabindex", "-1");
              stable.focus({ preventScroll: true });
            }
          }, { protectOpenDialogs: closeDialogOpen });
        }
        if ((sessionChanged || managerChanged || forceManager) && stagedRoot && !isHiddenDmRegion(stagedRoot) && typeof payload.staged_articles_html === "string") {
          markOpenArticleConfirmationStale(stagedRoot, payload.staged_articles_html, "staged");
          for (const articleId of collectOpenSessionArticleIds(stagedRoot)) {
            openSessionArticleIds.add(articleId);
          }
          replaceRegion(stagedRoot, payload.staged_articles_html, () => {
            const stagedState = window.__playerWikiSessionStagedState || null;
            let didReplaceStagedRoot = false;
            if (stagedState && typeof stagedState.replaceHtml === "function") {
              const stagedReplacement = stagedState.replaceHtml(stagedRoot, payload.staged_articles_html, {
                ignoreDirtyArticleIds: ignoreDirtyStagedArticleIds,
              });
              didReplaceStagedRoot = stagedReplacement?.applied === true;
            } else {
              stagedRoot.innerHTML = payload.staged_articles_html;
              didReplaceStagedRoot = true;
            }
            initializeFileFields(stagedRoot);
            initializePresentation(stagedRoot);
            restoreOpenSessionArticleIds(stagedRoot, openSessionArticleIds);
            return didReplaceStagedRoot;
          }, { protectDirty: false, protectFocus: false,
            protectOpenDialogs: openArticleConfirmationDialogs(stagedRoot).length > 0
              && !(replaceSubmittedDialog && acceptedForm && stagedRoot.contains(acceptedForm)) });
        }
        if ((sessionChanged || managerChanged || forceManager) && revealedRoot && !isHiddenDmRegion(revealedRoot) && typeof payload.revealed_articles_html === "string") {
          markOpenArticleConfirmationStale(revealedRoot, payload.revealed_articles_html, "revealed");
          for (const articleId of collectOpenSessionArticleIds(revealedRoot)) {
            openSessionArticleIds.add(articleId);
          }
          replaceRegion(revealedRoot, payload.revealed_articles_html, () => {
            revealedRoot.innerHTML = payload.revealed_articles_html;
            initializePresentation(revealedRoot);
          }, { retainInteractions: openArticleConfirmationDialogs(revealedRoot).length === 0,
            protectOpenDialogs: openArticleConfirmationDialogs(revealedRoot).length > 0
              && !(replaceSubmittedDialog && acceptedForm && revealedRoot.contains(acceptedForm)),
            afterRetained: () => initializePresentation(revealedRoot) });
        }
        if ((sessionChanged || managerChanged || forceManager) && logsRoot && !isHiddenDmRegion(logsRoot) && typeof payload.logs_html === "string") {
          replaceRegion(logsRoot, payload.logs_html);
        }

        if (replacedRegions.includes(stagedRoot)) {
          initializeFileFields(stagedRoot);
          restoreOpenSessionArticleIds(stagedRoot, openSessionArticleIds);
        }
        if (replacedRegions.includes(revealedRoot)) {
          initializeFileFields(revealedRoot);
          restoreOpenSessionArticleIds(revealedRoot, openSessionArticleIds);
        }

        if (forceFlash && flashRoot && typeof payload.flash_html === "string") {
          flashRoot.innerHTML = payload.flash_html;
        }
        if (sessionFeedbackForm instanceof HTMLFormElement) {
          if (flashRoot) {
            flashRoot.innerHTML = "";
          }
          renderSessionFormFeedback(sessionFeedbackForm, payload.flash_html);
        }

        activeSessionId = nextActiveSessionId;
        managerStateToken = nextManagerStateToken;
        liveRoot.dataset.activeSessionId = activeSessionId;
        liveRoot.dataset.sessionManagerStateToken = managerStateToken;
        if (sessionChanged) {
          liveRoot.dispatchEvent(new CustomEvent("playerWiki:session-state-changed", {
            bubbles: true,
            detail: {
              activeSessionId,
              managerStateToken,
            },
          }));
        }
        if (managerChanged) {
          liveRoot.dispatchEvent(new CustomEvent("playerWiki:session-manager-state-changed", {
            bubbles: true,
            detail: {
              activeSessionId,
              managerStateToken,
            },
          }));
        }
        if (uiStateTools) {
          uiStateTools.restoreFocus(liveRoot, focusState);
          uiStateTools.restoreViewportAnchor(liveRoot, viewportAnchor);
        }
        if (!suppressAnchor) {
          scrollToAnchor(payload.anchor || "");
        }
        return createDeferredReplacementResult(replacedRegions);
      };

      const refreshLiveState = async ({
        forceManager = false,
        forceComposer = false,
        allowShortCircuit = true,
        bypassGuards = false,
        reschedule = true,
        mode = allowShortCircuit ? "steady" : "cold",
      } = {}) => {
        if (isPaused()) {
          return;
        }
        if (!bypassGuards && (pollInFlight || requestInFlight || document.hidden)) {
          if (reschedule) {
            scheduleNextPoll();
          }
          return;
        }

        const readTicket = asyncPolicy ? asyncPolicy.beginRead(liveViewName) : null;
        if (asyncPolicy && !readTicket) {
          if (reschedule && !isPaused()) {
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
          const readIsCurrent = () => !asyncPolicy || asyncPolicy.snapshot().currentReadId === readTicket?.id;
          const options = {
            cache: "no-store",
            credentials: "same-origin",
            signal: readTicket?.signal,
          };
          const readNative = (conditional) => fetch(pollUrl, {
            ...options,
            headers: conditional ? buildLiveHeaders() : { "X-Requested-With": "XMLHttpRequest" },
          });
          let chatRead = Boolean(chatUrl && activeSessionId && activeSessionId !== nativeOnlySession
            && readTicket && allowShortCircuit && !bypassGuards && !forceManager && !forceComposer
            && reschedule && leanReads < 2);
          let response;
          let payload;
          if (chatRead) {
            response = await fetch(chatUrl, {
              ...options,
              headers: {
                "X-Requested-With": "XMLHttpRequest",
                "X-Session-Chat-Session": activeSessionId,
                "X-Session-Chat-View": "ordinary",
                "X-Session-Chat-Can-Post": composerRoot?.querySelector("[data-session-composer-form]") ? "1" : "0",
                "X-Session-Chat-Cursor": chatCursor,
              },
            });
            if (!readIsCurrent()) return asyncPolicy.settleRead(readTicket, "superseded-response");
            if (response.redirected || [401, 403, 404].includes(response.status)) {
              fragmentGuard?.denyAuthority();
              chatCard?.replaceChildren();
              chatCursor = "";
              cursorChatHtml = "";
              return asyncPolicy.settleRead(readTicket, "poll-error", {
                message: "This Session view is no longer available. Refresh and compare before continuing.",
              });
            }
            if (response.ok) {
              payload = await response.json();
              if (!readIsCurrent()) return asyncPolicy.settleRead(readTicket, "superseded-response");
              if (payload?.kind === "session-chat-v1" && payload.reconcile === true) {
                nativeOnlySession = activeSessionId;
                leanReads = 0;
                chatRead = false;
                payload = null;
                forceComposer = true;
                response = await readNative(false);
              }
            }
          } else {
            leanReads = 0;
            response = await readNative(allowShortCircuit);
          }
          if (asyncPolicy && asyncPolicy.snapshot().currentReadId !== readTicket.id) {
            return asyncPolicy.settleRead(readTicket, "superseded-response");
          }
          if (!response.ok) {
            if ([401, 403, 404].includes(response.status)) fragmentGuard?.denyAuthority();
            if (asyncPolicy) {
              asyncPolicy.settleRead(readTicket, "poll-error", {
                message: [401, 403, 404].includes(response.status)
                  ? "This Session view is no longer available. Your draft is retained; refresh and compare before continuing."
                  : "",
              });
            }
            return;
          }

          payload ??= await response.json();
          if (!readIsCurrent()) {
            return asyncPolicy.settleRead(readTicket, "superseded-response");
          }
          if (!payload || typeof payload !== "object" || typeof payload.changed !== "boolean") {
            if (asyncPolicy) {
              asyncPolicy.settleRead(readTicket, "poll-error");
            }
            return;
          }
          if (chatRead) {
            if (payload.kind !== "session-chat-v1" || typeof payload.cursor !== "string"
              || !/^[0-9a-f]{64}$/.test(payload.cursor)
              || (payload.changed && (typeof payload.chat_html !== "string" || typeof payload.status_html !== "string"))) {
              return asyncPolicy.settleRead(readTicket, "poll-error");
            }
            chatCursor = payload.cursor;
            if (payload.changed) cursorChatHtml = payload.chat_html;
            leanReads += 1;
          } else {
            syncLiveMetadata(payload, response);
          }
          logLiveDiagnostics(`session-${liveViewName}`, response, payload);
          const requestMs = performance.now() - requestStartedAt;
          if (payload && payload.changed === false) {
            if (asyncPolicy) {
              asyncPolicy.settleRead(readTicket, "unchanged");
            }
            return buildLiveMetric(response, payload, { mode, requestMs, applyMs: 0 });
          }
          const applyStartedAt = performance.now();
          const replacement = renderPayload(
            chatRead ? { ...payload, active_session_id: activeSessionId, manager_state_token: managerStateToken } : payload,
            { forceManager, forceComposer },
          );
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
          if (shouldRefreshImmediately && !isPaused()) {
            requestImmediateRefresh();
          } else if (reschedule) {
            scheduleNextPoll();
          }
        }
      };

      const requestImmediateRefresh = () => {
        if (pollInFlight) {
          pendingImmediateRefresh = true;
          window.clearTimeout(pollTimerId);
          pollTimerId = 0;
          return;
        }
        refreshLiveState({ forceManager: true, forceComposer: true });
      };

      const handleSubmit = async (event) => {
        const form = event.target;
        if (!isSessionAsyncForm(form) || !liveRoot.contains(form)) {
          return;
        }

        event.preventDefault();
        const confirmMessage = form.dataset.sessionConfirm;
        if (typeof confirmMessage === "string" && confirmMessage.trim()) {
          if (!window.confirm(confirmMessage)) {
            return;
          }
        }
        if (requestInFlight) {
          return;
        }

        const buttons = Array.from(form.querySelectorAll("button, input[type='submit']"));
        const submittingArticleDetail = form.closest("details[data-session-article-id]");
        const submittingArticleId = submittingArticleDetail instanceof HTMLElement
          ? String(submittingArticleDetail.dataset.sessionArticleId || "")
          : "";
        const mutationTicket = asyncPolicy ? asyncPolicy.beginMutation(form) : { form };
        if (!mutationTicket) {
          return;
        }
        requestInFlight = true;
        try {
          fragmentGuard?.clearPending();
          window.__playerWikiSessionStagedState?.clearPending?.();
          markActivity();
          hideDestructiveRecovery(form);
          hideArticleMutationRecovery(form);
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
            body: new FormData(form),
            credentials: "same-origin",
          });
          if (!response.ok && ![400, 409].includes(response.status)) {
            if (asyncPolicy) {
              asyncPolicy.settleMutation(form, "mutation-unknown");
            }
            showMutationRecovery(form);
            return;
          }

          const payload = await response.json();
          if (!payload || typeof payload !== "object" || typeof payload.ok !== "boolean") {
            if (asyncPolicy) {
              asyncPolicy.settleMutation(form, "mutation-unknown");
            }
            showMutationRecovery(form);
            return;
          }
          if (asyncPolicy) {
            asyncPolicy.settleMutation(form, payload.ok ? "success" : "validation");
          }
          syncLiveMetadata(payload, response);
          logLiveDiagnostics(`session-${liveViewName}-mutation`, response, payload);
          const isComposerForm = form.matches("[data-session-composer-form]");
          const composerValidationFailed = isComposerForm && payload.ok === false;
          const destructiveValidationFailed = form.matches("[data-destructive-confirmation-form]")
            && payload.ok === false;
          const articleValidationFailed = form.matches("[data-session-article-form]")
            && payload.ok === false;
          if (articleValidationFailed) {
            form.dataset.sessionArticleValidationRetained = "1";
          } else if (payload.ok === true && form.matches("[data-session-article-form]")) {
            delete form.dataset.sessionArticleValidationRetained;
          }
          if (form.matches(".session-article-edit-form") && !payload.ok) {
            form.dataset.sessionArticleValidationRetained = "1";
          }
          renderPayload(payload, {
            acceptedForm: payload.ok || destructiveValidationFailed ? form : null,
            replaceSubmittedDialog: payload.ok === true,
            forceManager: true,
            forceComposer: !composerValidationFailed,
            preserveComposer: composerValidationFailed,
            forceFlash: !composerValidationFailed,
            sessionFeedbackForm: composerValidationFailed ? form : null,
            suppressAnchor: composerValidationFailed || destructiveValidationFailed,
            ignoreDirtyStagedArticleIds: payload.ok && submittingArticleId
              ? [submittingArticleId]
              : [],
          });
          if (isComposerForm && payload.ok === true) {
            restoreComposerFocus();
          }
          if (payload.ok && form.matches("[data-session-article-form]")) {
            clearSessionArticleForm(form);
          }
        } catch (_) {
          if (asyncPolicy) {
            asyncPolicy.settleMutation(form, "mutation-unknown");
          }
          showMutationRecovery(form);
          return;
        } finally {
          asyncPolicy?.endMutation(mutationTicket);
          requestInFlight = false;
          setDestructiveFormBusy(form, false);
          if (!form.matches("[data-destructive-confirmation-form]")) {
            form.removeAttribute("aria-busy");
          }
          for (const button of buttons) {
            if (form.dataset.liveAuthorityUnavailable !== "1") button.disabled = false;
          }
          fragmentGuard?.flush();
          scheduleNextPoll(activeIntervalMs);
        }
      };

      const pause = () => {
        paused = true;
        pendingImmediateRefresh = false;
        window.clearTimeout(pollTimerId);
        pollTimerId = 0;
        liveRoot.dataset.sessionLivePaused = "1";
        liveRoot.dataset.loading = "0";
        if (asyncPolicy) {
          asyncPolicy.pause("pane-hidden");
        }
      };

      const resume = ({ refresh = true } = {}) => {
        paused = false;
        liveRoot.dataset.sessionLivePaused = "0";
        markActivity();
        if (asyncPolicy && !asyncPolicy.resume()) {
          return;
        }
        if (refresh) {
          requestImmediateRefresh();
        } else {
          scheduleNextPoll(0);
        }
      };

      initializeFileFields();
      initializeSessionArticleSourceSearch();
      initializePresentation(liveRoot);
      liveRoot.addEventListener("close", (event) => {
        const dialog = event.target;
        if (!(dialog instanceof HTMLDialogElement)
          || !dialog.matches("[data-destructive-confirmation-dialog]")) return;
        if (dialog.matches("[data-session-close-confirmation-dialog]")) {
          const expectedId = dialog.querySelector('input[name="expected_session_id"]')?.value || "";
          queueMicrotask(() => {
            fragmentGuard?.flush();
            const trigger = controlsRoot?.querySelector("[data-session-close-trigger-id]");
            if (trigger instanceof HTMLElement && trigger.dataset.sessionCloseTriggerId === expectedId
              && !trigger.hidden && trigger.getClientRects().length > 0) {
              trigger.focus({ preventScroll: true });
            } else if (controlsRoot instanceof HTMLElement) {
              const stable = controlsRoot.querySelector(".session-status-controls-card") || controlsRoot;
              stable.setAttribute("tabindex", "-1");
              stable.focus({ preventScroll: true });
            }
          });
          return;
        }
        const detail = dialog.closest("details[data-session-article-id]");
        if (!(detail instanceof HTMLElement)) return;
        const region = dialog.closest("[data-session-staged-root], [data-session-revealed-root]");
        const articleId = detail.dataset.sessionArticleId;
        const focusKey = dialog.closest("[data-destructive-confirmation]")
          ?.querySelector("[data-presentation-dialog-trigger][data-live-focus-key]")
          ?.getAttribute("data-live-focus-key");
        queueMicrotask(() => {
          fragmentGuard?.flush();
          const trigger = focusKey && region?.isConnected
            ? Array.from(region.querySelectorAll("[data-presentation-dialog-trigger][data-live-focus-key]"))
              .find((candidate) => candidate.getAttribute("data-live-focus-key") === focusKey
                && candidate.closest("details[data-session-article-id]")?.dataset.sessionArticleId === articleId)
            : null;
          if (trigger instanceof HTMLElement && trigger.isConnected && !trigger.hidden
            && !trigger.hasAttribute("disabled") && trigger.getAttribute("aria-disabled") !== "true"
            && trigger.getClientRects().length > 0) {
            trigger.focus({ preventScroll: true });
            return;
          }
          const stable = region?.isConnected ? region.querySelector(".card") || region : liveRoot;
          stable.setAttribute("tabindex", "-1");
          stable.focus({ preventScroll: true });
        });
      }, true);
      liveRoot.addEventListener("submit", handleSubmit);
      liveRoot.addEventListener("click", (event) => {
        const retry = event.target instanceof Element
          ? event.target.closest("[data-live-safe-read-retry]")
          : null;
        if (!(retry instanceof HTMLButtonElement) || !liveRoot.contains(retry)) {
          return;
        }
        event.preventDefault();
        markActivity();
        refreshLiveState({
          forceManager: true,
          forceComposer: true,
          bypassGuards: false,
          reschedule: true,
          mode: "steady",
        });
      });
      ["pointerdown", "keydown", "input", "focusin"].forEach((eventName) => {
        liveRoot.addEventListener(eventName, markActivity, true);
      });
      window.addEventListener("pageshow", () => {
        if (isPaused()) {
          return;
        }
        markActivity();
        requestImmediateRefresh();
      });
      document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
          pendingImmediateRefresh = false;
          window.clearTimeout(pollTimerId);
          pollTimerId = 0;
          if (asyncPolicy) {
            asyncPolicy.pause("document-hidden");
          }
          return;
        }
        if (!paused && !isPaneHidden() && navigator.onLine) {
          if (asyncPolicy) {
            asyncPolicy.resume();
          }
          markActivity();
          requestImmediateRefresh();
        }
      });
      window.addEventListener("offline", () => {
        pendingImmediateRefresh = false;
        window.clearTimeout(pollTimerId);
        pollTimerId = 0;
        if (asyncPolicy) {
          asyncPolicy.pause("offline");
        }
      });
      window.addEventListener("online", () => {
        if (paused || isPaneHidden() || document.hidden) {
          return;
        }
        if (asyncPolicy) {
          asyncPolicy.resume();
        }
        markActivity();
        requestImmediateRefresh();
      });
      if (diagnosticsEnabled && diagnosticsTools) {
        diagnosticsTools.ensureMetricsStore();
        diagnosticsTools.registerSampler(metricName, async (options = {}) => {
          const requestedMode = options && options.mode === "cold" ? "cold" : "steady";
          return refreshLiveState({
            forceManager: Boolean(options.forceManager),
            forceComposer: Boolean(options.forceComposer),
            allowShortCircuit: requestedMode !== "cold",
            bypassGuards: true,
            reschedule: false,
            mode: requestedMode,
          });
        });
      }

      const controller = {
        root: liveRoot,
        pause,
        resume,
        refresh: refreshLiveState,
        rebindRegions,
        snapshot: () => asyncPolicy ? asyncPolicy.snapshot() : null,
      };
      controllers.set(liveRoot, controller);
      controllerSet.add(controller);
      if (autoStart) {
        if (isPaneHidden()) {
          pause();
        } else {
          resume();
        }
      }
      return controller;
    };

    const init = (root = document, options = {}) => {
      const roots = root instanceof HTMLElement && root.matches("[data-session-live-root]")
        ? [root]
        : Array.from(root.querySelectorAll("[data-session-live-root]"));
      for (const liveRoot of roots) {
        initSessionLiveRoot(liveRoot, options);
      }
    };

    const activatePane = (pane) => {
      if (!(pane instanceof HTMLElement)) {
        return;
      }
      const shellRoot = pane.closest("[data-session-shell-root]");
      const scope = shellRoot || document;
      const roots = Array.from(scope.querySelectorAll("[data-session-live-root]"));
      for (const liveRoot of roots) {
        const controller = initSessionLiveRoot(liveRoot, { autoStart: false });
        if (!controller) {
          continue;
        }
        if (pane.contains(liveRoot) && !pane.hidden) {
          controller.resume();
        } else {
          controller.pause();
        }
      }
    };

    const rebindRegions = (liveRoot) => {
      if (!(liveRoot instanceof HTMLElement)) {
        return;
      }
      const controller = initSessionLiveRoot(liveRoot, { autoStart: false });
      if (controller && typeof controller.rebindRegions === "function") {
        controller.rebindRegions();
      }
    };

    const snapshot = (liveRoot) => {
      if (!(liveRoot instanceof HTMLElement)) {
        return null;
      }
      const controller = initSessionLiveRoot(liveRoot, { autoStart: false });
      return controller && typeof controller.snapshot === "function"
        ? controller.snapshot()
        : null;
    };

    window.__playerWikiSessionLive = {
      init,
      activatePane,
      rebindRegions,
      snapshot,
    };

    const activePane = document.querySelector("[data-session-shell-root] [data-session-shell-pane]:not([hidden])");
    init(document, { autoStart: !(activePane instanceof HTMLElement) });
    if (activePane instanceof HTMLElement) {
      activatePane(activePane);
    }
  })();
