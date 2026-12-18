@echo off
rem SwiftGrab - build an update release (zip + manifest.json).
rem Usage: MAKE-RELEASE.bat --notes "What changed" --base-url https://github.com/YOU/swiftgrab/releases/download/v1.6.0
rem Add --include-exe (after BUILD-INSTALLER.bat) so installed
rem SwiftGrab.exe copies update the app itself, not just extension files.
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 MAKE-RELEASE.py %*
) else (
  python MAKE-RELEASE.py %*
)
if errorlevel 1 (
  echo.
  echo MAKE-RELEASE failed - see the message above.
  pause
  exit /b 1
)
echo.
echo Upload release\swiftgrab-update-*.zip AND release\manifest.json
echo to the same GitHub release / HTTPS host, then point
echo Settings -^> Update source at the manifest URL (once per install).
pause
