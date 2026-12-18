#!/usr/bin/env bash
# One-time SwiftGrab setup for macOS / Linux.
# Registers the native-messaging host so the extension can auto-launch
# the app, and optionally adds auto-start on login.
set -e
DIR="$(cd "$(dirname "$0")/.." && pwd)"
HOST="$DIR/host/swiftgrab_host.py"
EXT_ID="fdgdbakgppalnmgbofebojpbbelajbfp"
chmod +x "$HOST"

write_manifest() {
  mkdir -p "$1"
  cat > "$1/com.swiftgrab.host.json" <<EOF
{
  "name": "com.swiftgrab.host",
  "description": "SwiftGrab auto-launch host",
  "path": "$HOST",
  "type": "stdio",
  "allowed_origins": ["chrome-extension://$EXT_ID/"]
}
EOF
  echo "  registered: $1/com.swiftgrab.host.json"
}

echo "Registering SwiftGrab auto-launch host…"
if [ "$(uname)" = "Darwin" ]; then
  write_manifest "$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts"
  write_manifest "$HOME/Library/Application Support/Chromium/NativeMessagingHosts"
  write_manifest "$HOME/Library/Application Support/Microsoft Edge/NativeMessagingHosts"
  write_manifest "$HOME/Library/Application Support/BraveSoftware/Brave-Browser/NativeMessagingHosts"
else
  write_manifest "$HOME/.config/google-chrome/NativeMessagingHosts"
  write_manifest "$HOME/.config/chromium/NativeMessagingHosts"
  write_manifest "$HOME/.config/microsoft-edge/NativeMessagingHosts"
  write_manifest "$HOME/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts"
fi

read -r -p "Also start SwiftGrab automatically when you log in? [y/N] " ans
if [ "$ans" = "y" ] || [ "$ans" = "Y" ]; then
  if [ "$(uname)" = "Darwin" ]; then
    PLIST="$HOME/Library/LaunchAgents/com.swiftgrab.app.plist"
    mkdir -p "$(dirname "$PLIST")"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.swiftgrab.app</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string><string>$DIR/app.py</string><string>--no-open</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict></plist>
EOF
    launchctl load "$PLIST" 2>/dev/null || true
    echo "  LaunchAgent installed: $PLIST"
  else
    DESKTOP="$HOME/.config/autostart/swiftgrab.desktop"
    mkdir -p "$(dirname "$DESKTOP")"
    cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=SwiftGrab
Exec=python3 "$DIR/app.py" --no-open
X-GNOME-Autostart-enabled=true
EOF
    echo "  Autostart installed: $DESKTOP"
  fi
fi
echo "Done. Restart Chrome, then just click Download — the app starts itself."
