import { $, state } from "./state.js";
export function applyTheme() {
  document.documentElement.dataset.theme = state.theme === "dark" ? "dark" : "light";
  $("#theme-toggle").setAttribute("aria-label", state.theme === "dark" ? "라이트 모드 전환" : "다크 모드 전환");
}

export function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function formatDate(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.valueOf()) ? "날짜 미상" : new Intl.DateTimeFormat("ko-KR", { year: "numeric", month: "long", day: "numeric", timeZone: "Asia/Seoul" }).format(date);
}

export function showToast(message, undo) {
  const toast = $("#toast");
  toast.textContent = message;
  if (undo) {
    const button = make("button", "", "실행 취소");
    button.onclick = () => { toast.classList.remove("visible"); undo(); };
    toast.append(button);
  }
  ($("dialog[open]") || document.body).append(toast);
  toast.classList.add("visible");
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { toast.classList.remove("visible"); toast.replaceChildren(); }, 5000);
}
