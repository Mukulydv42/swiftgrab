// SwiftGrab popup — extension-first. Direct files download in Chrome;
// page videos auto-launch the app in the background. Never blocks.
"use strict";

const $ = (s) => document.querySelector(s);
let pageUrl = "";

function setMsg(text, kind) {
  const m = $("#msg");
  m.innerHTML = text;
  m.className = "msg" + (kind ? " " + kind : "");
}

function refreshButtons() {
  $("#download-page").disabled = !/^https?:\/\//i.test(pageUrl);
  $("#download-url").disabled = !$("#url").value.trim();
}

function sendViaBackground(url, kind) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(
      { type: "swiftgrab-send", url, kind },
      (resp) => resolve(chrome.runtime.lastError ? { ok: false } : resp));
  });
}

async function send(url, kind) {
  if (!/^https?:\/\//i.test(url)) {
    setMsg("Paste a full http:// or https:// link.", "err");
    return;
  }
  setMsg(kind === "video" ? "Getting the video…" : "Starting download…");
  const resp = await sendViaBackground(url, kind);
  if (resp && resp.ok) {
    setMsg(resp.via === "chrome"
      ? "Downloading in Chrome ✓"
      : "Sent — pick a quality on the video, or in the SwiftGrab app.", "ok");
    if (kind !== "video") $("#url").value = "";
  } else if (resp && resp.needsSetup) {
    setMsg("One-time setup: run the installer in the <code>host</code> " +
           "folder once, then this launches itself.", "err");
  } else {
    setMsg("Couldn't start that download. Try again.", "err");
  }
  refreshButtons();
}

$("#download-page").addEventListener("click", () => send(pageUrl, "video"));
$("#download-url").addEventListener("click", () =>
  send($("#url").value.trim(), "auto"));
$("#url").addEventListener("input", refreshButtons);
$("#url").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !$("#download-url").disabled)
    send($("#url").value.trim(), "auto");
});
$("#open-app").addEventListener("click", async () => {
  setMsg("Opening SwiftGrab…");
  const resp = await new Promise((resolve) => {
    chrome.runtime.sendMessage({ type: "swiftgrab-open-app" },
      (r) => resolve(chrome.runtime.lastError ? { ok: false } : r));
  });
  setMsg(resp && resp.ok ? "" :
    "One-time setup: run the installer in the <code>host</code> folder once.",
    resp && resp.ok ? "" : "err");
});

chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
  const tab = tabs && tabs[0];
  if (tab && /^https?:\/\//i.test(tab.url || "")) {
    pageUrl = tab.url;
    $("#page-title").textContent = tab.title || "This page";
    $("#page-url").textContent = tab.url;
    $("#page-card").hidden = false;
  }
  refreshButtons();
});

// Status: always Ready. Only hint if the one-time host setup is missing
// (direct downloads still work without it).
chrome.runtime.sendMessage({ type: "swiftgrab-status" }, (resp) => {
  const ok = !chrome.runtime.lastError && resp && resp.hostInstalled;
  $("#dot").className = "dot on";
  $("#status-text").textContent = "Ready";
  if (!ok) {
    setMsg("Tip: run the one-time installer in the <code>host</code> " +
           "folder so video pages work without opening the app.");
  }
});
refreshButtons();

// On-video button toggle (content.js reads the same key; default on).
const toggle = $("#show-video-button");
chrome.storage.local.get({ showVideoButton: true }, (v) => {
  toggle.checked = v.showVideoButton !== false;
});
toggle.addEventListener("change", () => {
  chrome.storage.local.set({ showVideoButton: toggle.checked });
});
