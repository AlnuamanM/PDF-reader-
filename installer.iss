; Inno Setup script - https://jrsoftware.org/isinfo.php
; build.py passes the version: iscc /DMyVersion=3.5 installer.iss
#ifndef MyVersion
  #define MyVersion "0.0"
#endif

[Setup]
AppId={{B7E1C3A4-5D2F-4E86-9A31-6C0D4A8F1E27}
AppName=D&A PDF reader
AppVersion={#MyVersion}
VersionInfoVersion={#MyVersion}
CloseApplications=yes
RestartApplications=no
AppPublisher=D&A
DefaultDirName={autopf}\DA PDF Reader
DefaultGroupName=D&A PDF reader
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\DAPDFReader.exe
OutputBaseFilename=DAPDFReader-Setup
OutputDir=installer_output
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "openwith"; Description: "Add to the 'Open with' menu for PDF files"; Flags: unchecked

[Files]
Source: "dist\DAPDFReader\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\D&A PDF reader"; Filename: "{app}\DAPDFReader.exe"
Name: "{autodesktop}\D&A PDF reader"; Filename: "{app}\DAPDFReader.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\Applications\DAPDFReader.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "D&A PDF reader"; Tasks: openwith; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Applications\DAPDFReader.exe\shell\open\command"; ValueType: string; ValueData: """{app}\DAPDFReader.exe"" ""%1"""; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithList\DAPDFReader.exe"; Flags: uninsdeletekey; Tasks: openwith

[Run]
Filename: "{app}\DAPDFReader.exe"; Description: "Launch D&A PDF reader"; Flags: nowait postinstall skipifsilent
; after an automatic (silent) update, start the new version again
Filename: "{app}\DAPDFReader.exe"; Flags: nowait; Check: WizardSilent
