// Runs before the first paint, so a dark reader never sees a white flash.
(() => {
  let theme;
  try { theme = JSON.parse(localStorage.getItem("moaread-state-v1") || "{}").theme; } catch { /* Use the system setting. */ }
  if (!["dark", "light"].includes(theme)) theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  document.documentElement.dataset.theme = theme;
})();
