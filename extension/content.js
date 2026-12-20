// SwiftGrab content script — IDM-style floating download button on videos.
// Runs in every frame; each frame watches its own <video> elements.
(() => {
  "use strict";
  if (window.__swiftGrabInjected) return;
  window.__swiftGrabInjected = true;

  const MIN_W = 240, MIN_H = 135;      // ignore tiny / ad / preview videos
  const IDLE_MS = 2600;                // fade out after this long without hover
  let enabled = true;

  // video element -> { host, btn, label, hideTimer, stateTimer, hovering }
  const tracked = new Map();

  const CSS = `
    :host { all: initial; }
    button {
      all: unset; box-sizing: border-box; cursor: pointer;
      display: inline-flex; align-items: center; gap: 6px;
      padding: 7px 14px 7px 11px; border-radius: 999px;
      font: 600 13px/1 -apple-system, BlinkMacSystemFont, "SF Pro Text",
            "Helvetica Neue", Helvetica, Arial, sans-serif;
      letter-spacing: -0.01em; color: #fff; white-space: nowrap;
      background: rgba(0,113,227,.82);
      -webkit-backdrop-filter: blur(14px) saturate(180%);
      backdrop-filter: blur(14px) saturate(180%);
      box-shadow: 0 4px 16px rgba(0,0,0,.28), inset 0 1px 0 rgba(255,255,255,.35);
      opacity: 0; transform: translateY(-4px) scale(.96);
      pointer-events: none;
      transition: opacity .22s ease, transform .22s ease, background .15s ease;
    }
    button.show { opacity: 1; transform: none; pointer-events: auto; }
    button:hover { background: rgba(0,119,237,.94); }
    button:active { transform: scale(.97); }
    button.sent { background: rgba(48,209,88,.9); }
    button.error { background: rgba(28,28,30,.88); }
    img.logo { width:16px;height:16px;border-radius:4.5px;flex:0 0 auto;
      box-shadow:0 1px 4px rgba(0,0,0,.25); }
  `;
  const ICON = `<img class="logo" alt="" src="data:image/png;base64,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">`;

  function makeButton(video) {
    const host = document.createElement("div");
    host.setAttribute("data-swiftgrab", "1");
    host.style.cssText =
      "position:fixed;z-index:2147483647;margin:0;padding:0;border:0;" +
      "pointer-events:none;";
    const root = host.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = CSS;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.title = "Download this video with SwiftGrab";
    btn.innerHTML = ICON + "<span>Download</span>";
    root.append(style, btn);
    (document.fullscreenElement || document.body || document.documentElement)
      .appendChild(host);

    const entry = { host, btn, label: btn.querySelector("span"),
                    hideTimer: 0, stateTimer: 0, hovering: false, busy: false };
    tracked.set(video, entry);

    const wake = () => { entry.hovering = true; show(entry); };
    const sleep = () => { entry.hovering = false; scheduleHide(entry); };
    video.addEventListener("mouseenter", wake);
    video.addEventListener("mousemove", wake);
    video.addEventListener("mouseleave", sleep);
    video.addEventListener("play", () => flash(entry));
    host.addEventListener("mouseenter", wake);
    host.addEventListener("mouseleave", sleep);
    btn.addEventListener("click", (e) => {
      e.preventDefault(); e.stopPropagation();
      onClick(video, entry);
    });
    position(video, entry);
    flash(entry); // brief appearance so the button is discoverable
    return entry;
  }

  function show(entry) {
    clearTimeout(entry.hideTimer);
    entry.btn.classList.add("show");
  }
  function scheduleHide(entry) {
    clearTimeout(entry.hideTimer);
    if (entry.busy) return;
    entry.hideTimer = setTimeout(() => {
      if (!entry.hovering && !entry.busy) entry.btn.classList.remove("show");
    }, IDLE_MS);
  }
  function flash(entry) { show(entry); scheduleHide(entry); }

  function setState(entry, text, cls, revertMs) {
    entry.label.textContent = text;
    entry.btn.classList.remove("sent", "error");
    if (cls) entry.btn.classList.add(cls);
    show(entry);
    clearTimeout(entry.stateTimer);
    if (revertMs) entry.stateTimer = setTimeout(() => {
      entry.label.textContent = "Download";
      entry.btn.classList.remove("sent", "error");
      entry.busy = false;
      scheduleHide(entry);
    }, revertMs);
  }

  function pickTarget(video) {
    // Direct stream file → download inside Chrome, no app needed.
    const src = video.currentSrc || video.src || "";
    if (/^https?:\/\//i.test(src) &&
        /\.(mp4|webm|mov|m4v|mkv)(\?|#|$)/i.test(src)) {
      return { url: src, direct: true };
    }
    // Instagram feed/reels: the page URL is often just / or /reels/
    // with no post id, so probing it finds nothing. Find the
    // reel/post link wrapping or near this video first.
    if (/(^|\.)instagram\.com$/i.test(location.hostname)) {
      const link = video.closest("a[href*='/reel/'],a[href*='/p/'],a[href*='/tv/']")
        || video.parentElement?.closest?.("article")
             ?.querySelector("a[href*='/reel/'],a[href*='/p/'],a[href*='/tv/']");
      if (link && /^https?:\/\//i.test(link.href))
        return { url: link.href, direct: false };
      if (/\/(reel|p|tv)\//.test(location.pathname))
        return { url: location.href, direct: false };
    }
    // Blob/MSE player (YouTube etc.) → send the page to the app, which
    // auto-launches. Prefer the top page (watch page, pin, …).
    try {
      const top = window.top.location.href;
      if (/^https?:\/\//i.test(top)) return { url: top, direct: false };
    } catch (e) { /* cross-origin iframe */ }
    // Otherwise this frame's URL (e.g. a YouTube/Vimeo embed URL).
    return { url: location.href, direct: false };
  }

  function onClick(video, entry) {
    const target = pickTarget(video);
    if (!target.direct) { openSheet(video, target.url); return; }
    if (entry.busy) return;
    entry.busy = true;
    setState(entry, "Sending…", "", 0);
    try {
      chrome.runtime.sendMessage(
        { type: "swiftgrab-download-video", url: target.url, direct: target.direct },
        (resp) => {
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            setState(entry,
              resp && resp.needsSetup ? "Run one-time setup" : "Couldn't start",
              "error", 3400);
          } else {
            setState(entry,
              resp.via === "chrome" ? "Downloading ✓" : "Sent ✓",
              "sent", 2400);
          }
        });
    } catch (e) {
      setState(entry, "Open SwiftGrab app", "error", 3200);
    }
  }


  // ---------------------------------------------------------- sheet
  // In-page quality picker + live progress, anchored to the video.
  // All app API calls go through background.js (host permission).
  let sheet = null; // {host, root, video, poll, probeId, dlId, picked}

  const SHEET_CSS = `
    :host { all: initial; }
    * { box-sizing: border-box; margin: 0; }
    .sheet {
      width: 324px; max-width: calc(100vw - 16px);
      font: 400 13px/1.45 -apple-system, BlinkMacSystemFont, "SF Pro Text",
            "Helvetica Neue", Helvetica, Arial, sans-serif;
      color: #1d1d1f; background: rgba(250,250,252,.86);
      -webkit-backdrop-filter: blur(22px) saturate(180%);
      backdrop-filter: blur(22px) saturate(180%);
      border: .5px solid rgba(0,0,0,.12); border-radius: 16px;
      box-shadow: 0 12px 40px rgba(0,0,0,.32);
      padding: 14px 16px 16px; pointer-events: auto;
      animation: in .22s cubic-bezier(.2,.9,.3,1.2);
    }
    @keyframes in { from { opacity:0; transform: translateY(-6px) scale(.97);} }
    @media (prefers-color-scheme: dark) {
      .sheet { color:#f5f5f7; background: rgba(32,32,36,.86);
               border-color: rgba(255,255,255,.16); }
      .sub, .opt .size, .meta { color:#a1a1a6 !important; }
      .opt { border-color: rgba(255,255,255,.12) !important; }
      .opt:hover { background: rgba(255,255,255,.08) !important; }
      .track { background: rgba(255,255,255,.16) !important; }
      .ghost { background: rgba(255,255,255,.12) !important; color:#f5f5f7 !important; }
    }
    .head { display:flex; align-items:center; gap:8px; margin-bottom:2px; }
    .head img { width:20px;height:20px;border-radius:5px; }
    .head .t { font-weight:650; font-size:13.5px; letter-spacing:-.01em; flex:1;
      white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
    .x { all:unset; cursor:pointer; width:22px;height:22px; border-radius:50%;
      display:grid; place-items:center; font-size:12px; opacity:.55;
      background: rgba(120,120,128,.18); }
    .x:hover { opacity:1; }
    .sub { color:#6e6e73; font-size:12px; margin: 2px 0 10px;
      display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical;
      overflow:hidden; }
    .opts { max-height: 238px; overflow-y:auto; overflow-x:hidden; margin: 0 -4px; padding: 0 4px; }
    .opt { all:unset; cursor:pointer; display:flex; align-items:center; gap:8px;
      padding:8px 10px; border-radius:10px;
      border:.5px solid rgba(0,0,0,.08); margin-bottom:6px; }
    .opt:hover { background: rgba(0,0,0,.045); }
    .opt .lab { flex:1; font-weight:550; }
    .opt .size { color:#6e6e73; font-size:12px; }
    .opt .tick { width:16px; text-align:center; color:#0071e3; font-weight:700;
      visibility:hidden; }
    .opt.sel { border-color:#0071e3; box-shadow: inset 0 0 0 .5px #0071e3; }
    .opt.sel .tick { visibility:visible; }
    .notice { font-size:11.5px; color:#b25000; margin: 4px 0 8px; }
    .row { display:flex; gap:8px; margin-top:10px; }
    .primary { all:unset; cursor:pointer; flex:1; text-align:center;
      background:#0071e3; color:#fff; font-weight:600; padding:9px 0;
      border-radius:10px; }
    .primary:hover { background:#0077ed; }
    .primary:disabled { opacity:.45; cursor:default; }
    .ghost { all:unset; cursor:pointer; flex:1; text-align:center;
      background: rgba(120,120,128,.16); color:#1d1d1f; font-weight:550;
      padding:9px 0; border-radius:10px; }
    .spin { width:22px;height:22px; margin:14px auto 8px; border-radius:50%;
      border:2.5px solid rgba(120,120,128,.3); border-top-color:#0071e3;
      animation: sp .8s linear infinite; }
    @keyframes sp { to { transform: rotate(360deg);} }
    .center { text-align:center; padding: 6px 0 4px; }
    .track { height:6px; border-radius:3px; background: rgba(120,120,128,.22);
      overflow:hidden; margin: 10px 0 7px; }
    .fill { height:100%; width:0%; border-radius:3px; background:#0071e3;
      transition: width .45s ease; }
    .fill.done { background:#30d158; }
    .fill.ind { width:38% !important; animation: ind 1.2s ease-in-out infinite; }
    @keyframes ind { 0%{margin-left:-38%} 100%{margin-left:100%} }
    .meta { display:flex; justify-content:space-between; color:#6e6e73;
      font-size:12px; font-variant-numeric: tabular-nums; }
    .big { font-size:26px; font-weight:700; letter-spacing:-.02em; }
    .err { color:#d70015; font-size:12.5px; margin-top:6px; }
  `;

  function api(method, path, body) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(
          { type: "swiftgrab-api", method, path, body },
          (resp) => resolve(chrome.runtime.lastError
            ? { ok: false } : (resp || { ok: false })));
      } catch (e) { resolve({ ok: false }); }
    });
  }
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;",
              "'": "&#39;" }[c]));

  function closeSheet(dismissProbe) {
    if (!sheet) return;
    clearInterval(sheet.poll);
    if (dismissProbe && sheet.probeId && !sheet.picked)
      api("POST", "/api/dismiss", { probe_id: sheet.probeId });
    sheet.host.remove();
    sheet = null;
    document.removeEventListener("keydown", sheetEsc, true);
  }
  function sheetEsc(e) {
    if (e.key === "Escape") { e.stopPropagation(); closeSheet(true); }
  }

  function sheetHTML(inner, title) {
    sheet.root.querySelector(".sheet").innerHTML =
      `<div class="head">${ICON}<div class="t">${esc(title || "SwiftGrab")}</div>
       <button class="x" title="Close">✕</button></div>` + inner;
    sheet.root.querySelector(".x").addEventListener("click",
      () => closeSheet(true));
  }

  // Instagram page-context extraction. IG gates the app's yt-dlp
  // probe behind a login, and Edge/Chrome app-bound encryption
  // makes its cookies unreadable to the app — qualities never
  // loaded. But this script runs signed-in on instagram.com, so it
  // can ask IG's own API (same-origin, credentials included) for
  // the reel's direct CDN URLs and hand those to the app instead.
  function igShortcode(url) {
    const m = String(url || "").match(
      /instagram\.com\/(?:[^/]+\/)?(?:reels?|p|tv)\/([A-Za-z0-9_-]+)/i);
    return m ? m[1] : null;
  }
  function igMediaId(code) {
    const alpha =
      "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let id = 0n;
    for (const c of code) id = id * 64n + BigInt(alpha.indexOf(c));
    return id.toString();
  }
  async function igExtract(url) {
    const code = igShortcode(url);
    if (!code || !/(^|\.)instagram\.com$/i.test(location.hostname))
      return null;
    try {
      const res = await fetch(
        "https://www.instagram.com/api/v1/media/" +
          igMediaId(code) + "/info/",
        { credentials: "include",
          headers: { "X-IG-App-ID": "936619743392459",
                     "X-Requested-With": "XMLHttpRequest" },
          signal: AbortSignal.timeout(8000) });
      if (!res.ok) return null;
      const data = await res.json();
      let item = (data.items || [])[0];
      if (!item) return null;
      if (!item.video_versions && item.carousel_media)
        item = item.carousel_media.find((c) => c.video_versions) || item;
      const versions = (item.video_versions || [])
        .filter((v) => v && /^https:\/\//.test(v.url || ""))
        .sort((a, b) => (b.height || 0) - (a.height || 0));
      if (!versions.length) return null;
      const seen = new Set(), options = [];
      for (const v of versions) {
        const h = v.height || 0;
        if (seen.has(h)) continue;
        seen.add(h);
        options.push({ url: v.url, height: h,
                       label: h ? h + "p MP4" : "Best MP4" });
      }
      const caption = item.caption && item.caption.text;
      return {
        page_url: url, options,
        title: (caption || "Instagram video").split("\n")[0].slice(0, 120),
        uploader: (item.user && item.user.username) || "",
        duration: item.video_duration || null,
      };
    } catch (e) { return null; }
  }

  async function openSheet(video, url) {
    closeSheet(true);
    const host = document.createElement("div");
    host.setAttribute("data-swiftgrab-sheet", "1");
    host.style.cssText = "position:fixed;z-index:2147483647;margin:0;" +
      "padding:0;border:0;pointer-events:none;";
    const root = host.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = SHEET_CSS;
    const box = document.createElement("div");
    box.className = "sheet";
    root.append(style, box);
    (document.fullscreenElement || document.body ||
     document.documentElement).appendChild(host);
    sheet = { host, root, video, poll: 0, probeId: null, dlId: null,
              picked: false, sel: 0 };
    document.addEventListener("keydown", sheetEsc, true);
    positionSheet();
    sheetHTML(`<div class="spin"></div>
      <div class="center sub">Getting qualities…</div>`);
    // Instagram: extract direct CDN URLs from the signed-in page
    // first (fast, no cookie extraction); fall back to the app's
    // yt-dlp probe if that fails for any reason.
    let resp = null;
    const ig = await igExtract(url);
    if (!sheet) return;
    if (ig) resp = await api("POST", "/api/direct-probe", ig);
    if (!sheet) return;
    if (!resp || !resp.ok || !resp.data || !resp.data.probe_id)
      resp = await api("POST", "/api/add",
                       { url, force_video: true, origin: "page" });
    if (!sheet) return;
    if (!resp.ok || !resp.data || !resp.data.probe_id) {
      sheetHTML(`<div class="err">${resp.needsSetup
        ? "One-time setup needed — run SwiftGrab-Setup (or SETUP.bat) once, then this works by itself."
        : esc((resp.data && resp.data.error) ||
              "Couldn't reach the SwiftGrab app.")}</div>
        <div class="row"><button class="ghost" id="ok">OK</button></div>`);
      sheet.root.querySelector("#ok").addEventListener("click",
        () => closeSheet(false));
      return;
    }
    sheet.probeId = resp.data.probe_id;
    sheet.probeStartedAt = Date.now();
    sheet.poll = setInterval(pollProbe, 600);
    pollProbe();
  }

  async function pollProbe() {
    if (!sheet || sheet.picked) return;
    // Hard client timeout: never sit on "Getting qualities…" forever
    // (server probe caps at 45s; allow a little slack).
    if (sheet.probeStartedAt &&
        Date.now() - sheet.probeStartedAt > 55000) {
      clearInterval(sheet.poll);
      api("POST", "/api/dismiss", { probe_id: sheet.probeId });
      sheetHTML(`<div class="err">Timed out getting the qualities — the site took too long. Try again, or paste the link in the SwiftGrab app.</div>
        <div class="row"><button class="ghost" id="ok">OK</button></div>`);
      sheet.root.querySelector("#ok").addEventListener("click",
        () => closeSheet(false));
      return;
    }
    const resp = await api("GET", "/api/state");
    if (!sheet || sheet.picked || !resp.ok) return;
    const p = (resp.data.pending || []).find((x) => x.id === sheet.probeId);
    if (!p) return;
    if (p.status === "probing" && p.stage && p.stage !== sheet.stage) {
      sheet.stage = p.stage;
      sheetHTML(`<div class="spin"></div>
        <div class="center sub">${esc(p.stage)}</div>`);
    }
    if (p.status === "error") {
      clearInterval(sheet.poll);
      sheetHTML(`<div class="err">${esc(p.error || "Couldn't read that video.")}</div>
        <div class="row"><button class="ghost" id="ok">OK</button></div>`);
      sheet.root.querySelector("#ok").addEventListener("click",
        () => closeSheet(false));
      return;
    }
    if (p.status !== "ready" || !p.info) return;
    clearInterval(sheet.poll);
    const info = p.info;
    sheet.sel = 0;
    const opts = info.options.map((o, i) =>
      `<button class="opt${i === 0 ? " sel" : ""}" data-i="${i}">
         <span class="tick">✓</span><span class="lab">${esc(o.label)}</span>
         <span class="size">${esc(o.size_h || "")}</span></button>`).join("");
    const subs = info.subtitles || [];
    const subRow = (subs.length || info.is_playlist)
      ? `<label style="display:flex;gap:6px;align-items:center;margin:8px 0">
           <input type="checkbox" id="subs"> Subtitles (.srt)
           <select id="sub-lang">${(subs.length ? subs :
             [{lang:"en",name:"English"},{lang:"hi",name:"Hindi"}])
             .map((x) => `<option value="${esc(x.lang)}">${esc(x.name)}${x.auto ? " (auto)" : ""}</option>`).join("")}
           </select></label>` : "";
    sheetHTML(
      `<div class="sub">${esc(info.title)}${info.is_playlist
          ? " · Playlist · " + info.playlist_count + " videos" : ""}${info.uploader
          ? " · " + esc(info.uploader) : ""}${info.duration_h
          ? " · " + esc(info.duration_h) : ""}</div>
       <div class="opts">${opts}</div>${subRow}
       ${info.is_mix ? `<div class="notice">YouTube Mix detected — downloading this video only.</div>` : ""}
       ${info.playlist_available ? `<div class="row"><button class="ghost" id="playlist">⬇ Playlist — download all videos</button></div>` : ""}
       ${info.notice ? `<div class="notice">${esc(info.notice)}</div>` : ""}
       <div class="row"><button class="primary" id="go">${info.is_playlist ? "Download all" : "Download"}</button></div>`,
      "Choose quality");
    sheet.root.querySelectorAll(".opt").forEach((el) =>
      el.addEventListener("click", () => {
        sheet.sel = Number(el.dataset.i);
        sheet.root.querySelectorAll(".opt").forEach((o) =>
          o.classList.toggle("sel", o === el));
      }));
    sheet.root.querySelector("#go").addEventListener("click", startDownload);
    const plBtn = sheet.root.querySelector("#playlist");
    if (plBtn) plBtn.addEventListener("click", async () => {
      plBtn.disabled = true; plBtn.textContent = "Fetching playlist…";
      const r = await api("POST", "/api/playlist", { probe_id: sheet.probeId });
      if (!sheet) return;
      if (!r.ok || !r.data || !r.data.probe_id) {
        sheetHTML(`<div class="err">${esc((r.data && r.data.error) || "Couldn't read that playlist.")}</div>
          <div class="row"><button class="ghost" id="ok">OK</button></div>`);
        sheet.root.querySelector("#ok").addEventListener("click", () => closeSheet(false));
        return;
      }
      sheet.probeId = r.data.probe_id;
      sheet.probeStartedAt = Date.now();
      sheetHTML(`<div class="spin"></div><div class="center sub">Fetching playlist…</div>`, "Playlist");
      sheet.poll = setInterval(pollProbe, 600); pollProbe();
    });
  }

  async function startDownload() {
    if (!sheet) return;
    const btn = sheet.root.querySelector("#go");
    if (btn) { btn.disabled = true; btn.textContent = "Starting…"; }
    const subBox = sheet.root.querySelector("#subs");
    const subLang = sheet.root.querySelector("#sub-lang");
    const resp = await api("POST", "/api/pick",
      { probe_id: sheet.probeId, option: sheet.sel,
        subtitle_lang: subBox && subBox.checked && subLang
          ? subLang.value : null });
    if (!sheet) return;
    if (!resp.ok || !resp.data || !resp.data.id) {
      sheetHTML(`<div class="err">${esc((resp.data && resp.data.error) ||
        "Couldn't start that download.")}</div>
        <div class="row"><button class="ghost" id="ok">OK</button></div>`);
      sheet.root.querySelector("#ok").addEventListener("click",
        () => closeSheet(false));
      return;
    }
    sheet.picked = true;
    sheet.dlId = resp.data.id;
    sheetHTML(`<div class="spin"></div>
      <div class="center sub">Starting download…</div>`, "Downloading");
    sheet.poll = setInterval(pollDownload, 700);
    pollDownload();
  }

  async function pollDownload() {
    if (!sheet || !sheet.dlId) return;
    const resp = await api("GET", "/api/state");
    if (!sheet || !resp.ok) return;
    const d = (resp.data.downloads || []).find((x) => x.id === sheet.dlId);
    if (!d) return;
    const pct = d.progress == null ? null
      : Math.max(0, Math.min(100, Math.round(d.progress * 100)));
    if (d.status === "complete") {
      clearInterval(sheet.poll);
      sheetHTML(`<div class="center"><div class="big">Done ✓</div>
        <div class="sub">${esc(d.filename)}</div></div>
        <div class="track"><div class="fill done" style="width:100%"></div></div>
        <div class="row">
          <button class="primary" id="folder">Open folder</button>
          <button class="ghost" id="ok">Close</button></div>`, "SwiftGrab");
      sheet.root.querySelector("#folder").addEventListener("click",
        () => api("POST", "/api/open-folder", {}));
      sheet.root.querySelector("#ok").addEventListener("click",
        () => closeSheet(false));
      return;
    }
    if (d.status === "error" || d.status === "cancelled") {
      clearInterval(sheet.poll);
      sheetHTML(`<div class="sub">${esc(d.filename)}</div>
        <div class="err">${d.status === "cancelled" ? "Cancelled."
          : esc(d.error || "Download failed.")}</div>
        <div class="row"><button class="ghost" id="ok">OK</button></div>`,
        "SwiftGrab");
      sheet.root.querySelector("#ok").addEventListener("click",
        () => closeSheet(false));
      return;
    }
    const paused = d.status === "paused";
    const statusText = d.status === "merging" ? "Merging video + audio…"
      : d.status === "queued" ? "Queued…"
      : paused ? "Paused" : "Downloading";
    sheetHTML(
      `<div class="sub">${esc(d.filename)}</div>
       <div class="meta"><span>${statusText}</span>
         <span>${pct == null ? "" : pct + "%"}</span></div>
       <div class="track"><div class="fill${pct == null ? " ind" : ""}"
         style="width:${pct == null ? 38 : pct}%"></div></div>
       <div class="meta"><span>${esc(d.downloaded_h || "")}${
          d.total_h ? " of " + esc(d.total_h) : ""}</span>
         <span>${paused || !d.speed_h ? "" : esc(d.speed_h) + "/s"}${
          d.eta_h && !paused ? " · " + esc(d.eta_h) + " left" : ""}</span></div>
       ${d.notice ? `<div class="notice">${esc(d.notice)}</div>` : ""}
       <div class="row">
         <button class="ghost" id="pr">${paused ? "Resume" : "Pause"}</button>
         <button class="ghost" id="cx">Cancel</button></div>`,
      "Downloading");
    sheet.root.querySelector("#pr").addEventListener("click", async () => {
      await api("POST", "/api/action",
        { id: sheet.dlId, action: paused ? "resume" : "pause" });
      pollDownload();
    });
    sheet.root.querySelector("#cx").addEventListener("click", async () => {
      await api("POST", "/api/action",
        { id: sheet.dlId, action: "cancel" });
      pollDownload();
    });
  }

  function positionSheet() {
    if (!sheet) return;
    const fs = document.fullscreenElement;
    const parent = fs || document.body || document.documentElement;
    if (sheet.host.parentNode !== parent) parent.appendChild(sheet.host);
    const w = 324;
    if (!sheet.video) {
      // Right-click dialog: no video anchor — pin top-right.
      sheet.host.style.left = "auto";
      sheet.host.style.right = "16px";
      sheet.host.style.top = "16px";
      return;
    }
    const r = sheet.video.getBoundingClientRect();
    const left = Math.max(8, Math.min(r.right - w - 10,
                                      innerWidth - w - 8));
    sheet.host.style.left = left + "px";
    sheet.host.style.right = "auto";
    sheet.host.style.top = Math.max(8, r.top + 48) + "px";
  }

  function visibleRect(video) {
    const r = video.getBoundingClientRect();
    if (r.width < MIN_W || r.height < MIN_H) return null;
    if (r.bottom < 0 || r.right < 0 ||
        r.top > innerHeight || r.left > innerWidth) return null;
    const cs = getComputedStyle(video);
    if (cs.display === "none" || cs.visibility === "hidden" ||
        cs.opacity === "0") return null;
    return r;
  }

  function position(video, entry) {
    const r = visibleRect(video);
    if (!r || !enabled) { entry.host.style.display = "none"; return; }
    entry.host.style.display = "";
    // Keep the host inside the fullscreen element so it renders there.
    const fs = document.fullscreenElement;
    const parent = fs || document.body || document.documentElement;
    if (entry.host.parentNode !== parent) parent.appendChild(entry.host);
    entry.host.style.top = Math.max(8, r.top + 10) + "px";
    entry.host.style.left = "auto";
    entry.host.style.right =
      Math.max(8, innerWidth - r.right + 10) + "px";
  }

  function scan() {
    if (!enabled) return;
    for (const video of document.querySelectorAll("video")) {
      if (!tracked.has(video) && visibleRect(video)) makeButton(video);
    }
    for (const [video, entry] of tracked) {
      if (!video.isConnected) {
        if (sheet && sheet.video === video) closeSheet(true);
        entry.host.remove();
        tracked.delete(video);
      } else {
        position(video, entry);
      }
      if (sheet && sheet.video === video) positionSheet();
    }
  }

  function teardown() {
    closeSheet(true);
    for (const entry of tracked.values()) entry.host.remove();
    tracked.clear();
  }

  // SPA-aware detection: DOM mutations + a light periodic scan (covers
  // shadow-DOM players and size changes), reposition on scroll/resize.
  let rafQueued = false;
  const queueScan = () => {
    if (rafQueued) return;
    rafQueued = true;
    requestAnimationFrame(() => { rafQueued = false; scan(); });
  };
  new MutationObserver(queueScan)
    .observe(document.documentElement, { childList: true, subtree: true });
  setInterval(scan, 700);
  addEventListener("scroll", queueScan, { passive: true, capture: true });
  addEventListener("resize", queueScan, { passive: true });
  document.addEventListener("fullscreenchange", queueScan);
  queueScan();

  // Right-click menu (background.js) → open the quality dialog
  // right here on the page, anchored to the page's main video if
  // there is one, otherwise pinned top-right. Never the app window.
  try {
    chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
      if (!msg || msg.type !== "swiftgrab-open-sheet" || !msg.url) return;
      let video = null;
      for (const v of document.querySelectorAll("video")) {
        if (visibleRect(v)) { video = v; break; }
      }
      openSheet(video, msg.url);
      sendResponse({ ok: true });
    });
  } catch (e) { /* messaging unavailable */ }

  // Popup toggle: "Show download button on videos" (default on).
  try {
    chrome.storage.local.get({ showVideoButton: true }, (v) => {
      enabled = v.showVideoButton !== false;
      if (enabled) scan(); else teardown();
    });
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area !== "local" || !("showVideoButton" in changes)) return;
      enabled = changes.showVideoButton.newValue !== false;
      if (enabled) scan(); else teardown();
    });
  } catch (e) { /* storage unavailable — stay enabled */ }
})();
