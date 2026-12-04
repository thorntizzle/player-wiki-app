(() => {
  const resetters = new WeakMap();
  const prompt = "Type at least 2 letters to search published wiki pages and Systems entries.";
  const searching = "Searching published wiki pages and Systems entries...";
  const errorMessage = "Could not search article sources right now.";

  const initialize = (root) => {
    const forms = root instanceof HTMLFormElement ? [root] : root.querySelectorAll("[data-session-article-form]");
    for (const form of forms) {
      if (!(form instanceof HTMLFormElement) || resetters.has(form)) {
        continue;
      }
      const query = form.querySelector("[data-session-article-source-query]");
      const select = form.querySelector("[data-session-article-source-results]");
      const status = form.querySelector("[data-session-article-source-status]");
      const searchUrl = form.dataset.sessionArticleSourceSearchUrl;
      if (!(query instanceof HTMLInputElement) || !(select instanceof HTMLSelectElement)
          || !(status instanceof HTMLElement) || !searchUrl) {
        continue;
      }

      let controller = null;
      let timer = 0;
      let generation = 0;

      const resetResults = (message) => {
        const option = document.createElement("option");
        option.value = "";
        option.textContent = "Search to load matching articles";
        select.replaceChildren(option);
        select.disabled = true;
        status.textContent = message;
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
          const options = results.map((result) => {
            const option = document.createElement("option");
            option.value = String(result.source_ref || "");
            option.textContent = String(result.select_label || result.title || "");
            return option;
          });
          select.replaceChildren(...options);
          select.selectedIndex = 0;
          select.disabled = false;
          status.textContent = label || "Found " + results.length + " matching articles.";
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

