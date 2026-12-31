import { $, state } from "./state.js";
import { showToast } from "./ui.js";
import { applySnapshot, canonical, mergeSnapshots, snapshot } from "./sync.js";

// The reader's own private repository carries the state between devices, so there is no server to run.
// The key stays in this browser: it is not part of the settings that are exported or synced.
const LINK_KEY = "moaread-cloud";
const FILE = "moaread.json";
const API = "https://api.github.com/repos/";
const REPOSITORY = /^(?:https:\/\/github\.com\/)?([\w-]+\/[\w.-]+?)(?:\.git)?\/?$/;
const AFTER_CHANGE = 15000;
const REGULAR = 5 * 60 * 1000;

const reasons = {
  401: "토큰이 만료됐거나 맞지 않습니다. 새 토큰으로 다시 연결해 주세요.",
  403: "토큰에 이 저장소의 Contents 읽기·쓰기 권한이 필요합니다.",
  404: "저장소를 찾지 못했습니다. 이름과 토큰의 저장소 권한을 확인해 주세요.",
};

class CloudError extends Error {
  constructor(status) {
    super(reasons[status] || `GitHub 응답 오류 (${status})`);
    this.status = status;
  }
}

function readLink() {
  try {
    const link = JSON.parse(localStorage.getItem(LINK_KEY));
    return typeof link?.token === "string" && REPOSITORY.test(link.repository) ? link : null;
  } catch {
    return null;
  }
}

function call(link, path = "", options = {}) {
  return fetch(API + link.repository + path, {
    cache: "no-cache", referrerPolicy: "no-referrer", ...options,
    headers: { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
      Authorization: `Bearer ${link.token}`, ...options.headers },
  });
}

/** Reading history must never end up in a public place. */
async function verify(link) {
  const response = await call(link);
  if (!response.ok) throw new CloudError(response.status);
  const repository = await response.json();
  if (repository.private !== true) throw new Error("공개 저장소에는 읽음 기록을 저장하지 않습니다. 비공개 저장소를 지정해 주세요.");
}

async function download(link) {
  const response = await call(link, `/contents/${FILE}`, { headers: { Accept: "application/vnd.github.raw+json" } });
  if (response.status === 404) return { text: "" };
  if (!response.ok) throw new CloudError(response.status);
  const bytes = new Uint8Array(await response.arrayBuffer());
  // The name GitHub gives this content. Sending it back proves which version was merged.
  const head = new TextEncoder().encode(`blob ${bytes.length}\0`);
  const blob = new Uint8Array(head.length + bytes.length);
  blob.set(head);
  blob.set(bytes, head.length);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-1", blob));
  return { text: new TextDecoder().decode(bytes), sha: [...digest].map(byte => byte.toString(16).padStart(2, "0")).join("") };
}

function base64(text) {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (let start = 0; start < bytes.length; start += 8192) binary += String.fromCharCode(...bytes.subarray(start, start + 8192));
  return btoa(binary);
}

/** False when another device saved in between; its changes have to be merged first. */
async function upload(link, text, sha) {
  const response = await call(link, `/contents/${FILE}`, { method: "PUT",
    body: JSON.stringify({ message: "Sync", content: base64(text), ...(sha && { sha }) }) });
  if (response.status === 409 || response.status === 422) return false;
  if (!response.ok) throw new CloudError(response.status);
  return true;
}

export function bindCloud(valid, save, render) {
  let link = readLink();
  let busy = false;
  let changed = false;
  let last = 0;
  let timer;
  let warned = false;
  const form = $("#cloud-form");
  const status = $("#cloud-status");

  function show(message) {
    form.hidden = !!link;
    $("#cloud-linked").hidden = !link;
    $("#cloud-name").textContent = link?.repository || "";
    if (message !== undefined) status.textContent = message;
  }

  async function sync() {
    clearTimeout(timer);
    // Another tab may have cut the link.
    if (link && !readLink()) { link = null; show(""); }
    if (!link || navigator.onLine === false) return;
    if (busy) { changed = true; return; }
    busy = true;
    changed = false;
    const target = link;
    try {
      for (let attempt = 0; ; attempt++) {
        const remote = await download(target);
        if (link !== target) return;
        const mine = snapshot(state);
        const data = remote.text ? mergeSnapshots(mine, JSON.parse(remote.text), valid) : mine;
        if (canonical(data) !== canonical(mine)) {
          applySnapshot(state, data);
          save(true);
          render();
        }
        if (remote.text && canonical(data) === canonical(JSON.parse(remote.text))) break;
        if (await upload(target, JSON.stringify(data), remote.sha)) break;
        if (attempt === 3) throw new Error("다른 기기와 저장이 겹쳤습니다. 잠시 뒤 다시 시도합니다.");
      }
      if (link !== target) return;
      last = Date.now();
      warned = false;
      show(`동기화 완료 · ${new Date().toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" })}`);
    } catch (error) {
      if (link !== target) return;
      console.warn(error);
      show(`동기화하지 못했습니다. ${error instanceof TypeError ? "연결을 확인해 주세요." : error.message}`);
      // Without this the devices would drift apart unnoticed once the key expires.
      if (error.status === 401 && !warned) {
        warned = true;
        showToast("기기 간 동기화의 토큰이 만료됐습니다. 설정에서 다시 연결해 주세요.");
      }
    } finally {
      busy = false;
      if (changed || link !== target) later();
    }
  }

  function later() {
    changed = true;
    clearTimeout(timer);
    if (link) timer = setTimeout(sync, AFTER_CHANGE);
  }

  form.onsubmit = async event => {
    event.preventDefault();
    const repository = $("#cloud-repository").value.trim().match(REPOSITORY)?.[1];
    const token = $("#cloud-token").value.trim();
    if (!repository || !token) return show("저장소 이름(계정/저장소)과 토큰을 모두 입력해 주세요.");
    const button = form.querySelector("button");
    button.disabled = true;
    show("저장소를 확인하는 중입니다.");
    try {
      const candidate = { repository, token };
      await verify(candidate);
      localStorage.setItem(LINK_KEY, JSON.stringify(candidate));
      link = candidate;
      $("#cloud-token").value = "";
      show("첫 동기화 중입니다.");
      await sync();
    } catch (error) {
      show(error instanceof TypeError ? "GitHub에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요." : error.message);
    } finally {
      button.disabled = false;
    }
  };
  $("#cloud-now").onclick = sync;
  $("#cloud-leave").onclick = () => {
    clearTimeout(timer);
    localStorage.removeItem(LINK_KEY);
    link = null;
    show("이 기기의 연결을 끊었습니다. 저장소의 기록과 이 기기의 글은 그대로입니다.");
  };
  window.addEventListener("moaread-change", later);
  window.addEventListener("online", sync);
  // Opening an article hides this page, and the reader comes back to it after reading.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && (changed || Date.now() - last > 60000)) sync();
  });
  setInterval(() => { if (!document.hidden) sync(); }, REGULAR);
  show();
  sync();
}
