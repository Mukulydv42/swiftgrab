# SwiftGrab — Security Audit

Date: 2026-12-18 · Scope: `app.py`, `engine.py`, `video.py`, `extension/`, `host/`, `installer/`, `SETUP.bat`, `BUILD-INSTALLER.bat` (v1.4.0). Read-only review; no code changed.

**Bottom line:** The download engines themselves (yt-dlp, ffmpeg, the segmented engine) are fine. The weak point is the local API: it trusts anything that can reach `127.0.0.1:8765`. Combined with an unsanitised filename, that trust can be turned into writing files outside the Downloads folder. Fix the top two findings and the app is in good shape for personal/friends use.

**Counts:** 0 Critical · 3 High · 6 Medium · 7 Low

---

## High

### H1. Local API has no authentication and allows any origin (CSRF / drive-by downloads)
- **Evidence:** `app.py:288` sends `Access-Control-Allow-Origin: *` on every response; `app.py:300-305` answers CORS preflight for any origin; `do_POST` (`app.py:329-368`) performs no token, Origin, or Host check before `/add`, `/api/add`, `/api/pick`, `/api/action`, `/api/settings`, `/api/open-folder`, `/api/show`. `_body()` (`app.py:295-297`) parses JSON regardless of `Content-Type`, so a cross-origin "simple request" (`text/plain`, no preflight) is accepted.
- **Exploit:** Any website the user visits while the engine runs (it auto-starts at login and hides in the tray) can try to POST to `http://127.0.0.1:8765/add` to start downloads, change the download folder via `/api/settings`, cancel/remove downloads, or pop open Explorer via `/api/open-folder` — no click needed. Modern Chrome's Private Network Access checks may block some public→localhost fetches, but that is the browser saving you, not the app: other browsers, older versions, local-network pages, DNS-rebinding (no Host-header validation), and any local process all bypass it.
- **Fix:** Generate a random per-install token, store it in settings, require it (header `X-SwiftGrab-Token`) on every POST and on `/api/state`; have the extension fetch it via native messaging (the host reads the settings file) instead of hard-coding. Drop `Access-Control-Allow-Origin: *` (the extension uses host permissions and doesn't need CORS; the app window is same-origin). Validate `Host` is `127.0.0.1:8765`/`localhost:8765` to kill DNS rebinding.

### H2. Path traversal via download filename — write outside Downloads
- **Evidence:** `engine.py:118-120` — `self.filename = filename or filename_from_url(url)` then `os.path.join(dest_dir, self.filename)` with no sanitisation of the caller-supplied `filename` (accepted from `/add`, `app.py:342`). Worse, `filename_from_url` (`engine.py:68-71`) takes `os.path.basename` **before** `unquote`, so a URL ending in `..%2f..%2f..%2fStartup%2fevil.bat` decodes to `../../../Startup/evil.bat` after the basename check. `.part` files, the `.mdm.json` state file, and the merged final file all follow the escaped path (`engine.py:121, 240, 335-348`). `_merge` only avoids overwriting via `unique_path`; it happily creates new files anywhere the user can write.
- **Exploit:** A malicious link (pasted, sent via the extension context menu, or POSTed per H1) writes an attacker-controlled file into e.g. the Windows Startup folder → code execution at next login. Even without H1, "download this file" links from untrusted sites are exactly this app's job.
- **Fix:** One `safe_filename()` used everywhere: `unquote` first, then strip both `/` and `\` path components, reject `..`, leading dots, trailing dots/spaces, Windows reserved names (CON, PRN, AUX, NUL, COM1…), cap length. After joining, assert `os.path.commonpath([dest_dir, dest_path]) == dest_dir`. Apply the same to the Content-Disposition path (`engine.py:210-217`, currently basename-only — backslashes survive on POSIX) and video titles (`video.py:436`, mostly OK).

### H3. Arbitrary download directory + unrestricted target URLs (SSRF / write-anywhere)
- **Evidence:** `/api/settings` accepts any `download_dir` and creates it (`app.py:200-203`); `/add` and `/api/add` accept any `http(s)://` URL including `127.0.0.1`, LAN addresses, and router admin pages (`app.py:338, 345`); `engine.py` fetches with redirects and saves the body to disk. yt-dlp probing (`video.py:328-341`) likewise fetches arbitrary internal URLs.
- **Exploit:** Chained with H1: a web page sets the download folder to Startup, then adds a payload URL — persistence without needing H2. Alone: the app can be used to probe/download from internal services (SSRF) and drop the responses on disk.
- **Fix:** H1's token largely closes this. Additionally: block URL hosts that resolve to loopback/private/link-local ranges for downloads and probes (allow an explicit settings override), and require the download dir change to come from the app UI only (token + same-origin).

---

## Medium

### M1. Download history and settings readable cross-origin
- **Evidence:** `GET /api/state` (`app.py:322-323`) returns every download's URL, filename, status, plus settings incl. the download folder path — with `Access-Control-Allow-Origin: *`, so any site that can reach localhost can *read* it, not just write.
- **Exploit:** A visited page silently learns what you've been downloading (URLs are often sensitive) and your folder layout.
- **Fix:** Same token + CORS removal as H1.

### M2. Browser cookies used by default, for any site that 403s
- **Evidence:** `video.py:189, 285-292` — on an anti-bot/403 error, retries with `cookiesfrombrowser` for Edge→Chrome→Brave→Firefox, default setting `auto` (`app.py:81`). yt-dlp loads the browser's whole cookie store and sends matching-domain cookies to the target site.
- **Exploit:** Mostly by design and disclosed in the UI, but: a download triggered for an attacker site (H1, or a pasted link) that returns 403 causes your cookies *for that domain* to be sent from the app — if you're logged into that domain, the request is authenticated as you. Cookies never go anywhere except the target site itself, and nothing is stored by SwiftGrab.
- **Fix:** Keep, but scope it: only auto-retry with cookies for a small allowlist of known video hosts (YouTube etc.), or ask once per site. Never cookie-retry a URL that arrived via the unauthenticated API (moot after H1).

### M3. Shell command injection via download folder (macOS/Linux)
- **Evidence:** `app.py:228-230` — `os.system(f'open "{folder}"')` / `xdg-open`. A folder path containing `"` or `$(...)` breaks out. Folder is settable via `/api/settings` (H1/H3). Windows path uses `os.startfile` and is safe.
- **Fix:** `subprocess.run(["open", folder])` / `["xdg-open", folder]` — list form, no shell.

### M4. No update mechanism; unpinned dependencies; ffmpeg fetched without checksum
- **Evidence:** No self-update anywhere. The frozen installer bundles whatever yt-dlp was current at build time (`installer/swiftgrab.spec:188`) — yt-dlp needs frequent updates for both site breakage and security fixes, and friends' installs will silently age. `SETUP.bat`/`BUILD-INSTALLER.bat` run `pip install --upgrade yt-dlp pyinstaller pywebview pystray pillow` unpinned and unhashed. `BUILD-INSTALLER.bat` downloads `ffmpeg-release-essentials.zip` from gyan.dev over HTTPS but verifies no checksum/signature before bundling it into the installer friends run.
- **Exploit:** A compromised/mirrored ffmpeg zip or a bad PyPI release flows straight into `SwiftGrab-Setup.exe`. Stale yt-dlp = unpatched parser bugs against hostile sites.
- **Fix:** Pin versions in the build, verify the ffmpeg zip against gyan.dev's published SHA-256, and add at minimum an in-app "yt-dlp is X months old — re-run setup / rebuild" nudge; ideally a signed update check.

### M5. Extension permissions are broad (by design, but worth trimming)
- **Evidence:** `extension/manifest.json` — content script on `<all_urls>`, all frames; permissions `downloads`, `nativeMessaging`, `notifications`, `storage`, `activeTab`, `contextMenus`. Host permission is correctly limited to `http://127.0.0.1:8765/*`, and there is no `externally_connectable`, so web pages cannot message the extension. `background.js:122-127` proxies arbitrary `method`+`path` from content-script messages to the local API with no allowlist and no sender check.
- **Exploit:** No direct web-page attack today. The risk is blast radius: if the extension were ever compromised or a content-script bug appeared, `<all_urls>` + `downloads` + native messaging is full control of downloads and app launch. The arbitrary-path proxy means any future content-script flaw reaches `/api/settings` too.
- **Fix:** Allowlist proxied paths in `background.js` (`/api/add`, `/api/state`, `/api/pick`, `/api/dismiss`, `/api/action`, `/api/open-folder`); check `sender.id === chrome.runtime.id`. Keep `<all_urls>` (the on-video button needs it) but note it in the store/friends description.

### M6. No size/queue limits — disk-fill and thread exhaustion
- **Evidence:** No maximum file size, no cap on queued downloads or pending probes; each probe spawns a thread (`app.py:156-166`), each download up to 32 segment threads (`app.py:205`). `_body()` trusts `Content-Length` with no cap (`app.py:296`).
- **Exploit:** Via H1 (or a malicious "download" link): queue many multi-GB files and fill the disk; or POST a huge body to balloon memory.
- **Fix:** Cap request body (e.g. 64 KB), cap pending probes/queue length, optional max file size setting, check free disk space before starting.

---

## Low

- **L1. Unsigned installer.** `installer/swiftgrab.iss:45-46` acknowledges SmartScreen warnings; friends are trained to click "Run anyway", which also trains them for malware. Code-signing cert is the fix; until then, publish the installer's SHA-256 alongside it.
- **L2. Auto-start defaults.** Installer startup task is checked by default (`swiftgrab.iss:52`, disclosed in wizard); `SETUP.bat` step 5 creates the Startup entry without asking (announced in its intro list). An always-on unauthenticated local server (H1) makes this matter more. Default-off or explicit opt-in preferred.
- **L3. Native host message length unchecked.** `host/swiftgrab_host.py:87-92` reads a 4-byte length and allocates accordingly; only the pinned extension can talk to it (allowed_origins is correctly a single ID in `SETUP.bat`, `host/install-windows.bat`, `swiftgrab.iss:106`), so impact is self-DoS. Cap at e.g. 1 MB anyway. Host actions are properly allowlisted (`launch`/`open`/`ping`, no message-supplied arguments, list-form `Popen`, no shell — `swiftgrab_host.py:37-59`).
- **L4. yt-dlp output-template injection via video title.** `video.py:546` builds `outtmpl` from the sanitised title; a title containing `%(field)s` is interpreted by yt-dlp as a template field. Separators are already stripped (`video.py:436`), so worst case is a weird filename, but escape `%` → `%%` in the stem.
- **L5. Resume state file trusts on-disk JSON.** `engine.py:259-278` uses `state["segments"][i]["index"]` directly in part-file paths; a planted `.mdm.json` next to a download target could steer part-file writes/deletes. Requires already writing to the download folder. Validate index is a small int and URL matches (URL check already present).
- **L6. Symlink following on merge.** `_merge` (`engine.py:335-348`) writes through a pre-existing symlink at the destination path. Local-planting required; use `O_NOFOLLOW`-style checks or refuse symlinked destinations if hardening.
- **L7. Short IDs.** Probe/download IDs are 8 hex chars (`app.py:144`, `engine.py:114`) — guessable in principle, but only reachable by someone who can already call the API; moot after H1's token. `video.py:433` uses `os.urandom` (good); use `secrets` everywhere for consistency.

---

## Already done right

- **Binds loopback only** — `ThreadingHTTPServer(("127.0.0.1", PORT))` (`app.py:489`); nothing is exposed to the LAN/Wi-Fi.
- **No telemetry, no accounts, no secrets** in code or settings; the only outbound traffic is to the sites the user downloads from. The `key` in `manifest.json` is the extension's *public* key (pins the ID), not a secret.
- **TLS verification on** everywhere (urllib/yt-dlp defaults; no `nocheckcertificate`).
- **No shell anywhere near URLs/titles:** yt-dlp is used as a library with an options dict (`video.py:542-567`) — no CLI, so no `--exec`-style option injection from a crafted URL; format selectors are built internally from heights only (`video.py:386-397`); ffmpeg is invoked by yt-dlp, never via a hand-built command string. The one `os.system` is M3.
- **Native messaging locked down:** single pinned extension ID in `allowed_origins` in all three registration paths; host accepts only three fixed actions and takes no paths/args from messages.
- **Installer is per-user, no admin:** `PrivilegesRequired=lowest`, installs to `%LOCALAPPDATA%`, registry writes are HKCU-only with `uninsdeletekey` cleanup (`swiftgrab.iss:32-35, 73-79`); SETUP/BUILD use winget with exact package IDs and `--scope user`.
- **Extension hygiene:** MV3, host permission scoped to localhost only, no `externally_connectable`, no remote code, page URL/video src only read on user click; sheet/UI escape all interpolated strings (`content.js` `esc()`, `ui.html:449`).
- **Cookie handling is honest:** retry only after an anti-bot block, UI notice names the browser used, `off` setting exists, cookies are never stored or sent anywhere except the target site.
- **Overwrite protection:** `unique_path` prevents clobbering existing files on merge; settings values (segments, concurrency, cookie browser) are clamped/allowlisted (`app.py:200-212`).
- **UPX disabled** in the PyInstaller spec to avoid AV-heuristic false positives (`swiftgrab.spec:223`).

## Recommended fix order

1. **H2** filename sanitisation (small, self-contained, closes the worst outcome).
2. **H1 + M1** token auth + CORS removal + Host check (closes drive-by downloads, settings changes, history leak).
3. **H3** private-IP URL block; **M3** subprocess list form; **M6** body/queue caps.
4. **M2** cookie-retry allowlist; **M5** background path allowlist.
5. **M4/L1/L2** supply-chain and installer polish before sharing more widely.

---

## Fix status — v1.5.0 (2026-12-18)

All findings addressed except L1/L2 (documented, see below).
Regression suite: `tests/test_security.py` — 67 checks, all passing
(traversal payloads, unauthenticated/wrong-token/cross-origin/
rebinding-Host/text-plain requests rejected, authed flow end-to-end
against a local server, private URLs blocked, normal segmented
download byte-identical).

| ID | Status | What changed |
|---|---|---|
| H1 | ✅ Fixed | Per-install token (`settings.json` `api_token`, `secrets.token_urlsafe(32)`) required on every POST + `/api/state`, constant-time compare. UI gets it same-origin (injected into `ui.html`); extension gets it via new native-host `token` action (host reads settings.json; only pinned extension ID can ask). Wildcard CORS removed (no ACAO at all, OPTIONS → 405), loopback `Host` validation, `application/json` required, cross-site `Origin` rejected. Same gate applied to legacy `app_tkinter.py`. |
| H2 | ✅ Fixed | `engine.safe_filename()`: repeated percent-decode first, strip `/`+`\` components, control/illegal chars, leading/trailing dots/spaces, Windows reserved names, 180-char cap. `safe_join()` asserts `commonpath` inside dest. Applied to URL names, caller filenames, Content-Disposition (incl. RFC 5987), video titles. |
| H3 | ✅ Fixed | `engine.validate_public_url()`: blocks loopback/private/link-local/reserved/CGNAT (incl. inet_aton forms `2130706433`, `0x7f000001`), localhost/.local/.internal, embedded credentials; DNS resolution checked; every engine redirect re-validated. Explicit opt-in: Settings → "Allow local-network downloads" (`allow_private_urls`). Download dir validated: no drive roots, Windows/system/Startup folders rejected. Residual: DNS TOCTOU between check and connect, and yt-dlp's internal redirects are not re-validated (initial URL is). |
| M1 | ✅ Fixed | `/api/state` token-gated; no CORS. Token never appears in state/settings responses. |
| M2 | ✅ Fixed | Cookie retry scoped to allowlist of major video hosts (YouTube, Vimeo, Instagram, Facebook, TikTok, X, Pinterest, …) with exact/subdomain match; lookalikes denied. |
| M3 | ✅ Fixed | `os.system` → `subprocess.Popen` list form in `app.py` and `app_tkinter.py`. |
| M4 | ✅ Mostly | Deps pinned exactly in `requirements.txt`, `SETUP.bat`, `BUILD-INSTALLER.bat` (yt-dlp 2025.02.19, PyInstaller 6.11.1, pywebview 5.3.2, pystray 0.19.5, Pillow 11.1.0). ffmpeg zip verified against gyan.dev `.sha256` before bundling (mismatch aborts build); winget copy path relies on winget's own hash verification. In-app nudge when bundled yt-dlp >6 months old. No self-update mechanism (deferred — signed updates are their own project; re-run SETUP / rebuild to update). |
| M5 | ✅ Fixed | `background.js` proxy allowlist (6 method+path pairs; `/api/settings` etc. unreachable from content scripts) + `sender.id` check. `<all_urls>` kept (on-video button needs it); `storage`/`activeTab` verified in use (toggle, popup tab URL) and kept. |
| M6 | ✅ Fixed | 64 KB request-body cap (413), queue cap 100, pending-probe cap 10, segments clamped ≤32, free-disk-space check before download starts. |
| L1 | 📄 Documented | Installer still unsigned (needs a paid code-signing cert). Mitigation shipped: `BUILD-INSTALLER.bat` writes `SwiftGrab-Setup.exe.sha256`; README tells users to share/verify the hash. |
| L2 | 📄 Documented | Auto-start remains default-on in installer/SETUP (disclosed in both; startup task is uncheckable in the wizard, Startup entry deletable). Risk is much lower now that the always-on API is authenticated. |
| L3 | ✅ Fixed | Native-host messages capped at 1 MB. |
| L4 | ✅ Fixed | `%` → `%%` escaped in yt-dlp outtmpl stem. |
| L5 | ✅ Fixed | Resume-state validated: segment count/index/range/type checks before use; symlinked part files ignored/removed. |
| L6 | ✅ Fixed | `unique_path` uses `lexists` (never writes through a symlink, incl. broken ones); part-file symlinks removed before writing. |
| L7 | ✅ Fixed | IDs are `secrets.token_hex(8)` (16 hex chars) for downloads, probes, videos. |

**Upgrade note:** v1.4.0 extension + v1.5.0 app will 401 — reload/
re-load the extension after updating the app. v1.5.0 extension +
v1.4.0 app still works (token header ignored by the old app).

## Updater threat model — v1.6.0 (2026-12-18)

M4's deferred self-update shipped in v1.6.0 (`updater.py`,
Settings → Updates). Threat model and mitigations:

- **Trust anchor is the manifest URL the user sets** (empty by
  default = idle, nothing fetched). Whoever controls that URL
  controls updates: the SHA-256 in the manifest proves the
  package matches the manifest, not that the publisher is
  honest. This is the same trust as downloading the installer
  from that source. Mitigation: user-chosen source only, README
  says point it at your own releases; no default third-party URL.
  (Code-signing / signed manifests remain future work, cf. L1.)
- **Transport:** HTTPS only for manifest + package (http allowed
  only for localhost testing); every redirect hop re-validated
  (no https→http downgrade; GitHub→S3 https redirects pass);
  credential-bearing URLs refused; TLS verification is urllib
  default. Manifest cap 256 KB, package cap 500 MB, extracted
  cap 1 GB, file-count cap.
- **Integrity:** package streamed while hashing; SHA-256
  mismatch = refused and deleted. Manifest/package version must
  agree and be newer than installed (no silent downgrade;
  `min_version` can force a full-setup step). Local-zip installs
  have no manifest hash — the computed hash is audit-logged and
  the user picked the file themselves.
- **Blast radius:** extraction is zip-slip protected (`..`,
  absolute, drive-letter, backslash entries refused) and
  restricted to an allowlist of known app/extension paths.
  `settings.json` (API token), downloads, backups and
  `update.log` are not allowlisted and cannot be overwritten;
  settings are also snapshotted/restored around apply. Nothing
  from the package is executed during update — files are
  replaced (running exe renamed aside on Windows), then the app
  restarts itself. Update endpoints sit behind the same token
  gate as the rest of the API; the extension proxy allowlist
  (M5) does not include them.
- **Recovery:** pre-update files backed up to
  `.backup-<version>-<timestamp>/`; apply failure auto-rolls
  back; Settings offers manual rollback. All events appended
  to `update.log` (token never logged). Apply is refused while
  downloads are active.
- **Extension self-reload:** extension compares its version to
  `/ping` (startup, 6-hourly alarm, after 401) and calls
  `chrome.runtime.reload()` at most once per app version
  (guard in `chrome.storage.local`), so stale on-disk files
  cannot cause a reload loop.
- **Residuals:** a compromised manifest host = compromised
  update (see trust anchor); frozen installs need
  `--include-exe` packages to update the exe itself (app warns
  on extension-only packages); DNS TOCTOU note from H3 applies
  to update hosts as to any HTTPS fetch, mitigated by TLS.

Tests: `tests/test_updater.py` (58 checks: manifest/version,
hash refusal, redirect downgrade, zip-slip, allowlist, apply
preserving settings/token, rollback, release build, API gating)
+ `tests/test_extension_update.js` (14 checks) + a localhost
end-to-end check→download→apply→restart run. `test_security.py`
still 67/67.
