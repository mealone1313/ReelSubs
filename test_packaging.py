import tomllib
import tarfile
import tempfile
import unittest
import subprocess
from pathlib import Path


class PackagingTests(unittest.TestCase):
    def test_appimage_torch_and_torchaudio_cpu_versions_match(self):
        project_file = Path(__file__).with_name("pyproject.toml")
        with project_file.open("rb") as file:
            dependencies = tomllib.load(file)["project"]["dependencies"]

        torch = next(dep for dep in dependencies if dep.startswith("torch=="))
        torchaudio = next(dep for dep in dependencies if dep.startswith("torchaudio=="))
        version = torch.removeprefix("torch==")
        self.assertTrue(version.endswith("+cpu"))
        self.assertEqual(torchaudio, f"torchaudio=={version}")

    def test_linux_bundle_contains_project_and_dependency_notices(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            subprocess.run(
                ["bash", str(root / "package.sh"), str(output)],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            with tarfile.open(output / "ReelSubs-linux.tar.gz") as archive:
                names = set(archive.getnames())

        self.assertIn("ReelSubs/LICENSE", names)
        self.assertIn("ReelSubs/RESPONSIBLE_AI.md", names)
        self.assertIn(
            "ReelSubs/packaging/THIRD_PARTY_NOTICES.md",
            names,
        )

    def test_desktop_and_appimage_packages_declare_legal_files(self):
        root = Path(__file__).resolve().parent
        pyinstaller_spec = (root / "packaging" / "reelsubs.spec").read_text()
        appimage_hook = (root / "packaging" / "pre_package.sh").read_text()
        project = tomllib.loads((root / "pyproject.toml").read_text())

        for path in ("LICENSE", "RESPONSIBLE_AI.md"):
            self.assertIn(path, pyinstaller_spec)
            self.assertIn(path, appimage_hook)
        self.assertIn(
            "packaging/THIRD_PARTY_NOTICES.md",
            project["tool"]["appimage"]["extra_files"],
        )


if __name__ == "__main__":
    unittest.main()
