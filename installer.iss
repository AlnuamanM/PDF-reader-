; Inno Setup script - https://jrsoftware.org/isinfo.php
[Setup]
AppName=Simple PDF Reader
AppVersion=1.0
DefaultDirName={autopf}\Simple PDF Reader
DefaultGroupName=Simple PDF Reader
OutputBaseFilename=SimplePDFReader-Setup
OutputDir=installer_output
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "openwith"; Description: "Add to the 'Open with' menu for PDF files"; Flags: unchecked

[Files]
Source: "dist\SimplePDFReader\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Simple PDF Reader"; Filename: "{app}\SimplePDFReader.exe"
Name: "{autodesktop}\Simple PDF Reader"; Filename: "{app}\SimplePDFReader.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\Applications\SimplePDFReader.exe\shell\open\command"; ValueType: string; ValueData: """{app}\SimplePDFReader.exe"" ""%1"""; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithList\SimplePDFReader.exe"; Flags: uninsdeletekey; Tasks: openwith

[Run]
Filename: "{app}\SimplePDFReader.exe"; Description: "Launch Simple PDF Reader"; Flags: nowait postinstall skipifsilent
