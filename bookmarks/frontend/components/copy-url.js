document.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-copy-url]");
  if (!button) return;
  const url = button.dataset.copyUrl;
  try {
    await navigator.clipboard.writeText(url);
    button.textContent = "Copied!";
    setTimeout(() => (button.textContent = "Copy"), 1600);
  } catch {
    window.prompt("Copy this address", url);
  }
});
