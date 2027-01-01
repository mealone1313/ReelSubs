import tomllib
import tarfile
import tempfile
import os
import hashlib
import unittest
import subprocess
import runpy
from pathlib import Path


class PackagingTests(unittest.TestCase):
    def test_torch_install_plan_uses_declared_version_per_platform(self):
        project_file = Path(__file__).with_name("pyproject.toml")
        install_plan = runpy.run_path(
            str(project_file.with_name("packaging") / "install_torch.py")
        )["install_plan"]
        with project_file.open("rb") as file:
            dependencies = tomllib.load(file)["project"]["dependencies"]

        torch = next(dep for dep in dependencies if dep.startswith("torch=="))
        torchaudio = next(dep for dep in dependencies if dep.startswith("torchaudio=="))
        version = torch.removeprefix("torch==")
        self.assertEqual(torchaudio, f"torchaudio=={version}")
        linux = install_plan(project_file, "Linux")
        self.assertEqual(
            linux["requirements"],
            [f"torch=={version}+cpu", f"torchaudio=={version}+cpu"],
        )
        self.assertTrue(linux["extra_index"].endswith("/cpu"))
        macos = install_plan(project_file, "Darwin")
        self.assertEqual(
            macos["requirements"],
            [f"torch=={version}", f"torchaudio=={version}"],
        )
        self.assertIsNone(macos["extra_index"])

    def test_installers_and_workflow_use_platform_torch_helper(self):
        root = Path(__file__).resolve().parent
        for relative_path in (
            "install.sh",
            "setup-usb.sh",
            ".github/workflows/desktop.yml",
        ):
            contents = (root / relative_path).read_text()
            self.assertIn("packaging/install_torch.py", contents)
            self.assertNotIn("pip install torch torchaudio", contents)
            self.assertNotIn('torch_version: "2.6.0"', contents)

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

    def test_source_bundle_contains_torch_declaration_helper(self):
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

        self.assertIn("ReelSubs/pyproject.toml", names)
        self.assertIn("ReelSubs/packaging/install_torch.py", names)

    def test_usb_downloader_verifies_checksum_before_installing(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            asset = temporary / "ReelSubs-v1.2.0-linux-x86_64.AppImage"
            asset.write_bytes(b"verified-appimage")
            manifest = temporary / "SHA256SUMS"
            import hashlib

            digest = hashlib.sha256(asset.read_bytes()).hexdigest()
            manifest.write_text(f"{digest}  {asset.name}\n", encoding="ascii")
            destination = temporary / "usb"
            destination.mkdir()

            result = subprocess.run(
                [
                    "bash",
                    str(root / "download-appimage-to-usb.sh"),
                    asset.as_uri(),
                    str(destination),
                    manifest.as_uri(),
                ],
                cwd=root,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            installed = destination / asset.name
            self.assertEqual(installed.read_bytes(), asset.read_bytes())

            installed.unlink()
            manifest.write_text(
                f"{'0' * 64}  {asset.name}\n", encoding="ascii"
            )
            failed = subprocess.run(
                [
                    "bash",
                    str(root / "download-appimage-to-usb.sh"),
                    asset.as_uri(),
                    str(destination),
                    manifest.as_uri(),
                ],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse(installed.exists())

    def test_usb_downloader_rejects_draft_release_metadata(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            metadata = temporary / "release.json"
            metadata.write_text(
                '{"tag_name":"v1.2.0","draft":true,"prerelease":false,'
                '"assets":[]}',
                encoding="utf-8",
            )
            destination = temporary / "usb"
            destination.mkdir()
            result = subprocess.run(
                [
                    "bash",
                    str(root / "download-appimage-to-usb.sh"),
                    "",
                    str(destination),
                ],
                cwd=root,
                env={
                    **os.environ,
                    "REELSUB_RELEASE_API_URL": metadata.as_uri(),
                },
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("cannot be downloaded unauthenticated", result.stderr)

    def test_usb_downloader_rejects_incomplete_published_release(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            metadata = temporary / "release.json"
            metadata.write_text(
                '{"tag_name":"v1.2.0","draft":false,"prerelease":false,'
                '"assets":[{"name":"SHA256SUMS",'
                '"browser_download_url":"https://example.invalid/checksums"},'
                '{"name":"ReelSubs-v1.2.0-linux-x86_64.AppImage",'
                '"browser_download_url":"https://example.invalid/appimage"}]}',
                encoding="utf-8",
            )
            destination = temporary / "usb"
            destination.mkdir()
            result = subprocess.run(
                [
                    "bash",
                    str(root / "download-appimage-to-usb.sh"),
                    "",
                    str(destination),
                ],
                cwd=root,
                env={
                    **os.environ,
                    "REELSUB_RELEASE_API_URL": metadata.as_uri(),
                },
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("complete tag-matched", result.stderr)

    def test_usb_downloader_accepts_binary_checksum_separator(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            asset = temporary / "ReelSubs-v1.2.0-linux-x86_64.AppImage"
            asset.write_bytes(b"binary-checksum")
            manifest = temporary / "SHA256SUMS"
            digest = hashlib.sha256(asset.read_bytes()).hexdigest()
            manifest.write_text(f"{digest} *{asset.name}\n", encoding="ascii")
            destination = temporary / "usb"
            destination.mkdir()

            result = subprocess.run(
                [
                    "bash",
                    str(root / "download-appimage-to-usb.sh"),
                    asset.as_uri(),
                    str(destination),
                    manifest.as_uri(),
                ],
                cwd=root,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
