param([string]$Python = 'python', [string]$Ziel = (Join-Path $PSScriptRoot 'build'), [string]$FFmpegOrdner,
      [switch]$Installer, [string]$ISCC = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe")
$ErrorActionPreference = 'Stop'
$Ziel = [IO.Path]::GetFullPath($Ziel)
New-Item -ItemType Directory -Force -Path $Ziel | Out-Null
$version = & $Python -c 'import runpy,sys; print(runpy.run_path(sys.argv[1])["VERSION"])' "$PSScriptRoot/version.py"
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Ungültige Songstudio-Version.' }
$parts = $version.Replace('.', ',')
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($parts,0), prodvers=($parts,0), mask=63, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0,0)),
  kids=[StringFileInfo([StringTable('040704B0', [
    StringStruct('ProductName','Songstudio'), StringStruct('FileDescription','Songstudio'),
    StringStruct('FileVersion','$version'), StringStruct('ProductVersion','$version'),
    StringStruct('OriginalFilename','Songstudio.exe')])]), VarFileInfo([VarStruct('Translation',[1031,1200])])])
"@ | Set-Content -LiteralPath "$Ziel/version.txt" -Encoding ASCII
$ffmpeg = Join-Path $PSScriptRoot '../StudioLaufzeit/ffmpeg/ffmpeg.exe'
$license = Join-Path $PSScriptRoot '../StudioLaufzeit/ffmpeg/LICENSE'
if ($FFmpegOrdner -or !(Test-Path -LiteralPath $ffmpeg)) {
    if (!$FFmpegOrdner) { $FFmpegOrdner = Join-Path $env:ProgramData 'chocolatey/lib/ffmpeg/tools/ffmpeg' }
    $ffmpeg = Join-Path $FFmpegOrdner 'bin/ffmpeg.exe'
    $license = Join-Path $FFmpegOrdner 'LICENSE'
}
if (!(Test-Path -LiteralPath $ffmpeg) -or !(Test-Path -LiteralPath $license)) {
    throw 'Bitte den FFmpeg-Distributionsordner mit bin/ffmpeg.exe und LICENSE als -FFmpegOrdner angeben.'
}
$env:SONGSTUDIO_FFMPEG = [IO.Path]::GetFullPath($ffmpeg)
$env:SONGSTUDIO_FFMPEG_LIZENZ = [IO.Path]::GetFullPath($license)
$env:SONGSTUDIO_VERSIONSDATEI = "$Ziel/version.txt"
& $Python -m PyInstaller --noconfirm --distpath "$Ziel/dist" --workpath "$Ziel/work" "$PSScriptRoot/Songstudio.spec"
if ($LASTEXITCODE -ne 0) { throw 'Songstudio konnte nicht gebaut werden.' }
Write-Output "Fertig: $Ziel/dist/Songstudio und $Ziel/dist/Songstudio.exe"
if ($Installer) {
    & $ISCC /Q "/DVersion=$version" "/DDist=$Ziel\dist" "/O$Ziel\dist" "$PSScriptRoot/Songstudio.iss"
    if ($LASTEXITCODE -ne 0) { throw 'Installer konnte nicht gebaut werden.' }
    Write-Output "Fertig: $Ziel/dist/Songstudio-Setup.exe"
}

