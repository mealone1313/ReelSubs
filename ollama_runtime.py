"""Download and manage a private Ollama runtime for ReelSubs."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any


OLLAMA_VERSION = "v0.40.26"
OLLAMA_MODEL = "qwen3:8b"
OLLAMA_ASSETS = {
    "Linux-x86_64": {
        "name": "ollama-linux-amd64.tar.zst",
        "sha256": "af4d3fd9162092b20626fcf1c28903d45fffe4b32a58a10343121467122a802d",
    },
    "Linux-aarch64": {
        "name": "ollama-linux-arm64.tar.zst",
        "sha256": "9be76f2e6c315b9d60b4a4bdcf6620e91bb742ab238f0daffb71a4c8e110aaaa",
    },
    "Darwin-x86_64": {
        "name": "ollama-darwin.tgz",
        "sha256": "9398294c675959cbe0e01aa87682dc01efd36a38d307eaa7ce1ba4bae040ab3c",
    },
    "Darwin-aarch64": {
        "name": "ollama-darwin.tgz",
        "sha256": "9398294c675959cbe0e01aa87682dc01efd36a38d307eaa7ce1ba4bae040ab3c",
    },
    "Windows-x86_64": {
        "name": "ollama-windows-amd64.zip",
        "sha256": "29af00634c3e9122d0c48bc4973b96b5a1fd62ce359b0a25043c36c522bfc891",
    },
    "Windows-aarch64": {
        "name": "ollama-windows-arm64.zip",
        "sha256": "fe1fd4d173883f2f4cc2dee2b33df05412afdc7ca4635690a3048aaa67687984",
    },
}
OLLAMA_ASSET_BASE_URL = (
    f"https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}"
)
DEFAULT_EXTERNAL_URL = "http://127.0.0.1:11434"
DEFAULT_MANAGED_URL = "http://127.0.0.1:11435"
STARTUP_TIMEOUT_SECONDS = 30.0


def cache_directory() -> Path:
    configured = os.environ.get("REELSUB_OLLAMA_HOME")
    if configured:
        return Path(configured).expanduser()
    if platform.system() == "Windows":
        cache_home = Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        )
    elif platform.system() == "Darwin":
        cache_home = Path.home() / "Library" / "Caches"
    else:
        cache_home = Path(
            os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")
        )
    return cache_home / "ReelSubs" / "ollama"


def managed_runtime_directory() -> Path:
    return cache_directory() / OLLAMA_VERSION


def managed_executable() -> Path:
    if platform.system() == "Windows":
        return managed_runtime_directory() / "ollama.exe"
    return managed_runtime_directory() / "bin" / "ollama"


def models_directory() -> Path:
    return cache_directory() / "models"


def executable() -> str | None:
    configured = os.environ.get("REELSUB_OLLAMA")
    if configured:
        configured_path = Path(configured).expanduser()
        return str(configured_path) if configured_path.is_file() else None
    bundled = managed_executable()
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    return shutil.which("ollama")


def _normalized_url(value: str) -> str:
    value = value.strip()
    if "://" not in value:
        value = f"http://{value}"
    return value.rstrip("/")


def base_url() -> str:
    configured = os.environ.get("REELSUB_OLLAMA_BASE_URL")
    if configured:
        return _normalized_url(configured)
    ollama_host = os.environ.get("OLLAMA_HOST")
    if ollama_host:
        return _normalized_url(ollama_host)
    if managed_executable().is_file():
        return DEFAULT_MANAGED_URL
    return DEFAULT_EXTERNAL_URL


def _request_json(path: str, timeout: float = 3.0) -> dict[str, Any]:
    request = urllib.request.Request(f"{base_url()}/{path.lstrip('/')}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except (
        OSError,
        TimeoutError,
        urllib.error.URLError,
        json.JSONDecodeError,
    ) as error:
        raise RuntimeError(f"Ollama is not responding at {base_url()}: {error}") from error
    if not isinstance(payload, dict):
        raise RuntimeError("Ollama returned an invalid JSON response.")
    return payload


def check_runtime() -> tuple[bool, str]:
    try:
        payload = _request_json("api/tags")
    except RuntimeError as error:
        runtime = executable()
        if runtime:
            return False, f"installed but not running ({runtime}): {error}"
        return False, f"runtime is not installed: {error}"
    models = payload.get("models", [])
    names = {
        str(item.get("name") or item.get("model"))
        for item in models
        if isinstance(item, dict)
    }
    if OLLAMA_MODEL not in names:
        return False, f"the {OLLAMA_MODEL} model is not installed"
    return True, f"Ollama and {OLLAMA_MODEL} are ready at {base_url()}"


def runtime_status() -> str:
    installed = executable()
    if installed is None:
        return f"Needs download — managed Ollama {OLLAMA_VERSION}"
    if Path(installed) == managed_executable():
        return f"Ready — managed Ollama {OLLAMA_VERSION}"
    return f"Ready — external Ollama runtime ({installed})"


def model_cached() -> bool:
    manifest = (
        models_directory()
        / "manifests"
        / "registry.ollama.ai"
        / "library"
        / "qwen3"
        / "8b"
    )
    if manifest.is_file():
        return True
    try:
        payload = _request_json("api/tags")
    except RuntimeError:
        return False
    return any(
        isinstance(item, dict)
        and (item.get("name") or item.get("model")) == OLLAMA_MODEL
        for item in payload.get("models", [])
    )


def current_asset() -> dict[str, str]:
    machine = platform.machine().lower()
    aliases = {
        "amd64": "x86_64",
        "x86_64": "x86_64",
        "arm64": "aarch64",
        "aarch64": "aarch64",
    }
    key = f"{platform.system()}-{aliases.get(machine)}"
    if key not in OLLAMA_ASSETS:
        raise RuntimeError(
            f"Unsupported Ollama platform: {platform.system()} {platform.machine()}"
        )
    return OLLAMA_ASSETS[key]


def _download_file(
    url: str,
    destination: Path,
    progress: Callable[[int, int], None] | None = None,
) -> None:
    request = urllib.request.Request(
        url, headers={"User-Agent": f"ReelSubs/{OLLAMA_VERSION}"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length", "0") or "0")
        downloaded = 0
        with destination.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                downloaded += len(chunk)
                if progress is not None:
                    progress(downloaded, total)


def _extract_archive(archive_path: Path) -> None:
    archive_name = archive_path.name.removesuffix(".part")
    if archive_name.endswith(".zip"):
        _extract_zip(archive_path)
        return
    if archive_name.endswith(".tgz"):
        _extract_tar_gzip(archive_path)
        return
    _extract_tar_zstd(archive_path)


def _extract_zip(archive_path: Path) -> None:
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        _stage_archive_members(
            archive_path,
            (
                (
                    member.filename,
                    archive.open(member),
                    member.external_attr >> 16,
                    None,
                    False,
                )
                for member in members
                if not member.is_dir()
            ),
        )


def _extract_tar_gzip(archive_path: Path) -> None:
    with tarfile.open(archive_path, mode="r:gz") as archive:
        _stage_archive_members(
            archive_path,
            _tar_members(archive),
        )


def _tar_members(archive: tarfile.TarFile):
    for member in archive:
        if member.issym() or member.islnk():
            yield member.name, None, member.mode, member.linkname, member.issym()
            continue
        if not member.isfile():
            continue
        extracted = archive.extractfile(member)
        if extracted is None:
            raise RuntimeError(f"Could not extract Ollama member: {member.name}")
        yield member.name, extracted, member.mode, None, False


def _extract_tar_zstd(archive_path: Path) -> None:
    try:
        import zstandard
    except ImportError as error:
        raise RuntimeError(
            "The zstandard package is required to install the managed Ollama runtime."
        ) from error

    with archive_path.open("rb") as compressed:
        decompressor = zstandard.ZstdDecompressor()
        with decompressor.stream_reader(compressed) as stream:
            with tarfile.open(fileobj=stream, mode="r|") as archive:
                _stage_archive_members(archive_path, _tar_members(archive))


def _stage_archive_members(
    archive_path: Path, members: Any
) -> None:
    destination = managed_runtime_directory()
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(prefix=f".{OLLAMA_VERSION}-", dir=destination.parent)
    )
    try:
        for member_name, source, mode, link_name, symbolic in members:
            target = (temporary / member_name).resolve()
            try:
                target.relative_to(temporary.resolve())
            except ValueError as error:
                raise RuntimeError(
                    f"Unsafe Ollama archive path: {member_name}"
                ) from error
            target.parent.mkdir(parents=True, exist_ok=True)
            if source is None:
                link_name = link_name or ""
                link_target = (
                    target.parent / link_name
                    if symbolic
                    else temporary / link_name
                ).resolve()
                try:
                    link_target.relative_to(temporary.resolve())
                except ValueError as error:
                    raise RuntimeError(
                        f"Unsafe Ollama link target: {member_name} -> {link_name}"
                    ) from error
                relative_target = os.path.relpath(link_target, target.parent)
                target.symlink_to(relative_target)
                continue
            with source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            if platform.system() != "Windows":
                target.chmod((mode or 0o755) & 0o777)
        executable_name = "ollama.exe" if platform.system() == "Windows" else "ollama"
        candidates = [
            path
            for path in temporary.rglob(executable_name)
            if path.is_file()
        ]
        if not candidates:
            raise RuntimeError(
                f"The Ollama archive did not contain {executable_name}."
            )
        installed = managed_executable()
        replacement = candidates[0]
        bin_directory = temporary / "bin"
        if platform.system() == "Darwin":
            bin_directory.mkdir(exist_ok=True)
            for companion in list(replacement.parent.iterdir()):
                if companion == bin_directory:
                    continue
                shutil.move(companion, bin_directory / companion.name)
        elif platform.system() != "Windows":
            bin_directory.mkdir(exist_ok=True)
            if replacement != bin_directory / executable_name:
                shutil.copy2(replacement, bin_directory / executable_name)
        if destination.exists():
            shutil.rmtree(destination)
        temporary.rename(destination)
        if platform.system() != "Windows":
            installed.chmod(0o755)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def install_runtime(
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    installed = managed_executable()
    if installed.is_file() and os.access(installed, os.X_OK):
        return installed
    asset = current_asset()
    root = cache_directory()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive_path = root / f"{asset['name']}.part"
    try:
        _download_file(
            f"{OLLAMA_ASSET_BASE_URL}/{asset['name']}",
            archive_path,
            progress,
        )
        digest = hashlib.sha256()
        with archive_path.open("rb") as archive:
            while chunk := archive.read(1024 * 1024):
                digest.update(chunk)
        if digest.hexdigest() != asset["sha256"]:
            raise RuntimeError(
                f"Checksum mismatch for {asset['name']}; the partial download was discarded."
            )
        _extract_archive(archive_path)
    finally:
        archive_path.unlink(missing_ok=True)
    return managed_executable()


class OllamaServer:
    def __init__(self) -> None:
        self.process: subprocess.Popen[bytes] | None = None
        self._log: Any | None = None

    def __enter__(self) -> "OllamaServer":
        ready, _ = check_runtime()
        if ready or self._responding_with_missing_model():
            return self
        runtime = executable()
        if runtime is None:
            raise RuntimeError(
                "Ollama is not installed. Run Setup / model downloads first."
            )
        cache_directory().mkdir(mode=0o700, parents=True, exist_ok=True)
        log_path = cache_directory() / "server.log"
        self._log = log_path.open("ab")
        environment = os.environ.copy()
        environment["OLLAMA_HOST"] = base_url().removeprefix("http://").removeprefix(
            "https://"
        )
        if Path(runtime) == managed_executable():
            models_directory().mkdir(mode=0o700, parents=True, exist_ok=True)
            environment["OLLAMA_MODELS"] = str(models_directory())
        try:
            self.process = subprocess.Popen(
                [runtime, "serve"],
                stdout=self._log,
                stderr=subprocess.STDOUT,
                env=environment,
            )
            deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if self._responding_with_missing_model():
                    return self
                if self.process.poll() is not None:
                    raise RuntimeError(
                        f"Ollama exited during startup; see {log_path}."
                    )
                time.sleep(0.25)
            raise RuntimeError(
                f"Ollama did not start within 30 seconds; see {log_path}."
            )
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def _responding_with_missing_model(self) -> bool:
        try:
            _request_json("api/tags")
        except RuntimeError:
            return False
        return True

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self._log is not None:
            self._log.close()
        self.process = None
        self._log = None
