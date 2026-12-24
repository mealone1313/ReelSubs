import unittest
from unittest.mock import patch

import reelsubs_core
import setup_wizard


class SetupWizardTests(unittest.TestCase):
    def test_download_preflight_allows_missing_qwen_model(self):
        with (
            patch(
                "setup_wizard.shutil.which",
                side_effect=lambda command: f"/usr/bin/{command}",
            ),
            patch("setup_wizard._module_available", return_value=True),
            patch(
                "standard_pipeline.whisperx_executable",
                return_value="/usr/bin/whisperx",
            ),
            patch.object(
                reelsubs_core,
                "check_ollama",
                return_value=(False, "the qwen3:8b model is not installed"),
            ),
        ):
            errors = setup_wizard._download_prerequisite_errors()

        self.assertEqual(errors, [])

    def test_download_preflight_requires_ollama_and_bundled_runtime(self):
        with (
            patch("setup_wizard.shutil.which", return_value=None),
            patch("setup_wizard._module_available", return_value=False),
            patch(
                "standard_pipeline.whisperx_executable",
                side_effect=RuntimeError("WhisperX not found"),
            ),
            patch.object(
                reelsubs_core,
                "check_ollama",
                return_value=(False, "Ollama not running"),
            ),
        ):
            errors = setup_wizard._download_prerequisite_errors()

        self.assertIn("Missing command: ollama", errors)
        self.assertIn("Ollama is not ready: Ollama not running", errors)
        self.assertIn("WhisperX is unavailable: WhisperX not found", errors)

    def test_runtime_status_reports_dependencies_hardware_and_cache_space(self):
        with (
            patch(
                "setup_wizard.shutil.which",
                side_effect=lambda command: f"/usr/bin/{command}",
            ),
            patch("setup_wizard._module_available", return_value=True),
            patch("setup_wizard._available_memory_gib", return_value=8.0),
            patch("setup_wizard._free_space_gib", return_value=12.5),
            patch(
                "standard_pipeline.whisperx_executable",
                return_value="/usr/bin/whisperx",
            ),
            patch.object(
                reelsubs_core,
                "check_ollama",
                return_value=(False, "the qwen3:8b model is not installed"),
            ),
        ):
            status = setup_wizard.runtime_status()

        self.assertIn("Ready — FFmpeg", status)
        self.assertIn("Ready — FFprobe", status)
        self.assertIn("Ready — WhisperX", status)
        self.assertIn("Needs setup — the qwen3:8b model is not installed", status)
        self.assertIn("Available memory: 8.0 GiB", status)
        self.assertEqual(
            sum("free space: 12.5 GiB" in line for line in status), 2
        )

    def test_runtime_status_handles_missing_parent_python_packages(self):
        with (
            patch("setup_wizard.shutil.which", return_value=None),
            patch(
                "setup_wizard._module_available",
                side_effect=lambda name: name == "torch",
            ),
            patch("setup_wizard._available_memory_gib", return_value=None),
            patch("setup_wizard._free_space_gib", return_value=None),
            patch(
                "standard_pipeline.whisperx_executable",
                side_effect=RuntimeError("WhisperX not found"),
            ),
            patch.object(
                reelsubs_core,
                "check_ollama",
                return_value=(False, "Ollama not running"),
            ),
        ):
            status = setup_wizard.runtime_status()

        self.assertIn("Ready — PyTorch", status)
        self.assertIn("Missing — Demucs", status)
        self.assertIn("Missing — pyannote.audio", status)
        self.assertIn("Missing — WhisperX", status)
        self.assertIn("Available memory: unknown", status)
        self.assertIn("Hugging Face cache free space: unavailable", status)


if __name__ == "__main__":
    unittest.main()
