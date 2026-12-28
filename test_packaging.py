import tomllib
import unittest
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


if __name__ == "__main__":
    unittest.main()
