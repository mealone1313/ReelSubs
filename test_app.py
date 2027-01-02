import unittest
import io
import json
import os
import queue
from pathlib import Path
import subprocess
import sys
import threading
import io
import wave
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import reelsubs_core

from PySide6.QtCore import QEvent, QMimeData, QPoint, QSettings, QSize, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFileDialog,
    QLabel,
    QListView,
    QMessageBox,
    QToolButton,
    QTreeView,
)

from reelsubs_core import (
    __version__,
    DARK_COLORS,
    LIGHT_COLORS,
    build_srt,
    config_directory,
    ensure_huggingface_hub_auth_compatibility,
    ensure_pyannote_checkpoint_compatibility,
    ensure_torchaudio_legacy_io,
    check_ollama,
    cleanup_diagnostic_bundles,
    format_srt_time,
    import_reference_entry,
    is_model_access_accepted,
    load_saved_token,
    save_token,
    proofread_with_ollama,
    pyannote_model_access_error,
    reference_library_entries,
    redact_command,
    retain_diagnostic_bundle,
    save_model_access_acceptance,
    save_setup_wizard_dismissed,
    speaker_for_segment,
    setup_wizard_dismissed,
    subtitle_output_paths,
    structure_matches,
    translate_with_ollama,
    validate_srt,
)
from reelsubs_qt import (
    DropQueue,
    MediaFileDialog,
    MediaQueue,
    ReelSubsApp,
    application_icon_path,
    main,
)


class SubtitleHelpersTests(unittest.TestCase):
    def test_version_command_uses_package_version(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["reelsubs", "--version"]), redirect_stdout(output):
            main()

        self.assertEqual(output.getvalue().strip(), __version__)

    def test_frozen_windows_version_uses_attached_console(self):
        with (
            patch.object(sys, "argv", ["ReelSubs.exe", "--version"]),
            patch("reelsubs_qt.sys.platform", "win32"),
            patch("reelsubs_qt.sys.frozen", True, create=True),
            patch(
                "reelsubs_qt._write_version_to_windows_console",
                return_value=True,
            ) as write_console,
            patch("reelsubs_qt.QMessageBox.information") as information,
        ):
            main()

        write_console.assert_called_once_with(__version__)
        information.assert_not_called()

    def test_frozen_desktop_build_opens_first_run_wizard(self):
        qt_app = QApplication.instance() or QApplication([])
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("reelsubs_qt.sys.frozen", True, create=True),
            patch(
                "reelsubs_core.setup_wizard_dismissed",
                return_value=False,
            ),
            patch("reelsubs_qt.QTimer.singleShot") as single_shot,
        ):
            application = ReelSubsApp()
            self.addCleanup(application.close)

        self.assertTrue(qt_app)
        single_shot.assert_called_once()
        self.assertEqual(single_shot.call_args.args[0], 0)
    def test_application_icon_path_uses_appimage_asset(self):
        with TemporaryDirectory() as directory:
            icon_path = Path(directory) / "icons" / "reelsubs.png"
            icon_path.parent.mkdir()
            icon_path.write_bytes(b"image")

            with patch.dict(os.environ, {"APPDIR": directory}):
                self.assertEqual(application_icon_path(), icon_path)

    def test_application_sets_its_window_icon(self):
        qt_app = QApplication.instance() or QApplication([])
        with (
            patch("reelsubs_core.load_saved_token", return_value=""),
            patch("reelsubs_core.is_model_access_accepted", return_value=False),
        ):
            application = ReelSubsApp()
            self.addCleanup(application.close)

        self.assertFalse(application.icon.isNull())
        self.assertEqual(
            application.windowTitle(),
            f"ReelSubs {__version__}",
        )
        self.assertIsNotNone(qt_app)

    def test_format_srt_time_rounds_milliseconds(self):
        self.assertEqual(format_srt_time(3661.2346), "01:01:01,235")

    def test_speaker_for_segment_uses_greatest_overlap(self):
        turns = [(0.0, 1.0, "SPEAKER_00"), (0.5, 2.0, "SPEAKER_01")]
        self.assertEqual(speaker_for_segment(0.6, 1.4, turns), "SPEAKER_01")

    def test_speaker_for_segment_sums_noncontiguous_turn_overlap(self):
        turns = [
            (0.0, 0.6, "SPEAKER_00"),
            (0.6, 1.4, "SPEAKER_01"),
            (1.4, 2.0, "SPEAKER_00"),
        ]
        self.assertEqual(speaker_for_segment(0.0, 2.0, turns), "SPEAKER_00")

    def test_build_srt_splits_aligned_segment_at_speaker_changes(self):
        result = build_srt(
            [
                {
                    "start": 0.0,
                    "end": 3.0,
                    "text": "Hello there. Hi back.",
                    "words": [
                        {"word": " Hello", "start": 0.0, "end": 0.5},
                        {"word": " there.", "start": 0.5, "end": 1.5},
                        {"word": " Hi", "start": 1.5, "end": 2.0},
                        {"word": " back.", "start": 2.0, "end": 3.0},
                    ],
                }
            ],
            [
                (0.0, 1.5, "SPEAKER_00"),
                (1.5, 3.0, "SPEAKER_01"),
            ],
        )
        self.assertEqual(
            result,
            "1\n00:00:00,000 --> 00:00:01,500\n[Speaker 1] Hello there.\n\n"
            "2\n00:00:01,500 --> 00:00:03,000\n[Speaker 2] Hi back.\n",
        )

    def test_build_srt_does_not_split_segment_with_unaligned_words(self):
        result = build_srt(
            [
                {
                    "start": 0.0,
                    "end": 2.0,
                    "text": "Hello back.",
                    "words": [
                        {"word": "Hello", "start": 0.0, "end": 1.0},
                        {"word": "back."},
                    ],
                }
            ],
            [(0.0, 2.0, "SPEAKER_00")],
        )
        self.assertEqual(
            result,
            "1\n00:00:00,000 --> 00:00:02,000\n[Speaker 1] Hello back.\n",
        )

    def test_build_srt_formats_transcript_and_unknown_speaker(self):
        result = build_srt(
            [{"start": 1.0, "end": 2.5, "text": " Hello there. "}],
            [(0.0, 0.5, "SPEAKER_00")],
        )
        self.assertEqual(
            result,
            "1\n00:00:01,000 --> 00:00:02,500\n[UNKNOWN] Hello there.\n",
        )

    def test_build_srt_formats_numbered_speakers(self):
        segments = [
            {"start": 0.0, "end": 1.0, "text": "Hello."},
            {"start": 1.0, "end": 2.0, "text": "Hi."},
            {"start": 2.0, "end": 3.0, "text": "Goodbye."},
        ]
        turns = [
            (0.0, 1.0, "SPEAKER_00"),
            (1.0, 2.0, "SPEAKER_12"),
            (2.0, 3.0, "CUSTOM"),
        ]
        self.assertEqual(
            build_srt(segments, turns),
            "1\n00:00:00,000 --> 00:00:01,000\n[Speaker 1] Hello.\n\n"
            "2\n00:00:01,000 --> 00:00:02,000\n[Speaker 13] Hi.\n\n"
            "3\n00:00:02,000 --> 00:00:03,000\n[CUSTOM] Goodbye.\n",
        )

    def test_validate_srt(self):
        first = "1\n00:00:01,000 --> 00:00:02,000\nHello"
        second = "2\n00:00:02,000 --> 00:00:03,000\nWorld"
        cases = (
            ("", False, "Subtitle file is empty."),
            ("1\n00:00:01,000 --> 00:00:02,000", False, "Subtitle 1 is incomplete."),
            ("x\n00:00:01,000 --> 00:00:02,000\nHello", False,
             "Subtitle 1 has an invalid index."),
            (first + "\n\n3\n00:00:02,000 --> 00:00:03,000\nWorld", False,
             "Expected subtitle 2, found 3."),
            ("1\n00:00:01.000 --> 00:00:02,000\nHello", False,
             "Subtitle 1 has an invalid timestamp."),
            (first + "\n\n" + second, True, "Valid SRT."),
            ("\ufeff" + first + "\n\n" + second, True, "Valid SRT."),
            ((first + "\n\n" + second).replace("\n", "\r\n"), True, "Valid SRT."),
        )
        for text, valid, reason in cases:
            with self.subTest(text=text):
                self.assertEqual(validate_srt(text), (valid, reason))

    def test_folder_processing_uses_sorted_mp4s_and_standard_worker(self):
        import standard_pipeline

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in ("b.mp4", "a.mp4", "ignored.mkv", "ignored.MP4"):
                (folder / name).touch()
            (folder / "nested.mp4").mkdir()
            app = ReelSubsApp.__new__(ReelSubsApp)
            app.video_paths = [Path("/queue/unchanged.mp4")]
            app.processing_profile = Mock(currentText=Mock(return_value="balanced"))
            app.profile_combo = app.processing_profile
            app.mode_combo = Mock(currentText=Mock(return_value="full"))
            app.parallel_queue_mode = Mock(isChecked=Mock(return_value=False))
            app.token = Mock(text=Mock(return_value="token"))
            app.model_access_accepted = Mock(isChecked=Mock(return_value=True))
            app.start_button = Mock()
            app.folder_button = Mock()
            app.progress = Mock()
            app._write_log = Mock()
            with patch("reelsubs_qt.shutil.which", return_value="/usr/bin/ffmpeg"), \
                    patch("reelsubs_qt.threading.Thread") as thread:
                app.process_folder(folder)

            self.assertEqual(
                thread.call_args.kwargs["args"],
                (app, [(folder / "a.mp4", folder / "a.srt"),
                       (folder / "b.mp4", folder / "b.srt")],
                 "token", "balanced", 1, "full"),
            )
            self.assertIs(thread.call_args.kwargs["target"], standard_pipeline.process_batch)
            thread.return_value.start.assert_called_once_with()
            self.assertEqual(app.video_paths, [Path("/queue/unchanged.mp4")])
            app.start_button.setEnabled.assert_called_once_with(False)
            app.folder_button.setEnabled.assert_called_once_with(False)

    def test_start_enables_two_workers_when_parallel_mode_selected(self):
        import standard_pipeline

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            video = folder / "clip.mp4"
            output_dir = folder / "out"
            output_dir.mkdir()
            video.touch()

            app = ReelSubsApp.__new__(ReelSubsApp)
            app.video_paths = [video]
            app.processing_profile = Mock(currentText=Mock(return_value="balanced"))
            app.profile_combo = app.processing_profile
            app.mode_combo = Mock(currentText=Mock(return_value="full"))
            app.parallel_queue_mode = Mock(isChecked=Mock(return_value=True))
            app.token = Mock(text=Mock(return_value="token"))
            app.model_access_accepted = Mock(isChecked=Mock(return_value=True))
            app.start_button = Mock()
            app.folder_button = Mock()
            app.progress = Mock()
            app._write_log = Mock()

            with patch("reelsubs_qt.shutil.which", return_value="/usr/bin/ffmpeg"), patch(
                "reelsubs_qt.threading.Thread"
            ) as thread:
                app._start()

            self.assertIs(thread.call_args.kwargs["target"], standard_pipeline.process_batch)
            self.assertEqual(
                thread.call_args.kwargs["args"],
                (
                    app,
                    [(video, video.with_suffix(".srt"))],
                    "token",
                    "balanced",
                    2,
                    "full",
                ),
            )

    def test_cancel_processing_signals_worker_and_disables_button(self):
        from reelsubs_qt import ReelSubsApp

        app = ReelSubsApp.__new__(ReelSubsApp)
        app.cancel_event = threading.Event()
        app.cancel_button = Mock()
        app._write_log = Mock()

        ReelSubsApp._cancel_processing(app)

        self.assertTrue(app.cancel_event.is_set())
        app.cancel_button.setText.assert_called_once_with("Stopping…")
        app.cancel_button.setEnabled.assert_called_once_with(False)
        app._write_log.assert_called_once()

    def test_diagnostic_bundle_keeps_only_redacted_failure_artifacts(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            (work / "extract.log").write_text(
                "Authorization=Bearer hf_secretvalue /tmp/private-recording.mp4",
                encoding="utf-8",
            )
            (work / "private.wav").write_bytes(b"audio")
            (work / "source.srt").write_text("private transcript", encoding="utf-8")
            (work / "quality_report.json").write_text(
                '{"warnings": ["short cue"], "mode": "full"}',
                encoding="utf-8",
            )
            (work / "model_versions.json").write_text(
                '{"whisperx": "large-v3"}',
                encoding="utf-8",
            )
            (work / "command_metadata.jsonl").write_text(
                '{"command": ["ffmpeg", "<media-file>"]}\n',
                encoding="utf-8",
            )

            bundle = retain_diagnostic_bundle(
                work,
                RuntimeError("token=supersecret"),
                profile="balanced",
                mode="full",
                stage="audio extraction",
                directory=root / "diagnostics",
            )
            retained = "\n".join(
                path.read_text(encoding="utf-8")
                for path in bundle.rglob("*")
                if path.is_file()
            )

            self.assertIn("audio extraction", retained)
            self.assertNotIn("supersecret", retained)
            self.assertNotIn("hf_secretvalue", retained)
            self.assertNotIn("private transcript", retained)
            self.assertFalse(any(path.suffix == ".wav" for path in bundle.rglob("*")))
            self.assertFalse(any(path.suffix == ".srt" for path in bundle.rglob("*")))
            self.assertTrue((bundle / "logs" / "00-extract.log").is_file())

    def test_diagnostic_command_redacts_paths_and_tokens(self):
        command = redact_command(
            [
                "/opt/ReelSubs/ffmpeg",
                "--token",
                "hf_private",
                "-i",
                "/home/user/private recording.mp4",
                "/tmp/work/output.wav",
            ]
        )
        self.assertEqual(command[0], "ffmpeg")
        self.assertEqual(command[2], "[redacted]")
        self.assertIn("<media-file>", command)
        self.assertIn("<audio-file>", command)
        self.assertNotIn("private recording.mp4", " ".join(command))

    def test_diagnostic_redaction_preserves_json_and_quoted_paths(self):
        redacted = reelsubs_core.redact_diagnostic_text(
            '{"api_key": "private-key", "access_token":"abc123", '
            '"path": "/Volumes/My Drive/secret recording.mp4"}'
        )
        parsed = json.loads(redacted)
        self.assertEqual(parsed["api_key"], "[redacted]")
        self.assertEqual(parsed["access_token"], "[redacted]")
        self.assertEqual(parsed["path"], "<private-path>")
        self.assertNotIn("private-key", redacted)
        self.assertNotIn("secret recording.mp4", redacted)

    def test_diagnostic_redaction_omits_transcript_content(self):
        redacted = reelsubs_core.redact_diagnostic_text(
            "Detected language: en\nTranscript: private spoken words\nDone\n"
        )
        self.assertNotIn("private spoken words", redacted)
        self.assertIn("[transcript omitted]", redacted)

    def test_diagnostic_tail_reader_bounds_large_logs(self):
        with TemporaryDirectory() as directory:
            log_path = Path(directory) / "large.log"
            log_path.write_text(
                "x" * 100_000 + "\nlast record\n" + "y" * 1000,
                encoding="utf-8",
            )
            text = reelsubs_core._read_bounded_tail(log_path, max_bytes=2048)

            self.assertLessEqual(len(text.encode("utf-8")), 2048)
            self.assertIn("last record", text)
            self.assertFalse(text.startswith("x"))

    def test_retention_path_survives_pruning_error(self):
        with TemporaryDirectory() as directory:
            with patch.object(
                reelsubs_core,
                "cleanup_diagnostic_bundles",
                side_effect=OSError("busy"),
            ):
                bundle = retain_diagnostic_bundle(
                    None,
                    RuntimeError("failed"),
                    profile="balanced",
                    mode="source",
                    directory=Path(directory),
                )
            self.assertTrue(bundle.is_dir())

    def test_diagnostic_cleanup_bounds_age_count_and_size(self):
        with TemporaryDirectory() as directory:
            diagnostics = Path(directory)
            now = datetime.now(timezone.utc)
            for index, age_days in enumerate((40, 2, 1, 0)):
                bundle = diagnostics / f"failure-{index}"
                bundle.mkdir()
                (bundle / "summary.json").write_bytes(b"x" * (index + 1))
                timestamp = (now - timedelta(days=age_days)).timestamp()
                os.utime(bundle, (timestamp, timestamp))

            removed = cleanup_diagnostic_bundles(
                diagnostics,
                now=now,
                max_bundles=2,
                max_total_bytes=5,
            )

            self.assertTrue(removed)
            self.assertFalse((diagnostics / "failure-0").exists())
            self.assertLessEqual(
                sum(
                    path.stat().st_size
                    for path in diagnostics.rglob("*")
                    if path.is_file()
                ),
                5,
            )

    def test_close_waits_for_processing_cleanup_when_cancelled(self):
        from reelsubs_qt import ReelSubsApp

        app = ReelSubsApp.__new__(ReelSubsApp)
        app.cancel_event = threading.Event()
        app.worker_thread = Mock(is_alive=Mock(return_value=True))
        app.cancel_button = Mock()
        app.close_after_processing = False
        app._write_log = Mock()
        event = Mock()

        with patch("reelsubs_qt.QMessageBox.question", return_value=QMessageBox.Yes):
            ReelSubsApp.closeEvent(app, event)

        event.ignore.assert_called_once_with()
        self.assertTrue(app.cancel_event.is_set())
        self.assertTrue(app.close_after_processing)
        app.cancel_button.setText.assert_called_once_with("Stopping…")

    def test_close_can_keep_processing_open(self):
        from reelsubs_qt import ReelSubsApp

        app = ReelSubsApp.__new__(ReelSubsApp)
        app.cancel_event = threading.Event()
        app.worker_thread = Mock(is_alive=Mock(return_value=True))
        app.close_after_processing = False
        app._write_log = Mock()
        event = Mock()

        with patch("reelsubs_qt.QMessageBox.question", return_value=QMessageBox.No):
            ReelSubsApp.closeEvent(app, event)

        event.ignore.assert_called_once_with()
        self.assertFalse(app.cancel_event.is_set())
        self.assertFalse(app.close_after_processing)

    def test_close_accepts_if_processing_finishes_during_prompt(self):
        from reelsubs_qt import ReelSubsApp

        app = ReelSubsApp.__new__(ReelSubsApp)
        app.cancel_event = None
        worker = Mock()
        worker.is_alive.side_effect = [True, False]
        app.worker_thread = worker
        app.close_after_processing = False
        app._write_log = Mock()
        app.timer = Mock()
        event = Mock()

        with (
            patch("reelsubs_qt.QMessageBox.question", return_value=QMessageBox.Yes),
            patch.object(app, "_processing_active", side_effect=[True, False]),
            patch("reelsubs_qt.QMainWindow.closeEvent"),
        ):
            ReelSubsApp.closeEvent(app, event)

        event.ignore.assert_called_once_with()
        event.accept.assert_called_once_with()
        app.timer.stop.assert_called_once_with()
        self.assertFalse(app.close_after_processing)

    def test_worker_stopped_closes_only_after_cleanup(self):
        from reelsubs_qt import ReelSubsApp

        app = ReelSubsApp.__new__(ReelSubsApp)
        app.events = queue.Queue()
        app.events.put(("worker_stopped", ""))
        worker = Mock()
        app.worker_thread = worker
        app.cancel_event = threading.Event()
        app.close_after_processing = True
        app.progress = Mock()
        app.start_button = Mock()
        app.folder_button = Mock()
        app.cancel_button = Mock()
        app.close = Mock()
        app._write_log = Mock()

        ReelSubsApp._drain_events(app)

        self.assertIsNone(app.worker_thread)
        self.assertIsNone(app.cancel_event)
        app.start_button.setEnabled.assert_called_once_with(True)
        app.folder_button.setEnabled.assert_called_once_with(True)
        app.close.assert_called_once_with()

    def test_worker_stopped_event_joins_worker_before_clearing(self):
        from reelsubs_qt import ReelSubsApp

        app = ReelSubsApp.__new__(ReelSubsApp)
        app.events = queue.Queue()
        app.events.put(("worker_stopped", ""))
        worker = Mock()
        app.worker_thread = worker
        app.cancel_event = threading.Event()
        app.close_after_processing = False
        app.progress = Mock()
        app.start_button = Mock()
        app.folder_button = Mock()
        app.cancel_button = Mock()
        app._write_log = Mock()

        ReelSubsApp._drain_events(app)

        self.assertIsNone(app.worker_thread)
        worker.join.assert_called_once_with()

    def test_cancelled_review_request_does_not_open_dialog(self):
        from reelsubs_qt import ReelSubsApp

        app = ReelSubsApp.__new__(ReelSubsApp)
        request = {
            "cancel_event": threading.Event(),
            "completed": threading.Event(),
        }
        request["cancel_event"].set()

        with patch.object(app, "_show_srt_approval_dialog") as approval_dialog:
            ReelSubsApp._review_srt_request(app, request)

        approval_dialog.assert_not_called()
        self.assertTrue(request["completed"].is_set())

    def test_source_mode_does_not_require_hugging_face_access(self):
        with TemporaryDirectory() as directory:
            video = Path(directory) / "clip.mp4"
            video.touch()
            app = ReelSubsApp.__new__(ReelSubsApp)
            app.video_paths = [video]
            app.profile_combo = Mock(currentText=Mock(return_value="balanced"))
            app.mode_combo = Mock(currentText=Mock(return_value="source"))
            app.parallel_queue_mode = Mock(isChecked=Mock(return_value=False))
            app.token = Mock(text=Mock(return_value=""))
            app.model_access_accepted = Mock(isChecked=Mock(return_value=False))
            app.start_button = Mock()
            app.folder_button = Mock()
            app.progress = Mock()
            app._write_log = Mock()

            with (
                patch("reelsubs_qt.shutil.which", return_value="/usr/bin/ffmpeg"),
                patch("reelsubs_qt.threading.Thread") as thread,
                patch("reelsubs_qt.QMessageBox.critical") as critical,
            ):
                app._start()

            critical.assert_not_called()
            self.assertEqual(
                thread.call_args.kwargs["args"],
                (
                    app,
                    [(video, video.with_suffix(".srt"))],
                    "",
                    "balanced",
                    1,
                    "source",
                ),
            )

    def test_srt_review_delete_and_approve_without_library(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "video.srt"
            output.touch()
            app = ReelSubsApp.__new__(ReelSubsApp)
            app.root = Mock()
            app._write_log = Mock()

            for approved in (False, True):
                request = {
                    "video": root / "video.mp4",
                    "output": output,
                    "source_srt": root / "source.srt",
                    "audio_wav": root / "audio.wav",
                    "english_srt": output,
                    "completed": threading.Event(),
                }
                with (
                    patch.object(
                        app, "_show_srt_approval_dialog", return_value=approved
                    ) as approval_dialog,
                    patch("reelsubs_qt.QMessageBox.question",
                          return_value=QMessageBox.No),
                ):
                    app._review_srt_request(request)
                    approval_dialog.assert_called_once_with(
                        output, request["source_srt"], output
                    )
                self.assertTrue(request["completed"].is_set())
                self.assertEqual(request["approved"], approved)
                if approved:
                    self.assertNotIn("library_added", request)

    def test_srt_review_approve_adds_reference_triplet(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output" / "video.srt"
            english = root / "work" / "final.srt"
            english.parent.mkdir()
            english.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hello.\n",
                encoding="utf-8",
            )
            source = root / "source.srt"
            audio = root / "audio.wav"
            app = ReelSubsApp.__new__(ReelSubsApp)
            app.root = Mock()
            app._write_log = Mock()
            app._refresh_reference_library_count = Mock()
            request = {
                "video": root / "media" / "video.mp4",
                "output": output,
                "source_srt": source,
                "audio_wav": audio,
                "english_srt": english,
                "completed": threading.Event(),
            }
            imported = root / "library" / "video"

            with (
                patch.object(
                    app, "_show_srt_approval_dialog", return_value=True
                ) as approval_dialog,
                patch("reelsubs_qt.QMessageBox.question",
                      return_value=QMessageBox.Yes),
                patch("reelsubs_core.reference_library_directory", return_value=root / "library"),
                patch("reelsubs_core.import_reference_entry", return_value=imported) as importer,
            ):
                app._review_srt_request(request)
                approval_dialog.assert_called_once_with(output, source, english)

            self.assertTrue(request["approved"])
            self.assertTrue(request["library_added"])
            self.assertTrue(request["completed"].is_set())
            importer.assert_called_once_with(
                source,
                english,
                audio,
                "video",
                root / "library",
                speaker_labels=True,
            )
            self.assertFalse(output.exists())

    def test_srt_review_does_not_import_source_when_library_is_declined(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.srt"
            source.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hola.\n",
                encoding="utf-8",
            )
            english = root / "final.srt"
            english.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hello.\n",
                encoding="utf-8",
            )
            app = ReelSubsApp.__new__(ReelSubsApp)
            app.root = Mock()
            app._write_log = Mock()
            request = {
                "video": root / "video.mp4",
                "output": root / "video.srt",
                "source_srt": source,
                "audio_wav": root / "audio.wav",
                "english_srt": english,
                "completed": threading.Event(),
            }

            with (
                patch.object(app, "_show_srt_approval_dialog", return_value=True),
                patch("reelsubs_qt.QMessageBox.question",
                      return_value=QMessageBox.No),
                patch("reelsubs_core.import_reference_entry") as importer,
            ):
                app._review_srt_request(request)

            self.assertTrue(request["approved"])
            self.assertNotIn("library_added", request)
            importer.assert_not_called()
            self.assertFalse(request["output"].exists())

    def test_source_mode_does_not_offer_english_reference_library(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "source.srt"
            source.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\nHola.\n",
                encoding="utf-8",
            )
            final = Path(directory) / "final.srt"
            final.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            app = ReelSubsApp.__new__(ReelSubsApp)
            app.root = Mock()
            app._write_log = Mock()
            request = {
                "video": Path(directory) / "video.mp4",
                "output": Path(directory) / "video.srt",
                "source_srt": source,
                "audio_wav": Path(directory) / "audio.wav",
                "english_srt": final,
                "completed": threading.Event(),
                "processing_mode": "source",
            }

            with (
                patch.object(
                    app, "_show_srt_approval_dialog", return_value=True
                ),
                patch("reelsubs_qt.QMessageBox.question") as question,
                patch("reelsubs_core.import_reference_entry") as importer,
            ):
                app._review_srt_request(request)

            question.assert_not_called()
            importer.assert_not_called()
            self.assertTrue(request["approved"])

    def test_srt_verification_opens_in_text_editor(self):
        with TemporaryDirectory() as directory:
            final = Path(directory) / "final.srt"
            final.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello.\n")
            app = ReelSubsApp.__new__(ReelSubsApp)
            app.root = Mock()
            app._write_log = Mock()

            with (
                patch(
                    "reelsubs_qt.shutil.which",
                    side_effect=lambda command: (
                        "/usr/bin/xdg-open" if command == "xdg-open" else None
                    ),
                ),
                patch("reelsubs_qt.subprocess.Popen") as popen,
            ):
                app._open_srt_for_verification(final)
            popen.assert_called_once_with(["xdg-open", str(final)])

    def test_folder_processing_reports_empty_or_missing_folder(self):
        with TemporaryDirectory() as directory:
            app = ReelSubsApp.__new__(ReelSubsApp)
            app._start = Mock()
            with patch("reelsubs_qt.QMessageBox.critical") as showerror:
                app.process_folder(Path(directory))
                self.assertEqual(showerror.call_args.args[1], "No MP4 files")
                app.process_folder(Path(directory) / "missing")
                self.assertEqual(showerror.call_args.args[1], "Folder not found")
            app._start.assert_not_called()

    def test_proofread_with_ollama_runs_qwen3_and_returns_trimmed_output(self):
        srt_text = "1\n00:00:01,000 --> 00:00:02,000\nHello.\n"
        response = io.BytesIO(
            json.dumps({"response": "  " + srt_text + "\n"}).encode()
        )

        with (
            patch("reelsubs_core.ollama_runtime.OllamaServer"),
            patch(
                "reelsubs_core.ollama_runtime.base_url",
                return_value="http://127.0.0.1:11435",
            ),
            patch(
                "reelsubs_core.urllib.request.urlopen", return_value=response
            ) as urlopen,
        ):
            proofread = proofread_with_ollama(srt_text)

        self.assertEqual(proofread, srt_text.strip())
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:11435/api/generate")
        self.assertEqual(payload["model"], "qwen3:8b")
        self.assertFalse(payload["think"])
        self.assertIn("Return ONLY the complete corrected SRT file.", payload["prompt"])
        self.assertIn("television audio, radio broadcasts", payload["prompt"])
        self.assertIn("advertising, song lyrics", payload["prompt"])
        self.assertIn("(BACKGROUND)", payload["prompt"])
        self.assertIn("Do not modify timestamps or speaker labels", payload["prompt"])
        self.assertIn(srt_text, payload["prompt"])

    def test_check_ollama_reports_each_failure(self):
        cases = (
            ((True, "Ollama and qwen3:8b are ready"), True, "ready"),
            ((False, "the qwen3:8b model is not installed"), False, "qwen3:8b"),
            ((False, "runtime is not installed"), False, "not installed"),
        )
        for outcome, ready, message in cases:
            with self.subTest(message=message):
                with patch(
                    "reelsubs_core.ollama_runtime.check_runtime",
                    return_value=outcome,
                ):
                    ok, status = check_ollama()
                self.assertEqual(ok, ready)
                self.assertIn(message, status)

    def test_translate_with_ollama_uses_translation_prompt(self):
        srt_text = "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hola.\n"
        response = io.BytesIO(json.dumps({"response": srt_text}).encode())

        with (
            patch("reelsubs_core.ollama_runtime.OllamaServer"),
            patch(
                "reelsubs_core.ollama_runtime.base_url",
                return_value="http://127.0.0.1:11435",
            ),
            patch(
                "reelsubs_core.urllib.request.urlopen", return_value=response
            ) as urlopen,
        ):
            translate_with_ollama(srt_text, "Spanish")

        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertIn("Translate the text of this Spanish subtitle file", payload["prompt"])
        self.assertIn("Preserve the tense", payload["prompt"])
        self.assertIn("Preserve every (BACKGROUND) tag exactly", payload["prompt"])
        self.assertIn("Preserve all timestamps exactly", payload["prompt"])
        self.assertIn("Preserve all speaker labels", payload["prompt"])
        self.assertIn(srt_text, payload["prompt"])

    def test_structure_matches_requires_same_numbers_timestamps_and_speakers(self):
        source = "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hola\n"
        cases = (
            (source.replace("Hola", "Hello"), True),
            (source.replace("[Speaker 1]", "[Speaker 2]"), False),
            (source.replace("00:00:02,000", "00:00:03,000"), False),
            (source + "\n2\n00:00:02,000 --> 00:00:03,000\n[Speaker 1] Extra\n", False),
        )
        for new, expected in cases:
            with self.subTest(new=new):
                self.assertEqual(structure_matches(source, new), expected)

    def test_structure_matches_can_ignore_bracketed_text_as_labels(self):
        source = (
            "1\n00:00:01,000 --> 00:00:02,000\n[Général] Bonjour.\n"
        )
        translated = (
            "1\n00:00:01,000 --> 00:00:02,000\n[General] Hello.\n"
        )

        self.assertFalse(structure_matches(source, translated))
        self.assertTrue(
            structure_matches(
                source, translated, speaker_labels=False
            )
        )


    def test_subtitle_output_paths_use_media_folder_by_default(self):
        videos = [Path("/media/first.mp4"), Path("/media/second.wav")]

        self.assertEqual(
            subtitle_output_paths(videos),
            [Path("/media/first.srt"), Path("/media/second.srt")],
        )

    def test_subtitle_output_paths_use_selected_folder(self):
        videos = [Path("/media/first.mp4"), Path("/media/second.wav")]

        self.assertEqual(
            subtitle_output_paths(videos, Path("/output")),
            [Path("/output/first.srt"), Path("/output/second.srt")],
        )

    def test_subtitle_output_paths_reject_duplicate_names(self):
        videos = [Path("/one/clip.mp4"), Path("/two/clip.mkv")]

        with self.assertRaisesRegex(ValueError, "duplicate subtitle filenames"):
            subtitle_output_paths(videos, Path("/output"))

    def test_torchaudio_adapter_restores_legacy_io_apis(self):
        soundfile = ModuleType("soundfile")
        soundfile.info = lambda file: SimpleNamespace(
            samplerate=16000,
            frames=4,
            channels=1,
            subtype="PCM_16",
        )

        class Waveform:
            @property
            def T(self):
                return "transposed-waveform"

        soundfile.read = lambda *args, **kwargs: (Waveform(), 16000)

        torch = ModuleType("torch")
        torch.from_numpy = lambda waveform: ("tensor", waveform)
        torchaudio = ModuleType("torchaudio")
        numpy = ModuleType("numpy")
        numpy.ascontiguousarray = lambda waveform: waveform

        with patch.dict(
            sys.modules,
            {
                "soundfile": soundfile,
                "torch": torch,
                "torchaudio": torchaudio,
                "numpy": numpy,
            },
        ):
            ensure_torchaudio_legacy_io()

        self.assertEqual(torchaudio.list_audio_backends(), ["soundfile"])
        self.assertEqual(torchaudio.info("media.wav").num_frames, 4)
        self.assertEqual(
            torchaudio.load("media.wav"),
            (("tensor", "transposed-waveform"), 16000),
        )

    def test_huggingface_hub_adapter_maps_legacy_auth_arguments(self):
        huggingface_hub = ModuleType("huggingface_hub")
        downloads = []

        def hf_hub_download(repo_id, filename, *, token=None):
            downloads.append((repo_id, filename, token))
            return "downloaded-file"

        huggingface_hub.hf_hub_download = hf_hub_download
        with patch.dict(sys.modules, {"huggingface_hub": huggingface_hub}):
            ensure_huggingface_hub_auth_compatibility()
            self.assertEqual(
                huggingface_hub.hf_hub_download(
                    "model/repo", "config.yaml", user_auth_token="user-token"
                ),
                "downloaded-file",
            )
            self.assertEqual(
                huggingface_hub.hf_hub_download(
                    "model/repo", "weights.bin", use_auth_token="use-token"
                ),
                "downloaded-file",
            )

        self.assertEqual(
            downloads,
            [
                ("model/repo", "config.yaml", "user-token"),
                ("model/repo", "weights.bin", "use-token"),
            ],
        )

    def test_load_saved_token_reads_token_file(self):
        with TemporaryDirectory() as directory:
            token_path = Path(directory) / "huggingface_token"
            token_path.write_text("hf_example_token\n", encoding="utf-8")

            self.assertEqual(load_saved_token(token_path), "hf_example_token")

    def test_load_saved_token_uses_huggingface_cli_login(self):
        with TemporaryDirectory() as directory:
            config_directory = Path(directory) / "reelsubs"
            huggingface_home = Path(directory) / "huggingface"
            huggingface_home.mkdir()
            (huggingface_home / "token").write_text(
                "hf_cached_token\n", encoding="utf-8"
            )
            with patch.dict(
                "os.environ",
                {
                    "REELSUB_CONFIG_DIR": str(config_directory),
                    "HF_HOME": str(huggingface_home),
                },
                clear=True,
            ):
                self.assertEqual(load_saved_token(), "hf_cached_token")

    def test_config_directory_uses_usb_config_override(self):
        with TemporaryDirectory() as directory, patch.dict(
            "os.environ", {"REELSUB_CONFIG_DIR": directory}
        ):
            self.assertEqual(config_directory(), Path(directory))

    def test_config_directory_defaults_to_user_config(self):
        with patch.dict("os.environ", {}, clear=True), patch(
            "reelsubs_core.Path.home", return_value=Path("/home/test-user")
        ):
            self.assertEqual(
                config_directory(), Path("/home/test-user/.config/ReelSubs")
            )

    def test_load_saved_token_returns_empty_when_missing(self):
        with TemporaryDirectory() as directory:
            token_path = Path(directory) / "missing_token"

            self.assertEqual(load_saved_token(token_path), "")

    def test_save_token_uses_owner_only_permissions(self):
        with TemporaryDirectory() as directory:
            token_path = Path(directory) / "config" / "huggingface_token"
            save_token("  hf_example_token  ", token_path)

            self.assertEqual(token_path.read_text(encoding="utf-8"), "hf_example_token\n")
            self.assertEqual(token_path.stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(ValueError, "non-empty"):
                save_token("  ", token_path)

    def test_model_access_acceptance_is_saved_and_cleared(self):
        with TemporaryDirectory() as directory:
            acceptance_path = Path(directory) / "config" / "model_access_accepted"

            self.assertFalse(is_model_access_accepted(acceptance_path))
            save_model_access_acceptance(True, acceptance_path)
            self.assertTrue(is_model_access_accepted(acceptance_path))
            self.assertEqual(acceptance_path.stat().st_mode & 0o777, 0o600)
            save_model_access_acceptance(False, acceptance_path)
            self.assertFalse(is_model_access_accepted(acceptance_path))

    def test_setup_wizard_dismissal_is_saved_and_cleared(self):
        with TemporaryDirectory() as directory:
            status_path = Path(directory) / "config" / "setup_wizard_dismissed"

            self.assertFalse(setup_wizard_dismissed(status_path))
            save_setup_wizard_dismissed(True, status_path)
            self.assertTrue(setup_wizard_dismissed(status_path))
            self.assertEqual(status_path.stat().st_mode & 0o777, 0o600)
            save_setup_wizard_dismissed(False, status_path)
            self.assertFalse(setup_wizard_dismissed(status_path))

    def test_import_reference_entry_saves_only_matching_srt_and_wav(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "verified-source.srt"
            english = root / "verified-english.srt"
            audio = root / "verified-audio.wav"
            source.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hola.\n",
                encoding="utf-8",
            )
            english.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hello.\n",
                encoding="utf-8",
            )
            with wave.open(str(audio), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(b"\0\0" * 48000)

            library = root / "library"
            destination = import_reference_entry(
                source, english, audio, "Spanish - Interview 01", library
            )

            self.assertEqual(
                sorted(path.name for path in destination.iterdir()),
                ["audio.wav", "english.srt", "source.srt"],
            )
            self.assertEqual(reference_library_entries(library), [destination])
            with self.assertRaisesRegex(FileExistsError, "already exists"):
                import_reference_entry(
                    source, english, audio, "Spanish - Interview 01", library
                )

    def test_import_reference_entry_rejects_structure_or_audio_mismatch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.srt"
            english = root / "english.srt"
            audio = root / "audio.wav"
            source.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[Speaker 1] Hola.\n",
                encoding="utf-8",
            )
            english.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\n[Speaker 1] Hello.\n",
                encoding="utf-8",
            )
            with wave.open(str(audio), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(b"\0\0" * 16000)

            with self.assertRaisesRegex(ValueError, "matching cue numbers"):
                import_reference_entry(source, english, audio, "Mismatch", root / "library")

            english.write_text(
                source.read_text(encoding="utf-8"), encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "WAV is only"):
                import_reference_entry(source, english, audio, "Too long", root / "library")

    def test_import_reference_entry_can_accept_unlabeled_bracketed_text(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.srt"
            source.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[Général] Bonjour.\n",
                encoding="utf-8",
            )
            english = root / "english.srt"
            english.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\n[General] Hello.\n",
                encoding="utf-8",
            )
            audio = root / "audio.wav"
            with wave.open(str(audio), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(b"\0\0" * 32000)

            destination = import_reference_entry(
                source,
                english,
                audio,
                "Unlabeled English",
                root / "library",
                speaker_labels=False,
            )

            self.assertTrue((destination / "source.srt").is_file())
            self.assertTrue((destination / "english.srt").is_file())

    def test_pyannote_missing_model_error_explains_required_access(self):
        error = AttributeError("'NoneType' object has no attribute 'eval'")

        message = pyannote_model_access_error(error)

        self.assertIn("pyannote/segmentation-3.0", message)
        self.assertIn("Hugging Face token", message)
        self.assertIn("speaker-diarization-3.1", message)

    def test_pyannote_other_attribute_errors_are_not_rewritten(self):
        error = AttributeError("'NoneType' object has no attribute 'to'")

        self.assertIsNone(pyannote_model_access_error(error))

    def test_pyannote_checkpoint_compatibility_allowlists_checkpoint_types(self):
        torch = ModuleType("torch")
        torch.torch_version = SimpleNamespace(TorchVersion=type("TorchVersion", (), {}))
        torch.serialization = SimpleNamespace(add_safe_globals=Mock())
        torch_version = ModuleType("torch.torch_version")
        torch_version.TorchVersion = torch.torch_version.TorchVersion
        package_modules = {
            "pyannote": ModuleType("pyannote"),
            "pyannote.audio": ModuleType("pyannote.audio"),
            "pyannote.audio.core": ModuleType("pyannote.audio.core"),
            "pyannote.audio.core.task": ModuleType("pyannote.audio.core.task"),
        }
        task_types = {
            name: type(name, (), {})
            for name in ("Problem", "Resolution", "Specifications")
        }
        for name, value in task_types.items():
            setattr(package_modules["pyannote.audio.core.task"], name, value)

        with patch.dict(
            sys.modules,
            {
                "torch": torch,
                "torch.torch_version": torch_version,
                **package_modules,
            },
        ):
            ensure_pyannote_checkpoint_compatibility()

        torch.serialization.add_safe_globals.assert_called_once_with(
            [
                torch.torch_version.TorchVersion,
                task_types["Problem"],
                task_types["Resolution"],
                task_types["Specifications"],
            ]
        )


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.qt_app = QApplication.instance() or QApplication([])
        with (
            patch("reelsubs_core.load_saved_token", return_value=""),
            patch("reelsubs_core.is_model_access_accepted", return_value=False),
        ):
            self.app = ReelSubsApp()
        self.addCleanup(self.app.close)
        self.app.resize(1210, 728)
        self.app.show()
        self.qt_app.processEvents()

    def test_theme_icon_and_controls_fit_minimum_window(self):
        self.assertFalse(self.app.icon.isNull())
        for widget in (
            self.app.media_list, self.app.log, self.app.progress,
            self.app.start_button, self.app.folder_button,
            self.app.diagnostics_button,
        ):
            with self.subTest(widget=widget):
                self.assertTrue(widget.isWidgetType())
        self.assertEqual(self.app.diagnostics_button.text(), "Open diagnostics…")

    def test_only_one_processing_pipeline_is_offered(self):
        texts = []
        for widget in self.app.findChildren(QLabel):
            texts.append(widget.text())
        for label in ("Whisper model", "Translate to English", "Proofread with Ollama",
                      "Standard pipeline (WhisperX large-v3)"):
            self.assertNotIn(label, texts)
        self.assertIn(
            "WhisperX large-v3 transcription; output mode controls translation "
            "and speaker labels.",
            texts,
        )
        self.assertIn("Human-verified reference SRT library", texts)

    def test_processing_profile_control_has_expected_values(self):
        self.assertEqual(self.app.profile_combo.currentText(), "balanced")
        self.assertEqual(
            tuple(self.app.profile_combo.itemText(index)
                  for index in range(self.app.profile_combo.count())),
            ("quality", "balanced", "fast"),
        )

    def test_processing_mode_control_has_expected_values(self):
        self.assertEqual(self.app.mode_combo.currentText(), "full")
        self.assertEqual(
            tuple(
                self.app.mode_combo.itemText(index)
                for index in range(self.app.mode_combo.count())
            ),
            ("full", "english", "source"),
        )

    def test_diarization_controls_default_to_published_configuration(self):
        settings = self.app._selected_diarization_settings()
        self.assertIsNone(settings["num_speakers"])
        self.assertIsNone(settings["min_speakers"])
        self.assertIsNone(settings["max_speakers"])
        self.assertAlmostEqual(settings["clustering_threshold"], 0.704565)
        self.assertEqual(settings["clustering_min_cluster_size"], 12)
        self.assertEqual(settings["clustering_method"], "centroid")
        self.assertEqual(settings["min_duration_off"], 0.0)

    def test_exact_speaker_count_disables_range_controls(self):
        self.app.exact_speakers.setValue(2)
        self.app.min_speakers.setValue(3)
        self.assertFalse(self.app.min_speakers.isEnabled())
        self.assertFalse(self.app.max_speakers.isEnabled())
        self.assertEqual(self.app._selected_diarization_settings()["min_speakers"], None)
        self.app.exact_speakers.setValue(0)
        self.assertTrue(self.app.min_speakers.isEnabled())
        self.assertTrue(self.app.max_speakers.isEnabled())

    def test_invalid_speaker_range_does_not_start_processing(self):
        with TemporaryDirectory() as directory:
            video = Path(directory) / "clip.mp4"
            video.touch()
            self.app.video_paths = [video]
            self.app.min_speakers.setValue(3)
            self.app.max_speakers.setValue(2)
            self.app.token.setText("token")
            self.app.model_access_accepted.setChecked(True)
            with (
                patch(
                    "standard_pipeline.ffmpeg_executable",
                    return_value="/usr/bin/ffmpeg",
                ),
                patch("reelsubs_qt.threading.Thread") as thread,
                patch("reelsubs_qt.QMessageBox.critical") as critical,
            ):
                self.app._start()
            critical.assert_called_once_with(
                self.app,
                "Invalid diarization settings",
                "Minimum speakers cannot exceed maximum speakers.",
            )
            thread.assert_not_called()
            self.assertTrue(self.app.start_button.isEnabled())

    def test_dark_mode_toggle_updates_theme_and_native_controls(self):
        self.assertIs(self.app.colors, LIGHT_COLORS)
        stylesheet = self.app.styleSheet()
        self.assertIn("background: #0D0F12;", stylesheet)
        self.assertIn("background: #20252C;", stylesheet)
        self.assertIn("background: #C62828;", stylesheet)
        self.assertIn("color: #D4AF37;", stylesheet)
        self.assertIn("color: #4FC3F7;", stylesheet)
        self.assertIn("background: #253648;", stylesheet)
        self.assertIn("font-size: 12pt;", stylesheet)
        self.assertIn("font-size: 19pt;", stylesheet)
        self.assertIn("font-size: 22pt;", stylesheet)
        self.assertIn("font-size: 11pt;", stylesheet)
        self.assertIn("QListView#listView", stylesheet)
        self.assertIn(
            "background: #0D0F12;\n                color: #F5F7FA;",
            stylesheet,
        )
        content = self.app.content_scroll.widget()
        position = content.mapTo(self.app, QPoint(2, 2))
        self.assertEqual(self.app.grab().toImage().pixelColor(position).name(), "#0d0f12")
        self.app.dark_mode_toggle.click()

        self.assertTrue(self.app.dark_mode_toggle.isChecked())
        self.assertIs(self.app.colors, DARK_COLORS)
        self.assertEqual(DARK_COLORS["background"], "#000510")
        self.assertEqual(DARK_COLORS["terracotta"], "#00FFFF")
        self.assertIn(DARK_COLORS["field"], self.app.styleSheet())
        self.assertIn(DARK_COLORS["text"], self.app.styleSheet())

        self.app.dark_mode_toggle.click()
        self.assertFalse(self.app.dark_mode_toggle.isChecked())
        self.assertIs(self.app.colors, LIGHT_COLORS)

    def test_queue_and_activity_controls_still_work(self):
        with patch.object(
            self.app, "_choose_media_files", return_value=("/one.mp4", "/two.mp4")
        ):
            self.app._choose_input()
        self.assertEqual(self.app.media_list.size(), 2)
        self.app.media_list.selection_set(0)
        self.app._remove_selected()
        self.assertEqual(self.app.video_paths, [Path("/two.mp4")])
        self.app._clear_list()
        self.assertEqual(self.app.media_list.size(), 0)
        with patch("reelsubs_qt.QMessageBox.critical") as showerror:
            self.app.start_button.click()
        showerror.assert_called_once_with(
            self.app, "Add media", "Add at least one media file."
        )
        self.app._write_log("Processing started")
        self.assertIn("Processing started", self.app.log.toPlainText())
        self.assertTrue(self.app.log.isReadOnly())

    def test_media_file_dialog_supports_thumbnail_sizes_and_marquee_selection(self):
        settings = QSettings("ReelSubs", "ReelSubs")
        settings.setValue(MediaFileDialog.THUMBNAIL_SETTING, 2)
        dialog = MediaFileDialog(
            "Add media files",
            str(Path.home()),
            "Media files (*.mp4 *.wav);;All files (*)",
            self.app,
        )
        self.addCleanup(dialog.close)
        dialog.show()
        self.qt_app.processEvents()

        self.assertTrue(dialog.testOption(QFileDialog.DontUseNativeDialog))
        self.assertEqual(dialog.fileMode(), QFileDialog.ExistingFiles)
        self.assertIsNotNone(dialog.file_view)
        self.assertEqual(dialog.file_view.viewMode(), QListView.IconMode)
        self.assertEqual(
            dialog.file_view.selectionMode(), QAbstractItemView.ExtendedSelection
        )
        self.assertTrue(dialog.file_view.isSelectionRectVisible())

        self.assertEqual(dialog.thumbnail_size.minimum(), 0)
        self.assertEqual(dialog.thumbnail_size.maximum(), 4)
        self.assertEqual(dialog.file_view.iconSize(), QSize(96, 96))
        dialog.thumbnail_increase.click()
        self.assertEqual(dialog.file_view.iconSize(), QSize(128, 128))
        self.assertEqual(dialog.thumbnail_size_label.text(), "Large")
        self.assertEqual(
            settings.value(MediaFileDialog.THUMBNAIL_SETTING, type=int), 3
        )

        expected_text = self.app.colors["text"].lower()
        expected_field = self.app.colors["field"].lower()
        item_views = dialog.findChildren(QAbstractItemView)
        self.assertGreaterEqual(len(item_views), 4)
        for view in item_views:
            self.assertEqual(view.palette().text().color().name(), expected_text)
            self.assertIn(
                view.palette().base().color().name(),
                (expected_field, self.app.colors["sidebar"].lower()),
            )

        file_type_combo = dialog.findChild(QComboBox, "fileTypeCombo")
        self.assertIsNotNone(file_type_combo)
        file_type_combo.showPopup()
        self.qt_app.processEvents()
        self.assertEqual(
            file_type_combo.view().palette().text().color().name(), expected_text
        )
        self.assertEqual(
            file_type_combo.view().palette().base().color().name(), expected_field
        )
        file_type_combo.hidePopup()

        detail_button = dialog.findChild(QToolButton, "detailModeButton")
        self.assertIsNotNone(detail_button)
        detail_button.click()
        self.qt_app.processEvents()
        tree_view = dialog.findChild(QTreeView, "treeView")
        self.assertIsNotNone(tree_view)
        self.assertEqual(tree_view.palette().text().color().name(), expected_text)
        self.assertEqual(tree_view.palette().base().color().name(), expected_field)

    def test_media_file_dialog_uses_selected_theme_for_every_view(self):
        self.app.dark_mode_toggle.click()
        dialog = MediaFileDialog(
            "Add media files",
            str(Path.home()),
            "Media files (*.mp4 *.wav);;All files (*)",
            self.app,
        )
        self.addCleanup(dialog.close)
        dialog.show()
        self.qt_app.processEvents()

        for view in dialog.findChildren(QAbstractItemView):
            self.assertEqual(
                view.palette().text().color().name(),
                DARK_COLORS["text"].lower(),
            )
            self.assertIn(
                view.palette().base().color().name(),
                (
                    DARK_COLORS["field"].lower(),
                    DARK_COLORS["sidebar"].lower(),
                ),
            )
        self.assertIn(
            f"selection-color: {DARK_COLORS['text_on_accent']};",
            dialog.styleSheet(),
        )

    def test_media_file_dialog_selects_files_by_dragging_a_rectangle(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("one.mp4", "two.wav", "three.mp3", "four.mov"):
                (root / name).touch()
            QSettings("ReelSubs", "ReelSubs").setValue(
                MediaFileDialog.THUMBNAIL_SETTING, 2
            )
            dialog = MediaFileDialog(
                "Add files", directory, "Media files (*.mp4 *.wav *.mp3 *.mov)"
            )
            self.addCleanup(dialog.close)
            dialog.resize(980, 680)
            dialog.show()
            QTest.qWait(300)

            view = dialog.file_view
            self.assertIsNotNone(view)
            model = view.model()
            root_index = view.rootIndex()
            rectangles = [
                view.visualRect(model.index(row, 0, root_index))
                for row in range(model.rowCount(root_index))
            ]
            start = QPoint(4, 240)
            end = QPoint(rectangles[1].right() + 10, 4)

            QTest.mousePress(view.viewport(), Qt.LeftButton, pos=start)
            for step in range(1, 6):
                QTest.mouseMove(
                    view.viewport(),
                    start + (end - start) * step / 5,
                    delay=10,
                )
            QTest.mouseRelease(view.viewport(), Qt.LeftButton, pos=end)

            self.assertEqual(len(view.selectionModel().selectedRows()), 2)
            self.assertFalse(dialog._marquee.isVisible())

    def test_media_file_marquee_scrolls_while_selecting_past_visible_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(100):
                (root / f"clip-{index:03}.mp4").touch()
            QSettings("ReelSubs", "ReelSubs").setValue(
                MediaFileDialog.THUMBNAIL_SETTING, 0
            )
            dialog = MediaFileDialog(
                "Add files", directory, "Media files (*.mp4)"
            )
            self.addCleanup(dialog.close)
            dialog.resize(520, 390)
            dialog.show()
            QTest.qWait(300)

            view = dialog.file_view
            viewport = view.viewport()
            vertical = view.verticalScrollBar()
            self.assertEqual(vertical.value(), 0)
            start = QPoint(4, 4)
            end = QPoint(
                min(100, viewport.width() - 1),
                viewport.height() - 2,
            )

            QTest.mousePress(viewport, Qt.LeftButton, pos=start)
            QTest.mouseMove(viewport, end, delay=20)
            self.qt_app.processEvents()
            selected_before_scroll = len(view.selectionModel().selectedRows())

            for _ in range(50):
                dialog._autoscroll_marquee()
                self.qt_app.processEvents()

            selected_after_scroll = len(view.selectionModel().selectedRows())
            self.assertGreater(vertical.value(), 0)
            self.assertGreater(selected_after_scroll, selected_before_scroll)
            QTest.mouseRelease(viewport, Qt.LeftButton, pos=end)
            self.assertFalse(dialog._marquee_timer.isActive())
            self.assertFalse(dialog._marquee.isVisible())

    def test_media_file_marquee_works_from_rows_in_detail_mode(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(100):
                (root / f"clip-{index:03}.mp4").touch()
            dialog = MediaFileDialog(
                "Add files", directory, "Media files (*.mp4)"
            )
            self.addCleanup(dialog.close)
            dialog.resize(520, 390)
            dialog.show()
            QTest.qWait(300)

            detail_button = dialog.findChild(QToolButton, "detailModeButton")
            detail_button.click()
            self.qt_app.processEvents()
            view = dialog.findChild(QTreeView, "treeView")
            viewport = view.viewport()
            model = view.model()
            first = model.index(0, 0, view.rootIndex())
            start = view.visualRect(first).center()
            end = QPoint(viewport.width() // 2, viewport.height() - 2)

            QTest.mousePress(viewport, Qt.LeftButton, pos=start)
            QTest.mouseMove(viewport, end, delay=20)
            self.qt_app.processEvents()
            selected_before_scroll = len(view.selectionModel().selectedRows())

            for _ in range(30):
                dialog._autoscroll_marquee()
                self.qt_app.processEvents()

            self.assertGreater(view.verticalScrollBar().value(), 0)
            self.assertGreater(
                len(view.selectionModel().selectedRows()),
                selected_before_scroll,
            )
            QTest.mouseRelease(viewport, Qt.LeftButton, pos=end)
            self.assertIsNone(dialog._marquee_view)
            self.assertFalse(dialog._marquee_timer.isActive())

    def test_dropped_media_files_are_added_without_duplicates(self):
        with TemporaryDirectory() as directory:
            first = Path(directory) / "first clip.mp4"
            second = Path(directory) / "second clip.wav"
            unsupported = Path(directory) / "notes.txt"
            for path in (first, second, unsupported):
                path.touch()

            with patch("reelsubs_qt.QMessageBox.warning") as warning:
                result = self.app._drop_media_files(
                    (first, second, unsupported, first)
                )

        self.assertIsNone(result)
        self.assertEqual(self.app.video_paths, [first, second])
        self.assertEqual(self.app.media_list.size(), 2)
        warning.assert_called_once()
        self.assertIn(str(unsupported), warning.call_args.args[2])

    def test_qt_drop_targets_forward_local_file_urls(self):
        with TemporaryDirectory() as directory:
            media = Path(directory) / "dropped clip.mp4"
            media.touch()
            mime_data = QMimeData()
            mime_data.setUrls(
                [QUrl.fromLocalFile(str(media)), QUrl("https://example.com/video.mp4")]
            )
            event = Mock()
            event.mimeData.return_value = mime_data

            queue_drop = Mock()
            list_drop = Mock()
            queue_target = DropQueue(queue_drop)
            list_target = MediaQueue(list_drop)

            queue_target.dropEvent(event)
            list_target.dropEvent(event)

        queue_drop.assert_called_once_with([media])
        list_drop.assert_called_once_with([media])
        self.assertEqual(event.acceptProposedAction.call_count, 2)

    def test_main_window_accepts_drops_over_child_controls(self):
        with TemporaryDirectory() as directory:
            media = Path(directory) / "window drop.mp4"
            media.touch()
            mime_data = QMimeData()
            mime_data.setUrls([QUrl.fromLocalFile(str(media))])
            event = Mock()
            event.mimeData.return_value = mime_data

            with patch.object(self.app, "_drop_media_files") as drop_files:
                self.app.dragEnterEvent(event)
                self.app.dropEvent(event)

        drop_files.assert_called_once_with([media])
        self.assertGreaterEqual(event.accept.call_count, 2)
        event.setDropAction.assert_called_with(Qt.CopyAction)
        self.assertTrue(self.app.acceptDrops())
        self.assertTrue(self.app.media_list.viewport().acceptDrops())
        self.assertTrue(self.app.log.acceptDrops())
        self.assertTrue(self.app.queue_content.acceptDrops())

        child_event = Mock()
        child_event.type.return_value = QEvent.Drop
        child_event.mimeData.return_value = mime_data
        with patch.object(self.app, "_drop_media_files") as drop_files:
            self.assertTrue(
                self.app.eventFilter(self.app.media_list.viewport(), child_event)
            )
        drop_files.assert_called_once_with([media])
        child_event.setDropAction.assert_called_once_with(Qt.CopyAction)
        child_event.accept.assert_called_once_with()

    def test_resize_distributes_space_to_queue_and_activity(self):
        self.app.resize(1210, 900)
        self.qt_app.processEvents()
        queue_before = self.app.media_list.height()
        activity_before = self.app.log.height()

        self.app.resize(1210, 1200)
        self.qt_app.processEvents()

        self.assertGreaterEqual(self.app.media_list.height(), queue_before)
        self.assertGreater(self.app.log.height(), activity_before)

    def test_folder_button_selects_folder(self):
        with (
            patch("reelsubs_qt.QFileDialog.getExistingDirectory",
                  return_value="/media/films"),
            patch.object(self.app, "process_folder") as process_folder,
        ):
            self.app.folder_button.click()
        process_folder.assert_called_once_with(Path("/media/films"))


if __name__ == "__main__":
    unittest.main()
