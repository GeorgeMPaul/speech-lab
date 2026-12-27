; The Windows installer. build.py runs this with the version and the folder to pack.
; It installs for the person who runs it only, so no administrator password is needed.

[Setup]
AppId={{6B0B8F5C-3C0E-4B7B-9C0D-5A2E6C1F7E21}
AppName=Speech Elf
AppVersion={#Version}
AppPublisher=Speech Elf
AppPublisherURL=https://speechelf.xyz
DefaultDirName={localappdata}\Programs\Speech Elf
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputBaseFilename=Speech-Elf-Setup
SetupIconFile={#Folder}\icon.ico
UninstallDisplayIcon={app}\icon.ico
Compression=lzma2/max
LZMAUseSeparateProcess=yes
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Files]
Source: "{#Folder}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[InstallDelete]
; An older version's parts must not stay among the new ones.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{autoprograms}\Speech Elf"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s ""{app}\start.py"""; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"
Name: "{autodesktop}\Speech Elf"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s ""{app}\start.py"""; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-s ""{app}\start.py"""; WorkingDir: "{app}"; Description: "Start Speech Elf"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DirExists(ExpandConstant('{localappdata}\Speech Elf')) then
    if SuppressibleMsgBox('Also delete the accounts and speech models?' + #13#10 + #13#10 +
        'Transcripts saved in the browser can then never be opened again.',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(ExpandConstant('{localappdata}\Speech Elf'), True, True, True);
end;
