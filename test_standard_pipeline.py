import json
import os
import queue
import sys
import tempfile
import threading
import time
import types
import urllib.error
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

import standard_pipeline as pipeline
import reelsubs_core


class StandardPipelineTests(unittest.TestCase):
    def test_run_command_terminates_active_process_when_cancelled(self):
        with tempfile.TemporaryDirectory() as directory:
            cancel_event = threading.Event()
            timer = threading.Timer(0.2, cancel_event.set)
            timer.start()
            started = time.monotonic()
            try:
                with self.assertRaisesRegex(
                    pipeline.ProcessingCancelled, "Cancelled during test stage"
                ):
                    pipeline.run_command(
                        [
                            pipeline.sys.executable,
                            "-c",
                            "import time; time.sleep(30)",
                        ],
                        "test stage",
                        Path(directory) / "command.log",
                        cancel_event,
                    )
            finally:
                timer.cancel()
                timer.join()

            self.assertLess(time.monotonic() - started, 5)

    def test_run_command_does_not_start_after_cancellation(self):
        cancel_event = threading.Event()
        cancel_event.set()
        with tempfile.TemporaryDirectory() as directory, patch.object(
            pipeline.subprocess, "Popen"
        ) as popen:
            with self.assertRaises(pipeline.ProcessingCancelled):
                pipeline.run_command(
                    ["not-a-real-command"],
                    "test stage",
                    Path(directory) / "command.log",
                    cancel_event,
                )
        popen.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX process groups only")
    def test_terminate_process_group_stops_surviving_child_after_leader_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "pid"
            child_code = (
                "import pathlib,signal,time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                f"pathlib.Path({str(marker)!r}).write_text(str(__import__('os').getpid())); "
                "time.sleep(10)"
            )
            leader = pipeline.subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    f"import subprocess,sys; subprocess.Popen([sys.executable,'-c',{child_code!r}])",
                ],
                start_new_session=True,
            )
            leader.wait(timeout=2)
            for _ in range(50):
                if marker.exists():
                    break
                time.sleep(0.02)
            self.assertTrue(marker.exists())

            reelsubs_core.terminate_process_group(leader, timeout=0.2)

            child_pid = int(marker.read_text())
            for _ in range(50):
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.02)
            else:
                self.fail("SIGTERM-resistant child survived process-group cleanup.")

    def test_whisperx_command_suppresses_transcript_output(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "whisperx"
            python = Path(directory) / "python"
            executable.touch()
            python.touch()
            command = pipeline.whisperx_command(
                str(executable), ["/audio.wav", "--model", "large-v3"]
            )

        self.assertEqual(command[0], str(python))
        self.assertIn("Transcript:", command[2])

    def test_diarization_settings_validate_counts_and_ranges(self):
        settings = pipeline.diarization_settings(
            {
                "num_speakers": 2,
                "clustering_threshold": 0.8,
                "clustering_min_cluster_size": 8,
                "clustering_method": "average",
                "min_duration_off": 0.25,
            }
        )
        self.assertEqual(settings["num_speakers"], 2)
        self.assertEqual(settings["clustering_method"], "average")
        with self.assertRaisesRegex(ValueError, "exact speaker count"):
            pipeline.diarization_settings(
                {"num_speakers": 2, "min_speakers": 1}
            )
        with self.assertRaisesRegex(ValueError, "Minimum speakers"):
            pipeline.diarization_settings(
                {"min_speakers": 3, "max_speakers": 2}
            )

    def test_finish_passes_speaker_constraints_and_reports_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            output = work / "video.srt"
            (work / "audio.wav").touch()
            diarizer = Mock(
                return_value=SimpleNamespace(
                    itertracks=Mock(
                        return_value=[
                            (SimpleNamespace(start=0, end=4), None, "SPEAKER_00")
                        ]
                    )
                )
            )
            tuning = {
                "num_speakers": 2,
                "clustering_threshold": 0.6,
                "clustering_min_cluster_size": 10,
                "clustering_method": "average",
                "min_duration_off": 0.2,
            }
            with (
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(
                    pipeline,
                    "transcribe",
                    return_value=(
                        [{"start": 1.0, "end": 3.0, "text": "Hello."}],
                        "en",
                        [],
                    ),
                ),
                patch.object(
                    pipeline, "polish_source",
                    return_value="1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello.\n",
                ),
            ):
                pipeline.finish(
                    vocals,
                    work,
                    output,
                    diarizer,
                    lambda _: None,
                    "balanced",
                    pipeline.PROCESSING_PROFILES["balanced"],
                    mode="full",
                    diarization=tuning,
                )
            diarizer.assert_called_once_with(str(vocals), num_speakers=2)
            report = json.loads(
                (work / "quality_report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["diarization"]["num_speakers"], 2)
            self.assertEqual(report["diarization"]["clustering_method"], "average")

    def test_ffmpeg_falls_back_to_packaged_binary(self):
        imageio_ffmpeg = types.ModuleType("imageio_ffmpeg")
        imageio_ffmpeg.get_ffmpeg_exe = Mock(return_value="/app/ffmpeg")
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.dict(sys.modules, {"imageio_ffmpeg": imageio_ffmpeg}),
            patch.object(pipeline.shutil, "which", return_value=None),
            patch.object(Path, "is_file", return_value=True),
        ):
            self.assertEqual(pipeline.ffmpeg_executable(), "/app/ffmpeg")

    def test_pipeline_removes_scratch_workspace_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config"
            video = root / "video.mp4"
            video.touch()
            output = root / "video.srt"
            scratch_paths = []

            def fail_at_extraction(command, stage, logfile):
                scratch_paths.append(logfile.parent)
                self.assertTrue(logfile.parent.is_dir())
                raise RuntimeError("stop after checking workspace setup")

            with (
                patch.dict(
                    os.environ,
                    {"REELSUB_CONFIG_DIR": str(config)},
                    clear=False,
                ),
                patch.object(pipeline, "ffmpeg_executable", return_value="/ffmpeg"),
                patch.object(pipeline, "run_command", side_effect=fail_at_extraction),
                self.assertRaisesRegex(
                    RuntimeError, "stop after checking"
                ) as raised,
            ):
                pipeline.process(video, output, Mock(), Mock())

            self.assertFalse(scratch_paths[0].exists())
            diagnostic_path = raised.exception.diagnostics_path
            self.assertTrue(diagnostic_path.is_dir())
            self.assertEqual(
                sorted(path.name for path in root.iterdir()),
                ["config", "video.mp4"],
            )

    def test_strict_timestamp_and_overlap_validation(self):
        samples = (
            "1\n00:00:61,000 --> 00:01:02,000\nHello\n",
            "1\n00:00:02,000 --> 00:00:01,000\nHello\n",
            "1\n00:00:01,000 --> 00:00:03,000\nHello\n\n"
            "2\n00:00:02,000 --> 00:00:04,000\nBye\n",
        )
        for sample in samples:
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                pipeline.parse_srt(sample)

    def test_duration_and_readability_flags(self):
        text = "1\n00:00:00,000 --> 00:00:00,500\nA very long and fast subtitle.\n"
        self.assertEqual(len(pipeline.quality_checks(text)), 2)
        with self.assertRaises(ValueError):
            pipeline.check_duration(pipeline.parse_srt(text), 0.4)

    def test_pipeline_preserves_structure_and_outputs_stages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "video.mp4"
            video.touch()
            output = root / "video.srt"
            timeline = SimpleNamespace(start=0, end=4)
            diarizer = Mock(return_value=SimpleNamespace(
                itertracks=Mock(return_value=[(timeline, None, "SPEAKER_00")])))

            def fake_command(command, stage, logfile):
                logfile.touch()
                if stage == "Demucs":
                    stems = Path(command[command.index("-o") + 1]) / "htdemucs/denoised"
                    stems.mkdir(parents=True)
                    for stem in ("vocals", "drums", "bass", "other"):
                        (stems / f"{stem}.wav").write_bytes(b"test")

            with (
                patch.object(pipeline, "ffmpeg_executable", return_value="/ffmpeg"),
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(pipeline, "run_command", side_effect=fake_command),
                patch.object(pipeline.subprocess, "run",
                             return_value=SimpleNamespace(stdout="5.0\n")),
                patch.object(pipeline, "transcribe", return_value=(
                    [{"start": 1.0, "end": 3.0, "text": "Hello there."}], "en", [])),
                patch.object(pipeline, "polish_source",
                             return_value="1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello there.\n"),
            ):
                warnings = pipeline.process(video, output, diarizer, lambda _: None)
            self.assertEqual(warnings, [])
            self.assertIn("[Speaker 1]", output.read_text())
            self.assertEqual(
                sorted(path.name for path in root.iterdir()), ["video.mp4", "video.srt"]
            )
            with self.assertRaises(FileExistsError):
                pipeline.process(video, output, diarizer, lambda _: None)

    def test_demucs_disables_unsupported_nnpack_backend(self):
        command = pipeline.demucs_command(Path("/audio/clean.wav"), Path("/output"))

        self.assertEqual(command[:2], [pipeline.sys.executable, "-c"])
        self.assertIn("torch.backends.nnpack.set_flags(False)", command[2])
        self.assertEqual(command[command.index("-o") + 1], "/output")
        self.assertEqual(command[-1], "/audio/clean.wav")

    def test_frozen_demucs_command_uses_internal_worker(self):
        with patch.object(pipeline.sys, "frozen", True, create=True):
            command = pipeline.demucs_command(
                Path("/audio/clean.wav"), Path("/output")
            )

        self.assertEqual(
            command[:3],
            [pipeline.sys.executable, "--reelsubs-worker", "demucs"],
        )

    def test_non_english_pipeline_translates_then_polishes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "video.mp4"
            video.touch()
            output = root / "video.srt"
            diarizer = Mock(return_value=SimpleNamespace(itertracks=Mock(return_value=[
                (SimpleNamespace(start=0, end=4), None, "SPEAKER_00")
            ])))
            stages = []

            def fake_command(command, stage, logfile):
                stages.append(stage)
                logfile.touch()
                if stage == "Demucs":
                    stems = Path(command[command.index("-o") + 1]) / "htdemucs/denoised"
                    stems.mkdir(parents=True)
                    for stem in ("vocals", "drums", "bass", "other"):
                        (stems / f"{stem}.wav").write_bytes(b"test")

            def fake_response(request, timeout):
                import io
                payload = json.loads(request.data)
                stages.append("polish" if payload["prompt"].startswith("Polish") else "translate")
                text = "Hello." if stages[-1] == "translate" else "Hello there."
                response = {"response": json.dumps({"translations": [{"id": 1, "text": text}]})}
                return io.BytesIO(json.dumps(response).encode())

            with (
                patch.object(pipeline, "ffmpeg_executable", return_value="/ffmpeg"),
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(pipeline, "run_command", side_effect=fake_command),
                patch.object(pipeline.subprocess, "run", return_value=SimpleNamespace(stdout="5.0")),
                patch.object(pipeline, "transcribe", return_value=(
                    [{"start": 1.0, "end": 3.0, "text": "Bonjour."}], "fr", [])),
                patch.object(pipeline.urllib.request, "urlopen", side_effect=fake_response),
            ):
                warnings = pipeline.process(video, output, diarizer, lambda _: None)
            self.assertEqual(stages, [
                "FFmpeg extraction", "Noise reduction", "Demucs", "translate", "polish",
            ])
            self.assertEqual(warnings, [])
            self.assertEqual(output.read_text(), "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello there.\n")
            self.assertEqual(
                sorted(path.name for path in root.iterdir()), ["video.mp4", "video.srt"]
            )

    def test_translation_keeps_timestamps_and_rejects_bad_ids(self):
        source = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Bonjour.\n"
        class FakeResponse:
            def __init__(self, value):
                self.value = value
            def __enter__(self):
                import io
                return io.BytesIO(json.dumps({"response": json.dumps(self.value)}).encode())
            def __exit__(self, *args):
                pass
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            response = {"translations": [{"id": 1, "text": "Hello."}]}
            with patch.object(pipeline.urllib.request, "urlopen", return_value=FakeResponse(response)):
                translated = pipeline.translate_source(source, "fr", work)
            self.assertTrue(pipeline.reelsubs_core.structure_matches(source, translated))
            self.assertIn("Hello.", translated)
        with tempfile.TemporaryDirectory() as directory:
            response = {"translations": [{"id": 2, "text": "Hello."}]}
            with patch.object(pipeline.urllib.request, "urlopen", return_value=FakeResponse(response)):
                with self.assertRaises(ValueError):
                    pipeline.translate_source(source, "fr", Path(directory))

    def test_translation_retries_after_transient_ollama_error(self):
        source = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Bonjour.\n"

        class FakeResponse:
            def __init__(self, value):
                self.value = value

            def __enter__(self):
                import io

                return io.BytesIO(
                    json.dumps({"response": json.dumps(self.value)}).encode()
                )

            def __exit__(self, *args):
                return False

        ok = {"translations": [{"id": 1, "text": "Hello."}]}
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(
                    pipeline.urllib.request,
                    "urlopen",
                    side_effect=[
                        urllib.error.URLError("temporary"),
                        FakeResponse(ok),
                    ],
                ) as urlopen,
                patch.object(pipeline.time, "sleep") as sleep,
            ):
                translated = pipeline.translate_source(source, "fr", Path(directory))
        self.assertIn("Hello.", translated)
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once()

    def test_translation_chunks_large_requests(self):
        def stamp(total_seconds: int) -> str:
            minutes, seconds = divmod(total_seconds, 60)
            hours, minutes = divmod(minutes, 60)
            return f"{hours:02}:{minutes:02}:{seconds:02},000"

        blocks = []
        for index in range(1, 83):
            blocks.append(
                f"{index}\n{stamp(index)} --> {stamp(index + 1)}\n"
                f"[Speaker 1] Cue {index}.\n"
            )
        source = "\n".join(blocks)

        class FakeResponse:
            def __init__(self, value):
                self.value = value

            def __enter__(self):
                import io

                return io.BytesIO(
                    json.dumps({"response": json.dumps(self.value)}).encode()
                )

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout):
            payload = json.loads(request.data)
            chunk = json.loads(payload["prompt"].split("\n")[-1])
            translated = {
                "translations": [
                    {"id": item["id"], "text": f"EN {item['id']}"} for item in chunk
                ]
            }
            return FakeResponse(translated)

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                pipeline.urllib.request, "urlopen", side_effect=fake_urlopen
            ) as urlopen:
                translated = pipeline.translate_source(source, "fr", Path(directory))
        self.assertEqual(urlopen.call_count, 2)
        self.assertIn("[Speaker 1] EN 1", translated)
        self.assertIn("[Speaker 1] EN 82", translated)

    def test_whisperx_uses_detected_language_not_json_language(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            def fake_run(command, stage, logfile):
                self.assertIn("large-v3", command)
                self.assertNotIn("--language", command)
                logfile.write_text("Detected language: pt (0.28) in first 30s of audio\n")
                (work / "whisperx/vocals.json").write_text(json.dumps({
                    "language": "en",
                    "segments": [{"start": 1, "end": 2, "text": "Oi",
                                  "words": [{"word": "Oi", "start": 1, "end": 2}]}],
                }))
            with patch.object(pipeline, "whisperx_executable", return_value="/whisperx"), \
                    patch.object(pipeline, "run_command", side_effect=fake_run):
                _, language, warnings = pipeline.transcribe(
                    vocals,
                    work,
                    lambda _: None,
                    pipeline.PROCESSING_PROFILES["balanced"],
                )
            self.assertEqual(language, "pt")
            self.assertTrue(any("low" in warning for warning in warnings))

    def test_whisperx_retries_once_after_transient_native_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            calls = 0

            def fake_run(command, stage, logfile):
                nonlocal calls
                calls += 1
                if calls == 1:
                    logfile.write_text("segmentation-related first failure\n")
                    raise RuntimeError("WhisperX failed (exit 1)")
                logfile.write_text(
                    "Detected language: es (0.99) in first 30s of audio\n"
                )
                (work / "whisperx-retry/vocals.json").write_text(json.dumps({
                    "segments": [{
                        "start": 1, "end": 2, "text": "Hola",
                        "words": [{"word": "Hola", "start": 1, "end": 2}],
                    }],
                }))

            logs = []
            with (
                patch.object(pipeline, "whisperx_executable", return_value="/whisperx"),
                patch.object(pipeline, "run_command", side_effect=fake_run),
            ):
                segments, language, _ = pipeline.transcribe(
                    vocals,
                    work,
                    logs.append,
                    pipeline.PROCESSING_PROFILES["balanced"],
                )

            self.assertEqual(calls, 2)
            self.assertEqual(len(segments), 1)
            self.assertEqual(language, "es")
            self.assertTrue(any("retrying" in message for message in logs))

    def test_whisperx_retries_without_alignment_when_language_is_unsupported(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            calls = 0

            def fake_run(command, stage, logfile):
                nonlocal calls
                calls += 1
                if calls == 1:
                    logfile.write_text(
                        "No default alignment model found for language: jw\n"
                    )
                    raise RuntimeError("WhisperX failed (exit 1)")
                self.assertIn("--no_align", command)
                logfile.write_text(
                    "Detected language: jw (0.99) in first 30s of audio\n"
                )
                (work / "whisperx-retry/vocals.json").write_text(json.dumps({
                    "segments": [{
                        "start": 1, "end": 2, "text": "Speech",
                        "words": [{"word": "Speech"}],
                    }],
                }))

            logs = []
            with (
                patch.object(pipeline, "whisperx_executable", return_value="/whisperx"),
                patch.object(pipeline, "run_command", side_effect=fake_run),
            ):
                segments, language, warnings = pipeline.transcribe(
                    vocals,
                    work,
                    logs.append,
                    pipeline.PROCESSING_PROFILES["balanced"],
                )

            self.assertEqual(calls, 2)
            self.assertEqual(len(segments), 1)
            self.assertEqual(language, "jw")
            self.assertTrue(
                any("without word-level alignment" in message for message in logs)
            )
            self.assertTrue(any("no aligned word timestamps" in warning for warning in warnings))

    def test_run_command_includes_recent_log_lines_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            logfile = Path(directory) / "stage.log"

            def fail(command, **kwargs):
                kwargs["stdout"].write("native library failed\n")
                return SimpleNamespace(poll=Mock(return_value=1), returncode=1)

            with (
                patch.object(
                    pipeline.subprocess,
                    "Popen",
                    side_effect=fail,
                ),
                self.assertRaisesRegex(
                    RuntimeError, "Last WhisperX log lines:\\nnative library failed"
                ),
            ):
                pipeline.run_command(["whisperx"], "WhisperX", logfile)

    def test_whisperx_retries_with_full_audio_when_vocals_are_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            full_audio = work / "denoised.wav"
            vocals.touch()
            full_audio.touch()
            commands = []

            def fake_run(command, stage, logfile):
                commands.append(command)
                output_name = "denoised" if command[1] == str(full_audio) else "vocals"
                output_dir = work / (
                    "whisperx-full-audio" if output_name == "denoised" else "whisperx"
                )
                logfile.write_text(
                    "Detected language: en (0.99) in first 30s of audio\n"
                )
                segments = []
                if output_name == "denoised":
                    segments = [{
                        "start": 1, "end": 2, "text": "Speech",
                        "words": [{"word": "Speech", "start": 1, "end": 2}],
                    }]
                (output_dir / f"{output_name}.json").write_text(
                    json.dumps({"segments": segments})
                )

            with patch.object(pipeline, "whisperx_executable", return_value="/whisperx"), \
                    patch.object(pipeline, "run_command", side_effect=fake_run):
                segments, language, _ = pipeline.transcribe(
                    vocals,
                    work,
                    lambda _: None,
                    pipeline.PROCESSING_PROFILES["balanced"],
                )

            self.assertEqual([command[1] for command in commands], [
                str(vocals), str(full_audio)
            ])
            self.assertEqual(len(segments), 1)
            self.assertEqual(language, "en")

    def test_tuned_whisperx_settings_scales_for_high_core_hardware(self):
        settings = pipeline.PROCESSING_PROFILES["balanced"]
        with patch.object(pipeline.os, "cpu_count", return_value=24):
            cores, batch_size, threads = pipeline.tuned_whisperx_settings(settings)
        self.assertEqual((cores, batch_size, threads), (24, 8, 12))

    def test_tuned_whisperx_settings_scales_for_mid_core_hardware(self):
        settings = pipeline.PROCESSING_PROFILES["balanced"]
        with patch.object(pipeline.os, "cpu_count", return_value=8):
            cores, batch_size, threads = pipeline.tuned_whisperx_settings(settings)
        self.assertEqual((cores, batch_size, threads), (8, 6, 4))

    def test_tuned_whisperx_settings_allows_environment_overrides(self):
        settings = pipeline.PROCESSING_PROFILES["quality"]
        with (
            patch.object(pipeline.os, "cpu_count", return_value=16),
            patch.dict(
                pipeline.os.environ,
                {
                    "REELSUB_WHISPERX_BATCH_SIZE": "11",
                    "REELSUB_WHISPERX_THREADS": "3",
                },
                clear=False,
            ),
        ):
            cores, batch_size, threads = pipeline.tuned_whisperx_settings(settings)
        self.assertEqual((cores, batch_size, threads), (16, 11, 3))

    def test_transcribe_uses_tuned_batch_and_threads(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            seen_command = []
            log_messages = []

            def fake_run(command, stage, logfile):
                self.assertEqual(stage, "WhisperX")
                seen_command.extend(command)
                logfile.write_text("Detected language: en (0.95) in first 30s of audio\n")
                (work / "whisperx/vocals.json").write_text(
                    json.dumps(
                        {
                            "segments": [
                                {
                                    "start": 1,
                                    "end": 2,
                                    "text": "Hello",
                                    "words": [
                                        {"word": "Hello", "start": 1, "end": 2}
                                    ],
                                }
                            ]
                        }
                    ),
                    encoding="utf-8",
                )

            with (
                patch.object(pipeline, "whisperx_executable", return_value="/whisperx"),
                patch.object(pipeline, "run_command", side_effect=fake_run),
                patch.object(pipeline.os, "cpu_count", return_value=12),
                patch.dict(
                    pipeline.os.environ,
                    {
                        "REELSUB_WHISPERX_BATCH_SIZE": "13",
                        "REELSUB_WHISPERX_THREADS": "7",
                    },
                    clear=False,
                ),
            ):
                pipeline.transcribe(
                    vocals,
                    work,
                    log_messages.append,
                    pipeline.PROCESSING_PROFILES["balanced"],
                )

            batch_index = seen_command.index("--batch_size")
            thread_index = seen_command.index("--threads")
            self.assertEqual(seen_command[batch_index + 1], "13")
            self.assertEqual(seen_command[thread_index + 1], "7")
            self.assertTrue(
                any("WhisperX hardware tuning" in message for message in log_messages)
            )

    def test_frozen_transcribe_invokes_internal_whisperx_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            seen_command = []

            def fake_run(command, stage, logfile):
                seen_command.extend(command)
                logfile.write_text(
                    "Detected language: en (0.95) in first 30s of audio\n"
                )
                (work / "whisperx/vocals.json").write_text(
                    json.dumps(
                        {
                            "segments": [
                                {
                                    "start": 1,
                                    "end": 2,
                                    "text": "Speech",
                                    "words": [
                                        {"word": "Speech", "start": 1, "end": 2}
                                    ],
                                }
                            ]
                        }
                    )
                )

            with (
                patch.object(pipeline.sys, "frozen", True, create=True),
                patch.object(pipeline, "run_command", side_effect=fake_run),
            ):
                pipeline.transcribe(
                    vocals,
                    work,
                    lambda _: None,
                    pipeline.PROCESSING_PROFILES["balanced"],
                )

        self.assertEqual(
            seen_command[:3],
            [
                pipeline.sys.executable,
                "--reelsubs-worker",
                "whisperx",
            ],
        )
        self.assertNotIn("--log-level", seen_command)

    def test_fast_profile_skips_polish_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "video.mp4"
            video.touch()
            output = root / "video.srt"
            diarizer = Mock(return_value=SimpleNamespace(itertracks=Mock(return_value=[
                (SimpleNamespace(start=0, end=4), None, "SPEAKER_00")
            ])))

            def fake_command(command, stage, logfile):
                logfile.touch()
                if stage == "Demucs":
                    stems = Path(command[command.index("-o") + 1]) / "htdemucs/denoised"
                    stems.mkdir(parents=True)
                    for stem in ("vocals", "drums", "bass", "other"):
                        (stems / f"{stem}.wav").write_bytes(b"test")

            translated = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello.\n"
            with (
                patch.object(pipeline, "ffmpeg_executable", return_value="/ffmpeg"),
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(pipeline, "run_command", side_effect=fake_command),
                patch.object(pipeline.subprocess, "run", return_value=SimpleNamespace(stdout="5.0")),
                patch.object(pipeline, "transcribe", return_value=(
                    [{"start": 1.0, "end": 3.0, "text": "Hola."}], "es", [])),
                patch.object(pipeline, "translate_source", return_value=translated) as translate,
                patch.object(pipeline, "polish_source") as polish,
            ):
                warnings = pipeline.process(video, output, diarizer, lambda _: None, "fast")

            self.assertEqual(warnings, [])
            polish.assert_not_called()
            source = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hola.\n"
            translate.assert_called_once_with(
                source,
                "es",
                ANY,
                temperature=0.1,
            )
            self.assertFalse(Path(translate.call_args.args[2]).exists())
            self.assertEqual(output.read_text(encoding="utf-8"), translated)

    def test_source_mode_skips_diarization_translation_and_polish(self):
        source_segments = [
            {"start": 1.0, "end": 3.0, "text": "Bonjour."}
        ]
        expected = "1\n00:00:01,000 --> 00:00:03,000\nBonjour.\n"
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            output = work / "video.srt"
            (work / "audio.wav").touch()

            with (
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(
                    pipeline,
                    "transcribe",
                    return_value=(source_segments, "fr", []),
                ),
                patch.object(
                    pipeline.subprocess,
                    "run",
                    return_value=SimpleNamespace(stdout="5.0"),
                ),
                patch.object(pipeline, "translate_source") as translate,
                patch.object(pipeline, "polish_source") as polish,
            ):
                pipeline.finish(
                    vocals,
                    work,
                    output,
                    None,
                    lambda _: None,
                    "balanced",
                    pipeline.PROCESSING_PROFILES["balanced"],
                    mode="source",
                )

            translate.assert_not_called()
            polish.assert_not_called()
            self.assertEqual(output.read_text(encoding="utf-8"), expected)
            report = json.loads(
                (work / "quality_report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["processing_mode"], "source")
            self.assertFalse(report["speaker_labels"])
            self.assertFalse(report["translated_to_english"])

    def test_english_mode_translates_without_diarization(self):
        source_segments = [
            {"start": 1.0, "end": 3.0, "text": "Bonjour."}
        ]
        source = "1\n00:00:01,000 --> 00:00:03,000\nBonjour.\n"
        translated = "1\n00:00:01,000 --> 00:00:03,000\nHello.\n"
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            vocals.touch()
            output = work / "video.srt"
            (work / "audio.wav").touch()

            with (
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(
                    pipeline,
                    "transcribe",
                    return_value=(source_segments, "fr", []),
                ),
                patch.object(
                    pipeline.subprocess,
                    "run",
                    return_value=SimpleNamespace(stdout="5.0"),
                ),
                patch.object(
                    pipeline, "translate_source", return_value=translated
                ) as translate,
                patch.object(
                    pipeline, "polish_source", return_value=translated
                ) as polish,
            ):
                pipeline.finish(
                    vocals,
                    work,
                    output,
                    None,
                    lambda _: None,
                    "balanced",
                    pipeline.PROCESSING_PROFILES["balanced"],
                    mode="english",
                )

            translate.assert_called_once_with(
                source, "fr", ANY, temperature=0.0, speaker_labels=False
            )
            polish.assert_called_once_with(
                translated, ANY, temperature=0.0, speaker_labels=False
            )
            self.assertEqual(output.read_text(encoding="utf-8"), translated)

    def test_english_mode_translates_bracketed_unlabeled_text(self):
        source = "1\n00:00:01,000 --> 00:00:03,000\n[Général] Bonjour.\n"

        class FakeResponse:
            def __enter__(self):
                import io

                return io.BytesIO(
                    json.dumps(
                        {
                            "response": json.dumps(
                                {
                                    "translations": [
                                        {
                                            "id": 1,
                                            "text": "[General] Hello.",
                                        }
                                    ]
                                }
                            )
                        }
                    ).encode()
                )

            def __exit__(self, *args):
                return False

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(
                pipeline.urllib.request,
                "urlopen",
                return_value=FakeResponse(),
            ) as urlopen,
        ):
            translated = pipeline.translate_source(
                source,
                "fr",
                Path(directory),
                speaker_labels=False,
            )

        request_payload = json.loads(urlopen.call_args.args[0].data)
        self.assertIn("[Général] Bonjour.", request_payload["prompt"])
        self.assertEqual(
            translated,
            "1\n00:00:01,000 --> 00:00:03,000\n[General] Hello.\n",
        )

    def test_source_batch_does_not_start_qwen_or_import_pyannote(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / "media.mp4"
            output = Path(directory) / "media.srt"
            media.touch()
            events = queue.Queue()

            def create_output(video, destination, diarizer, *args):
                self.assertIsNone(diarizer)
                destination.write_text("source output", encoding="utf-8")
                return []

            with (
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(pipeline.shutil, "which", return_value="/usr/bin/mock"),
                patch.object(
                    pipeline, "whisperx_executable", return_value="/whisperx"
                ),
                patch.object(
                    pipeline.ollama_runtime, "OllamaServer"
                ) as ollama_server,
                patch.object(
                    pipeline.reelsubs_core, "check_ollama"
                ) as check_ollama,
                patch.object(
                    pipeline.reelsubs_core, "ensure_torchaudio_legacy_io"
                ) as torchaudio_adapter,
                patch.object(pipeline, "process", side_effect=create_output),
            ):
                pipeline.process_batch(
                    SimpleNamespace(events=events),
                    [(media, output)],
                    "",
                    "balanced",
                    mode="source",
                )

            ollama_server.assert_not_called()
            check_ollama.assert_not_called()
            torchaudio_adapter.assert_not_called()
            self.assertTrue(output.exists())

    def test_cancelled_batch_does_not_start_next_job(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jobs = []
            for stem in ("a", "b"):
                video = root / f"{stem}.mp4"
                video.touch()
                jobs.append((video, video.with_suffix(".srt")))

            events = queue.Queue()
            cancel_event = threading.Event()
            gui = SimpleNamespace(events=events, cancel_event=cancel_event)

            def create_output(video, output, *args, **kwargs):
                output.write_text("Approved subtitle", encoding="utf-8")
                cancel_event.set()
                return []

            with (
                patch.object(pipeline, "ffmpeg_executable", return_value="/ffmpeg"),
                patch.object(
                    pipeline, "whisperx_executable", return_value="/whisperx"
                ),
                patch.object(pipeline, "process", side_effect=create_output) as process,
            ):
                pipeline.process_batch(gui, jobs, "", "balanced", mode="source")

            self.assertEqual(process.call_count, 1)
            self.assertTrue(jobs[0][1].is_file())
            self.assertFalse(jobs[1][1].exists())
            for _ in range(4):
                self.assertEqual(events.get_nowait()[0], "log")
            final_kind, final_message = events.get_nowait()
            self.assertEqual(final_kind, "cancelled")
            self.assertIn("Approved 1 review draft(s)", final_message)

    def test_missing_whisperx_is_reported(self):
        with patch.dict(os.environ, {"REELSUB_WHISPERX": "/no/such/whisperx"}):
            with self.assertRaisesRegex(RuntimeError, "WhisperX executable not found"):
                pipeline.whisperx_executable()

    def test_rejects_qwen_timestamp_changes(self):
        source = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello.\n"
        altered = source.replace("03,000", "04,000")
        self.assertFalse(pipeline.reelsubs_core.structure_matches(source, altered))

    def test_subtitle_with_only_speaker_label_is_rejected(self):
        with self.assertRaises(ValueError):
            pipeline.parse_srt("1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1]\n")

    def test_queue_always_uses_standard_pipeline(self):
        from reelsubs_qt import ReelSubsApp
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / "media.mp4"
            media.touch()
            output_dir = Path(directory) / "output"
            output_dir.mkdir()
            gui = SimpleNamespace(
                video_paths=[media],
                token=Mock(text=Mock(return_value="token")),
                profile_combo=Mock(currentText=Mock(return_value="balanced")),
                mode_combo=Mock(currentText=Mock(return_value="full")),
                parallel_queue_mode=Mock(isChecked=Mock(return_value=False)),
                model_access_accepted=Mock(isChecked=Mock(return_value=True)),
                standard_pipeline=Mock(get=Mock(return_value=False)),
                start_button=Mock(), folder_button=Mock(), progress=Mock(), _write_log=Mock(),
            )
            with patch("reelsubs_qt.shutil.which", return_value="/usr/bin/ffmpeg"), \
                    patch("reelsubs_qt.threading.Thread") as thread:
                ReelSubsApp._start(gui)
            self.assertIs(thread.call_args.kwargs["target"], pipeline.process_batch)
            self.assertEqual(thread.call_args.kwargs["args"],
                             (gui, [(media, media.with_suffix(".srt"))], "token",
                              "balanced", 1, "full"))
            gui.standard_pipeline.get.assert_not_called()
            thread.return_value.start.assert_called_once_with()

    def test_process_batch_parallel_mode_uses_two_workers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jobs = []
            for stem in ("a", "b"):
                video = root / f"{stem}.mp4"
                output = root / f"{stem}.srt"
                video.touch()
                jobs.append((video, output))

            events = queue.Queue()
            gui = SimpleNamespace(events=events)

            fake_audio = types.ModuleType("pyannote.audio")
            loaded_pipeline = Mock()

            class FakePipeline:
                @staticmethod
                def from_pretrained(*args, **kwargs):
                    return loaded_pipeline

            fake_audio.Pipeline = FakePipeline
            fake_root = types.ModuleType("pyannote")
            fake_root.audio = fake_audio

            def create_output(video, output, *args, **kwargs):
                output.write_text("Approved subtitle", encoding="utf-8")
                self.assertEqual(args[-1]["clustering_threshold"], 0.6)
                return []

            with (
                patch.dict(
                    "sys.modules",
                    {"pyannote": fake_root, "pyannote.audio": fake_audio},
                ),
                patch.object(pipeline.shutil, "which", return_value="/usr/bin/mock"),
                patch.object(pipeline, "whisperx_executable", return_value="/whisperx"),
                patch.object(pipeline.ollama_runtime, "OllamaServer"),
                patch.object(pipeline.reelsubs_core, "check_ollama", return_value=(True, "ready")),
                patch.object(pipeline.reelsubs_core, "ensure_torchaudio_legacy_io"),
                patch.object(pipeline.reelsubs_core, "ensure_huggingface_hub_auth_compatibility"),
                patch.object(pipeline.reelsubs_core, "ensure_pyannote_checkpoint_compatibility"),
                patch.object(pipeline, "process", side_effect=create_output),
            ):
                pipeline.process_batch(
                    gui,
                    jobs,
                    "token",
                    "balanced",
                    max_workers=2,
                    diarization={
                        "num_speakers": 2,
                        "clustering_threshold": 0.6,
                    },
                )

            self.assertEqual(loaded_pipeline.instantiate.call_count, 2)
            loaded_pipeline.instantiate.assert_called_with(
                {
                    "segmentation": {"min_duration_off": 0.0},
                    "clustering": {
                        "method": "centroid",
                        "min_cluster_size": 12,
                        "threshold": 0.6,
                    },
                }
            )

            messages = []
            done_message = ""
            while not events.empty():
                kind, message = events.get_nowait()
                messages.append(message)
                if kind == "done":
                    done_message = message

            self.assertTrue(any("Queue workers: 2" in message for message in messages))
            self.assertTrue(any("num_speakers=2" in message for message in messages))
            self.assertIn(
                "Approved 2 review draft(s); 0 skipped; 0 deleted.", done_message
            )

    def test_review_can_delete_generated_output(self):
        source = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello.\n"
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            output = work / "video.srt"
            (work / "audio.wav").touch()
            diarizer = Mock(return_value=SimpleNamespace(itertracks=Mock(return_value=[
                (SimpleNamespace(start=0, end=4), None, "SPEAKER_00")
            ])))
            reviewer = Mock(return_value=False)

            with (
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(pipeline, "transcribe", return_value=(
                    [{"start": 1.0, "end": 3.0, "text": "Hello."}], "en", [])),
                patch.object(
                    pipeline.subprocess, "run",
                    return_value=SimpleNamespace(stdout="5.0"),
                ),
                patch.object(pipeline, "polish_source", return_value=source),
            ):
                pipeline.finish(
                    vocals,
                    work,
                    output,
                    diarizer,
                    lambda _: None,
                    "balanced",
                    pipeline.PROCESSING_PROFILES["balanced"],
                    reviewer,
                    work / "video.mp4",
                )

            self.assertFalse(output.exists())
            reviewer.assert_called_once()

    def test_approval_creates_final_output_only_after_review(self):
        source = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello.\n"
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            output = work / "video.srt"
            (work / "audio.wav").touch()
            diarizer = Mock(return_value=SimpleNamespace(itertracks=Mock(return_value=[
                (SimpleNamespace(start=0, end=4), None, "SPEAKER_00")
            ])))

            def approve(video, final_path, source_srt, audio_wav, english_srt):
                self.assertFalse(final_path.exists())
                self.assertTrue(source_srt.is_file())
                self.assertTrue(audio_wav.is_file())
                self.assertTrue(english_srt.is_file())
                english_srt.write_text(
                    "\ufeff"
                    + source.replace(
                        "00:00:03,000", "00:00:04,000"
                    ).replace("Hello.", "Hello, edited."),
                    encoding="utf-8",
                )
                return True

            with (
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(pipeline, "transcribe", return_value=(
                    [{"start": 1.0, "end": 3.0, "text": "Hello."}], "en", [])),
                patch.object(
                    pipeline.subprocess, "run",
                    return_value=SimpleNamespace(stdout="5.0"),
                ),
                patch.object(pipeline, "polish_source", return_value=source),
            ):
                pipeline.finish(
                    vocals,
                    work,
                    output,
                    diarizer,
                    lambda _: None,
                    "balanced",
                    pipeline.PROCESSING_PROFILES["balanced"],
                    approve,
                    work / "video.mp4",
                )

            self.assertEqual(
                output.read_text(encoding="utf-8"),
                source.replace(
                    "00:00:03,000", "00:00:04,000"
                ).replace("Hello.", "Hello, edited."),
            )

    def test_final_output_created_during_processing_is_not_overwritten(self):
        source = "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello.\n"
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            vocals = work / "vocals.wav"
            output = work / "video.srt"
            diarizer = Mock(return_value=SimpleNamespace(itertracks=Mock(return_value=[
                (SimpleNamespace(start=0, end=4), None, "SPEAKER_00")
            ])))

            def create_output(*args, **kwargs):
                output.write_text("Another process", encoding="utf-8")
                return source

            with (
                patch.object(pipeline, "audio_duration", return_value=5.0),
                patch.object(pipeline, "transcribe", return_value=(
                    [{"start": 1.0, "end": 3.0, "text": "Hello."}], "en", [])),
                patch.object(pipeline.subprocess, "run", return_value=SimpleNamespace(stdout="5.0")),
                patch.object(pipeline, "polish_source", side_effect=create_output),
                self.assertRaises(FileExistsError),
            ):
                pipeline.finish(
                    vocals,
                    work,
                    output,
                    diarizer,
                    lambda _: None,
                    "balanced",
                    pipeline.PROCESSING_PROFILES["balanced"],
                )
            self.assertEqual(output.read_text(encoding="utf-8"), "Another process")


if __name__ == "__main__":
    unittest.main()
