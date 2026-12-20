// SwiftGrab extension — hybrid, extension-first.
// Direct media files download inside Chrome (chrome.downloads) with no
// app at all. Page videos (YouTube/Pinterest/…) go to the desktop app,
// which auto-launches silently via native messaging if it isn't running.

const BASE = "http://127.0.0.1:8765";
const NATIVE_HOST = "com.swiftgrab.host";
const DIRECT_RE =
  /\.(mp4|webm|mov|m4v|mkv|mp3|m4a|wav|flac|zip|rar|7z|tar|gz|pdf|exe|msi|dmg|iso|apk)(\?|#|$)/i;

const isDirect = (url) => /^https?:\/\//i.test(url || "") && DIRECT_RE.test(url);

async function appUp() {
  try {
    const res = await fetch(BASE + "/ping",
      { signal: AbortSignal.timeout(1200) });
    const data = await res.json();
    return res.ok && data.app === "SwiftGrab";
  } catch (e) {
    return false;
  }
}

// --- Extension self-update (v1.6.0) -------------------------------------
// The app updater replaces the extension folder on disk; an unpacked
// extension picks that up with chrome.runtime.reload(). We compare
// our manifest version with the app version from /ping and reload
// once per app version. The once-per-version guard (stored) prevents
// a reload loop when the files on disk were NOT updated (e.g. the
// extension was loaded from a different folder than the app's).
function compareVersions(a, b) {
  const pa = String(a || "0").split(".").map((n) => parseInt(n, 10) || 0);
  const pb = String(b || "0").split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < 3; i++) {
    if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) > (pb[i] || 0) ? 1 : -1;
  }
  return 0;
}

function shouldReloadForAppVersion(ownVersion, appVersion, lastReloadFor) {
  if (!appVersion) return false;
  if (compareVersions(appVersion, ownVersion) <= 0) return false;
  return lastReloadFor !== appVersion;  // already tried: don't loop
}

let lastVersionCheckAt = 0;
async function checkExtensionUpdate(force) {
  const now = Date.now();
  if (!force && now - lastVersionCheckAt < 60 * 60 * 1000) return false;
  lastVersionCheckAt = now;
  try {
    const res = await fetch(BASE + "/ping",
      { signal: AbortSignal.timeout(1200) });
    if (!res.ok) return false;
    const data = await res.json();
    const own = chrome.runtime.getManifest().version;
    const stored = await chrome.storage.local.get(
      ["swiftgrabReloadedForAppVersion"]);
    if (!shouldReloadForAppVersion(
          own, data.version, stored.swiftgrabReloadedForAppVersion)) {
      return false;
    }
    await chrome.storage.local.set(
      { swiftgrabReloadedForAppVersion: data.version });
    notify("SwiftGrab updated to v" + data.version +
           " — refreshing the extension.");
    chrome.runtime.reload();
    return true;
  } catch (e) {
    return false;  // app not running: nothing to compare against
  }
}

// Make sure the app is running, auto-launching it if needed.
async function ensureApp() {
  if (await appUp()) return true;
  try {
    await chrome.runtime.sendNativeMessage(NATIVE_HOST, { action: "launch" });
  } catch (e) {
    return false; // native host not installed yet
  }
  for (let i = 0; i < 40; i++) {           // wait up to ~8s for /ping
    await new Promise((r) => setTimeout(r, 200));
    if (await appUp()) return true;
  }
  return false;
}

// Per-install API token (v1.5.0): fetched from the native host,
// which reads settings.json. Only this extension (pinned ID) can
// ask. Cached in memory; refreshed once on a 401.
let apiToken = "";
let tokenRetryAt = 0;
async function getToken(force) {
  if (apiToken && !force) return apiToken;
  // Old app/host without token support: don't stall every request
  // re-asking; retry at most once a minute.
  if (!force && Date.now() < tokenRetryAt) return apiToken;
  tokenRetryAt = Date.now() + 60000;
  try {
    const r = await chrome.runtime.sendNativeMessage(
      NATIVE_HOST, { action: "token" });
    if (r && r.ok && r.token) apiToken = r.token;
  } catch (e) { /* host not installed / old version */ }
  return apiToken;
}

async function authedFetch(path, options) {
  options = options || {};
  for (let attempt = 0; attempt < 2; attempt++) {
    const token = await getToken(attempt > 0);
    const res = await fetch(BASE + path, {
      ...options,
      headers: { ...(options.headers || {}),
                 "X-SwiftGrab-Token": token },
    });
    if (res.status !== 401 || attempt > 0) {
      if (res.status === 401) checkExtensionUpdate(true);
      return res;
    }
    apiToken = "";  // stale (app reinstalled): refetch and retry once
  }
}

async function sendToApp(url, type, quiet) {
  if (!url || !/^https?:\/\//i.test(url)) return { ok: false };
  if (!(await ensureApp())) {
    if (!quiet) notify("One-time setup needed: run the installer in the " +
      "host folder, then SwiftGrab launches itself.");
    return { ok: false, needsSetup: true };
  }
  try {
    const res = await authedFetch("/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, type, origin: "app" }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      if (!quiet) notify(data.error || "SwiftGrab couldn't read that link.");
      return { ok: false, error: data.error };
    }
    if (!quiet) notify(type === "video"
      ? "Video sent to SwiftGrab — pick a quality in the app."
      : "Download started in SwiftGrab.");
    return { ok: true, via: "app" };
  } catch (e) {
    if (!quiet) notify("Couldn't reach the SwiftGrab app.");
    return { ok: false };
  }
}

// Direct file → download right inside Chrome, no app needed.
async function directDownload(url, quiet) {
  try {
    await chrome.downloads.download({ url, saveAs: false });
    if (!quiet) notify("Downloading in Chrome.");
    return { ok: true, via: "chrome" };
  } catch (e) {
    // Signed/odd URLs sometimes refuse — fall back to the app engine.
    return sendToApp(url, "auto", quiet);
  }
}

// Smart route: direct files stay in Chrome; pages go to the app.
function smartSend(url, type, quiet) {
  if (type !== "video" && isDirect(url)) return directDownload(url, quiet);
  return sendToApp(url, type, quiet);
}

function notify(message) {
  chrome.notifications.create({
    type: "basic",
    iconUrl: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=",
    title: "SwiftGrab",
    message,
  });
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create("swiftgrab-version-check",
                       { periodInMinutes: 360 });  // every 6 hours
  checkExtensionUpdate(true);
  chrome.contextMenus.create({
    id: "swiftgrab-link",
    title: "Download with SwiftGrab",
    contexts: ["link"],
  });
  chrome.contextMenus.create({
    id: "swiftgrab-video",
    title: "Download video with SwiftGrab",
    contexts: ["page", "video"],
  });
});

const VIDEO_PAGE_RE =
  /(youtube\.com|youtu\.be|instagram\.com|twitter\.com|x\.com|pinterest\.|reddit\.com|vimeo\.com|tiktok\.com|facebook\.com|twitch\.tv|dailymotion\.com)/i;

// Right-click → quality dialog ON THE PAGE (content.js sheet),
// never the app window. Falls back to the app only when the page
// can't host a content script (chrome://, Web Store, PDF viewer…).
async function openPageSheet(info, tab, url) {
  if (tab && tab.id != null) {
    try {
      const opts = info.frameId != null ? { frameId: info.frameId } : {};
      const resp = await chrome.tabs.sendMessage(
        tab.id, { type: "swiftgrab-open-sheet", url }, opts);
      if (resp && resp.ok) return;
    } catch (e) { /* no content script in that frame */ }
    try {
      const resp = await chrome.tabs.sendMessage(
        tab.id, { type: "swiftgrab-open-sheet", url },
        { frameId: 0 });
      if (resp && resp.ok) return;
    } catch (e) { /* fall through to app */ }
  }
  sendToApp(url, "video", false);
}

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === "swiftgrab-link") {
    if (isDirect(info.linkUrl)) directDownload(info.linkUrl, false);
    else if (VIDEO_PAGE_RE.test(info.linkUrl || ""))
      openPageSheet(info, tab, info.linkUrl);
    else smartSend(info.linkUrl, "auto", false);
  } else if (info.menuItemId === "swiftgrab-video") {
    // Right-clicked a <video> with a direct stream? Grab it in Chrome.
    if (info.srcUrl && isDirect(info.srcUrl)) directDownload(info.srcUrl, false);
    else openPageSheet(info, tab, info.pageUrl);
  }
});

// Messages from content.js (on-video button) and popup.js.
// API proxy for content.js: the in-page sheet can't fetch 127.0.0.1
// reliably from arbitrary pages, so background (host permission)
// makes the calls. Ensures the engine is up first.
// Only these app endpoints may be proxied for content scripts
// (audit M5) — never /api/settings, /api/show, etc.
const API_ALLOWLIST = {
  "GET /api/state": true,
  "POST /api/add": true,
  "POST /api/direct-probe": true,
  "POST /api/pick": true,
  "POST /api/playlist": true,
  "POST /api/dismiss": true,
  "POST /api/action": true,
  "POST /api/open-folder": true,
};

async function apiCall(method, path, body) {
  method = (method || "GET").toUpperCase();
  path = String(path || "").split("?")[0];
  if (!API_ALLOWLIST[method + " " + path]) {
    return { ok: false, error: "endpoint not allowed" };
  }
  if (!(await ensureApp())) return { ok: false, needsSetup: true };
  try {
    const res = await authedFetch(path, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok && data.ok !== false, status: res.status, data };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return;
  // Only our own extension contexts (content/popup) may command us.
  if (!sender || sender.id !== chrome.runtime.id) return;
  if (msg.type === "swiftgrab-api") {
    apiCall(msg.method || "GET", msg.path, msg.body).then(sendResponse);
    return true;
  }
  if (msg.type === "swiftgrab-download-video") {
    // Direct stream → Chrome; page URL → app (auto-launched).
    const p = msg.direct ? directDownload(msg.url, true)
                         : sendToApp(msg.url, "video", true);
    p.then(sendResponse);
    return true;
  }
  if (msg.type === "swiftgrab-send") {
    smartSend(msg.url, msg.kind || "auto", true).then(sendResponse);
    return true;
  }
  if (msg.type === "swiftgrab-status") {
    (async () => {
      let hostInstalled = true;
      try {
        await chrome.runtime.sendNativeMessage(NATIVE_HOST, { action: "ping" });
      } catch (e) {
        hostInstalled = false;
      }
      sendResponse({ hostInstalled, appRunning: await appUp() });
    })();
    return true;
  }
  if (msg.type === "swiftgrab-open-app") {
    (async () => {
      // Launch/show the native app window via the host. Only if the
      // host is missing do we fall back to a browser tab.
      try {
        await chrome.runtime.sendNativeMessage(NATIVE_HOST,
                                               { action: "open" });
        sendResponse({ ok: true, via: "window" });
        return;
      } catch (e) { /* host not installed */ }
      const ok = await ensureApp();
      if (ok) chrome.tabs.create({ url: BASE + "/" });
      sendResponse({ ok, via: ok ? "tab" : undefined });
    })();
    return true;
  }
});

chrome.runtime.onStartup.addListener(() => checkExtensionUpdate(true));
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "swiftgrab-version-check") checkExtensionUpdate(false);
});
