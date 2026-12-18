@echo off
rem ============================================================
rem  SwiftGrab - one-click setup for Windows
rem  Double-click this file. It does everything except loading
rem  the browser extension (Chrome requires you to click that
rem  yourself - a guide page opens at the end showing how).
rem  Safe to re-run. No admin rights needed (per-user install).
rem ============================================================
setlocal EnableExtensions
title SwiftGrab Setup
cd /d "%~dp0"
set "ROOT=%~dp0"
set "EXT_ID=fdgdbakgppalnmgbofebojpbbelajbfp"
set "FAIL=0"
set "PYEXE="

echo.
echo  ============================================
echo   SwiftGrab Setup
echo   Fast downloads + videos, IDM-style
echo  ============================================
echo.
echo  This will:
echo    1. Check for Python (install it if missing)
echo    2. Install the video engine (yt-dlp)
echo    3. Install ffmpeg (merges video + audio into one MP4)
echo    4. Connect the browser extension to the app
echo    5. Make the app start quietly when you log in
echo    6. Start the app and verify it is working
echo.

rem Warn if running from a temp folder (e.g. opened inside the zip)
echo "%ROOT%" | findstr /I /C:"\Temp\" >nul
if not errorlevel 1 (
  echo  [!] It looks like SwiftGrab is in a temporary folder:
  echo      %ROOT%
  echo      Please unzip it somewhere permanent first ^(e.g. Documents^),
  echo      then run SETUP.bat from there. Setup points at this folder.
  echo.
  pause
  exit /b 1
)

rem ------------------------------------------------------------
echo [1/6] Checking for Python...
call :find_python
if defined PYEXE goto :python_ok

echo       Python not found. Trying to install it with winget...
where winget >nul 2>nul
if errorlevel 1 goto :python_manual
winget install --exact --id Python.Python.3.12 --silent --scope user --accept-package-agreements --accept-source-agreements --override "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_pip=1"
call :find_python
if defined PYEXE goto :python_ok
rem One more try without the custom installer options
winget install --exact --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
call :find_python
if defined PYEXE goto :python_ok
goto :python_manual

:python_manual
echo.
echo  [X] Could not install Python automatically.
echo      Please install it manually, then run SETUP.bat again:
echo        1. Go to https://www.python.org/downloads/
echo        2. Download the Windows installer and run it
echo        3. IMPORTANT: tick "Add python.exe to PATH"
echo      Opening the download page for you...
start "" "https://www.python.org/downloads/"
set "FAIL=1"
goto :summary

:python_ok
echo       OK: %PYEXE%
set "PYW=%PYEXE:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PYEXE%"

rem ------------------------------------------------------------
echo [2/6] Installing the video engine (yt-dlp)...
"%PYEXE%" -m ensurepip --upgrade >nul 2>nul
"%PYEXE%" -m pip install --quiet "yt-dlp==2025.02.19"
if errorlevel 1 (
  echo       [!] pip reported a problem, retrying once...
  "%PYEXE%" -m pip install "yt-dlp==2025.02.19"
)
"%PYEXE%" -c "import yt_dlp; print('       OK: yt-dlp ' + yt_dlp.version.__version__)"
if errorlevel 1 (
  echo  [!] yt-dlp did not install. File downloads will still work,
  echo      but video sites ^(YouTube etc.^) need it. Check your
  echo      internet connection and re-run SETUP.bat.
  set "FAIL=1"
)

rem ------------------------------------------------------------
echo [3/6] Checking for ffmpeg (merges video + audio)...
call :find_ffmpeg
if defined FFMPEG goto :ffmpeg_ok

echo       ffmpeg not found. Trying to install it with winget...
where winget >nul 2>nul
if errorlevel 1 goto :ffmpeg_missing
winget install --exact --id Gyan.FFmpeg --silent --scope user --accept-package-agreements --accept-source-agreements
call :find_ffmpeg
if defined FFMPEG goto :ffmpeg_ok
rem One more try without the per-user scope (some winget versions
rem reject --scope for this package)
echo       [!] Retrying ffmpeg install once...
winget install --exact --id Gyan.FFmpeg --silent --accept-package-agreements --accept-source-agreements
call :find_ffmpeg
if defined FFMPEG goto :ffmpeg_ok
goto :ffmpeg_missing

:ffmpeg_missing
echo  [!] ffmpeg could not be installed automatically.
echo      Downloads will still work, but max video quality is
echo      limited ^(YouTube serves HD video and audio separately;
echo      ffmpeg joins them into one MP4^). To fix later, run:
echo        winget install Gyan.FFmpeg
echo      then re-run SETUP.bat. Continuing setup...
set "FAIL=1"
goto :ffmpeg_done

:ffmpeg_ok
for /f "delims=" %%V in ('"%FFMPEG%" -version 2^>nul ^| findstr /B /C:"ffmpeg version"') do echo       OK: %%V

:ffmpeg_done

rem ------------------------------------------------------------
echo [4/6] Connecting the browser extension to the app...
set "SWIFTGRAB_HOSTBAT=%ROOT%host\swiftgrab_host.bat"
set "SWIFTGRAB_MANIFEST=%ROOT%host\com.swiftgrab.host.json"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$m=[ordered]@{name='com.swiftgrab.host';description='SwiftGrab auto-launch host';path=$env:SWIFTGRAB_HOSTBAT;type='stdio';allowed_origins=@('chrome-extension://%EXT_ID%/')}; $m | ConvertTo-Json | Set-Content -Encoding ascii $env:SWIFTGRAB_MANIFEST"
if errorlevel 1 (
  echo  [!] Could not write the host registration file.
  set "FAIL=1"
) else (
  reg add "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.swiftgrab.host" /ve /t REG_SZ /d "%SWIFTGRAB_MANIFEST%" /f >nul
  reg add "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.swiftgrab.host" /ve /t REG_SZ /d "%SWIFTGRAB_MANIFEST%" /f >nul
  reg add "HKCU\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.swiftgrab.host" /ve /t REG_SZ /d "%SWIFTGRAB_MANIFEST%" /f >nul
  echo       OK: registered for Chrome, Edge and Brave.
  rem Rename cleanup: drop the pre-rename (Muse DM) host keys.
  reg delete "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.musedm.host" /f >nul 2>nul
  reg delete "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.musedm.host" /f >nul 2>nul
  reg delete "HKCU\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.musedm.host" /f >nul 2>nul
)

rem ------------------------------------------------------------
echo [5/6] Making SwiftGrab start quietly when you log in...
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
if exist "%STARTUP%" (
  > "%STARTUP%\SwiftGrab.bat" echo @echo off
  >> "%STARTUP%\SwiftGrab.bat" echo start "" "%PYW%" "%ROOT%app.py" --no-open
  del "%STARTUP%\MuseDM.bat" >nul 2>nul
  echo       OK: startup entry created ^(delete SwiftGrab.bat in your
  echo           Startup folder any time to undo^).
) else (
  echo  [!] Startup folder not found, skipping auto-start.
  echo      The extension can still launch the app on demand.
)

rem ------------------------------------------------------------
echo [6/6] Starting SwiftGrab and verifying...
start "" "%PYW%" "%ROOT%app.py" --no-open
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ok=$false; foreach($i in 1..20){ try{ $r=Invoke-RestMethod 'http://127.0.0.1:8765/ping' -TimeoutSec 1; if($r.app -eq 'SwiftGrab'){$ok=$true;break} }catch{}; Start-Sleep -Milliseconds 700 }; if($ok){exit 0}else{exit 1}"
if errorlevel 1 (
  echo  [!] The app did not respond yet. It may still be starting,
  echo      or something else is using port 8765. Try opening
  echo      http://127.0.0.1:8765 in your browser in a minute.
  set "FAIL=1"
) else (
  echo       OK: SwiftGrab is running at http://127.0.0.1:8765
)

rem ------------------------------------------------------------
rem  Generate the extension guide with the real folder path,
rem  then open it (and try to open chrome://extensions too).
set "SWIFTGRAB_TPL=%ROOT%setup-guide-template.html"
set "SWIFTGRAB_GUIDE=%ROOT%setup-guide.html"
set "SWIFTGRAB_EXT=%ROOT%extension"
set "SWIFTGRAB_ROOT=%ROOT%"
if exist "%SWIFTGRAB_TPL%" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "(Get-Content -Raw $env:SWIFTGRAB_TPL).Replace('__EXT_PATH__',$env:SWIFTGRAB_EXT).Replace('__ROOT_PATH__',$env:SWIFTGRAB_ROOT) | Set-Content -Encoding utf8 $env:SWIFTGRAB_GUIDE"
)
start "" chrome "chrome://extensions/" >nul 2>nul
if exist "%SWIFTGRAB_GUIDE%" start "" "%SWIFTGRAB_GUIDE%"

:summary
echo.
echo  ============================================
if "%FAIL%"=="0" (
  echo   Setup complete!
  echo.
  echo   One last step ^(Chrome makes you click it yourself^):
  echo   follow the guide page that just opened to load the
  echo   extension. Then restart Chrome and hover any video -
  echo   a Download button will appear on it.
) else (
  echo   Setup finished with some problems - see [!] / [X]
  echo   messages above. Fix those, then run SETUP.bat again.
  echo   ^(Re-running is safe.^)
)
echo  ============================================
echo.
pause
exit /b %FAIL%

rem ------------------------------------------------------------
:find_python
rem Sets PYEXE to a real Python 3.10+ interpreter, or leaves it
rem empty. Uses the py launcher so the Microsoft Store stub
rem (WindowsApps\python.exe) is never mistaken for real Python.
set "PYEXE="
where py >nul 2>nul
if errorlevel 1 goto :eof
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 goto :eof
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
if defined PYEXE if not exist "%PYEXE%" set "PYEXE="
goto :eof

rem ------------------------------------------------------------
:find_ffmpeg
rem Sets FFMPEG to a working ffmpeg.exe, or leaves it empty.
rem Checks PATH first, then the winget install location (a fresh
rem winget install updates PATH for new shells, but this already-
rem running SETUP window does not see the change).
set "FFMPEG="
where ffmpeg >nul 2>nul
if not errorlevel 1 (
  ffmpeg -version >nul 2>nul
  if not errorlevel 1 set "FFMPEG=ffmpeg"
)
if defined FFMPEG goto :eof
for /f "delims=" %%F in ('dir /b /s "%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\ffmpeg.exe" 2^>nul') do set "FFMPEG=%%F"
if defined FFMPEG (
  "%FFMPEG%" -version >nul 2>nul
  if errorlevel 1 set "FFMPEG="
)
goto :eof
