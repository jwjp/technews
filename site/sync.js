// Positive timestamps add an ID, negative timestamps remove it. Legacy IDs
// start at 1 so an imported backup cannot resurrect a newer deletion.
const fields = ["readIds", "savedIds"];
// Articles leave the feed after 180 days, so older read marks match nothing.
const READ_LIFETIME = 190 * 86400000;

// Marks without a real time (stamp 1) and bookmark deletions are always kept.
function expired(key, stamp) {
  const time = Math.abs(stamp);
  return key.startsWith("readIds/") && time > 1 && time < Date.now() - READ_LIFETIME;
}

const text = value => typeof value === "string" && value.length <= 5000;
const ids = value => Array.isArray(value) && value.every(item => typeof item === "string");
const map = check => value => !!value && typeof value === "object" && !Array.isArray(value) && Object.values(value).every(check);
/** What follows the reader to another device, besides read and saved articles. Looks and sorting stay on each one. */
export const preferences = {
  favoriteKeywords: text, hiddenKeywords: text, companies: text, personal: value => typeof value === "boolean",
  weights: map(value => [1, 2, 3].includes(value)), folders: map(value => typeof value === "string" && value.length <= 40),
  disabledSources: ids, followedEvents: ids, hiddenEvents: ids,
};

const weight = value => value === true ? 1 : !value ? 0 : typeof value === "string" ? value.length : Object.keys(value).length;

// The later change wins. Values from before there were times: the one that holds more, the same on every device.
function newer([stamp, value], [otherStamp, other]) {
  if (stamp !== otherStamp) return stamp > otherStamp;
  if (weight(value) !== weight(other)) return weight(value) > weight(other);
  return JSON.stringify(value) >= JSON.stringify(other);
}

const sorted = value => value && typeof value === "object" && !Array.isArray(value)
  ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : 1)) : value;

/** Equal texts for equal states. A saved article counts by its ID, since each device keeps its own copy of the text. */
export function canonical(data) {
  return JSON.stringify([[...data.changes].sort(([a], [b]) => a < b ? -1 : 1), data.savedArticles.map(a => a.id).sort(),
    Object.entries(sorted(data.preferences || {})).map(([key, [stamp, value]]) => [key, stamp, sorted(value)])]);
}

export function expireReads(state) {
  const old = new Set();
  for (const [key, stamp] of state.changes) {
    if (!expired(key, stamp)) continue;
    state.changes.delete(key);
    old.add(key.slice("readIds/".length));
  }
  if (old.size) state.readIds = state.readIds.filter(id => !old.has(id));
}

export function snapshot(state) {
  const changes = new Map(state.changes);
  for (const field of fields) {
    for (const id of state[field]) {
      const key = field + "/" + id;
      if (!changes.has(key)) changes.set(key, 1);
    }
  }
  const chosen = Object.keys(preferences).filter(key => state[key] !== undefined).map(key => [key, [state.stamps?.[key] || 0, state[key]]]);
  return { version: 1, changes: [...changes], savedArticles: state.savedArticles, preferences: Object.fromEntries(chosen) };
}

export function recordChange(state, field, id) {
  const key = field + "/" + id;
  const time = Math.max(Date.now(), Math.abs(state.changes.get(key) || 0) + 1);
  state.changes.set(key, state[field].includes(id) ? time : -time);
  if (typeof window !== "undefined") window.dispatchEvent(new Event("moaread-change"));
}

export function mergeSnapshots(local, remote, valid) {
  if (remote.version !== 1 || !Array.isArray(remote.changes) ||
      !Array.isArray(remote.savedArticles) || !remote.savedArticles.every(valid)) throw Error("잘못된 동기화 파일");
  const changes = new Map(local.changes);
  for (const [key, stamp] of remote.changes) {
    if (typeof key !== "string" || !/^(readIds|savedIds)\/.+/.test(key) ||
        !Number.isSafeInteger(stamp) || !stamp || Math.abs(stamp) > Date.now() + 86400000) {
      throw Error("잘못된 변경 기록");
    }
    // Another device's file must not bring back marks removed here.
    if (expired(key, stamp)) continue;
    const old = changes.get(key) || 0;
    if (Math.abs(stamp) > Math.abs(old) || (stamp < 0 && stamp === -old)) changes.set(key, stamp);
  }
  const articles = new Map([...remote.savedArticles, ...local.savedArticles].map(a => [a.id, a]));
  const savedArticles = [...articles.values()].filter(a => changes.get("savedIds/" + a.id) > 0);
  const chosen = { ...local.preferences };
  for (const [key, check] of Object.entries(preferences)) {
    const entry = remote.preferences?.[key];
    if (entry === undefined) continue;
    if (!Array.isArray(entry) || !Number.isSafeInteger(entry[0]) || entry[0] < 0 || entry[0] > Date.now() + 86400000
        || !check(entry[1])) throw Error("잘못된 설정 기록");
    if (!chosen[key] || !newer(chosen[key], entry)) chosen[key] = [entry[0], entry[1]];
  }
  return { version: 1, changes: [...changes], savedArticles, preferences: chosen };
}

export function applySnapshot(state, data) {
  state.changes = new Map(data.changes);
  state.savedArticles = data.savedArticles;
  for (const field of fields) {
    state[field] = data.changes.filter(([key, stamp]) => stamp > 0 && key.startsWith(field + "/"))
      .map(([key]) => key.slice(field.length + 1));
  }
  for (const [key, [stamp, value]] of Object.entries(data.preferences || {})) {
    state[key] = value;
    (state.stamps ||= {})[key] = stamp;
  }
}

// Separate files prevent two devices from overwriting each other's edits.
export function bindSync(state, valid, save, render) {
  const button = document.querySelector("#sync-folder");
  const status = document.querySelector("#sync-status");
  if (!window.showDirectoryPicker) {
    button.hidden = true;
    status.textContent = "폴더 연결을 지원하지 않는 브라우저입니다. 설정 파일로 옮길 수 있습니다.";
    return;
  }
  let directory, timer, busy = false;
  window.addEventListener("moaread-change", () => queueMicrotask(sync));
  async function sync() {
    if (!directory || busy) return;
    busy = true;
    const folder = directory;
    try {
      let id = localStorage.getItem("moaread-device");
      if (!id) {
        id = crypto.randomUUID();
        localStorage.setItem("moaread-device", id);
      }
      const name = "moaread-" + id + ".json";
      let data = snapshot(state);
      let previous;
      for await (const entry of folder.values()) {
        if (entry.kind !== "file" || !/^moaread-[a-f0-9-]{36}\.json$/.test(entry.name)) continue;
        const file = await entry.getFile();
        if (!file.size) continue;
        if (file.size > 10000000) throw Error("파일 크기 초과");
        const text = await file.text();
        if (entry.name === name) previous = text;
        data = mergeSnapshots(data, JSON.parse(text), valid);
      }
      if (folder !== directory) return;
      const current = snapshot(state);
      data = mergeSnapshots(current, data, valid);
      const text = JSON.stringify(data);
      if (new Blob([text]).size > 10000000) throw Error("파일 크기 초과");
      if (text !== JSON.stringify(current)) {
        applySnapshot(state, data);
        save(true);
        render();
      }
      if (text !== previous) {
        const handle = await folder.getFileHandle(name, {create:true});
        const writer = await handle.createWritable();
        await writer.write(text);
        await writer.close();
      }
      if (directory !== folder) return;
      status.textContent = "동기화 완료 · " + new Date().toLocaleTimeString("ko-KR");
    } catch (error) {
      status.textContent = "동기화 실패 · 폴더 권한과 파일을 확인하세요.";
      console.error(error);
    } finally {
      busy = false;
    }
  }
  button.onclick = async () => {
    if (directory) {
      clearInterval(timer);
      directory = null;
      button.textContent = "동기화 폴더 연결";
      status.textContent = "연결을 해제했습니다. 폴더의 파일은 유지됩니다.";
      return;
    }
    try {
      directory = await window.showDirectoryPicker({mode:"readwrite"});
      button.textContent = "동기화 해제";
      timer = setInterval(sync, 30000);
      await sync();
    } catch (error) {
      if (error.name !== "AbortError") status.textContent = "폴더를 열 수 없습니다.";
    }
  };
}
