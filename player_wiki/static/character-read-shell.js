  (() => {
    const shellRoot = document.querySelector("[data-character-read-shell-root]");
    if (!shellRoot) {
      return;
    }

    const liveUiTools = window.__playerWikiLiveUiTools || {};
    const captureFocus = typeof liveUiTools.captureFocus === "function" ? liveUiTools.captureFocus : null;
    const restoreFocus = typeof liveUiTools.restoreFocus === "function" ? liveUiTools.restoreFocus : null;
    const restoreFocusKey = typeof liveUiTools.restoreFocusKey === "function"
      ? liveUiTools.restoreFocusKey
      : null;
    const captureViewportAnchor = typeof liveUiTools.captureViewportAnchor === "function"
      ? liveUiTools.captureViewportAnchor
      : null;
    const restoreViewportAnchor = typeof liveUiTools.restoreViewportAnchor === "function"
      ? liveUiTools.restoreViewportAnchor
      : null;

    const normalizeMode = (value) => {
      const normalized = String(value || "").trim().toLowerCase();
      return normalized === "session" ? "session" : "read";
    };

    const normalizeSubpage = (value) => {
      const normalized = String(value || "").trim().toLowerCase();
      return normalized || "quick";
    };

    const parseModeAndPageFromUrl = (rawUrl) => {
      try {
        const url = new URL(rawUrl, window.location.origin);
        const params = new URLSearchParams(url.search);
        const requestedPage = params.get("page");
        const mode = normalizeMode(params.get("mode"));
        const rest = String(params.get("confirm_rest") || "").trim().toLowerCase();
        return {
          mode,
          confirmRest: mode === "session" && ["short", "long"].includes(rest) ? rest : "",
          page: normalizeSubpage(requestedPage || "quick"),
          hash: url.hash || "",
          path: url.pathname || window.location.pathname,
          href: `${url.pathname}${url.search}${url.hash}`,
        };
      } catch (_error) {
        return {
          mode: normalizeMode(shellRoot.dataset.characterReadShellMode || "read"),
          confirmRest: "",
          page: normalizeSubpage(shellRoot.dataset.characterReadShellPage || "quick"),
          hash: window.location.hash || "",
          path: window.location.pathname,
          href: window.location.pathname + window.location.search + window.location.hash,
        };
      }
    };

    const buildCharacterReadHref = ({ mode, page, path, hash, confirmRest }) => {
      const searchParams = new URLSearchParams();
      const normalizedMode = normalizeMode(mode);
      const normalizedPage = normalizeSubpage(page);
      if (normalizedMode === "session" || confirmRest) {
        searchParams.set("mode", "session");
      }
      searchParams.set("page", normalizedPage);
      if (confirmRest) searchParams.set("confirm_rest", confirmRest);
      const query = searchParams.toString();
      return `${path || window.location.pathname}${query ? `?${query}` : ""}${hash || ""}`;
    };

    let mountedRestConfirmation = parseModeAndPageFromUrl(window.location.href).confirmRest;

    const getPanel = () => shellRoot.querySelector("[data-character-read-shell-panel]");
    const getSectionContent = () => shellRoot.querySelector("[data-character-read-section-content]");
    const getPanelLinks = () => Array.from(
      shellRoot.querySelectorAll("[data-character-read-subpage-link]"),
    );
    const getLoadingStatus = () => shellRoot.querySelector("[data-character-read-shell-loading]");
    let mountedSectionTransition = null;
    const clearSubpageBusy = (controller = null) => {
      const activeController = window._characterReadShellAbortController || null;
      if (controller && activeController && activeController !== controller) {
        return;
      }
      shellRoot.removeAttribute("aria-busy");
      const loadingStatus = getLoadingStatus();
      if (loadingStatus) {
        loadingStatus.hidden = true;
      }
      for (const link of getPanelLinks()) {
        link.removeAttribute("data-character-read-pending");
      }
      if (!controller || activeController === controller) {
        window._characterReadShellAbortController = null;
      }
    };
    const cancelActiveSubpageRequest = () => {
      const activeController = window._characterReadShellAbortController || null;
      if (!activeController) {
        rollbackMountedSectionTransition();
        clearSubpageBusy();
        return;
      }
      activeController.abort();
      rollbackMountedSectionTransition(activeController);
      clearSubpageBusy(activeController);
    };
    const setSubpageBusy = (controller, targetState) => {
      window._characterReadShellAbortController = controller;
      shellRoot.setAttribute("aria-busy", "true");
      const targetLink = getPanelLinks().find((link) => {
        const linkState = parseModeAndPageFromUrl(link.getAttribute("href") || "");
        return linkState.mode === targetState.mode && linkState.page === targetState.page;
      });
      if (targetLink) {
        targetLink.setAttribute("data-character-read-pending", "true");
      }
      const loadingStatus = getLoadingStatus();
      if (loadingStatus) {
        const loadingMessage = loadingStatus.querySelector(
          "[data-character-read-shell-loading-message]",
        );
        if (loadingMessage) {
          const targetLabel = String(targetLink?.textContent || "").trim();
          loadingMessage.textContent = targetLabel
            ? `Loading ${targetLabel}...`
            : "Loading character section...";
        }
        loadingStatus.hidden = false;
      }
    };
    const showSubpageUnavailable = () => {
      const loadingStatus = getLoadingStatus();
      if (!loadingStatus) {
        return;
      }
      const loadingMessage = loadingStatus.querySelector(
        "[data-character-read-shell-loading-message]",
      );
      if (loadingMessage) {
        loadingMessage.textContent = "Character pages are busy. Wait a moment, then choose the section again.";
      }
      loadingStatus.hidden = false;
    };
    const POST_SAVE_BUSY_RETRY_LIMIT = 4;
    const POST_SAVE_BUSY_DEFAULT_DELAY_MS = 2000;
    const POST_SAVE_BUSY_MAX_DELAY_MS = 5000;
    const POST_SAVE_BUSY_JITTER_MS = 250;
    const getPostSaveBusyRetryDelayMs = (response) => {
      const retryAfterSeconds = Number.parseFloat(
        String(response.headers.get("Retry-After") || ""),
      );
      const requestedDelayMs = Number.isFinite(retryAfterSeconds) && retryAfterSeconds >= 0
        ? retryAfterSeconds * 1000
        : POST_SAVE_BUSY_DEFAULT_DELAY_MS;
      const boundedDelayMs = Math.min(
        POST_SAVE_BUSY_MAX_DELAY_MS,
        Math.max(100, requestedDelayMs),
      );
      return boundedDelayMs + Math.floor(Math.random() * POST_SAVE_BUSY_JITTER_MS);
    };
    const showPostSaveRefreshPending = () => {
      shellRoot.setAttribute("aria-busy", "true");
      const loadingStatus = getLoadingStatus();
      if (!loadingStatus) {
        return;
      }
      const loadingMessage = loadingStatus.querySelector(
        "[data-character-read-shell-loading-message]",
      );
      if (loadingMessage) {
        loadingMessage.textContent = "Change submitted. Waiting for the refreshed character sheet...";
      }
      loadingStatus.hidden = false;
    };
    const showPostSaveRefreshUnavailable = () => {
      const loadingStatus = getLoadingStatus();
      if (!loadingStatus) {
        return;
      }
      const loadingMessage = loadingStatus.querySelector(
        "[data-character-read-shell-loading-message]",
      );
      if (loadingMessage) {
        loadingMessage.textContent = "Change submitted, but the refreshed character sheet is still busy. Wait a moment, then choose another section and return.";
      }
      loadingStatus.hidden = false;
    };
    const retryBusyPostSaveRefresh = async (initialResponse, fallbackHref, actionHref, showLocalWait) => {
      let normalizedActionHref = "";
      try {
        normalizedActionHref = new URL(actionHref, window.location.origin).href;
      } catch (_error) {
        normalizedActionHref = "";
      }
      let reachedRedirectTarget = false;
      try {
        const redirectUrl = new URL(initialResponse.url);
        reachedRedirectTarget = initialResponse.redirected
          && redirectUrl.origin === window.location.origin
          && redirectUrl.pathname === window.location.pathname
          && initialResponse.url !== normalizedActionHref;
      } catch (_error) {
        reachedRedirectTarget = false;
      }
      if (initialResponse.status !== 503 || !reachedRedirectTarget) {
        return {
          response: initialResponse,
          attempted: false,
          exhausted: false,
        };
      }

      const refreshHref = initialResponse.url || fallbackHref;
      if (!refreshHref) {
        return {
          response: initialResponse,
          attempted: false,
          exhausted: false,
        };
      }

      let response = initialResponse;
      showLocalWait();
      for (let attempt = 0; attempt < POST_SAVE_BUSY_RETRY_LIMIT; attempt += 1) {
        showPostSaveRefreshPending();
        await new Promise((resolve) => {
          window.setTimeout(resolve, getPostSaveBusyRetryDelayMs(response));
        });
        try {
          response = await fetch(refreshHref, {
            headers: {
              "X-Requested-With": "XMLHttpRequest",
              "Accept": "text/html",
            },
            cache: "no-store",
            credentials: "same-origin",
          });
        } catch (_error) {
          return {
            response,
            attempted: true,
            exhausted: true,
          };
        }
        if (response.status !== 503) {
          return {
            response,
            attempted: true,
            exhausted: false,
          };
        }
      }

      return {
        response,
        attempted: true,
        exhausted: true,
      };
    };
    const getShellState = () => {
      return {
        mode: normalizeMode(shellRoot.dataset.characterReadShellMode || "read"),
        confirmRest: mountedRestConfirmation,
        subpage: normalizeSubpage(shellRoot.dataset.characterReadShellPage || "quick"),
      };
    };

    const isTrackableField = (field) => {
      if (field instanceof HTMLInputElement) {
        return !["hidden", "submit", "button", "file"].includes(field.type);
      }
      return field instanceof HTMLTextAreaElement || field instanceof HTMLSelectElement;
    };

    const captureMountedState = (root) => {
      if (!(root instanceof Element)) {
        return null;
      }
      const fields = Array.from(root.querySelectorAll("input, textarea, select"));
      const trackedFields = [];
      for (const field of fields) {
        if (!isTrackableField(field)) {
          continue;
        }
        const index = trackedFields.length;
        const fieldState = {
          index,
          tagName: field.tagName.toLowerCase(),
          type: field instanceof HTMLInputElement ? String(field.type || "").toLowerCase() : "",
          name: field.name || "",
          value: String(field.value || ""),
        };
        if (field instanceof HTMLInputElement && (field.type === "checkbox" || field.type === "radio")) {
          fieldState.checked = !!field.checked;
        }
        if (field instanceof HTMLSelectElement) {
          if (field.multiple) {
            fieldState.selectedValues = Array.from(field.selectedOptions || []).map(
              (option) => String(option.value || ""),
            );
          } else {
            fieldState.selectedIndex = Number.isInteger(field.selectedIndex) ? field.selectedIndex : 0;
          }
        }
        trackedFields.push(fieldState);
      }

      const openDetails = Array.from(root.querySelectorAll("details")).map((details, index) => ({
        index,
        open: !!details.open,
      }));
      const spellcastingViews = Array.from(root.querySelectorAll("[data-character-spellcasting-view-switch]"))
        .map((viewSwitch, index) => {
          if (!(viewSwitch instanceof HTMLElement)) {
            return null;
          }
          const activePanel = Array.from(
            viewSwitch.querySelectorAll("[data-character-spellcasting-view-panel]"),
          ).find((panel) => panel instanceof HTMLElement && !panel.hidden);
          if (!(activePanel instanceof HTMLElement)) {
            return null;
          }
          return {
            index,
            view: activePanel.dataset.characterSpellcastingViewPanel || "",
          };
        })
        .filter(Boolean);
      const focusState = captureFocus ? captureFocus(root) : null;
      const viewportAnchor = captureViewportAnchor ? captureViewportAnchor(root) : null;
      return {
        trackedFields,
        openDetails,
        spellcastingViews,
        focusState,
        viewportAnchor,
      };
    };

    const captureLiveMountedState = (root) => {
      if (!(root instanceof Element)) {
        return null;
      }
      const activeElement = document.activeElement;
      const modalDialog = activeElement instanceof Element
        ? activeElement.closest("dialog:modal")
        : null;
      const modalDialogTrigger = modalDialog instanceof HTMLDialogElement && modalDialog.id
        ? Array.from(root.querySelectorAll("[data-presentation-dialog-trigger]")).find(
          (trigger) => (
            trigger instanceof HTMLElement
            && (trigger.getAttribute("data-presentation-dialog-trigger") || "").trim() === modalDialog.id
          ),
        ) || null
        : null;
      return {
        focusState: captureFocus ? captureFocus(root) : null,
        modalDialog: modalDialog instanceof HTMLDialogElement ? modalDialog : null,
        modalDialogTrigger,
        viewportAnchor: {
          descriptor: null,
          top: 0,
          scrollY: window.scrollY,
        },
      };
    };

    const restoreMountedState = (root, snapshot, { restoreFieldValues = true } = {}) => {
      if (!(root instanceof Element) || !snapshot || typeof snapshot !== "object") {
        return;
      }
      if (restoreFieldValues && Array.isArray(snapshot.trackedFields)) {
        const fields = Array.from(root.querySelectorAll("input, textarea, select"));
        const trackedFields = fields.filter(isTrackableField);
        for (const snapshotField of snapshot.trackedFields) {
          if (!snapshotField || typeof snapshotField.index !== "number") {
            continue;
          }
          const field = trackedFields[snapshotField.index];
          if (
            !(field instanceof HTMLInputElement)
            && !(field instanceof HTMLTextAreaElement)
            && !(field instanceof HTMLSelectElement)
          ) {
            continue;
          }
          if (field instanceof HTMLInputElement && (field.type === "checkbox" || field.type === "radio")) {
            if (typeof snapshotField.checked === "boolean") {
              field.checked = snapshotField.checked;
            }
            continue;
          }
          if (field instanceof HTMLSelectElement) {
            if (field.multiple && Array.isArray(snapshotField.selectedValues)) {
              const selectedValues = new Set(snapshotField.selectedValues.map(String));
              for (const option of Array.from(field.options)) {
                option.selected = selectedValues.has(String(option.value || ""));
              }
              continue;
            }
            const selectedIndex = Number.isInteger(snapshotField.selectedIndex) ? snapshotField.selectedIndex : 0;
            if (selectedIndex >= 0 && selectedIndex < field.options.length) {
              field.selectedIndex = selectedIndex;
            }
            continue;
          }
          if (typeof snapshotField.value === "string") {
            field.value = snapshotField.value;
          }
        }
      }

      const details = Array.from(root.querySelectorAll("details"));
      if (Array.isArray(snapshot.openDetails)) {
        for (const detailState of snapshot.openDetails) {
          const detailsIndex = Number(detailState?.index);
          const detailsNode = detailState
            && Number.isInteger(detailsIndex)
            && details[detailsIndex];
          if (detailsNode instanceof HTMLDetailsElement) {
            detailsNode.open = !!detailState.open;
          }
        }
      }

      if (Array.isArray(snapshot.spellcastingViews)) {
        const viewSwitches = Array.from(root.querySelectorAll("[data-character-spellcasting-view-switch]"));
        for (const spellcastingViewState of snapshot.spellcastingViews) {
          const viewSwitchIndex = Number(spellcastingViewState?.index);
          const viewSwitch = spellcastingViewState
            && Number.isInteger(viewSwitchIndex)
            && viewSwitches[viewSwitchIndex];
          const activateView = viewSwitch && viewSwitch.__characterSpellcastingActivateView;
          if (viewSwitch instanceof HTMLElement && typeof activateView === "function") {
            activateView(String(spellcastingViewState.view || ""));
          }
        }
      }

      // Selection belongs to this mount. A later frame must not overwrite an
      // edit made after publication, including on a retained cached node.
      if (restoreFocus) restoreFocus(root, snapshot.focusState);
      const restorationIntent = navigationIntent;
      window.requestAnimationFrame(() => {
        if (root !== getSectionContent() || restorationIntent !== navigationIntent) return;
        if (restoreViewportAnchor) {
          restoreViewportAnchor(root, snapshot.viewportAnchor);
        }
      });
    };

    const restoreLiveMountedState = (root, snapshot) => {
      if (!(root instanceof Element) || !snapshot || typeof snapshot !== "object") {
        return;
      }
      const modalDialog = snapshot.modalDialog;
      const modalDialogTrigger = snapshot.modalDialogTrigger;
      if (
        modalDialog instanceof HTMLDialogElement
        && modalDialog.isConnected
        && modalDialog.open
        && !modalDialog.matches(":modal")
      ) {
        modalDialog.open = false;
        const presentationController = window.__playerWikiPresentationController;
        const reopened = presentationController && typeof presentationController.openDialog === "function"
          ? presentationController.openDialog(modalDialog, modalDialogTrigger)
          : false;
        if (!reopened) {
          modalDialog.open = true;
        }
      }
      if (restoreFocus) restoreFocus(root, snapshot.focusState);
      const restorationIntent = navigationIntent;
      window.requestAnimationFrame(() => {
        if (root !== getSectionContent() || restorationIntent !== navigationIntent) return;
        if (restoreViewportAnchor) {
          restoreViewportAnchor(root, snapshot.viewportAnchor);
        }
      });
    };

    const beginMountedSectionTransition = ({
      controller = null,
      committedHref,
      committedSection,
      committedMountedState,
      restoreMutableState = false,
      stagedSection,
      draftTransfers = [],
    }) => {
      const token = {};
      mountedSectionTransition = {
        token,
        controller,
        committedHref,
        committedSection,
        committedMountedState,
        restoreMutableState,
        stagedSection,
        draftTransfers,
        rollbackPublication: null,
      };
      return token;
    };

    const completeMountedSectionTransition = (token) => {
      if (!mountedSectionTransition || mountedSectionTransition.token !== token) {
        return false;
      }
      mountedSectionTransition = null;
      return true;
    };

    const isMountedSectionTransitionCurrent = (token) => (
      !!mountedSectionTransition && mountedSectionTransition.token === token
    );

    const rollbackMountedSectionTransition = (controller = null) => {
      const transition = mountedSectionTransition;
      if (!transition || (controller && transition.controller !== controller)) {
        return false;
      }
      mountedSectionTransition = null;
      rollbackDraftTransfers(transition.draftTransfers);
      if (
        transition.stagedSection instanceof Element
        && transition.stagedSection.isConnected
        && transition.committedSection instanceof Element
      ) {
        transition.stagedSection.replaceWith(transition.committedSection);
        syncShellState(parseModeAndPageFromUrl(transition.committedHref));
        if (transition.restoreMutableState) {
          restoreMountedState(transition.committedSection, transition.committedMountedState);
        } else {
          restoreLiveMountedState(transition.committedSection, transition.committedMountedState);
        }
      }
      if (transition.rollbackPublication) transition.rollbackPublication();
      return true;
    };

    const syncActiveNav = (targetSubpage) => {
      const normalized = normalizeSubpage(targetSubpage);
      for (const link of getPanelLinks()) {
        const isActive = normalizeSubpage(link.dataset.characterReadTargetSubpage || "") === normalized;
        link.classList.toggle("button-link", isActive);
        link.classList.toggle("ghost-button", !isActive);
        if (isActive) {
          link.setAttribute("aria-current", "page");
        } else {
          link.removeAttribute("aria-current");
        }
      }
    };

    const syncShellState = ({ mode, subpage, page, confirmRest = "" }) => {
      const nextMode = confirmRest ? "read" : normalizeMode(mode);
      mountedRestConfirmation = confirmRest;
      const nextSubpage = normalizeSubpage(subpage || page);
      shellRoot.dataset.characterReadShellMode = nextMode;
      shellRoot.dataset.characterReadShellPage = nextSubpage;
      syncActiveNav(nextSubpage);
    };

    const syncElementAttributes = (currentElement, responseElement) => {
      for (const attribute of Array.from(currentElement.attributes)) {
        if (!responseElement.hasAttribute(attribute.name)) {
          currentElement.removeAttribute(attribute.name);
        }
      }
      for (const attribute of Array.from(responseElement.attributes)) {
        currentElement.setAttribute(attribute.name, attribute.value);
      }
    };

    const reconcileCommonChrome = ({ responseHeader, responseNavCard, responseNav }) => {
      const panel = getPanel();
      const currentHeader = panel?.querySelector(".character-header");
      const currentNavCard = panel?.querySelector("[data-character-subpage-nav-card]");
      const currentNav = currentNavCard?.querySelector(".character-subpage-nav");
      if (
        !(currentHeader instanceof HTMLElement)
        || !(currentNavCard instanceof HTMLElement)
        || !(currentNav instanceof HTMLElement)
        || !(responseHeader instanceof HTMLElement)
        || !(responseNavCard instanceof HTMLElement)
        || !(responseNav instanceof HTMLElement)
      ) {
        return false;
      }

      const currentLinks = Array.from(
        currentNav.querySelectorAll("[data-character-read-subpage-link]"),
      );
      const currentLinksBySubpage = new Map();
      for (const link of currentLinks) {
        const subpage = String(link.dataset.characterReadTargetSubpage || "").trim();
        if (!subpage || currentLinksBySubpage.has(subpage)) {
          return false;
        }
        currentLinksBySubpage.set(subpage, link);
      }

      const responseLinks = Array.from(
        responseNav.querySelectorAll("[data-character-read-subpage-link]"),
      );
      const desiredLinks = [];
      const desiredSubpages = new Set();
      for (const responseLink of responseLinks) {
        const subpage = String(responseLink.dataset.characterReadTargetSubpage || "").trim();
        if (!subpage || desiredSubpages.has(subpage)) {
          return false;
        }
        desiredSubpages.add(subpage);
        const currentLink = currentLinksBySubpage.get(subpage) || responseLink;
        if (currentLink !== responseLink) {
          syncElementAttributes(currentLink, responseLink);
          currentLink.replaceChildren(...Array.from(responseLink.childNodes));
        }
        desiredLinks.push(currentLink);
      }

      syncElementAttributes(currentHeader, responseHeader);
      currentHeader.replaceChildren(...Array.from(responseHeader.childNodes));
      syncElementAttributes(currentNavCard, responseNavCard);
      syncElementAttributes(currentNav, responseNav);

      let insertionPoint = currentNav.firstElementChild;
      for (const desiredLink of desiredLinks) {
        if (desiredLink !== insertionPoint) {
          currentNav.insertBefore(desiredLink, insertionPoint);
        }
        insertionPoint = desiredLink.nextElementSibling;
      }
      for (const currentLink of currentLinks) {
        const subpage = String(currentLink.dataset.characterReadTargetSubpage || "").trim();
        if (!desiredSubpages.has(subpage)) {
          currentLink.remove();
        }
      }
      return true;
    };

    const getResponseStateFromHtml = (html) => {
      const parser = new DOMParser();
      const responseDocument = parser.parseFromString(html, "text/html");
      const responseShellRoot = responseDocument.querySelector("[data-character-read-shell-root]");
      const responsePanel = responseDocument.querySelector("[data-character-read-shell-panel]");
      const responseHeader = responsePanel?.querySelector(".character-header");
      const responseNavCard = responsePanel?.querySelector("[data-character-subpage-nav-card]");
      const responseNav = responseNavCard?.querySelector(".character-subpage-nav");
      const responseContent = responsePanel?.querySelector("[data-character-read-section-content]");
      const flashStack = responseDocument.querySelector("[data-flash-stack-root]");
      const hasErrorFlash = !!(flashStack && flashStack.querySelector(".flash-error"));
      if (
        !responseShellRoot
        || !responsePanel
        || !responseHeader
        || !responseNavCard
        || !responseNav
        || !responseContent
      ) {
        return null;
      }
      return {
        responsePanel,
        responseHeader,
        responseNavCard,
        responseNav,
        responseContent,
        responseMode: normalizeMode(responseShellRoot.dataset.characterReadShellMode || ""),
        responseSubpage: normalizeSubpage(responseShellRoot.dataset.characterReadShellPage || ""),
        flashStackHtml: flashStack ? flashStack.innerHTML : "",
        hasErrorFlash,
      };
    };

    const replaceFlashStack = (flashStackHtml) => {
      const currentFlashStack = document.querySelector("[data-flash-stack-root]");
      if (!currentFlashStack || typeof flashStackHtml !== "string") {
        return;
      }
      currentFlashStack.innerHTML = flashStackHtml;
    };

    const waitForMountedContentSettlement = () => new Promise((resolve) => {
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(resolve);
      });
    });

    const initialPanelState = getShellState();
    if (initialPanelState.mode !== "read") {
      return;
    }
    const initialState = parseModeAndPageFromUrl(window.location.href);
    syncActiveNav(initialPanelState.subpage);
    const sectionMountedStateCache = new Map();
    const initializedAutosubmitForms = new WeakSet();
    const resumeCharacterSearch = new WeakMap();
    const characterSearchFormSelector = "[data-character-spell-search-form], [data-character-systems-item-search-form]";
    const initializedSpellcastingViewSwitches = new WeakSet();
    const buildAutosubmitFormState = (form) => {
      if (!(form instanceof HTMLFormElement)) {
        return "";
      }
      const params = new URLSearchParams();
      for (const [name, value] of new FormData(form).entries()) {
        if (name === "expected_revision" && (form.hasAttribute("data-character-equipment-save-id")
          || form.dataset.characterSheetEditForm === "resource")) continue;
        params.append(name, typeof value === "string" ? value : "");
      }
      return params.toString();
    };
    const fieldAllowsAutosubmit = (field) => {
      if (field instanceof HTMLInputElement && field.type === "number" && field.value.trim() === "") {
        return false;
      }
      return true;
    };
    const queueAutosubmit = (form, field, delayMs = 350) => {
      if (!(form instanceof HTMLFormElement) || !fieldAllowsAutosubmit(field)) {
        return;
      }
      window.clearTimeout(Number(form.dataset.characterAutosubmitTimer || "0"));
      const submit = () => {
        form.dataset.characterAutosubmitTimer = "0";
        if (buildAutosubmitFormState(form) === String(form.dataset.characterAutosubmitState || "")) {
          return;
        }
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit();
          return;
        }
        form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
      };
      form.dataset.characterAutosubmitTimer = String(window.setTimeout(submit, delayMs));
    };
    const initAutosubmitForms = (scope) => {
      if (!(scope instanceof Element)) {
        return;
      }
      const forms = Array.from(scope.querySelectorAll("[data-character-autosubmit]"));
      for (const form of forms) {
        if (!(form instanceof HTMLFormElement)) {
          continue;
        }
        form.dataset.characterAutosubmitState = buildAutosubmitFormState(form);
        if (initializedAutosubmitForms.has(form)) {
          continue;
        }
        initializedAutosubmitForms.add(form);
        form.addEventListener("input", (event) => {
          const field = event.target;
          if (!(field instanceof HTMLInputElement) || field.type !== "number") {
            return;
          }
          queueAutosubmit(form, field, 450);
        });
        form.addEventListener("change", (event) => {
          const field = event.target;
          if (
            !(field instanceof HTMLInputElement)
            && !(field instanceof HTMLSelectElement)
            && !(field instanceof HTMLTextAreaElement)
          ) {
            return;
          }
          queueAutosubmit(form, field, 0);
        });
        form.addEventListener("keydown", (event) => {
          const field = event.target;
          if (event.key !== "Enter" || !fieldAllowsAutosubmit(field)) {
            return;
          }
          if (
            !(field instanceof HTMLInputElement)
            && !(field instanceof HTMLSelectElement)
          ) {
            return;
          }
          event.preventDefault();
          queueAutosubmit(form, field, 0);
        });
      }
    };
    const initCharacterSearch = (form, {
      searchInput, resultsSelect, status, buildUrl, resultValue,
      emptyLabel, prompt, searching, noMatches, matchLabel, failure,
    }) => {
      if (!(searchInput instanceof HTMLInputElement) || !(resultsSelect instanceof HTMLSelectElement)
          || !(status instanceof HTMLElement)) {
        return;
      }

      let activeSearch = null;
      let timer = 0;
      let awaitingResults = false;

      const resetResults = (message) => {
        const option = document.createElement("option");
        option.value = "";
        option.textContent = emptyLabel;
        resultsSelect.replaceChildren(option);
        resultsSelect.disabled = true;
        status.textContent = message;
      };

      const renderResults = (results, message) => {
        if (!Array.isArray(results) || !results.length) {
          resetResults(message || noMatches);
          return;
        }
        const options = results.map((result) => {
          const option = document.createElement("option");
          option.value = String(resultValue(result));
          option.textContent = String(result.select_label || result.title || "");
          return option;
        });
        resultsSelect.replaceChildren(...options);
        resultsSelect.selectedIndex = 0;
        resultsSelect.disabled = false;
        status.textContent = message || matchLabel(results.length);
      };

      const run = async (term, controller) => {
        const ownsSelection = () => activeSearch === controller && form.isConnected
          && searchInput.value.trim() === term;
        try {
          if (!ownsSelection()) return;
          const response = await fetch(buildUrl(term), {
            headers: {
              "X-Requested-With": "XMLHttpRequest",
              "Accept": "application/json",
            },
            cache: "no-store",
            credentials: "same-origin",
            signal: controller.signal,
          });
          if (!ownsSelection()) return;
          if (!response.ok) {
            awaitingResults = false;
            resetResults(failure);
            return;
          }
          const { results, message } = await response.json();
          if (!ownsSelection()) return;
          renderResults(results, typeof message === "string" ? message : "");
          awaitingResults = false;
        } catch (error) {
          if (ownsSelection() && error?.name !== "AbortError") {
            awaitingResults = false;
            resetResults(failure);
          }
        } finally {
          if (activeSearch === controller) activeSearch = null;
        }
      };

      const queueSearch = () => {
        window.clearTimeout(timer);
        activeSearch?.abort();
        activeSearch = null;
        const term = searchInput.value.trim();
        awaitingResults = term.length >= 2;
        resetResults(awaitingResults ? searching : prompt);
        if (!awaitingResults) return;
        const controller = new AbortController();
        activeSearch = controller;
        timer = window.setTimeout(() => run(term, controller), 250);
      };

      searchInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") event.preventDefault();
      });
      searchInput.addEventListener("input", queueSearch);
      resumeCharacterSearch.set(form, () => {
        if (awaitingResults && !activeSearch) queueSearch();
      });
      resetResults(status.textContent || prompt);
    };

    const initPanelScriptForms = (scope) => {
      if (!(scope instanceof Element)) {
        return;
      }
      initAutosubmitForms(scope);
      liveUiTools.showCharacterAutosaveHints?.(scope);

      const spellcastingViewSwitches = Array.from(scope.querySelectorAll("[data-character-spellcasting-view-switch]"));
      for (const viewSwitch of spellcastingViewSwitches) {
        if (!(viewSwitch instanceof HTMLElement) || initializedSpellcastingViewSwitches.has(viewSwitch)) {
          continue;
        }
        initializedSpellcastingViewSwitches.add(viewSwitch);
        const buttons = Array.from(
          viewSwitch.querySelectorAll("[data-character-spellcasting-view-button]"),
        ).filter((button) => button instanceof HTMLElement);
        const panels = Array.from(
          viewSwitch.querySelectorAll("[data-character-spellcasting-view-panel]"),
        ).filter((panel) => panel instanceof HTMLElement);
        if (!buttons.length || !panels.length) {
          continue;
        }

        const panelViews = new Set(panels.map((panel) => panel.dataset.characterSpellcastingViewPanel || ""));
        const defaultView = panelViews.has(viewSwitch.dataset.characterSpellcastingDefaultView || "")
          ? viewSwitch.dataset.characterSpellcastingDefaultView
          : panels[0].dataset.characterSpellcastingViewPanel || "current";

        const activateView = (requestedView, { focusPanel = false } = {}) => {
          const nextView = panelViews.has(requestedView) ? requestedView : defaultView;
          for (const panel of panels) {
            const isActive = (panel.dataset.characterSpellcastingViewPanel || "") === nextView;
            panel.hidden = !isActive;
            panel.setAttribute("aria-hidden", isActive ? "false" : "true");
            if (isActive && focusPanel) {
              panel.focus({ preventScroll: true });
            }
          }
          for (const button of buttons) {
            const isActive = (button.dataset.characterSpellcastingViewButton || "") === nextView;
            button.classList.toggle("button-link", isActive);
            button.classList.toggle("ghost-button", !isActive);
            button.setAttribute("aria-selected", isActive ? "true" : "false");
          }
        };

        for (const button of buttons) {
          button.addEventListener("click", () => {
            activateView(button.dataset.characterSpellcastingViewButton || "", {
              focusPanel: true,
            });
          });
        }

        viewSwitch.__characterSpellcastingActivateView = activateView;
        activateView(defaultView);
      }

      const presentationController = window.__playerWikiPresentationController;
      if (presentationController && typeof presentationController.init === "function") {
        const triggerGates = [];
        for (const triggerTemplate of scope.querySelectorAll(
          "template[data-character-presentation-dialog-trigger-template]",
        )) {
          if (triggerTemplate instanceof HTMLTemplateElement) {
            const triggerGate = document.createElement("span");
            triggerGate.hidden = true;
            triggerGate.dataset.characterPresentationDialogTriggerGate = "";
            triggerGate.append(triggerTemplate.content.cloneNode(true));
            triggerTemplate.replaceWith(triggerGate);
            triggerGates.push(triggerGate);
          }
        }
        if (triggerGates.length) {
          document.documentElement.classList.remove("spell-modal-js");
        }
        let presentationInitializationFailed = false;
        try {
          presentationController.init(scope);
        } catch (_error) {
          presentationInitializationFailed = true;
          scope.dataset.characterPresentationDialogState = "unavailable";
        }
        if (!presentationInitializationFailed) {
          const spellModalTriggers = Array.from(
            scope.querySelectorAll("[data-character-spell-modal-trigger][data-presentation-dialog-trigger]"),
          );
          const allSpellModalTriggersEnabled = spellModalTriggers.length > 0 && spellModalTriggers.every(
            (trigger) => trigger instanceof HTMLElement && !trigger.hidden,
          );
          if (allSpellModalTriggersEnabled) {
            for (const triggerGate of triggerGates) {
              const trigger = triggerGate.querySelector(
                "[data-character-spell-modal-trigger][data-presentation-dialog-trigger]",
              );
              if (trigger instanceof HTMLElement) {
                triggerGate.replaceWith(trigger);
              }
            }
            scope.dataset.characterPresentationDialogState = "ready";
            document.documentElement.classList.add("spell-modal-js");
          } else {
            scope.dataset.characterPresentationDialogState = "unavailable";
          }
        }
      }

      for (const form of scope.querySelectorAll(characterSearchFormSelector)) {
        if (!(form instanceof HTMLFormElement) || resumeCharacterSearch.has(form)) continue;
        if (form.hasAttribute("data-character-spell-search-form")) {
          const searchUrl = form.dataset.characterSpellSearchUrl;
          if (!searchUrl) continue;
          const kind = form.dataset.characterSpellSearchKind || "spell";
          const targetClassRowId = form.dataset.characterSpellSearchTargetRow || "";
          initCharacterSearch(form, {
            searchInput: form.querySelector("[data-character-spell-query]"),
            resultsSelect: form.querySelector("[data-character-spell-results]"),
            status: form.querySelector("[data-character-spell-status]"),
            buildUrl: (term) => {
              const params = new URLSearchParams({ kind, q: term });
              if (targetClassRowId) params.set("target_class_row_id", targetClassRowId);
              return searchUrl + "?" + params.toString();
            },
            resultValue: (result) => result.selection_value || result.entry_slug || "",
            emptyLabel: form.dataset.characterSpellSearchEmptyLabel || "Search to load matching spells",
            prompt: form.dataset.characterSpellSearchPrompt || "Type at least 2 letters to search eligible class spells.",
            searching: "Searching spells...",
            noMatches: "No eligible class spells matched that search.",
            matchLabel: (count) => "Found " + count + " matching spells.",
            failure: "Could not search spells right now.",
          });
        } else {
          const searchUrl = form.dataset.characterSystemsItemSearchUrl;
          if (!searchUrl) continue;
          initCharacterSearch(form, {
            searchInput: form.querySelector("[data-character-systems-item-query]"),
            resultsSelect: form.querySelector("[data-character-systems-item-results]"),
            status: form.querySelector("[data-character-systems-item-status]"),
            buildUrl: (term) => searchUrl + "?q=" + encodeURIComponent(term),
            resultValue: (result) => result.entry_slug || "",
            emptyLabel: "Search to load matching items",
            prompt: "Type at least 2 letters to search enabled Systems items.",
            searching: "Searching Systems items...",
            noMatches: "No enabled Systems items matched that search.",
            matchLabel: (count) => "Found " + count + " matching Systems items.",
            failure: "Could not search Systems items right now.",
          });
        }
      }
    };

    // popstate changes the address before the requested pane can be admitted.
    let mountedHistory;
    let restoringHistory = null;
    const historyEntryKey = () => window.navigation?.currentEntry?.key;

    const cacheSectionState = (stateKey, section, mountedState = null) => {
      // Returning to a confirmation must read current server values.
      if (parseModeAndPageFromUrl(stateKey).confirmRest) return;
      sectionMountedStateCache.set(stateKey, {
        section,
        mountedState,
      });
    };

    const getHistoryKey = (rawUrl) => buildCharacterReadHref(parseModeAndPageFromUrl(rawUrl));

    const cacheCurrentSection = () => {
      const section = getSectionContent();
      if (!section) {
        return;
      }
      const href = mountedHistory.state.characterReadHref;
      const mountedState = captureLiveMountedState(section);
      cacheSectionState(href, section, mountedState);
      return { href, mountedState };
    };

    const commitHistory = ({ canonical, replace, address = canonical }) => {
      const canonicalState = parseModeAndPageFromUrl(canonical);
      const state = {
        characterReadMode: canonicalState.mode,
        characterReadSubpage: canonicalState.page,
        characterReadHref: canonical,
      };
      if (replace) {
        window.history.replaceState(state, "", address);
      } else {
        window.history.pushState(state, "", address);
      }
      mountedHistory = { href: window.location.href, state, key: historyEntryKey() };
    };

    const restoreMountedHistory = async (intent) => {
      const mounted = mountedHistory;
      const landedAt = window.location.href;
      const landedKey = historyEntryKey();
      const canTraverse = mounted.key && landedKey && mounted.key !== landedKey
        && typeof window.navigation.traverseTo === "function";
      const stillLanded = () => intent === navigationIntent && window.location.href === landedAt
        && historyEntryKey() === landedKey;
      const replaceLandedEntry = () => {
        // The pane's ordinary links still let the user retry the destination.
        if (stillLanded()) {
          window.history.replaceState(mounted.state, "", mounted.href);
          mountedHistory = { ...mounted, key: historyEntryKey() };
        }
      };
      if (!canTraverse) {
        replaceLandedEntry();
        return;
      }

      const restoration = { key: mounted.key, intent, queued: null, newerTraversal: null };
      const afterNavigateDispatch = () => new Promise(resolve => window.setTimeout(resolve, 0));
      // A newer browser traversal can start before its popstate updates the
      // address or the shell's intent. A canceled return must yield to it.
      const watchTraversal = (event) => {
        if (event.navigationType === "traverse" && event.info !== restoration) {
          restoration.newerTraversal = event;
        }
      };
      // Publish the gate before traverseTo can dispatch a native navigate event.
      restoration.done = Promise.resolve().then(async () => {
        if (intent !== navigationIntent) return;
        const navigation = window.navigation;
        navigation.addEventListener("navigate", watchTraversal);
        try {
          const { committed, finished } = navigation.traverseTo(mounted.key, { info: restoration });
          await Promise.all([committed, finished]);
        } catch (_error) {
          // Chrome can reject the return between listeners for the newer
          // navigate event. Give that event time to finish dispatching.
          await afterNavigateDispatch();
          // The newer event can also be canceled before it changes the address.
          // Wait for it to commit or abort before deciding whether to repair.
          while (stillLanded()) {
            const observed = restoration.newerTraversal;
            if (!observed || observed.defaultPrevented || observed.signal.aborted) break;
            await new Promise(resolve => {
              const listening = new AbortController();
              const settle = () => {
                listening.abort();
                resolve();
              };
              const options = { once: true, signal: listening.signal };
              navigation.addEventListener("currententrychange", settle, options);
              observed.signal.addEventListener("abort", settle, options);
              window.addEventListener("pagehide", settle, options);
            });
            await afterNavigateDispatch();
            if (restoration.newerTraversal === observed) break;
          }
          if (restoringHistory === restoration) restoringHistory = null;
          replaceLandedEntry();
        } finally {
          navigation.removeEventListener("navigate", watchTraversal);
        }
      });
      restoringHistory = restoration;
      await restoration.done;
    };

    const updateHistory = ({ href, replace }) => commitHistory({
      canonical: getHistoryKey(href),
      replace,
    });

    const restoreFromCache = (stateHref, targetState) => {
      const state = sectionMountedStateCache.get(stateHref);
      if (!state) {
        return false;
      }
      const section = getSectionContent();
      if (!section) {
        return false;
      }
      if (!(state.section instanceof Element)) {
        return false;
      }
      section.replaceWith(state.section);
      syncShellState(targetState);
      restoreLiveMountedState(state.section, state.mountedState);
      for (const form of state.section.querySelectorAll(characterSearchFormSelector)) {
        resumeCharacterSearch.get(form)?.();
      }
      return true;
    };

    const loadPanelFromResponseText = (responseText, responseHref, { fallbackPath = "" } = {}) => {
      const section = getSectionContent();
      if (!section) {
        return null;
      }

      const parsed = getResponseStateFromHtml(responseText);
      if (!parsed) {
        return null;
      }

      const responseUrl = parseModeAndPageFromUrl(responseHref || window.location.href);
      const canonicalHref = buildCharacterReadHref({
        mode: parsed.responseMode,
        confirmRest: responseUrl.confirmRest,
        page: parsed.responseSubpage,
        path: fallbackPath || responseUrl.path || window.location.pathname,
        hash: responseUrl.hash,
      });

      const mountedContent = parsed.responseContent;
      const draftTransfers = [];
      const ownSave = committedSaveRefresh;
      const ownSaveMatches = ownSave && Number(responseRevision(parsed)) === ownSave.revision;
      try {
        section.replaceWith(mountedContent);
        restoreDrafts(mountedContent, draftSections.get(canonicalHref), draftTransfers,
          ownSaveMatches ? ownSave.intent : null);
        initPanelScriptForms(mountedContent);
      } catch (error) {
        rollbackDraftTransfers(draftTransfers);
        if (mountedContent.isConnected) mountedContent.replaceWith(section);
        throw error;
      }

      return {
        mode: parsed.responseMode,
        page: parsed.responseSubpage,
        href: canonicalHref,
        content: mountedContent,
        draftTransfers,
        flashStackHtml: parsed.flashStackHtml,
        hasErrorFlash: !!parsed.hasErrorFlash,
        commonChrome: parsed,
      };
    };

    const buildSubmitPayload = (form, submitter) => {
      let formData;
      try {
        formData = submitter ? new FormData(form, submitter) : new FormData(form);
      } catch (_error) {
        formData = new FormData(form);
        if (
          submitter
          && (submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement)
          && submitter.name
          && !submitter.disabled
        ) {
          formData.append(submitter.name, submitter.value || "");
        }
      }
      return formData;
    };

    // Mutations and navigation have separate lifetimes. A POST is never cancelled or
    // repeated by transport recovery; a later navigation always owns the visible pane.
    const pendingMutations = [];
    const inventoryFeedback = new Map();
    const draftSections = new Map();
    const fileIdentities = new WeakMap();
    let nextFileIdentity = 0;
    let activeMutation = null;
    let pausedMutation = null;
    let committedSaveRefresh = null;
    let queuePaused = false;
    let controlsDeletePending = false;
    let publicationConflictPending = false;
    let accessBlocked = false;
    let navigationIntent = 0;
    let mutationEpoch = 0;
    let deferredNavigation = null;
    const revisionFromNodes = (panel, header) => {
      const revisions = new Set(Array.from(panel?.querySelectorAll("input[name='expected_revision']") || [])
        .map((field) => field.value).filter(Boolean));
      if (header?.hasAttribute("data-character-state-revision")) {
        revisions.add(header.getAttribute("data-character-state-revision") || "");
      }
      const value = revisions.size === 1 ? Array.from(revisions)[0] : "";
      return /^(0|[1-9][0-9]*)$/.test(value) && Number.isSafeInteger(Number(value)) ? value : "";
    };
    let knownRevision = revisionFromNodes(getPanel(), getPanel()?.querySelector(".character-header"));
    const characterPath = window.location.pathname;
    const initialCsrf = shellRoot.querySelector("input[name='_csrf_token']")?.value || "";
    const recovery = document.createElement("div");
    recovery.dataset.characterReadRecovery = "";
    recovery.setAttribute("role", "status");
    recovery.hidden = true;
    shellRoot.append(recovery);

    const formKey = (form) => JSON.stringify([
      form.getAttribute("action"),
      Array.from(form.querySelectorAll("input[type='hidden']"))
        .filter((field) => !["_csrf_token", "expected_revision"].includes(field.name))
        .map((field) => [field.name, field.value]),
      Array.from(form.querySelectorAll("input, textarea, select"))
        .filter((field) => isTrackableField(field) || field.type === "file")
        .map((field) => [field.name, field.type]),
    ]);
    const matchingForm = (root, key) => Array.from(root.querySelectorAll("form"))
      .find((form) => formKey(form) === key);
    const setAutosaveFeedback = (intent, message) => {
      const section = getSectionContent();
      if (section && !intent.inventoryId && !accessBlocked) {
        const form = section.contains(intent.form) ? intent.form : matchingForm(section, intent.key);
        liveUiTools.showCharacterAutosaveStatus?.(form, message);
      }
    };
    const fieldValue = (field) => {
      if (field.type === "file") {
        return Array.from(field.files || []);
      }
      if (["checkbox", "radio"].includes(field.type)) {
        return field.checked;
      }
      if (field instanceof HTMLSelectElement) {
        return Array.from(field.selectedOptions).map((option) => option.value);
      }
      return field.value;
    };
    const sameValue = (left, right) => Array.isArray(left) && Array.isArray(right)
      ? left.length === right.length && left.every((value, index) => value === right[index])
      : left === right;
    const editableFields = (form) => Array.from(form.querySelectorAll("input, textarea, select"))
      .filter((field) => isTrackableField(field) || field.type === "file");
    const captureFormFields = (form) => editableFields(form).map((field) => ({
      field,
      name: field.name,
      type: field.type,
      index: editableFields(form).filter((other) => other.name === field.name && other.type === field.type)
        .indexOf(field),
      value: fieldValue(field),
    }));
    const isDirtyField = (field) => {
      if (field.type === "file") {
        return field.files.length > 0;
      }
      if (["checkbox", "radio"].includes(field.type)) {
        return field.checked !== field.defaultChecked;
      }
      if (field instanceof HTMLSelectElement) {
        const options = Array.from(field.options);
        if (field.multiple) {
          return options.some((option) => option.selected !== option.defaultSelected);
        }
        let defaultIndex = -1;
        options.forEach((option, index) => { if (option.defaultSelected) defaultIndex = index; });
        if (defaultIndex < 0 && field.size <= 1) {
          defaultIndex = options.findIndex((option) => !option.disabled && !option.closest("optgroup[disabled]"));
        }
        return field.selectedIndex !== defaultIndex;
      }
      return field.value !== field.defaultValue;
    };
    const inventoryRequestId = (form, payload) => {
      if (form.dataset.characterSheetEditForm !== "inventory") return "";
      const itemId = String(form.dataset.characterSheetEditRowId || "");
      const allowed = new Set(["_csrf_token", "expected_revision", "mode", "page", "quantity", "operation", "return_view"]);
      if (!itemId || itemId !== itemId.trim() || Array.from(payload.keys()).some((name) => !allowed.has(name))
        || Array.from(allowed).some((name) => payload.getAll(name).length > 1)
        || ["_csrf_token", "expected_revision", "mode", "page", "quantity"].some((name) => payload.getAll(name).length !== 1)
        || typeof payload.get("_csrf_token") !== "string" || !payload.get("_csrf_token")
        || payload.get("mode") !== "read" || payload.get("page") !== "inventory"
        || ![null, ""].includes(payload.get("return_view"))
        || ![null, "", "quantity"].includes(payload.get("operation"))
        || typeof payload.get("quantity") !== "string" || !/^[0-9]+$/.test(payload.get("quantity"))) return "";
      try {
        const action = new URL(form.getAttribute("action") || "", document.baseURI);
        return action.origin === window.location.origin && !action.search && !action.hash
          && action.pathname === `${characterPath}/session/inventory/${encodeURIComponent(itemId)}` ? itemId : "";
      } catch (_error) { return ""; }
    };
    const inventoryQuantityLabel = (value) => typeof value === "string" && /^[0-9]{1,64}$/.test(value)
      ? `quantity ${value}` : "quantity";
    const refreshInventoryFeedback = () => {
      const panel = getPanel();
      if (!panel || accessBlocked) return;
      for (const [key, entry] of inventoryFeedback) {
        const form = matchingForm(panel, key);
        if (!form || form.dataset.characterSheetEditForm !== "inventory"
          || String(form.dataset.characterSheetEditRowId || "") !== entry.intent.inventoryId) continue;
        let status = form.querySelector("[data-character-inventory-save-status]");
        if (!status) {
          status = document.createElement("p");
          status.className = "meta";
          status.dataset.characterInventorySaveStatus = "";
          status.setAttribute("role", "status");
          status.setAttribute("aria-live", "polite");
          status.setAttribute("aria-atomic", "true");
          form.append(status);
        }
        const current = captureFormFields(form);
        const differs = entry.intent.fields.some((prior) => {
          const value = current.find((candidate) => candidate.name === prior.name
            && candidate.type === prior.type && candidate.index === prior.index);
          return !value || !sameValue(prior.value, value.value);
        });
        const lastQueued = pendingMutations.findLast((intent) => intent.key === key);
        const queued = !!lastQueued && lastQueued !== entry.intent;
        const dirty = current.some((value) => isDirtyField(value.field));
        const submitted = inventoryQuantityLabel(entry.intent.inventoryQuantity);
        const newer = queued ? " A newer quantity change is waiting to be saved."
          : differs && (entry.phase !== "saved" || dirty) ? " Newer edits have not been saved." : "";
        let message = entry.phase === "pending"
          ? `Submitted ${submitted} saved. Sheet refresh pending; you do not need to save it again.`
          : entry.phase === "saved" ? `Submitted ${submitted} saved.`
          : entry.phase === "saving" ? `Saving submitted ${submitted}...`
          : entry.phase === "queued" ? `Quantity change waiting to be saved.`
          : entry.phase === "review" ? "Review the quantity save feedback before trying again."
          : "Quantity save result unconfirmed. Check the sheet before repeating the change.";
        if (entry.phase === "saved" && differs && !newer) {
          const value = current.find((candidate) => candidate.name === "quantity");
          message += ` The current sheet shows ${inventoryQuantityLabel(value?.value)}.`;
        }
        status.dataset.characterInventorySavePhase = entry.phase;
        let text = status.querySelector("[data-character-inventory-save-message]");
        if (!text) {
          text = document.createElement("span");
          text.dataset.characterInventorySaveMessage = "";
          status.append(text);
        }
        const nextText = message + newer;
        if (text.textContent !== nextText) text.textContent = nextText;
        let button = status.querySelector("[data-character-inventory-refresh]");
        if (entry.phase === "pending" && !publicationConflictPending && !button) {
          button = document.createElement("button");
          button.type = "button";
          button.dataset.characterInventoryRefresh = "";
          button.textContent = "Refresh sheet";
          button.addEventListener("click", () => {
            if (activeMutation || window._characterReadShellAbortController || accessBlocked
              || !getPanel()?.contains(form)) return;
            void updateHistoryFromSubpage({ href: getHistoryKey(window.location.href),
              replaceHistory: true, forceRefresh: true });
          });
          status.append(" ", button);
        } else if (button && (entry.phase !== "pending" || publicationConflictPending)) {
          button.remove();
        }
      }
    };
    const setInventoryFeedback = (intent, phase) => {
      if (!intent?.inventoryId) return;
      inventoryFeedback.set(intent.key, { intent, phase });
      refreshInventoryFeedback();
    };
    const formRevision = (form) => form.querySelector("input[name='expected_revision']")?.value ?? null;
    const capturedDraftRevision = (form) => form.dataset.characterDraftRevision ?? formRevision(form);
    const revisionBeforeOwnSave = (intent, revision) => {
      const expected = intent?.payload.get("expected_revision");
      const previous = Number(expected);
      return expected && Number.isSafeInteger(previous) && Number(revision) === previous + 1 ? expected : null;
    };
    const captureDrafts = (section, acknowledged = null) => {
      if (!section) return [];
      acknowledged = acknowledged || committedSaveRefresh?.intent;
      return Array.from(section.querySelectorAll("form:not([data-character-rest-confirmation])")).map((form) => {
        const key = formKey(form);
        const values = captureFormFields(form).filter((value) => {
          const queued = pendingMutations.findLast((intent) => intent.key === key);
          const reference = queued || (acknowledged?.key === key ? acknowledged : null)
            || (activeMutation?.key === key ? activeMutation : null);
          const submitted = reference?.fields.find((prior) => (
            prior.name === value.name && prior.type === value.type && prior.index === value.index
          ));
          // A queued submission is explicit intent, including an empty value or
          // a return to the original default. Keep the current value through the
          // earlier response so its paint cannot masquerade as a later user edit.
          if (queued && submitted) return true;
          if (!queued && reference === acknowledged && submitted && sameValue(submitted.value, value.value)) return false;
          return isDirtyField(value.field) || (submitted && !sameValue(submitted.value, value.value));
        });
        return { key, values, revision: capturedDraftRevision(form) };
      }).filter((draft) => draft.values.length);
    };
    const rollbackDraftTransfers = (transfers) => {
      for (const transfer of [...transfers].reverse()) {
        const { live, sourceParent, sourceNext, placeholder, targetParent, targetNext } = transfer;
        if (live.parentNode === targetParent) live.replaceWith(placeholder);
        if (!placeholder.parentNode) {
          targetParent.insertBefore(placeholder, targetNext?.parentNode === targetParent ? targetNext : null);
        }
        sourceParent.insertBefore(live, sourceNext?.parentNode === sourceParent ? sourceNext : null);
      }
      transfers.length = 0;
    };
    const restoreDrafts = (section, drafts, transfers, acknowledged = null) => {
      for (const draft of drafts || []) {
        const form = matchingForm(section, draft.key);
        if (!form) continue; // Never restore an editor removed by an access change.
        const renderedRevision = formRevision(form);
        if (!form.querySelector("[data-character-note-conflict]")
          && renderedRevision !== null && draft.revision !== null && draft.revision !== renderedRevision
          && draft.revision !== revisionBeforeOwnSave(acknowledged, renderedRevision)) {
          // The form represents new server values. Retained fields are local
          // content whose write must still be checked against its own revision.
          form.dataset.characterDraftRevision = draft.revision;
          const notice = document.createElement("p");
          notice.className = "meta";
          notice.dataset.characterDraftRevisionNotice = "";
          notice.setAttribute("role", "status");
          notice.textContent = "This draft is from an earlier sheet revision. Copy it, then reload and review the current values before saving.";
          form.append(notice);
        }
        for (const value of draft.values) {
          const field = editableFields(form).filter((candidate) => (
            candidate.name === value.name && candidate.type === value.type
          ))[value.index];
          if (!field) continue;
          if (field.type === "file") {
            // Record both positions before moving a live input. Even a later
            // transfer or History failure must leave the retained form intact.
            transfers.push({
              live: value.field, sourceParent: value.field.parentNode, sourceNext: value.field.nextSibling,
              placeholder: field, targetParent: field.parentNode, targetNext: field.nextSibling,
            });
            field.replaceWith(value.field);
          } else if (["checkbox", "radio"].includes(field.type)) {
            field.checked = value.value;
          } else if (field instanceof HTMLSelectElement) {
            for (const option of field.options) option.selected = value.value.includes(option.value);
          } else {
            field.value = value.value;
          }
        }
      }
    };
    const rememberCachedDrafts = (acknowledged = null) => {
      for (const [href, entry] of sectionMountedStateCache) {
        draftSections.set(href, captureDrafts(entry.section, acknowledged));
      }
    };
    const rememberDrafts = (acknowledged = null) => {
      rememberCachedDrafts(acknowledged);
      draftSections.set(getHistoryKey(window.location.href), captureDrafts(getSectionContent(), acknowledged));
    };
    const expireCachedSections = (revision, previous, acknowledged = null) => {
      if (revision && (!previous || Number(revision) > Number(previous))) {
        rememberCachedDrafts(acknowledged);
        sectionMountedStateCache.clear();
      }
    };
    const admitResponse = (parsed, response, { allowAction = false } = {}) => {
      if (!parsed || parsed.responseMode !== "read") return false;
      if (response.url) {
        const url = new URL(response.url, window.location.origin);
        if (url.origin !== window.location.origin || (
          url.pathname !== characterPath && !(allowAction && url.pathname.startsWith(`${characterPath}/`))
        )) return false;
      }
      const links = Array.from(parsed.responseNav.querySelectorAll("[data-character-read-subpage-link]"));
      if (!links.length || links.some((link) => {
        const url = new URL(link.getAttribute("href"), window.location.origin);
        return url.origin !== window.location.origin || url.pathname !== characterPath;
      })) return false;
      const csrf = parsed.responsePanel.querySelector("input[name='_csrf_token']")?.value || "";
      return !initialCsrf || !csrf || csrf === initialCsrf;
    };
    const responseRevision = (parsed) => revisionFromNodes(parsed?.responsePanel, parsed?.responseHeader);
    const showRecovery = (message) => {
      refreshInventoryFeedback();
      recovery.replaceChildren();
      const guidance = document.createElement("p");
      const savedRefresh = committedSaveRefresh && !accessBlocked && !publicationConflictPending;
      guidance.textContent = savedRefresh
        ? `${committedSaveRefresh.intent.committedSaveLabel || "Change saved"}. The refreshed sheet is not ready yet. You do not need to save it again.`
          + (pendingMutations.length ? " Additional changes are waiting for a fresh sheet."
            : captureDrafts(getSectionContent()).length ? " Newer edits have not been saved." : "")
        : message;
      recovery.append(guidance);
      recovery.hidden = false;
      if (savedRefresh) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = "Refresh sheet";
        button.addEventListener("click", () => {
          if (activeMutation || window._characterReadShellAbortController || accessBlocked) return;
          void updateHistoryFromSubpage({ href: getHistoryKey(window.location.href),
            replaceHistory: true, forceRefresh: true });
        });
        recovery.append(button);
        return;
      }
      if (!knownRevision || accessBlocked || publicationConflictPending) return;
      const addContinuation = (label, repeat) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.addEventListener("click", () => {
          if (activeMutation || !knownRevision || accessBlocked) return;
          if (repeat && pausedMutation) pendingMutations.unshift(pausedMutation);
          pausedMutation = null;
          queuePaused = false;
          recovery.hidden = true;
          void drainMutations();
        });
        recovery.append(button);
      };
      if (pausedMutation) addContinuation("Repeat submitted change", true);
      if (pendingMutations.length) addContinuation("Continue queued changes", false);
    };
    const stopForAccess = () => {
      const savedLabel = committedSaveRefresh
        ? (committedSaveRefresh.intent.committedSaveLabel || "Change saved") : "";
      committedSaveRefresh = null;
      inventoryFeedback.clear();
      for (const status of getPanel()?.querySelectorAll("[data-character-inventory-save-status]") || []) status.remove();
      accessBlocked = true;
      queuePaused = true;
      knownRevision = "";
      pendingMutations.length = 0;
      pausedMutation = null;
      draftSections.clear();
      sectionMountedStateCache.clear();
      getPanel().hidden = true;
      showRecovery(savedLabel
        ? `${savedLabel}, but access to the refreshed sheet could not be confirmed. Reload to check access before editing.`
        : "Character access could not be confirmed. Reload the page to sign in or check access before editing.");
    };
    const isProtectedConflict = (parsed, response, expectedHref) => {
      if (![400, 409].includes(response.status)
        || !["character-revision-conflict", "publication-conflict"].includes(response.headers.get("X-Live-Mutation-Outcome"))
        || !parsed || parsed.responseMode !== "read"
        || parsed.responsePanel.dataset.characterWriteConflict !== decodeURIComponent(characterPath.split("/").pop())) return false;
      const expected = new URL(expectedHref, window.location.origin);
      const actual = new URL(response.url || expectedHref, window.location.origin);
      return expected.origin === window.location.origin && actual.origin === window.location.origin
        && actual.pathname === expected.pathname
        && (actual.pathname === characterPath || actual.pathname.startsWith(`${characterPath}/`));
    };
    const pauseProtectedConflict = (parsed, intent = null, { mount = true, publicationConflict = false } = {}) => {
      queuePaused = true;
      publicationConflictPending = publicationConflictPending || publicationConflict;
      knownRevision = "";
      pausedMutation = intent;
      rememberDrafts();
      const queuedDrafts = [];
      const copyValue = (value) => ["checkbox", "radio"].includes(value.type)
        ? (value.value ? "Yes" : "No")
        : Array.isArray(value.value) ? value.value.join(", ") : String(value.value);
      const copied = new Set();
      // The helper already copies mounted fields; the response retains the
      // submitted server draft. Add only distinct detached/queued values.
      for (const root of [getPanel(), parsed.responsePanel]) {
        for (const field of root.querySelectorAll("textarea[name], input[name], select[name]")) {
          if (["hidden", "password", "file"].includes(field.type)) continue;
          copied.add(JSON.stringify([field.name, copyValue({ type: field.type, value: fieldValue(field) })]));
        }
      }
      const keepDraft = (value) => {
        if (["hidden", "password", "file"].includes(value.type)) return;
        const text = copyValue(value);
        const key = JSON.stringify([value.name, text]);
        if (copied.has(key)) return;
        copied.add(key);
        queuedDrafts.push({ name: value.name, label: value.name, value: text });
      };
      for (const drafts of draftSections.values()) {
        for (const draft of drafts) {
          for (const value of draft.values) keepDraft(value);
        }
      }
      for (const queued of [intent, ...pendingMutations].filter(Boolean)) {
        for (const value of queued.fields) keepDraft(value);
      }
      liveUiTools.appendCharacterRecoveryDrafts?.(getPanel(), parsed.responsePanel, queuedDrafts);
      sectionMountedStateCache.clear();
      for (const field of getPanel().querySelectorAll("input[name='expected_revision']")) field.value = "";
      if (mount) {
        getSectionContent().replaceWith(parsed.responseContent);
        reconcileCommonChrome(parsed);
        replaceFlashStack(parsed.flashStackHtml);
      }
      const recoveryMessage = parsed.responsePanel.querySelector(".lede")?.textContent?.trim()
        || "This Character is temporarily unavailable. Refresh and review it before another update.";
      setInventoryFeedback(intent, "review");
      showRecovery(`${recoveryMessage} Queued changes are paused.`);
      if (!mount) recovery.append(parsed.responseContent);
    };
    const mountMutationResponse = (parsed, href, acknowledged = null) => {
      const revision = responseRevision(parsed);
      const previous = revisionFromNodes(getPanel(), getPanel()?.querySelector(".character-header"));
      const oldSection = getSectionContent();
      flushAutosubmits(oldSection);
      const mountedState = captureMountedState(oldSection);
      const drafts = captureDrafts(oldSection, acknowledged);
      const chrome = [getPanel().querySelector(".character-header"), getPanel().querySelector("[data-character-subpage-nav-card]"),
        getPanel().querySelector(".character-subpage-nav"), ...getPanelLinks()]
        .map((node) => ({ node, attributes: Array.from(node.attributes).map((attr) => [attr.name, attr.value]), children: Array.from(node.childNodes) }));
      const flashes = document.querySelector("[data-flash-stack-root]");
      const priorFlash = flashes?.innerHTML;
      const priorShell = getShellState();
      const priorCache = new Map(sectionMountedStateCache);
      const draftTransfers = [];
      try {
        oldSection.replaceWith(parsed.responseContent);
        initPanelScriptForms(parsed.responseContent);
        if (!reconcileCommonChrome(parsed)) throw new Error("Character chrome could not be mounted");
        restoreDrafts(parsed.responseContent, drafts, draftTransfers);
        replaceFlashStack(parsed.flashStackHtml);
        syncShellState(parseModeAndPageFromUrl(href));
        restoreMountedState(parsed.responseContent, mountedState, { restoreFieldValues: false });
        expireCachedSections(revision, previous, acknowledged);
        cacheSectionState(href, parsed.responseContent, null);
        updateHistory({ href, replace: true });
        draftSections.delete(href);
        return parsed.responseContent;
      } catch (error) {
        rollbackDraftTransfers(draftTransfers);
        if (parsed.responseContent.isConnected) parsed.responseContent.replaceWith(oldSection);
        for (const backup of chrome) {
          for (const attr of Array.from(backup.node.attributes)) backup.node.removeAttribute(attr.name);
          for (const [name, value] of backup.attributes) backup.node.setAttribute(name, value);
          backup.node.replaceChildren(...backup.children);
        }
        if (flashes) flashes.innerHTML = priorFlash;
        sectionMountedStateCache.clear();
        for (const [key, value] of priorCache) sectionMountedStateCache.set(key, value);
        syncShellState(priorShell);
        restoreMountedState(oldSection, mountedState, { restoreFieldValues: false });
        // A safe reconciliation may complete before the next animation frame.
        // Restore the live anchor now so that read captures the same user focus.
        if (restoreViewportAnchor) restoreViewportAnchor(oldSection, mountedState.viewportAnchor);
        if (restoreFocus) restoreFocus(oldSection, mountedState.focusState);
        throw error;
      }
    };
    const reconcileCurrentSection = async () => {
      if (window._characterReadShellAbortController || mountedSectionTransition) return;
      const intent = navigationIntent;
      const href = getHistoryKey(window.location.href);
      try {
        const response = await fetch(href, {
          headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "text/html" },
          cache: "no-store", credentials: "same-origin",
        });
        const parsed = getResponseStateFromHtml(await response.text());
        if (isProtectedConflict(parsed, response, href)) {
          if (intent === navigationIntent && href === getHistoryKey(window.location.href)
            && !window._characterReadShellAbortController && !mountedSectionTransition) {
            pauseProtectedConflict(parsed, null, {
              publicationConflict: response.headers.get("X-Live-Mutation-Outcome") === "publication-conflict",
            });
          }
          return;
        }
        if ([401, 403].includes(response.status) || (parsed && !admitResponse(parsed, response))) {
          stopForAccess();
          return;
        }
        if (!response.ok || !admitResponse(parsed, response)) return;
        // Navigation and new drafts may have advanced while this one safe read ran.
        if (intent !== navigationIntent || href !== getHistoryKey(window.location.href)
          || window._characterReadShellAbortController || mountedSectionTransition) return;
        if (parsed.responseSubpage !== getShellState().subpage) return;
        const revision = responseRevision(parsed);
        if (revision && knownRevision && Number(revision) < Number(knownRevision)) return;
        mountMutationResponse(parsed, href);
        if (revision && (!knownRevision || Number(revision) >= Number(knownRevision))) knownRevision = revision;
      } catch (_error) {
        // One attempt only. A subsequent user-selected section is a new safe read.
      }
    };
    const pauseUnknownMutation = async (intent, { reconcile = true } = {}) => {
      // A failed read/mount after an explicit commit receipt cannot undo it or
      // turn the acknowledged action back into a replayable unknown mutation.
      if (Number.isSafeInteger(intent.committedRevision)) {
        queuePaused = true;
        pausedMutation = null;
        knownRevision = "";
        if (accessBlocked || publicationConflictPending) return;
        committedSaveRefresh = { intent, revision: intent.committedRevision };
        setInventoryFeedback(intent, "pending");
        setAutosaveFeedback(intent, "Submitted change saved. Sheet refresh pending.");
        try {
          showRecovery("");
        } catch (_error) {
          recovery.textContent = `${intent.committedSaveLabel || "Change saved"}. The sheet refresh is pending. You do not need to save it again.`;
          recovery.hidden = false;
        }
        return;
      }
      mutationEpoch += 1;
      queuePaused = true;
      pausedMutation = intent;
      knownRevision = "";
      setInventoryFeedback(intent, "unknown");
      rememberDrafts();
      sectionMountedStateCache.clear();
      showRecovery("The save result could not be confirmed. Inspect the current sheet before repeating the action. Queued changes are paused.");
      if (reconcile) await reconcileCurrentSection();
      setAutosaveFeedback(intent, "Save unconfirmed. Check the sheet before trying again.");
      if (!accessBlocked) showRecovery("The save result could not be confirmed. Inspect the current sheet before repeating the action. Queued changes are paused.");
    };
    const fingerprintPayload = (payload) => JSON.stringify(Array.from(payload.entries())
      .filter(([name]) => name !== "expected_revision")
      .map(([name, value]) => {
        if (typeof value === "string") return [name, value];
        if (!value.size && !value.name) return [name, null];
        if (!fileIdentities.has(value)) fileIdentities.set(value, ++nextFileIdentity);
        return [name, fileIdentities.get(value)];
      }));
    const enqueueMutation = (form, submitter) => {
      if (accessBlocked) return;
      window.clearTimeout(Number(form.dataset.characterAutosubmitTimer || "0"));
      form.dataset.characterAutosubmitTimer = "0";
      const payload = buildSubmitPayload(form, submitter);
      const draftRevision = form.dataset.characterDraftRevision;
      if (draftRevision !== undefined && payload.has("expected_revision")) payload.set("expected_revision", draftRevision);
      const key = formKey(form);
      const fingerprint = fingerprintPayload(payload);
      const lastForForm = pendingMutations.findLast((intent) => intent.key === key)
        || (activeMutation?.key === key ? activeMutation : null)
        || (committedSaveRefresh?.intent.key === key ? committedSaveRefresh.intent : null);
      if (lastForForm?.fingerprint === fingerprint
        && lastForForm.payload.get("expected_revision") === payload.get("expected_revision")) return;
      form.dataset.characterAutosubmitState = buildAutosubmitFormState(form);
      const inventoryId = inventoryRequestId(form, payload);
      const intent = {
        form, key, payload, fingerprint, fields: captureFormFields(form),
        inventoryId, inventoryQuantity: inventoryId ? payload.get("quantity") : "",
        action: new URL(form.getAttribute("action") || "", document.baseURI).href,
        resourceId: form.dataset.characterSheetEditForm === "resource"
          ? String(form.dataset.characterSheetEditRowId || "") : "",
        href: getHistoryKey(window.location.href),
        navigationIntent, focusKey: String(form.dataset.postSubmitFocusKey || "").trim(),
      };
      pendingMutations.push(intent);
      const feedback = inventoryFeedback.get(key);
      if (inventoryId && !["saving", "pending"].includes(feedback?.phase)) setInventoryFeedback(intent, "queued");
      else refreshInventoryFeedback();
      if (queuePaused) showRecovery("Inspect the current sheet before repeating the action. Queued changes are paused.");
      void drainMutations();
    };
    const flushAutosubmits = (section) => {
      for (const form of section?.querySelectorAll("form[data-character-autosubmit]") || []) {
        if (Number(form.dataset.characterAutosubmitTimer || "0") && form.checkValidity()
          && buildAutosubmitFormState(form) !== form.dataset.characterAutosubmitState) {
          enqueueMutation(form, null);
        }
      }
    };
    const equipmentAckItem = (intent) => {
      const itemId = intent.form.dataset.characterEquipmentSaveId;
      if (!itemId || intent.payload.get("mode") !== "read" || intent.payload.get("page") !== "equipment") return "";
      const expected = window.location.origin + characterPath + "/equipment/" + encodeURIComponent(itemId) + "/state";
      return intent.action === expected ? itemId : "";
    };
    const isMountedSaveTarget = (section, intent) => (
      !mountedSectionTransition && intent.navigationIntent === navigationIntent
      && intent.href === getHistoryKey(window.location.href) && section?.contains(intent.form)
    );
    const advanceQueuedRevision = (intent, revision) => {
      // Only this tab's confirmed next revision can advance an intent captured
      // against the same inputs. A read may include another writer's changes.
      const expected = revisionBeforeOwnSave(intent, revision);
      if (expected === null) return;
      for (const queued of pendingMutations) {
        if (!queued.form.hasAttribute("data-character-rest-confirmation")
          && queued.payload.get("expected_revision") === expected) {
          queued.payload.set("expected_revision", String(revision));
        }
      }
    };
    const advanceMountedSaveRevision = (intent, revision, rebaseAutosubmit) => {
      rememberDrafts(intent);
      advanceQueuedRevision(intent, revision);
      mutationEpoch += 1;
      sectionMountedStateCache.clear();
      knownRevision = String(revision);
      const previous = revisionBeforeOwnSave(intent, revision);
      for (const field of getPanel().querySelectorAll("input[name='expected_revision']")) {
        const form = field.form;
        if (form?.hasAttribute("data-character-rest-confirmation")) continue;
        if (form?.dataset.characterDraftRevision === previous) {
          delete form.dataset.characterDraftRevision;
          form.querySelector("[data-character-draft-revision-notice]")?.remove();
        }
        field.value = knownRevision;
        rebaseAutosubmit?.(field, knownRevision);
      }
      getPanel().querySelector(".character-header[data-character-state-revision]")
        ?.setAttribute("data-character-state-revision", knownRevision);
    };
    const settleEquipmentReceipt = async (response, intent, itemId) => {
      if (response.status !== 200 || response.redirected || response.url !== intent.action
        || String(response.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase() !== "application/json") {
        throw new Error("Invalid Equipment response");
      }
      const receipt = await response.json();
      const fields = ["kind", "campaign_slug", "character_slug", "item_id", "previous_revision", "revision",
        "equipped", "armor_class"];
      const previous = Number(intent.payload.get("expected_revision"));
      if (!receipt || typeof receipt !== "object" || Array.isArray(receipt)
        || Object.keys(receipt).length !== fields.length || fields.some((field) => !Object.hasOwn(receipt, field))
        || receipt.kind !== "character-equipment-save-v1" || receipt.item_id !== itemId
        || typeof receipt.campaign_slug !== "string" || typeof receipt.character_slug !== "string"
        || characterPath !== "/campaigns/" + encodeURIComponent(receipt.campaign_slug)
          + "/characters/" + encodeURIComponent(receipt.character_slug)
        || !Number.isSafeInteger(previous) || previous < 1 || receipt.previous_revision !== previous
        || !Number.isSafeInteger(receipt.revision) || receipt.revision !== previous + 1
        || typeof receipt.equipped !== "boolean" || receipt.equipped !== intent.payload.has("is_equipped")
        || !Number.isSafeInteger(receipt.armor_class)) {
        throw new Error("Mismatched Equipment receipt");
      }

      intent.committedRevision = receipt.revision;
      intent.committedSaveLabel = "Equipment updated";
      if (accessBlocked) return;
      const section = getSectionContent();
      const control = intent.form.querySelector("input[type='checkbox'][name='is_equipped']");
      const label = intent.form.closest("article")?.querySelector("[data-character-equipment-label]");
      const count = section?.querySelector("[data-character-equipment-count]");
      const armor = section?.querySelector("[data-character-equipment-armor]");
      if (!isMountedSaveTarget(section, intent) || !control || !label || !count || !armor) {
        throw new Error("Equipment view changed during save");
      }
      const draftChecked = control.checked;
      control.defaultChecked = receipt.equipped;
      control.checked = draftChecked;
      advanceMountedSaveRevision(intent, receipt.revision);
      label.textContent = receipt.equipped ? "Equipped" : "Not equipped";
      count.textContent = receipt.equipped ? "1" : "0";
      armor.textContent = "Armor Class: " + receipt.armor_class;
      armor.hidden = false;
      pausedMutation = null;
      showRecovery("Equipment updated.");
    };
    const readSaveReceipt = async (response, intent, protocol) => {
      if (response.headers.get("X-Character-Save-Ack") !== protocol.header) return null;
      const action = new URL(intent.action);
      const actual = new URL(response.url);
      if (response.status !== 200 || response.redirected || actual.href !== action.href
        || actual.origin !== window.location.origin
        || action.pathname !== `${characterPath}/session/${protocol.action}`
        || String(response.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase() !== "application/json") {
        throw new Error("Invalid Character save receipt");
      }
      const receipt = await response.json();
      const fields = ["kind", "campaign_slug", "character_slug", "previous_revision", "revision", "refresh_url",
        ...(protocol.resourceId ? ["resource_id"] : []), ...(protocol.itemId ? ["item_id"] : []),
        ...(protocol.resourceDelta ? ["current", "maximum"] : [])];
      if (!receipt || typeof receipt !== "object" || Array.isArray(receipt)
        || Object.keys(receipt).length !== fields.length || fields.some((name) => !Object.hasOwn(receipt, name))
        || typeof receipt.campaign_slug !== "string" || typeof receipt.character_slug !== "string"
        || typeof receipt.refresh_url !== "string"
        || (protocol.resourceId && (typeof receipt.resource_id !== "string"
          || receipt.resource_id !== protocol.resourceId))
        || (protocol.itemId && (typeof receipt.item_id !== "string" || receipt.item_id !== protocol.itemId))) {
        throw new Error("Invalid Character receipt schema");
      }
      const previous = Number(intent.payload.get("expected_revision"));
      const refresh = new URL(receipt.refresh_url, window.location.origin);
      if (receipt.kind !== protocol.kind
        || !Number.isSafeInteger(previous) || previous < 1
        || receipt.previous_revision !== previous
        || !Number.isSafeInteger(receipt.revision) || receipt.revision !== previous + 1
        || characterPath !== `/campaigns/${encodeURIComponent(receipt.campaign_slug)}/characters/${encodeURIComponent(receipt.character_slug)}`
        || refresh.origin !== window.location.origin || refresh.pathname !== characterPath
        || refresh.searchParams.get("page") !== protocol.page
        || ![null, "read"].includes(refresh.searchParams.get("mode"))
        || Array.from(refresh.searchParams.keys()).some((key) => !["mode", "page"].includes(key))
        || (protocol.resourceDelta && (!Number.isSafeInteger(receipt.current)
          || !Number.isSafeInteger(receipt.maximum) || receipt.maximum < 1
          || receipt.current < 0 || receipt.current > receipt.maximum
          || receipt.current !== Number(intent.payload.get("current"))))
        || (protocol.itemId && refresh.href !== new URL(`${characterPath}?page=inventory#session-inventory`, window.location.origin).href)) {
        throw new Error("Mismatched Character save receipt");
      }
      return receipt;
    };
    const settleResourceReceipt = (receipt, intent) => {
      intent.committedRevision = receipt.revision;
      intent.committedSaveLabel = "Resource saved";
      if (accessBlocked) return;
      const section = getSectionContent();
      const control = intent.form.querySelector("input[type='number'][name='current']");
      const value = intent.form.querySelector(".resource-card__value");
      if (!isMountedSaveTarget(section, intent) || !control || control.max !== String(receipt.maximum) || !value) {
        throw new Error("Resource view changed during save");
      }
      const draft = control.value;
      control.defaultValue = String(receipt.current);
      control.value = draft;
      advanceMountedSaveRevision(intent, receipt.revision, (field, revision) => {
        const remembered = field.form?.dataset.characterAutosubmitState;
        if (remembered) {
          const next = new URLSearchParams(remembered);
          if (next.has("expected_revision")) {
            next.set("expected_revision", revision);
            field.form.dataset.characterAutosubmitState = next.toString();
          }
        }
      });
      value.textContent = receipt.current + " / " + receipt.maximum;
      pausedMutation = null;
      setAutosaveFeedback(intent, "Submitted change saved.");
      showRecovery("Resource saved.");
    };
    const finishCommittedSaveRefresh = (receipt, revision) => {
      // Admission/revision are captured before mounting transfers the parsed
      // form/nav nodes out of their response document. Settle only that receipt.
      if (!receipt || committedSaveRefresh !== receipt || accessBlocked
        || publicationConflictPending || !revision || Number(revision) < receipt.revision) return;
      advanceQueuedRevision(receipt.intent, receipt.revision);
      knownRevision = revision;
      setInventoryFeedback(receipt.intent, "saved");
      setAutosaveFeedback(receipt.intent, "Submitted change saved.");
      const hasNewerDrafts = captureDrafts(getSectionContent()).length > 0;
      const status = document.createElement("p");
      status.textContent = hasNewerDrafts
        ? `${receipt.intent.committedSubmittedLabel || "Submitted change saved"}. Newer edits have not been saved.`
        : `${receipt.intent.committedSaveLabel || "Change saved"}.`;
      recovery.replaceChildren(status);
      recovery.hidden = false;
      committedSaveRefresh = null;
      queuePaused = false;
      if (!activeMutation) void drainMutations();
    };
    const samePathSegments = (left, right) => {
      const parts = left.split("/");
      const otherParts = right.split("/");
      try {
        return parts.length === otherParts.length
          && parts.every((part, index) => decodeURIComponent(part) === decodeURIComponent(otherParts[index]));
      } catch (_error) {
        return false;
      }
    };
    const finishControlsDelete = async (intent, roster, canonicalCharacterPath) => {
      controlsDeletePending = true;
      queuePaused = true;
      deferredNavigation = null;
      cancelActiveSubpageRequest();
      let response = null;
      try {
        response = await fetch(intent.action, {
          method: "POST", headers: { "X-Character-Delete-Response": "roster-v1" },
          body: intent.payload, cache: "no-store", credentials: "same-origin", redirect: "error",
        });
      } catch (_error) { /* Inspect the roster when transport cannot confirm deletion. */ }
      deferredNavigation = null;
      const outcome = response?.headers.get("X-Character-Delete-Outcome");
      if (response?.status === 401 || response?.status === 403) {
        controlsDeletePending = false;
        stopForAccess();
        return;
      }
      if (response?.status === 409 && outcome === "review") {
        window.location.replace(buildCharacterReadHref({ mode: "read", page: "controls", path: canonicalCharacterPath }));
        return;
      }
      if (response?.status !== 204 || outcome !== "roster") {
        roster.searchParams.set("delete_result", "unconfirmed");
      }
      window.location.replace(roster.href);
    };
    const drainMutations = async () => {
      if (activeMutation || queuePaused || accessBlocked || !pendingMutations.length) return;
      const intent = pendingMutations.shift();
      activeMutation = intent;
      const form = intent.form;
      const savingNote = form.dataset.characterSheetEditForm === "notes";
      let confirmedNoteSave = false;
      form.dataset.characterReadSubmitting = "1";
      form.setAttribute("aria-busy", "true");
      setInventoryFeedback(intent, "saving");
      setAutosaveFeedback(intent, "Saving change…");
      mutationEpoch += 1;
      try {
        const action = new URL(intent.action);
        const actionPath = action.pathname;
        const deleteSuffix = "/controls/delete";
        if (action.origin === window.location.origin && samePathSegments(actionPath, `${characterPath}${deleteSuffix}`)
          && form.dataset.characterDeleteRoster) {
          const roster = new URL(form.dataset.characterDeleteRoster, window.location.origin);
          if (roster.origin === action.origin
            && samePathSegments(roster.pathname, characterPath.slice(0, characterPath.lastIndexOf("/")))) {
            await finishControlsDelete(intent, roster, actionPath.slice(0, -deleteSuffix.length));
            return;
          }
        }
        const readMode = intent.payload.get("mode") === "read";
        let resourceAction = "";
        let inventoryAction = "";
        try {
          if (intent.inventoryId && inventoryRequestId(form, intent.payload) === intent.inventoryId) {
            inventoryAction = `inventory/${encodeURIComponent(intent.inventoryId)}`;
          }
          if (intent.resourceId && intent.resourceId === intent.resourceId.trim()) {
            resourceAction = `resources/${encodeURIComponent(intent.resourceId)}`;
          }
        } catch (_error) { /* Unsupported row encoding keeps the legacy response path. */ }
        let protocol = readMode && actionPath === `${characterPath}/session/notes`
          && intent.payload.get("page") === "notes"
          ? { action: "notes", page: "notes", header: "notes-v1", kind: "character-notes-save-v1",
            savedLabel: "Note saved", submittedLabel: "Submitted note saved" }
          : readMode && actionPath === `${characterPath}/session/vitals` && intent.payload.get("page") === "quick"
            ? { action: "vitals", page: "quick", header: "vitals-v1", kind: "character-vitals-save-v1",
              savedLabel: "Vitals saved", submittedLabel: "Submitted vitals saved" }
            : readMode && intent.payload.get("page") === "quick" && resourceAction
              && actionPath === `${characterPath}/session/${resourceAction}`
              ? { action: resourceAction, page: "quick", header: intent.resourceId === "arcane-recovery" ? "resource-v2" : "resource-v1",
                kind: intent.resourceId === "arcane-recovery" ? "character-resource-save-v2" : "character-resource-save-v1",
                resourceDelta: intent.resourceId === "arcane-recovery", resourceId: intent.resourceId,
                savedLabel: "Resource saved", submittedLabel: "Submitted resource saved" }
              : readMode && intent.payload.get("page") === "inventory" && inventoryAction
                && actionPath === `${characterPath}/session/${inventoryAction}`
                ? { action: inventoryAction, page: "inventory", header: "inventory-v1", kind: "character-inventory-save-v1",
                  itemId: intent.inventoryId, savedLabel: `Submitted ${inventoryQuantityLabel(intent.inventoryQuantity)} saved`,
                  submittedLabel: `Submitted ${inventoryQuantityLabel(intent.inventoryQuantity)} saved` } : null;
        const equipmentItem = equipmentAckItem(intent);
        let response = await fetch(intent.action, {
          method: "POST", headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "text/html",
            ...(protocol ? { "X-Character-Save-Ack": protocol.header } : {}),
            ...(equipmentItem ? { "X-Character-Save-Ack": "equipment-v1" } : {}) },
          body: intent.payload, cache: "no-store", credentials: "same-origin",
        });
        if (equipmentItem && response.headers.get("X-Character-Save-Ack") === "equipment-v1") {
          await settleEquipmentReceipt(response, intent, equipmentItem);
          return;
        }
        if (protocol?.resourceDelta && response.headers.get("X-Character-Save-Ack") === "resource-v1") {
          protocol = { ...protocol, header: "resource-v1", kind: "character-resource-save-v1", resourceDelta: false };
        }
        const receipt = protocol && await readSaveReceipt(response, intent, protocol);
        if (receipt && protocol.resourceDelta) {
          settleResourceReceipt(receipt, intent);
          return;
        }
        if (receipt) {
          confirmedNoteSave = savingNote;
          intent.committedSaveLabel = protocol.savedLabel;
          intent.committedSubmittedLabel = protocol.submittedLabel;
          intent.committedRevision = receipt.revision;
          mutationEpoch += 1;
          pausedMutation = null;
          queuePaused = true;
          // The receipt proves a past commit, not current read/access authority.
          knownRevision = "";
          committedSaveRefresh = { intent, revision: receipt.revision,
            quickFragment: protocol.header === "vitals-v1" };
          // The write is complete; its separate read remains busy.
          form.removeAttribute("aria-busy");
          setInventoryFeedback(intent, "pending");
          setAutosaveFeedback(intent, "Submitted change saved. Sheet refresh pending.");
          if (accessBlocked) {
            committedSaveRefresh = null;
            showRecovery(`${protocol.savedLabel}, but access to the refreshed sheet could not be confirmed. Reload to check access before editing.`);
            return;
          }
          rememberDrafts(intent);
          sectionMountedStateCache.clear();
          showRecovery("");
          if (!window._characterReadShellAbortController) {
            const href = intent.navigationIntent === navigationIntent
              && intent.href === getHistoryKey(window.location.href)
              ? receipt.refresh_url : getHistoryKey(window.location.href);
            await updateHistoryFromSubpage({ href, replaceHistory: true, forceRefresh: true });
          }
          return;
        }
        // Preserve legacy HTML feedback. A later read cannot prove which
        // writer advanced a revision and cannot rebase another queued write.
        setInventoryFeedback(intent, "unknown");
        const refresh = await retryBusyPostSaveRefresh(response, intent.href, intent.action,
          () => setAutosaveFeedback(intent, "Waiting for the refreshed sheet…"));
        response = refresh.response;
        if (refresh.attempted && !window._characterReadShellAbortController) clearSubpageBusy();
        if (refresh.exhausted) {
          await pauseUnknownMutation(intent, { reconcile: false });
          showPostSaveRefreshUnavailable();
          return;
        }
        const parsed = getResponseStateFromHtml(await response.text());
        if (savingNote && restoringHistory) await restoringHistory.done;
        if (isProtectedConflict(parsed, response, intent.action)) {
          mutationEpoch += 1;
          pauseProtectedConflict(parsed, intent, { mount: intent.navigationIntent === navigationIntent
            && intent.href === getHistoryKey(window.location.href)
            && !window._characterReadShellAbortController && !mountedSectionTransition,
            publicationConflict: response.headers.get("X-Live-Mutation-Outcome") === "publication-conflict" });
          return;
        }
        if ([401, 403].includes(response.status) || (parsed && !admitResponse(parsed, response, { allowAction: true }))) {
          stopForAccess();
          return;
        }
        const revision = parsed && responseRevision(parsed);
        const feedback = [400, 409, 422].includes(response.status) || (response.ok && parsed?.hasErrorFlash);
        const confirmed = response.ok && !feedback && admitResponse(parsed, response, { allowAction: true })
          && revision && Number(revision) > Number(intent.payload.get("expected_revision"));
        if (!admitResponse(parsed, response, { allowAction: true }) || !revision || (!feedback && !confirmed)) {
          await pauseUnknownMutation(intent);
          return;
        }
        knownRevision = revision;
        mutationEpoch += 1;
        const stillCurrent = intent.navigationIntent === navigationIntent
          && intent.href === getHistoryKey(window.location.href)
          && !window._characterReadShellAbortController;
        if (confirmed) {
          rememberDrafts(intent);
          sectionMountedStateCache.clear();
        }
        if (stillCurrent) {
          cancelActiveSubpageRequest();
          const href = buildCharacterReadHref({ mode: "read", page: parsed.responseSubpage, path: characterPath });
          mountMutationResponse(parsed, href, confirmed ? intent : null);
          if (intent.focusKey && restoreFocusKey) restoreFocusKey(getPanel(), intent.focusKey);
        }
        if (feedback) {
          setInventoryFeedback(intent, "review");
          setAutosaveFeedback(intent, "Review this edit before saving.");
          const noteComparison = stillCurrent && response.status === 409
            && form.dataset.characterSheetEditForm === "notes"
            && getSectionContent().querySelector("[data-character-note-conflict]");
          if (noteComparison) {
            // The mounted draft includes any more recent local edits. Only a
            // new submit from the comparison may retry this note.
            for (let index = pendingMutations.length - 1; index >= 0; index -= 1) {
              if (pendingMutations[index].key === intent.key) pendingMutations.splice(index, 1);
            }
            pausedMutation = null;
            queuePaused = pendingMutations.length > 0;
            if (queuePaused) showRecovery("Other sheet edits are waiting for review.");
            else recovery.hidden = true;
          } else {
            queuePaused = true;
            pausedMutation = intent;
            if (!stillCurrent) replaceFlashStack(parsed.flashStackHtml);
            showRecovery("Review the validation or conflict feedback and current sheet before repeating the action. Queued changes are paused.");
          }
        } else if (!stillCurrent && !window._characterReadShellAbortController) {
          // Read the chosen section, never paint the old POST's section or chrome.
          await reconcileCurrentSection();
        }
        if (confirmed) {
          confirmedNoteSave = savingNote;
          setInventoryFeedback(intent, "saved");
          setAutosaveFeedback(intent, "Submitted change saved.");
        }
      } catch (_error) {
        await pauseUnknownMutation(intent);
      } finally {
        if (savingNote && !confirmedNoteSave) deferredNavigation = null;
        delete form.dataset.characterReadSubmitting;
        form.removeAttribute("aria-busy");
        activeMutation = null;
        refreshInventoryFeedback();
        if (!queuePaused) void drainMutations();
        resumeDeferredNavigation();
      }
    };
    const resumeDeferredNavigation = () => {
      if (!deferredNavigation || activeMutation || (!queuePaused && pendingMutations.length)) return;
      const navigation = deferredNavigation;
      deferredNavigation = null;
      void updateHistoryFromSubpage(navigation);
    };

    const updateHistoryFromSubpage = async (destination) => {
      if (controlsDeletePending) return;
      const { href, replaceHistory = false, fromHistory = false, forceRefresh = false } = destination;
      const settlingNote = activeMutation?.form.dataset.characterSheetEditForm === "notes";
      if (settlingNote && !forceRefresh) {
        if (fromHistory) await restoreMountedHistory(navigationIntent);
        else deferredNavigation = destination;
        return;
      }
      const restoration = restoringHistory;
      if (restoration && !fromHistory) {
        // A newer pane may publish from cache. Let the browser finish moving
        // before the latest section selection starts from that History entry.
        const queued = { observedTraversal: restoration.newerTraversal };
        restoration.queued = queued;
        try {
          await restoration.done;
        } catch (_error) {
          // The new selection can still run if History refused recovery.
        }
        if (controlsDeletePending || restoration.queued !== queued || restoration.intent !== navigationIntent
          || restoration.newerTraversal !== queued.observedTraversal) return;
      }
      flushAutosubmits(getSectionContent());
      if (!settlingNote) deferredNavigation = null;
      const intent = ++navigationIntent;
      const readEpoch = mutationEpoch;
      const targetState = parseModeAndPageFromUrl(href);
      const currentState = getShellState();
      cancelActiveSubpageRequest();
      if (!forceRefresh && !committedSaveRefresh && !(fromHistory && targetState.confirmRest)
        && currentState.mode === targetState.mode && currentState.subpage === targetState.page
        && currentState.confirmRest === targetState.confirmRest) {
        if (fromHistory || replaceHistory || window.location.href !== mountedHistory.href) {
          syncShellState(currentState);
          updateHistory({ href: targetState.href, replace: true });
        }
        return;
      }

      const targetKey = buildCharacterReadHref(targetState);
      const committedSection = getSectionContent();
      const committedRevision = revisionFromNodes(getPanel(), getPanel()?.querySelector(".character-header"));
      const committedSnapshot = cacheCurrentSection();
      if (committedSaveRefresh) {
        rememberDrafts();
        sectionMountedStateCache.clear();
      }
      if (!forceRefresh && !committedSaveRefresh && restoreFromCache(targetKey, targetState)) {
        commitHistory({ canonical: targetKey, replace: fromHistory || replaceHistory });
        refreshInventoryFeedback();
        return;
      }

      const controller = new AbortController();
      let showUnavailableAfterRequest = false;
      let admittedMount = false;
      const quickFragment = committedSaveRefresh?.quickFragment
        && targetState.mode === "read" && targetState.page === "quick"
        && targetState.path === characterPath;
      setSubpageBusy(controller, targetState);
      try {
        const response = await fetch(targetState.href, {
          headers: {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "text/html",
            ...(quickFragment ? { "X-Character-Read-Fragment": "quick-v1" } : {}),
          },
          cache: "no-store",
          credentials: "same-origin",
          signal: controller.signal,
        });
        if (controller.signal.aborted) {
          return;
        }
        if (response.status === 503) {
          showUnavailableAfterRequest = true;
          return;
        }
        const responseText = await response.text();
        if (controller.signal.aborted) return;
        if (readEpoch !== mutationEpoch) {
          // A response read before a confirmed write cannot become current truth.
          // Keep the latest destination and fetch it once the writes settle.
          deferredNavigation = { href, replaceHistory, fromHistory };
          return;
        }
        const parsed = getResponseStateFromHtml(responseText);
        if (isProtectedConflict(parsed, response, targetState.href)) {
          pauseProtectedConflict(parsed, null, {
            publicationConflict: response.headers.get("X-Live-Mutation-Outcome") === "publication-conflict",
          });
          return;
        }
        if (parsed && !admitResponse(parsed, response)) {
          stopForAccess();
          return;
        }
        if ([401, 403].includes(response.status)) {
          stopForAccess();
          return;
        }
        const refreshingSave = committedSaveRefresh;
        const revision = parsed ? responseRevision(parsed) : "";
        if ((refreshingSave && (!response.ok || !admitResponse(parsed, response)
          || !revision || Number(revision) < refreshingSave.revision))
          || (revision && committedRevision && Number(revision) < Number(committedRevision))) {
          showUnavailableAfterRequest = true;
          return;
        }
        admittedMount = !!parsed;
        const switched = loadPanelFromResponseText(responseText, response.url, {
          fallbackPath: targetState.path,
        });
        if (!switched) {
          if (committedSaveRefresh) {
            showUnavailableAfterRequest = true;
            return;
          }
          window.location.assign(targetState.href);
          return;
        }
        const transitionToken = beginMountedSectionTransition({
          controller,
          committedHref: committedSnapshot?.href || mountedHistory.state.characterReadHref,
          committedSection,
          committedMountedState: committedSnapshot?.mountedState || null,
          stagedSection: switched.content,
          draftTransfers: switched.draftTransfers,
        });
        await waitForMountedContentSettlement();
        if (controller.signal.aborted || !isMountedSectionTransitionCurrent(transitionToken)) {
          rollbackMountedSectionTransition(controller);
          return;
        }
        if (readEpoch !== mutationEpoch) {
          rollbackMountedSectionTransition(controller);
          deferredNavigation = { href, replaceHistory, fromHistory };
          return;
        }
        // Keep the live-field journal and the visible publication recoverable
        // until chrome, History, shell metadata and cache all agree.
        const priorChrome = [getPanel().querySelector(".character-header"), getPanel().querySelector("[data-character-subpage-nav-card]"),
          getPanel().querySelector(".character-subpage-nav"), ...getPanelLinks()]
          .map((node) => ({ node, attributes: Array.from(node.attributes).map((attr) => [attr.name, attr.value]), children: Array.from(node.childNodes) }));
        const priorFlash = document.querySelector("[data-flash-stack-root]")?.innerHTML;
        const priorCache = new Map(sectionMountedStateCache);
        const priorShell = parseModeAndPageFromUrl(mountedHistory.state.characterReadHref);
        mountedSectionTransition.rollbackPublication = () => {
          for (const backup of priorChrome) {
            for (const attr of Array.from(backup.node.attributes)) backup.node.removeAttribute(attr.name);
            for (const [name, value] of backup.attributes) backup.node.setAttribute(name, value);
            backup.node.replaceChildren(...backup.children);
          }
          replaceFlashStack(priorFlash);
          sectionMountedStateCache.clear();
          for (const [key, value] of priorCache) sectionMountedStateCache.set(key, value);
          syncShellState(priorShell);
        };
        let chromeReconciled = false;
        try {
          chromeReconciled = reconcileCommonChrome(switched.commonChrome);
          if (chromeReconciled) {
            replaceFlashStack(switched.flashStackHtml);
          }
        } catch (_error) {
          chromeReconciled = false;
        }
        if (!chromeReconciled) {
          rollbackMountedSectionTransition(controller);
          showUnavailableAfterRequest = true;
          return;
        }

        const shellStateFromHref = getHistoryKey(switched.href);
        syncShellState(parseModeAndPageFromUrl(shellStateFromHref));
        expireCachedSections(revision, committedRevision);
        cacheSectionState(shellStateFromHref, switched.content, null);
        commitHistory({ canonical: shellStateFromHref, replace: fromHistory || replaceHistory });
        draftSections.delete(shellStateFromHref);
        completeMountedSectionTransition(transitionToken);
        if (revision && (!activeMutation || queuePaused)
          && (!knownRevision || Number(revision) >= Number(knownRevision))) knownRevision = revision;
        finishCommittedSaveRefresh(refreshingSave, revision);
        refreshInventoryFeedback();
      } catch (error) {
        rollbackMountedSectionTransition(controller);
        if (controlsDeletePending || controller.signal.aborted || (error instanceof DOMException && error.name === "AbortError")) {
          return;
        }
        if (admittedMount || committedSaveRefresh) {
          showUnavailableAfterRequest = true;
          return;
        }
        window.location.assign(targetState.href);
      } finally {
        if (showUnavailableAfterRequest && intent === navigationIntent
          && (window.location.href !== mountedHistory.href || historyEntryKey() !== mountedHistory.key)) {
          try {
            await restoreMountedHistory(intent);
          } catch (_error) {
            // The browser can deny History writes during a document transition.
          }
        }
        if (intent === navigationIntent) {
          clearSubpageBusy(controller);
          if (showUnavailableAfterRequest) {
            showSubpageUnavailable();
          }
          resumeDeferredNavigation();
          if (queuePaused && !accessBlocked) {
            showRecovery("Inspect the current sheet before repeating the action. Queued changes are paused.");
          }
        }
      }
    };

    const clickHandler = (event) => {
      if (event.defaultPrevented || event.button !== 0) {
        return;
      }
      const link = event.target instanceof Element
        ? event.target.closest("[data-character-read-subpage-link]")
        : null;
      if (!link || !shellRoot.contains(link)) {
        return;
      }
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
        return;
      }

      const href = link.getAttribute("href") || "";
      if (!href) {
        return;
      }
      event.preventDefault();
      void updateHistoryFromSubpage({ href, replaceHistory: false });
    };

    const submitHandler = (event) => {
      const panel = getPanel();
      const form = event.target instanceof HTMLFormElement ? event.target : null;
      if (!form || !panel || !panel.contains(form)) {
        return;
      }

      const method = String(form.method || "get").trim().toLowerCase();
      if (method !== "post") {
        return;
      }
      const action = form.getAttribute("action") || "";
      if (!action) {
        return;
      }
      event.preventDefault();
      if (controlsDeletePending) return;
      const submitter = event.submitter instanceof HTMLElement ? event.submitter : null;
      enqueueMutation(form, submitter);
    };

    window.__playerWikiCharacterReadShell = {
      initPanelScriptForms,
      updateHistoryFromSubpage,
      syncActiveNav,
      toShellState: getShellState,
      cache: sectionMountedStateCache,
    };

    // The server may mount a fallback section for a direct URL or alias.
    // Keep that address on initial load, and key the pane by what is mounted.
    commitHistory({
      canonical: buildCharacterReadHref({
        ...initialState,
        mode: initialPanelState.mode,
        page: initialPanelState.subpage,
        confirmRest: initialPanelState.confirmRest,
      }),
      replace: true,
      address: initialState.href,
    });
    cacheCurrentSection();
    initPanelScriptForms(shellRoot);

    const panel = getPanel();
    if (panel) {
      syncActiveNav(initialPanelState.subpage);
    }

    shellRoot.addEventListener("click", clickHandler);
    shellRoot.addEventListener("submit", submitHandler);
    shellRoot.addEventListener("input", refreshInventoryFeedback);
    shellRoot.addEventListener("change", refreshInventoryFeedback);
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && (controlsDeletePending || parseModeAndPageFromUrl(window.location.href).confirmRest)) {
        window.location.reload();
      }
    });
    window.addEventListener("popstate", () => {
      if (controlsDeletePending) return;
      const restoration = restoringHistory;
      restoringHistory = null;
      const entryKey = historyEntryKey();
      if (restoration && !restoration.newerTraversal && restoration.key === entryKey) return;
      const queuedTraversal = restoration?.queued?.observedTraversal;
      // A section selected after this traversal started will read from the
      // landed entry once the browser settles.
      if (queuedTraversal && queuedTraversal === restoration.newerTraversal
        && queuedTraversal.destination.key === entryKey) return;
      const stateHref = window.history.state && typeof window.history.state.characterReadHref === "string"
        ? window.history.state.characterReadHref
        : window.location.pathname + window.location.search + window.location.hash;
      void updateHistoryFromSubpage({
        href: stateHref || window.location.pathname + window.location.search + window.location.hash,
        replaceHistory: true,
        fromHistory: true,
      });
    });
  })();
