import os
from pathlib import Path
import subprocess
import textwrap
import unittest

from reelsubs_core import __version__


class DesktopReleaseVersionTests(unittest.TestCase):
    def test_release_tag_validation(self):
        root = Path(__file__).resolve().parent
        workflow = (root / ".github/workflows/desktop.yml").read_text()
        step = workflow.split("      - name: Verify release version\n", 1)[1]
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


if __name__ == "__main__":
    unittest.main()
