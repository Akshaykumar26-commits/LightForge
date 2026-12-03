; Inno Setup script for LightForge. Built by packaging/build.ps1 (or the release workflow):
;   ISCC /DAppVersion=0.1.0 /DSourceDir=C:\LightForge-build\dist\LightForge packaging\installer.iss

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\LightForge"
#endif

[Setup]
AppId={{6B0F7C2E-4D83-4B52-9E1A-5C3F8A1D7E40}
AppName=LightForge
AppVersion={#AppVersion}
AppPublisher=LightForge contributors
AppPublisherURL=https://github.com/Akshaykumar26-commits/LightForge
DefaultDirName={localappdata}\Programs\LightForge
DefaultGroupName=LightForge
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
OutputBaseFilename=LightForge-Setup
UninstallDisplayName=LightForge
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\LightForge"; Filename: "{app}\LightForge.exe"
Name: "{autodesktop}\LightForge"; Filename: "{app}\LightForge.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\LightForge.exe"; Description: "Start LightForge now"; Flags: nowait postinstall skipifsilent
