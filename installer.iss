#define MyAppName "Shadow Media Studio Pro"
#define MyAppVersion "2.0.5"
#define MyAppPublisher "Shadow Media Studio"
#define MyAppExeName "Shadow.exe"
#ifndef MyAppSource
  #define MyAppSource "dist\Shadow"
#endif
#ifndef MyAppOutputName
  #define MyAppOutputName "Shadow-Media-Studio-Setup"
#endif
#ifndef MyAppCompression
  #define MyAppCompression "lzma2"
#endif
#ifndef MyAppSolidCompression
  #define MyAppSolidCompression "yes"
#endif
#ifndef MyAppDiskSpanning
  #define MyAppDiskSpanning "no"
#endif

[Setup]
AppId={{B8E54C55-7D35-4C78-9F26-0A8A4CF1C0E7}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
#ifdef MyAppUserInstall
DefaultDirName={localappdata}\Programs\{#MyAppName}
#else
DefaultDirName={autopf}\{#MyAppName}
#endif
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=no
PrivilegesRequired=lowest
#ifndef MyAppUserInstall
PrivilegesRequiredOverridesAllowed=dialog commandline
#endif
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=installer
OutputBaseFilename={#MyAppOutputName}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
LicenseFile=EULA.txt
Compression={#MyAppCompression}
SolidCompression={#MyAppSolidCompression}
DiskSpanning={#MyAppDiskSpanning}
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter=Shadow.exe
RestartApplications=no
#ifdef MyAppUserInstall
UsePreviousAppDir=no
#else
UsePreviousAppDir=yes
#endif
ChangesAssociations=yes
; Shadow Media Studio Pro is a 100% offline, private desktop media studio.

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a Desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "contextmenu"; Description: "Add 'Compress with Shadow Media Studio' to Windows Explorer context menu"; GroupDescription: "Windows Explorer Integration:"

[Files]
; Downloadable models are installed by Preferences into the user's profile.
Source: "{#MyAppSource}\*"; DestDir: "{app}"; Excludes: "\_internal\vendor\models\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#MyAppSource}\_internal\vendor\models\licenses\*"; DestDir: "{app}\_internal\vendor\models\licenses"; Flags: ignoreversion recursesubdirs skipifsourcedoesntexist

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\*\shell\ShadowMediaStudio"; ValueType: string; ValueName: ""; ValueData: "Compress with Shadow Media Studio"; Tasks: contextmenu; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\*\shell\ShadowMediaStudio"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#MyAppExeName}"""; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\*\shell\ShadowMediaStudio\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: contextmenu

Root: HKA; Subkey: "Software\Classes\Directory\shell\ShadowMediaStudio"; ValueType: string; ValueName: ""; ValueData: "Compress folder with Shadow Media Studio"; Tasks: contextmenu; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Directory\shell\ShadowMediaStudio"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#MyAppExeName}"""; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\Directory\shell\ShadowMediaStudio\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: contextmenu

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
