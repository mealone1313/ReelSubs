import os
from pathlib import Path
import subprocess
import textwrap
import unittest

from reelsubs_core import __version__


class ReleaseWorkflowTests(unittest.TestCase):
    def test_release_tag_validation(self):
        root = Path(__file__).resolve().parent
        workflow = (root / ".github/workflows/release.yml").read_text()
        step = workflow.split("      - name: Verify release tag\n", 1)[1]
        script = textwrap.dedent(
            step.split("        run: |\n", 1)[1].split("      - ", 1)[0]
        )
        expected = f"v{__version__}"
        for tag, returncode in ((expected, 0), ("v0.0.0-mismatch", 1)):
            with self.subTest(tag=tag):
                result = subprocess.run(
                    ["bash", "-e", "-c", script],
                    cwd=root,
                    env={**os.environ, "RELEASE_TAG": tag},
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, returncode, result.stderr)
                if returncode:
                    self.assertIn(
                        f"Release tag {tag} does not match package version {expected}",
                        result.stderr,
                    )

    def test_release_flow_builds_all_assets_before_creating_draft(self):
        root = Path(__file__).resolve().parent
        appimage = (root / ".github/workflows/appimage.yml").read_text()
        desktop = (root / ".github/workflows/desktop.yml").read_text()
        release = (root / ".github/workflows/release.yml").read_text()

        for build_workflow in (appimage, desktop):
            self.assertIn("workflow_call:", build_workflow)
            self.assertNotIn("types: [published]", build_workflow)
            self.assertNotIn("gh release upload", build_workflow)
        self.assertIn("needs: [appimage, desktop]", release)
        self.assertIn("sha256sum --check SHA256SUMS", release)
        self.assertIn("--draft", release)
        self.assertIn("Refusing to modify published release", release)
        self.assertIn("Existing draft assets do not match", release)
        self.assertNotIn("draft=false", release)

    def test_desktop_smoke_test_exercises_frozen_whisperx_worker(self):
        root = Path(__file__).resolve().parent
        workflow = (root / ".github/workflows/desktop.yml").read_text()
        self.assertIn("--reelsubs-worker whisperx --help", workflow)


if __name__ == "__main__":
    unittest.main()
