// Extension self-update logic tests (v1.6.0).
// Run: node tests/test_extension_update.js
// Loads extension/background.js in a vm with chrome.* stubs and
// exercises compareVersions / shouldReloadForAppVersion /
// checkExtensionUpdate (reload once per app version, no loop).
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

let pass = 0, fail = 0;
function check(name, cond, extra) {
  if (cond) { pass++; console.log("  ok  " + name); }
  else { fail++; console.log("FAIL  " + name + " " + (extra || "")); }
}

function loadBackground({ ownVersion, appVersion, stored }) {
  const calls = { reload: 0, notify: 0, set: [] };
  const storage = { ...(stored || {}) };
  const listener = () => ({ addListener: () => {} });
  const sandbox = {
    console, setTimeout, clearTimeout, AbortSignal, Date, Promise,
    fetch: async () => ({
      ok: true,
      json: async () => ({ app: "SwiftGrab", version: appVersion }),
    }),
    chrome: {
      runtime: {
        id: "fdgdbakgppalnmgbofebojpbbelajbfp",
        getManifest: () => ({ version: ownVersion }),
        reload: () => { calls.reload++; },
        onInstalled: listener(), onStartup: listener(),
        onMessage: listener(),
        sendNativeMessage: async () => ({ ok: true }),
      },
      alarms: { create: () => {}, onAlarm: listener() },
      contextMenus: { create: () => {}, onClicked: listener() },
      notifications: { create: () => { calls.notify++; } },
      downloads: { download: async () => 1 },
      tabs: { create: () => {} },
      storage: {
        local: {
          get: async (keys) => {
            const out = {};
            for (const k of keys) if (k in storage) out[k] = storage[k];
            return out;
          },
          set: async (obj) => {
            Object.assign(storage, obj);
            calls.set.push(obj);
          },
        },
      },
    },
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  const src = fs.readFileSync(
    path.join(__dirname, "..", "extension", "background.js"), "utf8");
  vm.runInContext(src, sandbox);
  return { sandbox, calls, storage };
}

(async () => {
  console.log("compareVersions / shouldReloadForAppVersion");
  const { sandbox } = loadBackground(
    { ownVersion: "1.6.0", appVersion: "1.6.0" });
  const cmp = sandbox.compareVersions;
  const should = sandbox.shouldReloadForAppVersion;
  check("functions exposed", typeof cmp === "function" &&
        typeof should === "function");
  check("1.6.0 > 1.5.0", cmp("1.6.0", "1.5.0") === 1);
  check("1.10.0 > 1.9.9", cmp("1.10.0", "1.9.9") === 1);
  check("equal", cmp("1.6.0", "1.6.0") === 0);
  check("app newer -> reload", should("1.5.0", "1.6.0", undefined));
  check("same version -> no reload", !should("1.6.0", "1.6.0", undefined));
  check("app older -> no reload", !should("1.6.0", "1.5.0", undefined));
  check("already reloaded for this app version -> no loop",
        !should("1.5.0", "1.6.0", "1.6.0"));
  check("newer app version again -> reload",
        should("1.5.0", "1.7.0", "1.6.0"));
  check("no app version -> no reload",
        !should("1.5.0", undefined, undefined));

  console.log("checkExtensionUpdate end-to-end (stubbed chrome)");
  let env = loadBackground({ ownVersion: "1.5.0", appVersion: "1.6.0" });
  let did = await env.sandbox.checkExtensionUpdate(true);
  check("reloads when app newer", did === true && env.calls.reload === 1);
  check("guard stored", env.storage.swiftgrabReloadedForAppVersion === "1.6.0");

  env = loadBackground({
    ownVersion: "1.5.0", appVersion: "1.6.0",
    stored: { swiftgrabReloadedForAppVersion: "1.6.0" },
  });
  did = await env.sandbox.checkExtensionUpdate(true);
  check("no reload loop when disk files unchanged",
        did === false && env.calls.reload === 0);

  env = loadBackground({ ownVersion: "1.6.0", appVersion: "1.6.0" });
  did = await env.sandbox.checkExtensionUpdate(true);
  check("up to date: no reload", did === false && env.calls.reload === 0);

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})();
