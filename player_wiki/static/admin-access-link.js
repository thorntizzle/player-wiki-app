(() => {
  const receipt = document.querySelector("[data-admin-access-link]");
  if (!receipt) return;

  const link = receipt.querySelector("input");
  const copyAction = receipt.querySelector("[data-copy-access-link]");
  const copyButton = copyAction.querySelector("button");
  const status = receipt.querySelector("[role='status']");
  copyAction.hidden = false;
  copyButton.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(link.value);
      status.textContent = "Link copied.";
    } catch {
      link.focus();
      link.select();
      status.textContent = "Link selected. Copy it from the link field.";
    }
  });
})();
