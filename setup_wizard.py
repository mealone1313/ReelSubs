"""First-run checks and model downloads for ReelSubs."""

from __future__ import annotations

import importlib.util
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

import reelsubs_core
import ollama_runtime


MODEL_REPOSITORIES = (
    "Systran/faster-whisper-large-v3",
    "pyannote/speaker-diarization-3.1",
    "pyannote/segmentation-3.0",
)
DEMUCS_WEIGHT_FILENAME = "955717e8-8726e21a.th"
RECOMMENDED_FREE_SPACE_GIB = 25.0
RECOMMENDED_MEMORY_GIB = 8.0


def _available_memory_gib() -> float | None:
    try:
        if sys.platform.startswith("linux"):
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024 / (1024**3)
        pages = os.sysconf("SC_AVPHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return pages * page_size / (1024**3)
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def _free_space_gib(path: Path) -> float | None:
    candidate = path
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    try:
        return shutil.disk_usage(candidate).free / (1024**3)
    except OSError:
        return None


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _cache_homes() -> tuple[Path, Path]:
    cache_home = Path(
        os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")
    ).expanduser()
    hf_home = Path(
        os.environ.get("HF_HOME", cache_home / "huggingface")
    ).expanduser()
    hf_hub_cache = Path(
        os.environ.get(
            "HF_HUB_CACHE",
            os.environ.get("HUGGINGFACE_HUB_CACHE", hf_home / "hub"),
        )
    ).expanduser()
    torch_home = Path(
        os.environ.get("TORCH_HOME", cache_home / "torch")
    ).expanduser()
    return hf_hub_cache, torch_home / "hub"


def _hugging_face_repository_cached(
    repository: str, hf_hub_cache: Path
) -> bool:
    try:
        from huggingface_hub import snapshot_download

        snapshot = Path(
            snapshot_download(
                repo_id=repository,
                cache_dir=str(hf_hub_cache),
                local_files_only=True,
            )
        )
        artifacts = list(snapshot.rglob("*"))
        return bool(artifacts) and all(
            artifact.resolve(strict=True).exists()
            for artifact in artifacts
        )
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def _demucs_model_cached(torch_hub: Path) -> bool:
    return (torch_hub / "checkpoints" / DEMUCS_WEIGHT_FILENAME).is_file()


def model_cache_status(mode: str = "full") -> list[str]:
    hf_hub_cache, torch_hub = _cache_homes()
    labels = (
        ("WhisperX large-v3", MODEL_REPOSITORIES[0]),
        ("pyannote speaker diarization", MODEL_REPOSITORIES[1]),
        ("pyannote segmentation", MODEL_REPOSITORIES[2]),
    )
    required_labels = labels if mode == "full" else labels[:1]
    lines = [
        (
            f"{'Cached' if _hugging_face_repository_cached(repository, hf_hub_cache) else 'Needs download'}"
            f" — {label}"
        )
        for label, repository in required_labels
    ]
    lines.append(
        f"{'Cached' if _demucs_model_cached(torch_hub) else 'Needs download'}"
        " — Demucs htdemucs"
    )
    if mode != "source":
        ollama_cached = ollama_runtime.model_cached()
        lines.append(
            (
                f"{'Cached' if ollama_cached else 'Needs download'} — "
                f"{reelsubs_core.OLLAMA_MODEL}"
            )
        )
    return lines


def runtime_status(mode: str = "full") -> list[str]:
    import standard_pipeline

    checks = [
        ("PyTorch", _module_available("torch")),
        ("Demucs", _module_available("demucs")),
    ]
    if mode == "full":
        checks.extend(
            (
                ("pyannote.audio", _module_available("pyannote.audio")),
                ("Hugging Face Hub", _module_available("huggingface_hub")),
            )
        )
    try:
        standard_pipeline.whisperx_executable()
        whisperx = True
    except RuntimeError:
        whisperx = False
    try:
        standard_pipeline.ffmpeg_executable()
        ffmpeg = True
    except RuntimeError:
        ffmpeg = False

    lines = [
        f"{'Ready' if found else 'Missing'} — {name}"
        for name, found in checks
    ]
    lines.append(f"{'Ready' if whisperx else 'Missing'} — WhisperX")
    lines.append(f"{'Ready' if ffmpeg else 'Missing'} — FFmpeg")
    if mode != "source":
        lines.append(ollama_runtime.runtime_status())
    lines.append(f"CPU threads: {os.cpu_count() or 'unknown'}")
    memory = _available_memory_gib()
    if memory is None:
        lines.append("Available memory: unknown")
    elif memory < RECOMMENDED_MEMORY_GIB:
        lines.append(
            f"Limited — available memory: {memory:.1f} GiB "
            f"(recommended: {RECOMMENDED_MEMORY_GIB:.0f} GiB or more)"
        )
    else:
        lines.append(f"Available memory: {memory:.1f} GiB")
    hf_hub_cache, torch_hub = _cache_homes()
    for label, path in (("Hugging Face cache", hf_hub_cache), ("PyTorch cache", torch_hub)):
        free = _free_space_gib(path)
        lines.append(
            f"{label} free space: {free:.1f} GiB" if free is not None
            else f"{label} free space: unavailable"
        )
    lines.extend(model_cache_status(mode))
    return lines


def _download_prerequisite_errors(mode: str = "full") -> list[str]:
    import standard_pipeline

    errors: list[str] = []
    try:
        standard_pipeline.ffmpeg_executable()
    except RuntimeError as error:
        errors.append(f"FFmpeg is unavailable: {error}")
    packages = ["imageio_ffmpeg", "torch", "demucs", "tqdm", "zstandard"]
    if mode == "full":
        packages.extend(("pyannote.audio", "huggingface_hub"))
    errors.extend(
        f"Missing Python package: {name}"
        for name in packages
        if not _module_available(name)
    )
    try:
        standard_pipeline.whisperx_executable()
    except RuntimeError as error:
        errors.append(f"WhisperX is unavailable: {error}")

    return errors


class ModelDownloadWorker(QThread):
    status = Signal(str)
    progress = Signal(int)
    succeeded = Signal()
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, token: str, mode: str = "full", parent=None) -> None:
        super().__init__(parent)
        self.token = token
        self.mode = mode
        self.cancel_event = threading.Event()
        self.process: subprocess.Popen[bytes] | None = None

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            if self.mode != "source":
                self._download_ollama_runtime()
            self._download_hugging_face_models()
            self._download_demucs_model()
            if self.mode != "source":
                self._download_ollama_model()
        except DownloadCancelled:
            self.cancelled.emit()
            return
        except Exception as error:
            details = str(error).replace(self.token, "[redacted]") if self.token else str(error)
            self.failed.emit(f"{type(error).__name__}: {details}")
            return
        self.progress.emit(100)
        self.succeeded.emit()

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise DownloadCancelled()

    def _download_ollama_runtime(self) -> None:
        self._check_cancelled()
        existing = ollama_runtime.executable()
        if existing is not None:
            self.status.emit(f"Using existing Ollama runtime: {existing}")
            self.progress.emit(15)
            return
        self.status.emit(
            f"Installing managed Ollama runtime {ollama_runtime.OLLAMA_VERSION}"
        )

        def report_progress(downloaded: int, total: int) -> None:
            self._check_cancelled()
            if total > 0:
                self.progress.emit(round(downloaded / total * 15))

        executable = ollama_runtime.install_runtime(report_progress)
        if not executable.is_file():
            raise RuntimeError("The managed Ollama runtime was not installed.")
        self.progress.emit(15)

    def _download_hugging_face_models(self) -> None:
        self._check_cancelled()
        from huggingface_hub import snapshot_download
        from tqdm.auto import tqdm

        repositories = (
            MODEL_REPOSITORIES
            if self.mode == "full"
            else MODEL_REPOSITORIES[:1]
        )
        interval = 45 / len(repositories)
        for index, repository in enumerate(repositories):
            base = round(15 + index * interval)
            self.status.emit(f"Downloading Hugging Face model: {repository}")

            class ProgressTqdm(tqdm):
                def display(bar, msg=None, pos=None):
                    return None

                def update(bar, amount=1):
                    self._check_cancelled()
                    result = super(ProgressTqdm, bar).update(amount)
                    if bar.total:
                        fraction = min(1.0, bar.n / bar.total)
                        self.progress.emit(round(base + fraction * interval))
                    return result

            snapshot_download(
                repo_id=repository,
                token=self.token,
                tqdm_class=ProgressTqdm,
            )
            self._check_cancelled()
            self.progress.emit(round(base + interval))

    def _download_demucs_model(self) -> None:
        self._check_cancelled()
        self.status.emit("Downloading Demucs htdemucs weights")
        self.progress.emit(65)
        if getattr(sys, "frozen", False):
            command = [
                sys.executable,
                "--reelsubs-worker",
                "demucs-download",
            ]
        else:
            command = [
                sys.executable,
                "-c",
                "from demucs.pretrained import get_model; get_model('htdemucs')",
            ]
        self._run_download_process(command, "Demucs model download", 65)
        self.progress.emit(75)

    def _download_ollama_model(self) -> None:
        self._check_cancelled()
        executable = ollama_runtime.executable()
        if executable is None:
            raise RuntimeError(
                "The managed Ollama runtime is unavailable. Retry the runtime download."
            )
        self.status.emit(f"Downloading Ollama model: {reelsubs_core.OLLAMA_MODEL}")
        with ollama_runtime.OllamaServer():
            environment = os.environ.copy()
            environment["OLLAMA_HOST"] = ollama_runtime.base_url().removeprefix(
                "http://"
            ).removeprefix("https://")
            if Path(executable) == ollama_runtime.managed_executable():
                environment["OLLAMA_MODELS"] = str(
                    ollama_runtime.models_directory()
                )
            self._run_download_process(
                [executable, "pull", reelsubs_core.OLLAMA_MODEL],
                "ollama pull",
                75,
                environment=environment,
            )

    def _run_download_process(
        self,
        command: list[str],
        description: str,
        progress_base: int,
        *,
        environment: dict[str, str] | None = None,
    ) -> None:
        self._check_cancelled()
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
            env=environment,
            **reelsubs_core.process_group_kwargs(),
        )
        self.process = process
        chunks: queue.Queue[bytes | None] = queue.Queue()
        if process.stdout is None:
            self.process = None
            reelsubs_core.terminate_process_group(process)
            raise RuntimeError(f"Could not read {description} progress.")

        def read_output() -> None:
            assert process.stdout is not None
            try:
                while chunk := process.stdout.read(4096):
                    chunks.put(chunk)
            finally:
                chunks.put(None)

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        pending = bytearray()
        last_output = ""
        reader_finished = False
        try:
            self._check_cancelled()
            while not reader_finished:
                self._check_cancelled()
                try:
                    chunk = chunks.get(timeout=0.1)
                except queue.Empty:
                    continue
                if chunk is None:
                    reader_finished = True
                    continue
                pending.extend(chunk)
                while b"\n" in pending or b"\r" in pending:
                    newline_positions = [
                        position
                        for marker in (b"\n", b"\r")
                        if (position := pending.find(marker)) >= 0
                    ]
                    end = min(newline_positions)
                    line = bytes(pending[:end]).decode(
                        "utf-8", errors="replace"
                    ).strip()
                    del pending[:end + 1]
                    if line:
                        last_output = line
                        match = re.search(r"(\d+(?:\.\d+)?)%", line)
                        if match:
                            self.progress.emit(
                                progress_base + round(float(match.group(1)) * 0.25)
                            )
                        self.status.emit(line)
            if pending:
                last_output = pending.decode(
                    "utf-8", errors="replace"
                ).strip()
                if last_output:
                    self.status.emit(last_output)
            result = process.wait()
            self._check_cancelled()
            if result:
                raise RuntimeError(
                    f"{description} failed with exit code {result}: {last_output}"
                )
        finally:
            if process.poll() is None or self.cancel_event.is_set():
                reelsubs_core.terminate_process_group(process)
            else:
                process.wait()
            reader.join()
            if process.stdout is not None:
                process.stdout.close()
            self.process = None


class DownloadCancelled(RuntimeError):
    pass


class SetupWizardDialog(QDialog):
    def __init__(
        self,
        token: str,
        access_accepted: bool,
        parent: QWidget | None = None,
        mode: str = "full",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ReelSubs setup")
        self.setMinimumSize(680, 620)
        self.token_value = token
        self.access_accepted = access_accepted
        self.mode = mode
        self.worker: ModelDownloadWorker | None = None
        self.close_after_downloads = False

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("1 / Check this computer"))
        self.checks = QPlainTextEdit()
        self.checks.setReadOnly(True)
        self.checks.setMaximumHeight(190)
        layout.addWidget(self.checks)

        layout.addWidget(QLabel("2 / Accept model access and add your token"))
        access_text = QLabel(
            (
                "Sign in to Hugging Face and accept the access terms for both "
                "pyannote models. ReelSubs cannot accept these terms for you."
            )
            if mode == "full"
            else (
                "This output mode does not use pyannote. Hugging Face model "
                "access and a token are not required."
            )
        )
        access_text.setWordWrap(True)
        layout.addWidget(access_text)
        links = QHBoxLayout()
        for label, url in (
            (
                "Speaker diarization model",
                "https://huggingface.co/pyannote/speaker-diarization-3.1",
            ),
            (
                "Segmentation model",
                "https://huggingface.co/pyannote/segmentation-3.0",
            ),
        ):
            button = QPushButton(label)
            button.clicked.connect(
                lambda _checked=False, target=url: self._open_model_page(target)
            )
            links.addWidget(button)
        layout.addLayout(links)

        self.acceptance = QCheckBox(
            "I accepted both model access terms on Hugging Face"
        )
        self.acceptance.setChecked(access_accepted)
        self.acceptance.toggled.connect(self._save_acceptance)
        self.acceptance.setEnabled(mode == "full")
        layout.addWidget(self.acceptance)

        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("Hugging Face token"))
        self.token_input = QLineEdit(token)
        self.token_input.setEchoMode(QLineEdit.Password)
        self.token_input.setEnabled(mode == "full")
        token_row.addWidget(self.token_input, 1)
        layout.addLayout(token_row)
        self.save_token_checkbox = QCheckBox(
            "Save token on this computer with owner-only permissions"
        )
        self.save_token_checkbox.setEnabled(mode == "full")
        layout.addWidget(self.save_token_checkbox)

        self.status = QLabel("Ready to check or download models.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(300)
        layout.addWidget(self.log, 1)

        buttons = QHBoxLayout()
        self.refresh_button = QPushButton("Refresh checks")
        self.refresh_button.clicked.connect(self._refresh_checks)
        self.download_button = QPushButton("Download required models")
        self.download_button.setObjectName("accent")
        self.download_button.clicked.connect(self._start_downloads)
        self.skip_button = QPushButton("Skip for now")
        self.skip_button.clicked.connect(self._skip)
        self.cancel_button = QPushButton("Cancel downloads")
        self.cancel_button.clicked.connect(self._cancel_downloads)
        self.cancel_button.setEnabled(False)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch()
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.skip_button)
        layout.addLayout(buttons)
        self._refresh_checks()

    def _refresh_checks(self) -> None:
        self.checks.setPlainText("\n".join(runtime_status(self.mode)))

    def _save_acceptance(self, accepted: bool) -> None:
        try:
            reelsubs_core.save_model_access_acceptance(accepted)
        except OSError as error:
            QMessageBox.critical(
                self,
                "Could not save model access status",
                f"Unable to update the local acceptance record: {error}",
            )
            self.acceptance.blockSignals(True)
            self.acceptance.setChecked(
                reelsubs_core.is_model_access_accepted()
            )
            self.acceptance.blockSignals(False)
            return
        self.access_accepted = accepted

    def _open_model_page(self, url: str) -> None:
        if not QDesktopServices.openUrl(QUrl(url)):
            QMessageBox.warning(
                self,
                "Could not open Hugging Face",
                f"Open this model page in your browser:\n{url}",
            )

    def _start_downloads(self) -> None:
        if self.mode == "full" and not self.acceptance.isChecked():
            QMessageBox.warning(
                self,
                "Model access not confirmed",
                "Accept both pyannote model access terms on Hugging Face first.",
            )
            return
        prerequisites = _download_prerequisite_errors(self.mode)
        if prerequisites:
            QMessageBox.warning(
                self,
                "Application runtime is incomplete",
                "Install or repair these requirements before downloading models:\n\n"
                + "\n".join(prerequisites),
            )
            return
        hf_hub_cache, torch_hub = _cache_homes()
        cache_paths = (
            ("Hugging Face cache", hf_hub_cache),
            ("PyTorch cache", torch_hub),
        )
        low_space = [
            label
            for label, path in cache_paths
            if (space := _free_space_gib(path)) is not None
            and space < RECOMMENDED_FREE_SPACE_GIB
        ]
        if low_space:
            response = QMessageBox.question(
                self,
                "Low disk space",
                f"Less than {RECOMMENDED_FREE_SPACE_GIB:.0f} GiB is available for "
                + " and ".join(low_space)
                + ". Model downloads need several GiB and may fail. Continue anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if response != QMessageBox.Yes:
                return

        token = self.token_input.text().strip()
        if self.mode == "full" and not token:
            QMessageBox.warning(
                self, "Hugging Face token required",
                "Enter a Hugging Face token for the account with model access.",
            )
            return
        if self.save_token_checkbox.isChecked():
            try:
                reelsubs_core.save_token(token)
            except (OSError, ValueError) as error:
                QMessageBox.critical(
                    self, "Could not save token", str(error)
                )
                return

        self.token_value = token
        self.download_button.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.skip_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress_bar.setValue(0)
        self.log.clear()
        self.status.setText("Starting model downloads…")
        self.log.appendPlainText(
            "Completed files are cached. If a download is interrupted, retrying "
            "will reuse the files already downloaded."
        )
        self.worker = ModelDownloadWorker(token, self.mode, self)
        self.worker.status.connect(self._on_status)
        self.worker.progress.connect(self.progress_bar.setValue)
        self.worker.succeeded.connect(self._on_success)
        self.worker.failed.connect(self._on_failure)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.finished.connect(self._on_thread_finished)
        self.worker.start()

    def _on_status(self, message: str) -> None:
        self.status.setText(message)
        self.log.appendPlainText(message)

    def _on_success(self) -> None:
        self.status.setText(
            "Model downloads completed. Review the checks before processing."
        )
        self.log.appendPlainText("All required model downloads completed.")
        try:
            reelsubs_core.save_setup_wizard_dismissed(True)
        except OSError as error:
            self.log.appendPlainText(
                f"Could not save setup preference; the wizard may reopen: {error}"
            )
        self.skip_button.setText("Close")
        self._refresh_checks()

    def _on_failure(self, message: str) -> None:
        self.status.setText(f"Download failed. Fix the issue and retry: {message}")
        self.log.appendPlainText(message)
        self.download_button.setText("Retry downloads")

    def _on_cancelled(self) -> None:
        self.status.setText("Model downloads cancelled. You can safely close or retry.")
        self.log.appendPlainText("Model downloads cancelled.")
        self.download_button.setText("Retry downloads")

    def _on_thread_finished(self) -> None:
        self.download_button.setEnabled(True)
        self.refresh_button.setEnabled(True)
        self.skip_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None
        if self.close_after_downloads:
            self.close_after_downloads = False
            self.reject()

    def _cancel_downloads(self) -> None:
        if self.worker is not None:
            self.worker.request_cancel()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling model downloads; waiting for cleanup…")

    def _skip(self) -> None:
        try:
            reelsubs_core.save_setup_wizard_dismissed(True)
        except OSError as error:
            QMessageBox.critical(
                self,
                "Could not save setup preference",
                f"The setup wizard will appear again next launch: {error}",
            )
        self.reject()

    def _active_download_worker(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def reject(self) -> None:
        if self._active_download_worker():
            if self.close_after_downloads:
                return
            response = QMessageBox.question(
                self,
                "Model downloads are active",
                "Cancel the active model downloads and wait for them to stop "
                "before closing setup?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if response != QMessageBox.Yes:
                return
            if not self._active_download_worker():
                super().reject()
                return
            self.close_after_downloads = True
            self._cancel_downloads()
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._active_download_worker():
            event.ignore()
            if self.close_after_downloads:
                return
            response = QMessageBox.question(
                self,
                "Model downloads are active",
                "Cancel the active model downloads and wait for them to stop "
                "before closing setup?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if response == QMessageBox.Yes:
                if not self._active_download_worker():
                    event.accept()
                    super().closeEvent(event)
                    return
                self.close_after_downloads = True
                self._cancel_downloads()
            return
        super().closeEvent(event)
