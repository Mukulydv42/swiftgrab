# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for SwiftGrab (Windows).

Builds two one-file executables into dist/:
  SwiftGrab.exe       the app (app.py + engine.py + video.py + ui.html
                   + yt-dlp bundled, no console window)
  swiftgrab_host.exe  the native-messaging host Chrome launches to
                   auto-start the app (host/swiftgrab_host.py)

Easiest: double-click BUILD-INSTALLER.bat in the package root - it
does this plus ffmpeg, Inno Setup, and the final SwiftGrab-Setup.exe.
Manually, from the package root on a Windows machine:
    py -m pip install pyinstaller yt-dlp
    py -m PyInstaller installer/swiftgrab.spec --noconfirm

Notes:
- All paths are anchored on SPECPATH (this file's folder) so the
  build works no matter which directory PyInstaller is run from.
- app.py loads ui.html from os.path.dirname(__file__); in a one-file
  build that is PyInstaller's extraction dir, so ui.html is added as
  a data file at the bundle root ('.') and the logo under assets/.
  Settings go next to SwiftGrab.exe instead (see app.py).
- yt-dlp is imported lazily in video.py and ships many extractor
  modules, so collect_all is required, not just hiddenimports.
- ffmpeg is NOT frozen into the exe (licensing/size). It is REQUIRED
  for full quality: HD sites serve video/audio separately and ffmpeg
  merges them. BUILD-INSTALLER.bat downloads ffmpeg.exe (+ffprobe)
  into the package root and swiftgrab.iss installs them next to
  SwiftGrab.exe, where video.py looks first. Without ffmpeg downloads
  still work but fall back to combined formats with a notice.
"""
import os

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.dirname(os.path.abspath(SPECPATH))  # package root


def p(*parts):
    return os.path.join(ROOT, *parts)


ytdlp_datas, ytdlp_binaries, ytdlp_hidden = collect_all("yt_dlp")
# Native app window (WebView2) + tray. Both optional at runtime
# (app falls back to a browser tab), but bundle them for the real
# IDM-style app experience.
extra_datas, extra_binaries, extra_hidden = [], [], []
for _pkg in ("webview", "pystray", "PIL"):
    try:
        _d, _b, _h = collect_all(_pkg)
        extra_datas += _d; extra_binaries += _b; extra_hidden += _h
    except Exception:
        pass  # BUILD-INSTALLER.bat installs them; missing = fallback

app_analysis = Analysis(
    [p("app.py")],
    pathex=[ROOT],
    binaries=ytdlp_binaries + extra_binaries,
    datas=[(p("ui.html"), "."), (p("assets", "logo.png"), "assets")]
    + ytdlp_datas + extra_datas,
    hiddenimports=ytdlp_hidden + extra_hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],  # app_tkinter.py is not part of the exe
    noarchive=False,
)
app_pyz = PYZ(app_analysis.pure)
app_exe = EXE(
    app_pyz,
    app_analysis.scripts,
    app_analysis.binaries,
    app_analysis.datas,
    [],
    name="SwiftGrab",
    icon=p("assets", "logo.ico"),
    debug=False,
    strip=False,
    upx=False,  # UPX often trips antivirus heuristics; skip it
    console=False,  # background engine: no console window
    disable_windowed_traceback=False,
)

host_analysis = Analysis(
    [p("host", "swiftgrab_host.py")],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)
host_pyz = PYZ(host_analysis.pure)
host_exe = EXE(
    host_pyz,
    host_analysis.scripts,
    host_analysis.binaries,
    host_analysis.datas,
    [],
    name="swiftgrab_host",
    icon=p("assets", "logo.ico"),
    debug=False,
    strip=False,
    upx=False,
    console=True,  # native messaging speaks over stdin/stdout
    disable_windowed_traceback=False,
)
