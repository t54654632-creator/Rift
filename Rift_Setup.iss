; Optional Inno Setup script to pack dist\Rift into a single Rift_Setup_v7.7.exe installer
[Setup]
AppName=Rift Music Player
AppVersion=7.7
DefaultDirName={localappdata}\Rift
DefaultGroupName=Rift
UninstallDisplayIcon={app}\rift_icon.ico
SetupIconFile=rift_icon.ico
PrivilegesRequired=lowest
OutputBaseFilename=Rift_Setup_v7.7
Compression=lzma2
SolidCompression=yes

[Files]
Source: "dist\Rift\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "rift_icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Rift"; Filename: "{app}\Rift.exe"; IconFilename: "{app}\rift_icon.ico"
Name: "{autodesktop}\Rift"; Filename: "{app}\Rift.exe"; IconFilename: "{app}\rift_icon.ico"

[Run]
Filename: "{app}\Rift.exe"; Description: "Запустить Rift"; Flags: nowait postinstall skipifsilent
