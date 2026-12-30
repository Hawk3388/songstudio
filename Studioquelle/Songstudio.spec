# Baut beide Ausgaben aus einer Analyse, aufgerufen von Bauen.ps1:
#   dist/Songstudio/     fertig entpackt für das Setup, startet schnell
#   dist/Songstudio.exe  portabel in einer Datei, entpackt sich bei jedem Start
import os
from pathlib import Path

HERE = Path(SPECPATH)
FFMPEG = os.environ["SONGSTUDIO_FFMPEG"]
LICENSE = os.environ["SONGSTUDIO_FFMPEG_LIZENZ"]
VERSION = os.environ["SONGSTUDIO_VERSIONSDATEI"]

a = Analysis(
    [str(HERE/"songstudio.py")],
    pathex=[str(HERE)],
    binaries=[(str(HERE/"x42/fat1.dll"), "x42")],
    datas=[(FFMPEG, "ffmpeg"), (LICENSE, "ffmpeg"), (str(HERE/"songstudio.ico"), "."),
           (str(HERE/"x42/COPYING"), "x42"), (str(HERE/"medien"), "medien")],
    # Build tools and help texts that other packages pull in.
    excludes=["setuptools", "pkg_resources", "pydoc_data", "lib2to3"],
)
pyz = PYZ(a.pure)
look = dict(name="Songstudio", console=False, icon=str(HERE/"songstudio.ico"), version=VERSION, upx=False)
installed = EXE(pyz, a.scripts, exclude_binaries=True, **look)
COLLECT(installed, a.binaries, a.datas, name="Songstudio", upx=False)
portable = EXE(pyz, a.scripts, a.binaries, a.datas, **look)
