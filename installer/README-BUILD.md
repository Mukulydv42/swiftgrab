# Building SwiftGrab-Setup.exe (the real Windows installer)

**Honest status:** this `.exe` cannot be built or tested from the Linux
machine SwiftGrab was developed on — PyInstaller does not cross-compile
to Windows. Everything needed is in this folder; the build below runs
on any Windows 10/11 PC in about 10 minutes, most of it waiting.

**Easiest: double-click `BUILD-INSTALLER.bat` in the package root.**
It does every step below unattended (Python, build tools incl.
pywebview/pystray for the native app window + tray, ffmpeg download,
PyInstaller, Inno Setup via winget, compile), logs to
`build-log.txt`, and ends by opening Explorer on
`installer\Output\SwiftGrab-Setup.exe` — the single file to share.

Until then, `SETUP.bat` in the package root is the one-click path: it
installs Python (via winget) if needed, installs yt-dlp, registers the
auto-launch host, adds the Startup entry, starts and verifies the
engine, and opens a guide page for the one step Chrome reserves for
the user (Load unpacked). The `.exe` removes the Python/winget
dependency entirely by bundling everything.

## Build steps (Windows)

```bat
:: 1. Get the code and Python 3.12 (tick "Add python.exe to PATH")
::    https://www.python.org/downloads/

:: 2. Install build tools
py -m pip install --upgrade pyinstaller yt-dlp pywebview pystray pillow

:: 3. Freeze the app + host  (run from the package root)
py -m PyInstaller installer\swiftgrab.spec --noconfirm
::    -> dist\SwiftGrab.exe, dist\swiftgrab_host.exe

:: 4. Smoke-test the frozen app before packaging
dist\SwiftGrab.exe --no-open
::    then open http://127.0.0.1:8765 and check the UI loads,
::    and probe a video URL to confirm yt-dlp works frozen.

:: 5. Install Inno Setup 6: https://jrsoftware.org/isinfo.php
:: 6. Compile the installer
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\swiftgrab.iss
::    -> installer\Output\SwiftGrab-Setup.exe
```

## What the installer does

- Per-user install to `%LOCALAPPDATA%\Programs\SwiftGrab` — **no admin
  rights, no Python needed** on the target machine.
- Registers the native-messaging host under
  `HKCU\Software\{Google\Chrome,Microsoft\Edge,BraveSoftware\Brave-Browser}\NativeMessagingHosts\com.swiftgrab.host`,
  pointing at a generated `host\com.swiftgrab.host.json` whose
  `allowed_origins` is the pinned extension ID
  `fdgdbakgppalnmgbofebojpbbelajbfp`.
- Optional Startup shortcut (`SwiftGrab.exe --no-open`), Start-menu entry,
  desktop shortcut. `SwiftGrab.exe` opens a native app window
  (pywebview/WebView2, tray icon, close = hide to tray); the
  extension popup's "Open SwiftGrab app" reveals the same window.
- Starts the engine and opens `setup-guide.html` (generated with the
  real extension path) for the Load-unpacked step.
- Uninstaller removes the registry keys and shortcuts.

## Known gaps / decisions

- **Unsigned:** SmartScreen warns on first run ("More info" → "Run
  anyway"). Removing that needs a code-signing certificate.
- **ffmpeg must ship with the installer.** Separate video+audio
  streams (all YouTube HD) need ffmpeg to merge into one MP4; a real
  user hit exactly this failure when it was missing. Before compiling,
  put a static `ffmpeg.exe` in the package root (e.g.
  `winget install Gyan.FFmpeg`, then copy `ffmpeg.exe` out of
  `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\`).
  `swiftgrab.iss` installs it next to `SwiftGrab.exe`
  (`skipifsourcedoesntexist`, so the build still works without it),
  and `video.py` looks next to the exe first, then PATH, then the
  winget folder. Without it, downloads fall back to combined formats
  with a plain-language notice — never a raw merge error. Check
  ffmpeg's license (LGPL/GPL depending on build) before redistributing.
- **Extension still loads unpacked.** Publishing to the Chrome Web
  Store would make that step one click too, but downloaders that
  fetch from YouTube are routinely rejected there; Load unpacked with
  the pinned ID is the pragmatic route.
- **Antivirus false positives** are common for unsigned PyInstaller
  one-file builds. UPX is disabled in the spec to reduce them;
  code-signing is the real fix.
- Version bumps: update `MyAppVersion` in `swiftgrab.iss` and `version`
  in `extension/manifest.json` together.
