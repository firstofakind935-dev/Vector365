; Inno Setup script for the vector365 overlay installer.
; Build:  ISCC.exe /DAppVersion=1.2.0 /DSourceDir=<PyInstaller dist\vector365> /DOutDir=<folder> packaging\vector365.iss

#ifndef AppVersion
  #define AppVersion "1.2.0"
#endif
#ifndef SourceDir
  #error Pass /DSourceDir=<path to PyInstaller dist\vector365>
#endif
#ifndef OutDir
  #define OutDir "."
#endif

[Setup]
AppId={{6F2C1E8A-3B7D-4C55-9A0E-5D1B2F7C9E31}
AppName=vector365
AppVersion={#AppVersion}
AppPublisher=vector365
DefaultDirName={autopf}\vector365
DefaultGroupName=vector365
DisableProgramGroupPage=yes
; Per-user install: no admin prompt, goes to %LOCALAPPDATA%\Programs\vector365.
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename=vector365-setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\vector365.exe
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\vector365"; Filename: "{app}\vector365.exe"
Name: "{group}\Uninstall vector365"; Filename: "{uninstallexe}"
Name: "{autodesktop}\vector365"; Filename: "{app}\vector365.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\vector365.exe"; Description: "Start vector365"; Flags: nowait postinstall skipifsilent
; the built-in updater runs this installer with /SILENT: open the new version straight away
Filename: "{app}\vector365.exe"; Flags: nowait skipifnotsilent
