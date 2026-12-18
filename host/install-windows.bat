@echo off
rem One-time SwiftGrab setup for Windows.
rem Registers the native-messaging host so the extension can auto-launch
rem the app, and optionally adds auto-start on login.
setlocal
set "DIR=%~dp0.."
set "EXT_ID=fdgdbakgppalnmgbofebojpbbelajbfp"
set "MANIFEST=%~dp0com.swiftgrab.host.json"

echo Registering SwiftGrab auto-launch host...
powershell -NoProfile -Command "$m = @{ name='com.swiftgrab.host'; description='SwiftGrab auto-launch host'; path='%~dp0swiftgrab_host.bat'; type='stdio'; allowed_origins=@('chrome-extension://%EXT_ID%/') }; $m | ConvertTo-Json | Set-Content -Encoding ascii '%MANIFEST%'"

reg add "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.swiftgrab.host" /ve /t REG_SZ /d "%MANIFEST%" /f >nul
reg add "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.swiftgrab.host" /ve /t REG_SZ /d "%MANIFEST%" /f >nul
reg add "HKCU\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.swiftgrab.host" /ve /t REG_SZ /d "%MANIFEST%" /f >nul
echo   registered for Chrome, Edge and Brave.

set /p ANS="Also start SwiftGrab automatically when you log in? [y/N] "
if /i "%ANS%"=="y" (
  > "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\SwiftGrab.bat" echo @start /min pythonw "%DIR%\app.py" --no-open
  echo   Startup shortcut installed.
)
echo Done. Restart Chrome, then just click Download - the app starts itself.
pause
