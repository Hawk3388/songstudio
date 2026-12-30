[Setup]
AppId={{9879B3DE-6492-4527-80AF-62C7D70D5429}
AppName=Songstudio
AppVersion={#Version}
AppPublisher=Hawk3388
AppPublisherURL=https://github.com/Hawk3388/songstudio
AppUpdatesURL=https://github.com/Hawk3388/songstudio/releases/latest
VersionInfoVersion={#Version}.0
DefaultDirName={localappdata}\Programs\Songstudio
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
DisableDirPage=auto
DisableWelcomePage=no
DisableReadyPage=yes
UninstallDisplayIcon={app}\Songstudio.exe
SetupIconFile=songstudio.ico
WizardStyle=modern dark
WizardImageFile=medien\session.png
WizardSmallImageFile=medien\session.png
WizardImageStretch=no
WizardImageBackColor=$221C18
OutputBaseFilename=Songstudio-Setup
Compression=lzma2/max
SolidCompression=yes
CloseApplications=no
RestartApplications=no
SetupMutex=SongstudioSetup

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Messages]
WelcomeLabel1=Willkommen bei Songstudio
WelcomeLabel2=Songstudio {#Version} für Windows x64%n%nNimm Gesang auf, schneide Spuren und stimme deine Stimme auf die Musik ab.%n%nDu installierst Songstudio für dein Windows-Konto. Künftige Updates findest du unter „Einstellungen“.
FinishedHeadingLabel=Songstudio ist bereit
FinishedLabel=Du kannst direkt mit einer Aufnahme starten oder ein vorhandenes Projekt öffnen.

[Tasks]
Name: "desktopicon"; Description: "Verknüpfung auf dem Desktop erstellen"; Flags: unchecked

[InstallDelete]
; Parts of the previous version must not stay behind next to the new ones.
Type: filesandordirs; Name: "{app}\_internal"
; Up to 0.5.5 the app was called Spurwerk. The AppId stays, so this setup replaces it.
Type: files; Name: "{app}\Spurwerk.exe"
Type: files; Name: "{userprograms}\Spurwerk.lnk"
Type: files; Name: "{userdesktop}\Spurwerk.lnk"

[UninstallDelete]
; Finished note sounds, see klangspeicher.py. Projects are never in there.
Type: filesandordirs; Name: "{localappdata}\Songstudio\Klangspeicher"

[Files]
Source: "{#Dist}\Songstudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\Schnellstart.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Songstudio"; Filename: "{app}\Songstudio.exe"
Name: "{userdesktop}\Songstudio"; Filename: "{app}\Songstudio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Songstudio.exe"; Description: "Songstudio starten"; Flags: nowait postinstall skipifsilent
Filename: "{app}\Songstudio.exe"; Flags: nowait; Check: IsAppUpdate

[Code]
function IsAppUpdate: Boolean;
begin
  { Spurwerk 0.5.5 and older start the update with their own switch. }
  Result := WizardSilent and ((ExpandConstant('{param:SONGSTUDIOUPDATE|0}') = '1') or
                              (ExpandConstant('{param:SPURWERKUPDATE|0}') = '1'));
end;

function ExeReleased(const ExePath: String): Boolean;
var
  Attempt: Integer;
  Existing: TFileStream;
begin
  Result := True;
  if not FileExists(ExePath) then Exit;
  { Up to 0.8.6 a one-file launcher released the executable only after the editor had exited. }
  for Attempt := 1 to 60 do
  begin
    try
      Existing := TFileStream.Create(ExePath, fmOpenReadWrite or fmShareExclusive);
      Existing.Free;
      Exit;
    except
      if not IsAppUpdate then Break;
      Sleep(250);
    end;
  end;
  Result := False;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not ExeReleased(ExpandConstant('{app}\Songstudio.exe')) or
     not ExeReleased(ExpandConstant('{app}\Spurwerk.exe')) then
    Result := 'Schließe alle geöffneten Songstudio- und Spurwerk-Fenster und versuche es erneut.';
end;
