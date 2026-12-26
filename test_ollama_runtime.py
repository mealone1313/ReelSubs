import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import ollama_runtime
from setup_wizard import ModelDownloadWorker


class OllamaRuntimeTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
