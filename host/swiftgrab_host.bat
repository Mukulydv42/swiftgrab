@echo off
rem SwiftGrab native-messaging host launcher (Windows).
rem Chrome runs this; it forwards stdin/stdout to the Python host.
rem Prefer the py launcher: plain "python" may be the Microsoft
rem Store stub, which cannot run scripts.
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 "%~dp0swiftgrab_host.py" %*
) else (
  python "%~dp0swiftgrab_host.py" %*
)
