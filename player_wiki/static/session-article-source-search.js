(() => {
  const resetters = new WeakMap();
  const prompt = "Type at least 2 letters to search published wiki pages and Systems entries.";
  const searching = "Searching published wiki pages and Systems entries...";
  const errorMessage = "Could not search article sources right now.";
  const matchTitle = (value) => String(value || "").trim().replace(/\s+/g, " ").toLowerCase();

  const initialize = (root) => {
    const forms = root instanceof HTMLFormElement ? [root] : root.querySelectorAll("[data-session-article-form]");
    for (const form of forms) {
      if (!(form instanceof HTMLFormElement) || resetters.has(form)) {
        continue;
      }
      const query = form.querySelector("[data-session-article-source-query]");
      const select = form.querySelector("[data-session-article-source-results]");
      const status = form.querySelector("[data-session-article-source-status]");
      const selection = form.querySelector("[data-session-article-source-selection]");
      const lookupMode = form.querySelector('input[name="article_mode"][value="wiki"]');
      const searchUrl = form.dataset.sessionArticleSourceSearchUrl;
      if (!(query instanceof HTMLInputElement) || !(select instanceof HTMLSelectElement)
          || !(status instanceof HTMLElement) || !(selection instanceof HTMLElement)
          || !(lookupMode instanceof HTMLInputElement) || !searchUrl) {
        continue;
      }

      let controller = null;
      let timer = 0;
      let generation = 0;

      const syncSelection = () => {
        const selected = lookupMode.checked && select.value ? select.selectedOptions[0] : null;
        select.required = lookupMode.checked;
        selection.textContent = selected ? `Stage ${selected.textContent}` : "";
        selection.hidden = !selected;
      };

      const resetResults = (message) => {
        const option = document.createElement("option");
        option.value = "";
        option.textContent = "Search to load matching articles";
        select.replaceChildren(option);
        select.disabled = true;
        status.textContent = message;
        syncSelection();
      };

      const invalidate = () => {
        const nextGeneration = ++generation;
        window.clearTimeout(timer);
        controller?.abort();
        controller = null;
        return nextGeneration;
      };

      const run = async (nextGeneration, term) => {
        if (generation !== nextGeneration || !form.isConnected) {
          return;
        }
        const requestController = new AbortController();
        controller = requestController;
        const ownsSelection = () => generation === nextGeneration && controller === requestController
          && form.isConnected && query.value.trim() === term;

        try {
          const response = await fetch(searchUrl + "?q=" + encodeURIComponent(term), {
            headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "application/json" },
            cache: "no-store",
            credentials: "same-origin",
            signal: requestController.signal,
          });
          if (!ownsSelection()) {
            return;
          }
          if (!response.ok) {
            resetResults(errorMessage);
            return;
          }
          const payload = await response.json();
          if (!ownsSelection()) {
            return;
          }
          const { results, message } = payload;
          const label = typeof message === "string" ? message : "";
          if (!Array.isArray(results) || !results.length) {
            resetResults(label || "No published wiki or Systems articles matched that search.");
            return;
          }
          const exact = [];
          const other = [];
          const queryTitle = matchTitle(term);
          for (const result of results) {
            const option = document.createElement("option");
            option.value = String(result.source_ref || "");
            option.textContent = String(result.select_label || result.title || "");
            (matchTitle(result.title) === queryTitle ? exact : other).push(option);
          }
          const options = [...exact, ...other];
          const multiple = options.length > 1;
          if (multiple) {
            const placeholder = document.createElement("option");
            placeholder.value = "";
            placeholder.textContent = "Choose a source";
            options.unshift(placeholder);
          }
          select.replaceChildren(...options);
          select.selectedIndex = 0;
          select.disabled = false;
          const count = label || `Found ${results.length} matching articles.`;
          status.textContent = multiple ? `${count} Choose a source to stage.` : count;
          syncSelection();
        } catch (error) {
          if (ownsSelection() && error.name !== "AbortError") {
            resetResults(errorMessage);
          }
        } finally {
          if (controller === requestController) {
            controller = null;
          }
        }
      };

      form.addEventListener("change", syncSelection);
      form.addEventListener("submit", (event) => {
        if (!lookupMode.checked || select.value) return;
        // The Session shell delegates submit events from this form.
        event.preventDefault();
        event.stopPropagation();
        (select.disabled ? query : select).focus();
      });

      query.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
        }
      });
      query.addEventListener("input", () => {
        const nextGeneration = invalidate();
        const term = query.value.trim();
        resetResults(term.length < 2 ? prompt : searching);
        if (term.length >= 2) {
          timer = window.setTimeout(() => run(nextGeneration, term), 250);
        }
      });
      resetters.set(form, () => {
        invalidate();
        query.value = "";
        resetResults(prompt);
      });
      resetResults(prompt);
    }
  };

  window.__playerWikiSessionArticleSourceSearch = {
    initialize,
    reset: (form) => resetters.get(form)?.(),
  };
})();

