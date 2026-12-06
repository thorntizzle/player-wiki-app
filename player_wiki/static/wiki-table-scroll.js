(() => {
  if (window.__playerWikiInitTableScroll) return;

  const init = (root) => {
    const observers = [];
    let bookTableNumber = 0;
    for (const region of root.querySelectorAll("[data-wiki-table-scroll], .systems-book-reference .table-scroll")) {
      const table = region.querySelector(":scope > table");
      if (!table) continue;

      let hint = null;
      let label = region.getAttribute("aria-label");
      if (region.matches(".systems-book-reference .table-scroll")) {
        bookTableNumber += 1;
        label = table.caption?.textContent.trim().replace(/\s+/g, " ") || `Table ${bookTableNumber}`;
        hint = document.createElement("p");
        hint.className = "meta systems-table-scroll-hint";
        hint.textContent = "Scroll table horizontally";
        region.before(hint);
      }

      const update = () => {
        const overflows = region.scrollWidth > region.clientWidth;
        if (hint) hint.hidden = !overflows;
        if (overflows) {
          region.tabIndex = 0;
          region.setAttribute("role", "region");
          region.setAttribute("aria-label", label);
        } else {
          region.removeAttribute("tabindex");
          region.removeAttribute("role");
          region.removeAttribute("aria-label");
        }
      };

      update();
      if (typeof ResizeObserver === "function") {
        const observer = new ResizeObserver(update);
        observer.observe(region);
        observer.observe(table);
        observers.push(observer);
      }
    }
    return () => observers.forEach(observer => observer.disconnect());
  };

  window.__playerWikiInitTableScroll = init;
  init(document);
})();
