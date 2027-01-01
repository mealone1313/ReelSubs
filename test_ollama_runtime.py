import io
import json
import os
import tarfile
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import ollama_runtime
from PySide6.QtWidgets import QMessageBox

from setup_wizard import ModelDownloadWorker, SetupWizardDialog


class OllamaRuntimeTests(unittest.TestCase):
    def test_current_asset_selects_windows_and_macos_downloads(self):
        with (
            patch("ollama_runtime.platform.system", return_value="Windows"),
            patch("ollama_runtime.platform.machine", return_value="AMD64"),
        ):
            self.assertEqual(
                ollama_runtime.current_asset()["name"],
                "ollama-windows-amd64.zip",
            )
        with (
            patch("ollama_runtime.platform.system", return_value="Darwin"),
            patch("ollama_runtime.platform.machine", return_value="arm64"),
        ):
            self.assertEqual(
                ollama_runtime.current_asset()["name"],
                "ollama-darwin.tgz",
            )

    def test_extracts_windows_zip_to_managed_runtime(self):
        with TemporaryDirectory() as directory:
            archive_path = Path(directory) / "ollama-windows-amd64.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("ollama.exe", b"windows-runtime")
                archive.writestr("lib/ollama/model.dll", b"library")
            cache = Path(directory) / "cache"

            with (
                patch("ollama_runtime.platform.system", return_value="Windows"),
                patch(
                    "ollama_runtime.cache_directory", return_value=cache
                ),
            ):
                ollama_runtime._extract_archive(archive_path)

                self.assertEqual(
                    ollama_runtime.managed_executable().read_bytes(),
                    b"windows-runtime",
                )
                self.assertTrue(
                    (
                        ollama_runtime.managed_runtime_directory()
                        / "lib"
                        / "ollama"
                        / "model.dll"
                    ).is_file()
                )

    def test_extracts_macos_runtime_with_companion_binaries(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            source.mkdir()
            (source / "ollama").write_bytes(b"ollama")
            (source / "llama-server").write_bytes(b"helper")
            (source / "libllama.1.dylib").write_bytes(b"library")
            archive_path = Path(directory) / "ollama-darwin.tgz"
            with tarfile.open(archive_path, "w:gz") as archive:
                archive.add(source / "ollama", arcname="ollama")
                archive.add(source / "llama-server", arcname="llama-server")
                archive.add(
                    source / "libllama.1.dylib",
                    arcname="libllama.1.dylib",
                )
                link = tarfile.TarInfo("libllama.dylib")
                link.type = tarfile.SYMTYPE
                link.linkname = "libllama.1.dylib"
                archive.addfile(link)
            cache = Path(directory) / "cache"

            with (
                patch("ollama_runtime.platform.system", return_value="Darwin"),
                patch("ollama_runtime.cache_directory", return_value=cache),
            ):
                ollama_runtime._extract_archive(archive_path)

                runtime = ollama_runtime.managed_runtime_directory() / "bin"
                self.assertTrue((runtime / "ollama").is_file())
                self.assertTrue((runtime / "llama-server").is_file())
                self.assertTrue((runtime / "libllama.dylib").is_symlink())
                self.assertEqual(
                    (runtime / "libllama.dylib").read_bytes(), b"library"
                )

    def test_cache_directory_uses_native_windows_and_macos_roots(self):
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"}),
            patch("ollama_runtime.platform.system", return_value="Windows"),
        ):
            self.assertEqual(
                ollama_runtime.cache_directory().parts[-2:],
                ("ReelSubs", "ollama"),
            )
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("ollama_runtime.platform.system", return_value="Darwin"),
            patch(
                "ollama_runtime.Path.home",
                return_value=Path("/Users/test"),
            ),
        ):
            self.assertEqual(
                ollama_runtime.cache_directory(),
                Path("/Users/test/Library/Caches/ReelSubs/ollama"),
            )

    def test_base_url_uses_private_managed_port(self):
        with (
            TemporaryDirectory() as directory,
            patch.dict(os.environ, {}, clear=True),
            patch(
                "ollama_runtime.managed_executable",
                return_value=Path(directory) / "bin" / "ollama",
            ),
        ):
            (Path(directory) / "bin").mkdir()
            managed = Path(directory) / "bin" / "ollama"
            managed.touch()

            self.assertEqual(
                ollama_runtime.base_url(),
                ollama_runtime.DEFAULT_MANAGED_URL,
            )

    def test_check_runtime_reports_qwen_model(self):
        response = io.BytesIO(
            json.dumps(
                {"models": [{"name": "llama3:latest"}, {"name": "qwen3:8b"}]}
            ).encode()
        )
        with (
            patch(
                "ollama_runtime.executable",
                return_value="/cache/ReelSubs/ollama/bin/ollama",
            ),
            patch(
                "ollama_runtime.urllib.request.urlopen",
                return_value=response,
            ),
        ):
            ready, message = ollama_runtime.check_runtime()

        self.assertTrue(ready)
        self.assertIn("qwen3:8b are ready", message)

    def test_check_runtime_reports_missing_model(self):
        response = io.BytesIO(json.dumps({"models": []}).encode())
        with patch(
            "ollama_runtime.urllib.request.urlopen", return_value=response
        ):
            ready, message = ollama_runtime.check_runtime()

        self.assertFalse(ready)
        self.assertIn("qwen3:8b model is not installed", message)

    def test_model_cached_uses_managed_manifest_without_server(self):
        with TemporaryDirectory() as directory:
            manifest = (
                Path(directory)
                / "manifests"
                / "registry.ollama.ai"
                / "library"
                / "qwen3"
                / "8b"
            )
            manifest.parent.mkdir(parents=True)
            manifest.write_text("manifest", encoding="utf-8")
            with (
                patch(
                    "ollama_runtime.models_directory",
                    return_value=Path(directory),
                ),
                patch("ollama_runtime._request_json") as request_json,
            ):
                self.assertTrue(ollama_runtime.model_cached())

        request_json.assert_not_called()

    def test_install_runtime_verifies_checksum_before_extraction(self):
        asset = {"name": "runtime.tar.zst", "sha256": "0" * 64}
        with (
            TemporaryDirectory() as directory,
            patch("ollama_runtime.cache_directory", return_value=Path(directory)),
            patch("ollama_runtime.current_asset", return_value=asset),
            patch(
                "ollama_runtime._download_file",
                side_effect=lambda _url, target, _progress: target.write_bytes(
                    b"archive"
                ),
            ),
            patch("ollama_runtime._extract_archive") as extract,
        ):
            with self.assertRaisesRegex(RuntimeError, "Checksum mismatch"):
                ollama_runtime.install_runtime()

        extract.assert_not_called()

    def test_server_uses_managed_runtime_and_stops_child(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.return_value = 0
        with (
            TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {"REELSUB_OLLAMA_HOME": directory},
                clear=True,
            ),
            patch(
                "ollama_runtime.check_runtime",
                return_value=(False, "model missing"),
            ),
            patch(
                "ollama_runtime.executable",
                return_value="/cache/runtime/bin/ollama",
            ),
            patch(
                "ollama_runtime.OllamaServer._responding_with_missing_model",
                side_effect=[False, True],
            ),
            patch(
                "ollama_runtime.base_url",
                return_value="http://127.0.0.1:11435",
            ),
            patch("ollama_runtime.subprocess.Popen", return_value=process) as popen,
        ):
            with ollama_runtime.OllamaServer():
                pass

        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=10)
        command = popen.call_args.args[0]
        self.assertEqual(command, ["/cache/runtime/bin/ollama", "serve"])
        self.assertEqual(
            popen.call_args.kwargs["env"]["OLLAMA_HOST"],
            "127.0.0.1:11435",
        )

    def test_server_closes_log_when_start_fails(self):
        with (
            TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {"REELSUB_OLLAMA_HOME": directory},
                clear=True,
            ),
            patch(
                "ollama_runtime.check_runtime",
                return_value=(False, "not running"),
            ),
            patch("ollama_runtime.executable", return_value="/runtime/ollama"),
            patch(
                "ollama_runtime.OllamaServer._responding_with_missing_model",
                return_value=False,
            ),
            patch(
                "ollama_runtime.subprocess.Popen",
                side_effect=FileNotFoundError("missing runtime"),
            ),
        ):
            server = ollama_runtime.OllamaServer()
            with self.assertRaises(FileNotFoundError):
                server.__enter__()

        self.assertIsNone(server.process)
        self.assertIsNone(server._log)

    def test_setup_worker_reuses_existing_external_runtime(self):
        worker = ModelDownloadWorker("")
        with (
            patch(
                "setup_wizard.ollama_runtime.executable",
                return_value="/usr/bin/ollama",
            ),
            patch(
                "setup_wizard.ollama_runtime.install_runtime"
            ) as install_runtime,
        ):
            worker._download_ollama_runtime()

        install_runtime.assert_not_called()

    def test_setup_close_requests_download_cancellation(self):
        dialog = SetupWizardDialog.__new__(SetupWizardDialog)
        dialog.worker = Mock(isRunning=Mock(return_value=True))
        dialog.close_after_downloads = False
        dialog._cancel_downloads = Mock()
        event = Mock()

        with patch(
            "setup_wizard.QMessageBox.question",
            return_value=QMessageBox.Yes,
        ):
            SetupWizardDialog.closeEvent(dialog, event)

        event.ignore.assert_called_once_with()
        self.assertTrue(dialog.close_after_downloads)
        dialog._cancel_downloads.assert_called_once_with()

    def test_setup_reject_is_guarded_during_downloads(self):
        dialog = SetupWizardDialog.__new__(SetupWizardDialog)
        dialog.worker = Mock(isRunning=Mock(return_value=True))
        dialog.close_after_downloads = False
        dialog._cancel_downloads = Mock()

        with patch(
            "setup_wizard.QMessageBox.question",
            return_value=QMessageBox.Yes,
        ), patch("setup_wizard.QDialog.reject") as reject:
            SetupWizardDialog.reject(dialog)

        reject.assert_not_called()
        self.assertTrue(dialog.close_after_downloads)
        dialog._cancel_downloads.assert_called_once_with()

    def test_download_request_cancel_does_not_block_gui_thread(self):
        worker = ModelDownloadWorker("token")
        worker.process = Mock()

        with patch(
            "setup_wizard.reelsubs_core.terminate_process_group"
        ) as terminate:
            worker.request_cancel()

        self.assertTrue(worker.cancel_event.is_set())
        terminate.assert_not_called()

    def test_setup_close_finishes_if_worker_stops_during_prompt(self):
        dialog = SetupWizardDialog.__new__(SetupWizardDialog)
        worker = Mock()
        worker.isRunning.side_effect = [True, False]
        dialog.worker = worker
        dialog.close_after_downloads = False
        dialog._cancel_downloads = Mock()
        event = Mock()

        with (
            patch(
                "setup_wizard.QMessageBox.question",
                return_value=QMessageBox.Yes,
            ),
            patch.object(dialog, "_active_download_worker", side_effect=[True, False]),
            patch("setup_wizard.QDialog.closeEvent"),
        ):
            SetupWizardDialog.closeEvent(dialog, event)

        event.ignore.assert_called_once_with()
        event.accept.assert_called_once_with()
        dialog._cancel_downloads.assert_not_called()


if __name__ == "__main__":
    unittest.main()
