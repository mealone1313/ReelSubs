import unittest
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import Mock, patch

import reelsubs_core
import ollama_runtime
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

    def test_download_preflight_requires_bundled_pipeline_runtime(self):
        with (
            patch("setup_wizard.shutil.which", return_value=None),
            patch("setup_wizard._module_available", return_value=False),
            patch(
                "standard_pipeline.whisperx_executable",
                side_effect=RuntimeError("WhisperX not found"),
            ),
        ):
            errors = setup_wizard._download_prerequisite_errors()

        self.assertIn("WhisperX is unavailable: WhisperX not found", errors)
        self.assertIn("Missing Python package: zstandard", errors)
        self.assertNotIn("Missing command: ollama", errors)

    def test_source_mode_preflight_does_not_require_diarization_packages(self):
        with (
            patch(
                "setup_wizard._module_available",
                side_effect=lambda name: name
                not in {"pyannote.audio", "huggingface_hub"},
            ),
            patch(
                "standard_pipeline.ffmpeg_executable",
                return_value="/usr/bin/ffmpeg",
            ),
            patch(
                "standard_pipeline.whisperx_executable",
                return_value="/usr/bin/whisperx",
            ),
        ):
            errors = setup_wizard._download_prerequisite_errors("source")

        self.assertEqual(errors, [])

    def test_source_mode_status_omits_pyannote_and_qwen_requirements(self):
        with (
            patch(
                "setup_wizard._module_available",
                return_value=True,
            ),
            patch("setup_wizard._available_memory_gib", return_value=8.0),
            patch("setup_wizard._free_space_gib", return_value=20.0),
            patch(
                "setup_wizard.model_cache_status",
                return_value=[
                    "Cached — WhisperX large-v3",
                    "Cached — Demucs htdemucs",
                ],
            ) as cache_status,
            patch(
                "ollama_runtime.runtime_status",
            ) as ollama_status,
            patch(
                "standard_pipeline.ffmpeg_executable",
                return_value="/usr/bin/ffmpeg",
            ),
            patch(
                "standard_pipeline.whisperx_executable",
                return_value="/usr/bin/whisperx",
            ),
        ):
            status = setup_wizard.runtime_status("source")

        cache_status.assert_called_once_with("source")
        ollama_status.assert_not_called()
        self.assertFalse(any("pyannote" in line for line in status))
        self.assertFalse(any("qwen3" in line for line in status))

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
                "setup_wizard.model_cache_status",
                return_value=[
                    "Cached — WhisperX large-v3",
                    "Cached — Demucs htdemucs",
                ],
            ),
            patch(
                "ollama_runtime.runtime_status",
                return_value="Ready — managed Ollama",
            ),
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
        self.assertIn("Ready — WhisperX", status)
        self.assertIn("Available memory: 8.0 GiB", status)
        self.assertEqual(
            sum("free space: 12.5 GiB" in line for line in status), 2
        )
        self.assertIn("Cached — WhisperX large-v3", status)
        self.assertIn("Cached — Demucs htdemucs", status)

    def test_runtime_status_handles_missing_parent_python_packages(self):
        with (
            patch("setup_wizard.shutil.which", return_value=None),
            patch(
                "setup_wizard._module_available",
                side_effect=lambda name: name == "torch",
            ),
            patch("setup_wizard._available_memory_gib", return_value=None),
            patch("setup_wizard._free_space_gib", return_value=None),
            patch("setup_wizard.model_cache_status", return_value=[]),
            patch(
                "ollama_runtime.runtime_status",
                return_value="Needs download — managed Ollama v0.40.26",
            ),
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
        self.assertIn("Needs download — managed Ollama v0.40.26", status)

    def test_runtime_status_warns_about_low_available_memory(self):
        with (
            patch("setup_wizard.shutil.which", return_value=None),
            patch("setup_wizard._module_available", return_value=True),
            patch("setup_wizard._available_memory_gib", return_value=3.5),
            patch("setup_wizard._free_space_gib", return_value=20.0),
            patch("setup_wizard.model_cache_status", return_value=[]),
            patch(
                "ollama_runtime.runtime_status",
                return_value="Ready — managed Ollama",
            ),
            patch(
                "standard_pipeline.whisperx_executable",
                return_value="/usr/bin/whisperx",
            ),
            patch.object(
                ollama_runtime,
                "model_cached",
                return_value=True,
            ),
        ):
            status = setup_wizard.runtime_status()

        self.assertIn(
            "Limited — available memory: 3.5 GiB (recommended: 8 GiB or more)",
            status,
        )

    def test_model_cache_status_detects_hugging_face_and_demucs_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            hf_hub_cache = root / "huggingface" / "hub"
            torch_hub = root / "torch" / "hub"
            demucs_checkpoint = (
                torch_hub
                / "checkpoints"
                / setup_wizard.DEMUCS_WEIGHT_FILENAME
            )
            demucs_checkpoint.parent.mkdir(parents=True)
            demucs_checkpoint.touch()

            with (
                patch(
                    "setup_wizard._cache_homes",
                    return_value=(hf_hub_cache, torch_hub),
                ),
                patch(
                    "setup_wizard._hugging_face_repository_cached",
                    side_effect=lambda repository, _cache: (
                        repository == setup_wizard.MODEL_REPOSITORIES[0]
                    ),
                ),
                patch.object(
                    ollama_runtime,
                    "model_cached",
                    return_value=True,
                ),
            ):
                status = setup_wizard.model_cache_status()

        self.assertIn("Cached — WhisperX large-v3", status)
        self.assertIn("Needs download — pyannote speaker diarization", status)
        self.assertIn("Needs download — pyannote segmentation", status)
        self.assertIn("Cached — Demucs htdemucs", status)
        self.assertIn("Cached — qwen3:8b", status)

    def test_source_mode_cache_status_only_reports_required_models(self):
        with (
            patch(
                "setup_wizard._cache_homes",
                return_value=(Path("/missing/hf"), Path("/missing/torch")),
            ),
            patch(
                "setup_wizard._hugging_face_repository_cached",
                return_value=False,
            ) as repository_cached,
            patch.object(ollama_runtime, "model_cached") as ollama_cached,
        ):
            status = setup_wizard.model_cache_status("source")

        repository_cached.assert_called_once_with(
            setup_wizard.MODEL_REPOSITORIES[0], Path("/missing/hf")
        )
        ollama_cached.assert_not_called()
        self.assertFalse(any("pyannote" in line for line in status))
        self.assertFalse(any("qwen3" in line for line in status))

    def test_hugging_face_cache_check_uses_local_snapshot_validation(self):
        with TemporaryDirectory() as directory:
            hf_hub_cache = Path(directory) / "hub"
            snapshot = Path(directory) / "snapshot"
            snapshot.mkdir(parents=True)
            (snapshot / "model.bin").write_bytes(b"cached")
            huggingface_hub = ModuleType("huggingface_hub")
            huggingface_hub.snapshot_download = Mock(return_value=str(snapshot))

            with patch.dict(sys.modules, {"huggingface_hub": huggingface_hub}):
                self.assertTrue(
                    setup_wizard._hugging_face_repository_cached(
                        "Systran/faster-whisper-large-v3", hf_hub_cache
                    )
                )

            huggingface_hub.snapshot_download.assert_called_once_with(
                repo_id="Systran/faster-whisper-large-v3",
                cache_dir=str(hf_hub_cache),
                local_files_only=True,
            )

    def test_hugging_face_cache_check_rejects_incomplete_local_cache(self):
        huggingface_hub = ModuleType("huggingface_hub")
        huggingface_hub.snapshot_download = Mock(
            side_effect=RuntimeError("missing cached file")
        )

        with patch.dict(sys.modules, {"huggingface_hub": huggingface_hub}):
            cached = setup_wizard._hugging_face_repository_cached(
                "Systran/faster-whisper-large-v3", Path("/cache/huggingface/hub")
            )

        self.assertFalse(cached)

    def test_cache_homes_honor_linux_cache_overrides(self):
        with patch.dict(
            "os.environ",
            {
                "XDG_CACHE_HOME": "/cache/xdg",
                "HF_HUB_CACHE": "/cache/hf-hub",
                "TORCH_HOME": "/cache/torch",
            },
            clear=True,
        ):
            self.assertEqual(
                setup_wizard._cache_homes(),
                (Path("/cache/hf-hub"), Path("/cache/torch/hub")),
            )


if __name__ == "__main__":
    unittest.main()
