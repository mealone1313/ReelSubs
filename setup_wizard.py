"""First-run checks and model downloads for ReelSubs."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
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


MODEL_REPOSITORIES = (
    "Systran/faster-whisper-large-v3",
    "pyannote/speaker-diarization-3.1",
    "pyannote/segmentation-3.0",
)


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


def runtime_status() -> list[str]:
    import standard_pipeline

    checks = [
        ("FFmpeg", shutil.which("ffmpeg")),
        ("FFprobe", shutil.which("ffprobe")),
        ("Ollama", shutil.which("ollama")),
        ("PyTorch", _module_available("torch")),
        ("Demucs", _module_available("demucs")),
        ("pyannote.audio", _module_available("pyannote.audio")),
        ("Hugging Face Hub", _module_available("huggingface_hub")),
    ]
    try:
        standard_pipeline.whisperx_executable()
        whisperx = True
    except RuntimeError:
        whisperx = False

    lines = [
        f"{'Ready' if found else 'Missing'} — {name}"
        for name, found in checks
    ]
    lines.append(f"{'Ready' if whisperx else 'Missing'} — WhisperX")
    ollama_ready, ollama_message = reelsubs_core.check_ollama()
    lines.append(
        f"{'Ready' if ollama_ready else 'Needs setup'} — {ollama_message}"
    )
    lines.append(f"CPU threads: {os.cpu_count() or 'unknown'}")
    memory = _available_memory_gib()
    lines.append(
        f"Available memory: {memory:.1f} GiB" if memory is not None
        else "Available memory: unknown"
    )
    hf_home = Path(
        os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")
    ).expanduser()
    torch_home = Path(
        os.environ.get("TORCH_HOME", Path.home() / ".cache" / "torch")
    ).expanduser()
    for label, path in (("Hugging Face cache", hf_home), ("PyTorch cache", torch_home)):
        free = _free_space_gib(path)
        lines.append(
            f"{label} free space: {free:.1f} GiB" if free is not None
            else f"{label} free space: unavailable"
        )
    return lines


def _download_prerequisite_errors() -> list[str]:
    import standard_pipeline

    errors = [
        f"Missing command: {command}"
        for command in ("ffmpeg", "ffprobe", "ollama")
        if shutil.which(command) is None
    ]
    errors.extend(
        f"Missing Python package: {name}"
        for name in ("torch", "demucs", "pyannote.audio", "huggingface_hub", "tqdm")
        if not _module_available(name)
    )
    try:
        standard_pipeline.whisperx_executable()
    except RuntimeError as error:
        errors.append(f"WhisperX is unavailable: {error}")

    ollama_ready, ollama_message = reelsubs_core.check_ollama()
    if (
        not ollama_ready
        and not ollama_message.startswith(
            f"the {reelsubs_core.OLLAMA_MODEL} model is not installed"
        )
    ):
        errors.append(f"Ollama is not ready: {ollama_message}")
    return errors


class ModelDownloadWorker(QThread):
    status = Signal(str)
    progress = Signal(int)
    succeeded = Signal()
    failed = Signal(str)

    def __init__(self, token: str, parent=None) -> None:
        super().__init__(parent)
        self.token = token

    def run(self) -> None:
        try:
            self._download_hugging_face_models()
            self._download_demucs_model()
            self._download_ollama_model()
        except Exception as error:
            details = str(error).replace(self.token, "[redacted]") if self.token else str(error)
            self.failed.emit(f"{type(error).__name__}: {details}")
            return
        self.progress.emit(100)
        self.succeeded.emit()

    def _download_hugging_face_models(self) -> None:
        from huggingface_hub import snapshot_download
        from tqdm.auto import tqdm

        for index, repository in enumerate(MODEL_REPOSITORIES):
            base = index * 20
            self.status.emit(f"Downloading Hugging Face model: {repository}")

            class ProgressTqdm(tqdm):
                def display(bar, msg=None, pos=None):
                    return None

                def update(bar, amount=1):
                    result = super(ProgressTqdm, bar).update(amount)
                    if bar.total:
                        fraction = min(1.0, bar.n / bar.total)
                        self.progress.emit(round(base + fraction * 20))
                    return result

            snapshot_download(
                repo_id=repository,
                token=self.token,
                tqdm_class=ProgressTqdm,
            )
            self.progress.emit((index + 1) * 20)

    def _download_demucs_model(self) -> None:
        self.status.emit("Downloading Demucs htdemucs weights")
        self.progress.emit(65)
        from demucs.pretrained import get_model

        get_model("htdemucs")
        self.progress.emit(75)

    def _download_ollama_model(self) -> None:
        executable = shutil.which("ollama")
        if executable is None:
            raise RuntimeError(
                "Ollama is not installed. Install and start Ollama, then retry."
            )
        self.status.emit(f"Downloading Ollama model: {reelsubs_core.OLLAMA_MODEL}")
        process = subprocess.Popen(
            [executable, "pull", reelsubs_core.OLLAMA_MODEL],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        if process.stdout is None:
            raise RuntimeError("Could not read Ollama download progress.")

        pending = bytearray()
        last_output = ""
        while chunk := os.read(process.stdout.fileno(), 4096):
            pending.extend(chunk)
            while b"\n" in pending or b"\r" in pending:
                newline_positions = [
                    position for marker in (b"\n", b"\r")
                    if (position := pending.find(marker)) >= 0
                ]
                end = min(newline_positions)
                line = bytes(pending[:end]).decode("utf-8", errors="replace").strip()
                del pending[:end + 1]
                if line:
                    last_output = line
                    match = re.search(r"(\d+(?:\.\d+)?)%", line)
                    if match:
                        self.progress.emit(
                            75 + round(float(match.group(1)) * 0.25)
                        )
                    self.status.emit(line)
        if pending:
            last_output = pending.decode("utf-8", errors="replace").strip()
            if last_output:
                self.status.emit(last_output)
        result = process.wait()
        if result:
            raise RuntimeError(
                f"ollama pull failed with exit code {result}: {last_output}"
            )


class SetupWizardDialog(QDialog):
    def __init__(
        self,
        token: str,
        access_accepted: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ReelSubs setup")
        self.setMinimumSize(680, 620)
        self.token_value = token
        self.access_accepted = access_accepted
        self.worker: ModelDownloadWorker | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("1 / Check this computer"))
        self.checks = QPlainTextEdit()
        self.checks.setReadOnly(True)
        self.checks.setMaximumHeight(190)
        layout.addWidget(self.checks)

        layout.addWidget(QLabel("2 / Accept model access and add your token"))
        access_text = QLabel(
            "Sign in to Hugging Face and accept the access terms for both "
            "pyannote models. ReelSubs cannot accept these terms for you."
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
        layout.addWidget(self.acceptance)

        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("Hugging Face token"))
        self.token_input = QLineEdit(token)
        self.token_input.setEchoMode(QLineEdit.Password)
        token_row.addWidget(self.token_input, 1)
        layout.addLayout(token_row)
        self.save_token_checkbox = QCheckBox(
            "Save token on this computer with owner-only permissions"
        )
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
        buttons.addWidget(self.refresh_button)
        buttons.addStretch()
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.skip_button)
        layout.addLayout(buttons)
        self._refresh_checks()

    def _refresh_checks(self) -> None:
        self.checks.setPlainText("\n".join(runtime_status()))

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
        if not self.acceptance.isChecked():
            QMessageBox.warning(
                self,
                "Model access not confirmed",
                "Accept both pyannote model access terms on Hugging Face first.",
            )
            return
        prerequisites = _download_prerequisite_errors()
        if prerequisites:
            QMessageBox.warning(
                self,
                "Application runtime is incomplete",
                "Install or repair these requirements before downloading models:\n\n"
                + "\n".join(prerequisites),
            )
            return
        cache_paths = (
            (
                "Hugging Face cache",
                Path(
                    os.environ.get(
                        "HF_HOME", Path.home() / ".cache" / "huggingface"
                    )
                ).expanduser(),
            ),
            (
                "PyTorch cache",
                Path(
                    os.environ.get(
                        "TORCH_HOME", Path.home() / ".cache" / "torch"
                    )
                ).expanduser(),
            ),
        )
        low_space = [
            label
            for label, path in cache_paths
            if (space := _free_space_gib(path)) is not None and space < 12
        ]
        if low_space:
            response = QMessageBox.question(
                self,
                "Low disk space",
                "Less than 12 GiB is available for "
                + " and ".join(low_space)
                + ". Model downloads need several GiB and may fail. Continue anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if response != QMessageBox.Yes:
                return

        token = self.token_input.text().strip()
        if not token:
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
        self.progress_bar.setValue(0)
        self.log.clear()
        self.status.setText("Starting model downloads…")
        self.worker = ModelDownloadWorker(token, self)
        self.worker.status.connect(self._on_status)
        self.worker.progress.connect(self.progress_bar.setValue)
        self.worker.succeeded.connect(self._on_success)
        self.worker.failed.connect(self._on_failure)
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

    def _on_thread_finished(self) -> None:
        self.download_button.setEnabled(True)
        self.refresh_button.setEnabled(True)
        self.skip_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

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

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.worker is not None and self.worker.isRunning():
            event.ignore()
            self.status.setText(
                "Model downloads are active. Wait for them to finish before closing."
            )
            return
        super().closeEvent(event)
