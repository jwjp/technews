import { $, state } from "./state.js";
import { make } from "./ui.js";
import { showPanel } from "./reader.js";

// Safari may clear what a site stored after seven days of use without a visit.
// Apps on the home screen are exempt, but they start with a storage of their own.
const SEEN_KEY = "moaread-keeping-seen";
const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const installed = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;

function seen() {
  try { return localStorage.getItem(SEEN_KEY) === "1"; } catch { return true; }
}

function dismiss() {
  try { localStorage.setItem(SEEN_KEY, "1"); } catch { /* Storage may be unavailable. */ }
  renderKeeping();
}

/** One line under the saved articles, only where they are at risk and only until it was read. */
export function renderKeeping() {
  $("#keeping").hidden = !apple || installed || state.view !== "saved" || !state.savedIds.length || seen();
}

export function setupKeeping() {
  $("#keeping-open").onclick = () => {
    dismiss();
    showPanel("settings");
    $("#keeping-guide").open = true;
    $("#keeping-guide").scrollIntoView({ block: "start" });
  };
  $("#keeping-close").onclick = () => { dismiss(); $("#view-title").focus({ preventScroll: true }); };
}

/** Installed iPhone apps have no download list, so they hand the file to the share sheet. */
export async function saveFile(name, text) {
  const type = "application/json";
  const file = new File([text], name, { type });
  if (apple && installed && navigator.canShare?.({ files: [file] })) {
    try {
      return await navigator.share({ files: [file] });
    } catch (error) {
      if (error.name === "AbortError") return;
      console.warn(error);
    }
  }
  const url = URL.createObjectURL(file);
  const link = make("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
