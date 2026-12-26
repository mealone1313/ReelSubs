from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all, copy_metadata


project = Path(SPECPATH).parent
datas = [(str(project / "icons" / "reelsubs.png"), "icons")]
datas += copy_metadata("whisperx")
binaries = []
hiddenimports = [
    "ollama_runtime",
    "reelsubs_core",
    "setup_wizard",
    "standard_pipeline",
]
packages = [
    "demucs",
    "faster_whisper",
    "huggingface_hub",
    "imageio_ffmpeg",
    "pyannote",
    "torch",
    "torchaudio",
    "whisperx",
]
if sys.platform == "darwin":
    packages.append("torchcodec")

for package in packages:
    package_datas, package_binaries, package_hidden = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hidden

analysis = Analysis(
    [str(project / "reelsubs_qt.py")],
    pathex=[str(project)],
    binaries=binaries,
    datas=datas,
    hiddenimports=list(dict.fromkeys(hiddenimports)),
    excludes=["PySide6.scripts"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="ReelSubs",
    console=False,
)
collection = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="ReelSubs",
)
