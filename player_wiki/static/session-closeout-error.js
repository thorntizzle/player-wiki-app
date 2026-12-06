(() => {
  const error = document.querySelector("[data-closeout-first-error-focus]");
  if (!error) return;

  const root = document.documentElement;
  const observer = new MutationObserver(focusAfterLoading);

  function focusAfterLoading() {
    if (root.classList.contains("app-loading") || root.classList.contains("app-loading-closing")) return;
    observer.disconnect();
    if (document.activeElement !== document.body && document.activeElement !== error) return;
    error.focus({ preventScroll: true });
    error.scrollIntoView({ block: "center" });
  }

  observer.observe(root, { attributes: true, attributeFilter: ["class"] });
  focusAfterLoading();
})();
