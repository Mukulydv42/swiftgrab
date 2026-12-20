; SwiftGrab - Inno Setup script
; Produces SwiftGrab-Setup.exe: a per-user installer (no admin rights)
; that installs the frozen app + extension files, registers the
; native-messaging host for Chrome/Edge/Brave, adds a Startup entry,
; starts the engine, and opens the extension guide page.
;
; Prerequisites (on a Windows build machine):
;   1. dist\SwiftGrab.exe and dist\swiftgrab_host.exe built via
;      installer\swiftgrab.spec (see README-BUILD.md)
;   2. ffmpeg.exe in the package root (REQUIRED for full quality:
;      YouTube serves HD video/audio as separate streams and ffmpeg
;      merges them; without it downloads still work but quality is
;      capped to combined formats and the UI says so). Get a static
;      build (e.g. winget install Gyan.FFmpeg, then copy ffmpeg.exe
;      from %LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\)
;      and drop it next to SETUP.bat before compiling. video.py
;      looks for ffmpeg.exe next to SwiftGrab.exe first.
;   2. Inno Setup 6: https://jrsoftware.org/isinfo.php
; Build:  ISCC.exe installer\swiftgrab.iss
; Output: installer\Output\SwiftGrab-Setup.exe

#define MyAppName "SwiftGrab"
#define MyAppVersion "1.8.6"
#define MyAppPublisher "SwiftGrab"
#define ExtId "fdgdbakgppalnmgbofebojpbbelajbfp"

[Setup]
AppId={{A9F205A6-0FB5-4595-9EAF-493721E03431}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\SwiftGrab
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputBaseFilename=SwiftGrab-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\logo.ico
UninstallDisplayIcon={app}\SwiftGrab.exe
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=SwiftGrab - Download Manager setup
; Unsigned exe: Windows SmartScreen will warn on first run
; ("More info" -> "Run anyway"). Code-sign to remove that.

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startup"; Description: "Start SwiftGrab quietly when I log in"; GroupDescription: "Background engine:"
Name: "desktopicon"; Description: "Create a desktop shortcut to the SwiftGrab app"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\SwiftGrab.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\swiftgrab_host.exe"; DestDir: "{app}\host"; Flags: ignoreversion
Source: "..\extension\*"; DestDir: "{app}\extension"; Flags: ignoreversion recursesubdirs
Source: "..\setup-guide-template.html"; DestDir: "{app}"; Flags: ignoreversion
; Fallback copy of the UI next to the exe (app.py also loads it from
; the PyInstaller bundle; this copy survives extraction-dir issues)
Source: "..\ui.html"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\assets\logo.png"; DestDir: "{app}\assets"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\assets\logo.ico"; DestDir: "{app}\assets"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs
; Updater release tooling (v1.6.0): lets the owner publish update
; packages; the updater itself is bundled inside SwiftGrab.exe.
Source: "..\MAKE-RELEASE.py"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\MAKE-RELEASE.bat"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\updater.py"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\engine.py"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
; Bundled ffmpeg: installed next to SwiftGrab.exe, where video.py
; finds it without PATH. skipifsourcedoesntexist keeps the build
; working without it (quality then capped, UI explains) - but ship
; it for a proper release.
Source: "..\ffmpeg.exe"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\ffprobe.exe"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\SwiftGrab"; Filename: "{app}\SwiftGrab.exe"
Name: "{userdesktop}\SwiftGrab"; Filename: "{app}\SwiftGrab.exe"; Tasks: desktopicon
Name: "{userstartup}\SwiftGrab"; Filename: "{app}\SwiftGrab.exe"; Parameters: "--no-open"; Tasks: startup

[Registry]
; Native-messaging host registration (per-user, no admin).
; The manifest JSON itself is generated in [Code] because it must
; contain the absolute install path.
Root: HKCU; Subkey: "Software\Google\Chrome\NativeMessagingHosts\com.swiftgrab.host"; ValueType: string; ValueName: ""; ValueData: "{app}\host\com.swiftgrab.host.json"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Microsoft\Edge\NativeMessagingHosts\com.swiftgrab.host"; ValueType: string; ValueName: ""; ValueData: "{app}\host\com.swiftgrab.host.json"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.swiftgrab.host"; ValueType: string; ValueName: ""; ValueData: "{app}\host\com.swiftgrab.host.json"; Flags: uninsdeletekey

[Run]
; Start the engine hidden, then open the extension guide.
Filename: "{app}\SwiftGrab.exe"; Flags: nowait postinstall skipifsilent; Description: "Open the SwiftGrab app"
Filename: "{app}\setup-guide.html"; Flags: shellexec nowait postinstall skipifsilent; Description: "Show me how to add the browser extension (30 seconds)"

[Code]
function JsonEscape(const S: string): string;
begin
  Result := S;
  StringChangeEx(Result, '\', '\\', True);
  StringChangeEx(Result, '"', '\"', True);
end;

procedure WriteHostManifest;
var
  ManifestPath, HostExe, Json: string;
begin
  HostExe := ExpandConstant('{app}\host\swiftgrab_host.exe');
  ManifestPath := ExpandConstant('{app}\host\com.swiftgrab.host.json');
  Json :=
    '{' + #13#10 +
    '  "name": "com.swiftgrab.host",' + #13#10 +
    '  "description": "SwiftGrab auto-launch host",' + #13#10 +
    '  "path": "' + JsonEscape(HostExe) + '",' + #13#10 +
    '  "type": "stdio",' + #13#10 +
    '  "allowed_origins": ["chrome-extension://{#ExtId}/"]' + #13#10 +
    '}' + #13#10;
  SaveStringToFile(ManifestPath, Json, False);
end;

procedure WriteGuide;
var
  TemplatePath, GuidePath, Content: string;
  Raw: AnsiString;
begin
  TemplatePath := ExpandConstant('{app}\setup-guide-template.html');
  GuidePath := ExpandConstant('{app}\setup-guide.html');
  if LoadStringFromFile(TemplatePath, Raw) then
  begin
    Content := string(Raw);
    StringChangeEx(Content, '__EXT_PATH__',
      ExpandConstant('{app}\extension'), True);
    StringChangeEx(Content, '__ROOT_PATH__',
      ExpandConstant('{app}'), True);
    SaveStringToFile(GuidePath, Content, False);
  end;
end;


// --- Rename migration: SwiftGrab was "Muse DM" (<= v1.6.0). Import
// the old settings (token/history/prefs), then remove the old
// install, its native-host registration and its shortcuts.
procedure MigrateLegacyInstall;
var
  OldDir, OldSettings, NewSettings, StartupDir: string;
begin
  OldDir := ExpandConstant('{localappdata}\Programs\MuseDM');
  if CompareText(OldDir, ExpandConstant('{app}')) = 0 then Exit;
  OldSettings := OldDir + '\settings.json';
  NewSettings := ExpandConstant('{app}\settings.json');
  if FileExists(OldSettings) and not FileExists(NewSettings) then
    FileCopy(OldSettings, NewSettings, False);
  // Old native-messaging host registration (all three browsers).
  RegDeleteKeyIncludingSubkeys(HKCU,
    'Software\Google\Chrome\NativeMessagingHosts\com.musedm.host');
  RegDeleteKeyIncludingSubkeys(HKCU,
    'Software\Microsoft\Edge\NativeMessagingHosts\com.musedm.host');
  RegDeleteKeyIncludingSubkeys(HKCU,
    'Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.musedm.host');
  // Old shortcuts / startup entries.
  StartupDir := ExpandConstant('{userstartup}');
  DeleteFile(StartupDir + '\Muse DM.lnk');
  DeleteFile(StartupDir + '\MuseDM.bat');
  DeleteFile(ExpandConstant('{userdesktop}\Muse DM.lnk'));
  DelTree(ExpandConstant('{userprograms}\Muse DM'), True, True, True);
  // Old install folder last (settings already copied above).
  if DirExists(OldDir) then
    DelTree(OldDir, True, True, True);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    MigrateLegacyInstall;
    WriteHostManifest;
    WriteGuide;
  end;
end;

[UninstallDelete]
; Generated at install time (host manifest + guide) and app settings.
; Registry keys and shortcuts are removed automatically
; (uninsdeletekey above; icons tracked by Inno).
Type: files; Name: "{app}\host\com.swiftgrab.host.json"
Type: files; Name: "{app}\setup-guide.html"
Type: files; Name: "{app}\settings.json"
