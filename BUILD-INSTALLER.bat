@echo off
rem ============================================================
rem  SwiftGrab - build the shareable installer (Windows only)
rem  Double-click this file. It builds ONE file you can send to
rem  friends:  installer\Output\SwiftGrab-Setup.exe
rem  They run it -> SwiftGrab app on their PC (Start Menu + desktop,
rem  native window, tray) + a guide to add the browser extension.
rem  No Python needed on their side. Safe to re-run.
rem  Everything is logged to build-log.txt next to this file.
rem ============================================================
setlocal EnableExtensions
title SwiftGrab - Build Installer
cd /d "%~dp0"
set "ROOT=%~dp0"
set "LOG=%ROOT%build-log.txt"
set "STEP=starting"
set "PYEXE="
set "ISCC="

echo SwiftGrab installer build - %DATE% %TIME% > "%LOG%"
echo.
echo  ============================================
echo   SwiftGrab - Build Installer
echo   Makes installer\Output\SwiftGrab-Setup.exe
echo   (the single file you share with friends)
echo  ============================================
echo.
echo  First build downloads a few things and can take
echo  several minutes. Later builds are much faster.
echo.

rem ------------------------------------------------------------
set "STEP=[1/6] Python"
echo [1/6] Checking for Python...
call :find_python
if defined PYEXE goto :python_ok
echo       Python not found. Installing with winget...
where winget >nul 2>nul
if errorlevel 1 goto :fail
winget install --exact --id Python.Python.3.12 --silent --scope user --accept-package-agreements --accept-source-agreements --override "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_pip=1" >> "%LOG%" 2>&1
call :find_python
if defined PYEXE goto :python_ok
winget install --exact --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements >> "%LOG%" 2>&1
call :find_python
if not defined PYEXE goto :fail
:python_ok
echo       OK: %PYEXE%
echo Python: %PYEXE% >> "%LOG%"

rem ------------------------------------------------------------
set "STEP=[2/6] Build tools (PyInstaller, yt-dlp, pywebview, pystray)"
echo [2/6] Installing build tools...
"%PYEXE%" -m ensurepip --upgrade >> "%LOG%" 2>&1
"%PYEXE%" -m pip install "pyinstaller==6.11.1" "yt-dlp==2025.02.19" "pywebview==5.3.2" "pystray==0.19.5" "pillow==11.1.0" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo       [!] pip reported a problem, retrying once...
  "%PYEXE%" -m pip install "pyinstaller==6.11.1" "yt-dlp==2025.02.19" "pywebview==5.3.2" "pystray==0.19.5" "pillow==11.1.0" >> "%LOG%" 2>&1
  if errorlevel 1 goto :fail
)
echo       OK

rem ------------------------------------------------------------
set "STEP=[3/6] ffmpeg"
echo [3/6] Checking for ffmpeg.exe to bundle...
if exist "%ROOT%ffmpeg.exe" goto :ffmpeg_ok
rem Reuse a winget-installed ffmpeg if present (no big download).
powershell -NoProfile -ExecutionPolicy Bypass -Command "$f = Get-ChildItem \"$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*\" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1; if ($f) { Copy-Item $f.FullName '%ROOT%ffmpeg.exe'; $p = Join-Path $f.DirectoryName 'ffprobe.exe'; if (Test-Path $p) { Copy-Item $p '%ROOT%ffprobe.exe' } }" >> "%LOG%" 2>&1
if exist "%ROOT%ffmpeg.exe" goto :ffmpeg_ok
echo       Downloading ffmpeg (about 110 MB, one time)...
rem Download + verify against gyan.dev's published SHA-256 before
rem bundling anything into the installer (audit M4). A checksum
rem mismatch aborts the build.
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile '%TEMP%\swiftgrab-ffmpeg.zip'; Invoke-WebRequest 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256' -OutFile '%TEMP%\swiftgrab-ffmpeg.zip.sha256'; $want = ((Get-Content '%TEMP%\swiftgrab-ffmpeg.zip.sha256' -Raw) -split '\s+')[0].Trim().ToLower(); $got = (Get-FileHash '%TEMP%\swiftgrab-ffmpeg.zip' -Algorithm SHA256).Hash.ToLower(); if ($got -ne $want) { Write-Host ('ffmpeg checksum MISMATCH: got ' + $got + ' want ' + $want); exit 1 }; Write-Host ('ffmpeg checksum OK: ' + $got); Expand-Archive '%TEMP%\swiftgrab-ffmpeg.zip' -DestinationPath '%TEMP%\swiftgrab-ffmpeg' -Force; $f = Get-ChildItem '%TEMP%\swiftgrab-ffmpeg' -Recurse -Filter ffmpeg.exe | Select-Object -First 1; Copy-Item $f.FullName '%ROOT%ffmpeg.exe'; $p = Join-Path $f.DirectoryName 'ffprobe.exe'; if (Test-Path $p) { Copy-Item $p '%ROOT%ffprobe.exe' }" >> "%LOG%" 2>&1
if errorlevel 1 goto :fail
if not exist "%ROOT%ffmpeg.exe" goto :fail
:ffmpeg_ok
echo       OK: ffmpeg.exe ready

rem ------------------------------------------------------------
set "STEP=[4/6] Building SwiftGrab.exe (PyInstaller)"
echo [4/6] Building the app (PyInstaller, a few minutes)...
"%PYEXE%" -m PyInstaller installer\swiftgrab.spec --noconfirm --distpath dist --workpath build >> "%LOG%" 2>&1
if errorlevel 1 goto :fail
if not exist "%ROOT%dist\SwiftGrab.exe" goto :fail
if not exist "%ROOT%dist\swiftgrab_host.exe" goto :fail
echo       OK: dist\SwiftGrab.exe + dist\swiftgrab_host.exe

rem ------------------------------------------------------------
set "STEP=[5/6] Inno Setup"
echo [5/6] Checking for Inno Setup...
call :find_iscc
if defined ISCC goto :iscc_ok
echo       Installing Inno Setup with winget...
where winget >nul 2>nul
if errorlevel 1 goto :fail
winget install --exact --id JRSoftware.InnoSetup --silent --scope user --accept-package-agreements --accept-source-agreements >> "%LOG%" 2>&1
call :find_iscc
if defined ISCC goto :iscc_ok
winget install --exact --id JRSoftware.InnoSetup --silent --accept-package-agreements --accept-source-agreements >> "%LOG%" 2>&1
call :find_iscc
if not defined ISCC goto :fail
:iscc_ok
echo       OK: %ISCC%

rem ------------------------------------------------------------
set "STEP=[6/6] Compiling SwiftGrab-Setup.exe"
echo [6/6] Compiling the installer...
"%ISCC%" installer\swiftgrab.iss >> "%LOG%" 2>&1
if errorlevel 1 goto :fail
if not exist "%ROOT%installer\Output\SwiftGrab-Setup.exe" goto :fail

for %%F in ("%ROOT%installer\Output\SwiftGrab-Setup.exe") do set "SIZE=%%~zF"
set /a SIZE_MB=%SIZE% / 1048576
echo.
echo  ============================================
echo   DONE! Your shareable installer is ready:
echo.
echo     installer\Output\SwiftGrab-Setup.exe  (%SIZE_MB% MB)
echo.
echo   Send friends that ONE file. They run it and get:
echo     - SwiftGrab app (Start Menu + desktop shortcut)
echo     - engine auto-starts, tray icon, native window
echo     - a guide page to add the browser extension
echo       (Chrome/Edge/Brave, about 30 seconds)
echo.
echo   Heads-up: the installer is unsigned, so Windows
echo   SmartScreen may warn on first run. Friends click
echo   "More info" then "Run anyway". That is normal for
echo   indie apps without a code-signing certificate.
echo  ============================================
echo.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$h=(Get-FileHash '%ROOT%installer\Output\SwiftGrab-Setup.exe' -Algorithm SHA256).Hash.ToLower(); Set-Content -Encoding ascii '%ROOT%installer\Output\SwiftGrab-Setup.exe.sha256' ($h + '  SwiftGrab-Setup.exe'); Write-Host ('SHA-256: ' + $h)"
echo   SHA-256 written to installer\Output\SwiftGrab-Setup.exe.sha256
echo   Share that hash with friends so they can verify the file
echo   they received is the one you built.
echo.
echo DONE installer\Output\SwiftGrab-Setup.exe %SIZE% bytes >> "%LOG%"
start "" explorer /select,"%ROOT%installer\Output\SwiftGrab-Setup.exe"
pause
exit /b 0

rem ------------------------------------------------------------
:fail
echo.
echo  [X] Build failed at step: %STEP%
echo      Details are in build-log.txt (next to this file).
echo      Fix that step and double-click BUILD-INSTALLER.bat
echo      again - it is safe to re-run and skips finished work.
echo.
echo FAILED at %STEP% >> "%LOG%"
pause
exit /b 1

rem ------------------------------------------------------------
:find_python
rem Real Python 3.10+ via the py launcher (never the Store stub).
set "PYEXE="
where py >nul 2>nul
if errorlevel 1 goto :eof
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 goto :eof
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
if defined PYEXE if not exist "%PYEXE%" set "PYEXE="
goto :eof

:find_iscc
set "ISCC="
for %%P in (
  "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
  "%ProgramFiles%\Inno Setup 6\ISCC.exe"
  "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
) do if exist %%P set "ISCC=%%~P"
if defined ISCC goto :eof
for /f "delims=" %%P in ('where ISCC 2^>nul') do set "ISCC=%%P"
goto :eof
