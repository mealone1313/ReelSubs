#!/usr/bin/env python3
"""Install the platform-appropriate Torch packages declared by ReelSubs."""

from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any


CPU_INDEX = "https://download.pytorch.org/whl/cpu"
PACKAGE_PATTERN = re.compile(
    r"^(torch|torchaudio)==([0-9]+(?:\.[0-9]+){1,3})(?:\+cpu)?$"
)


def declared_versions(project_file: Path) -> dict[str, str]:
    with project_file.open("rb") as stream:
        project = tomllib.load(stream)
    dependencies = project.get("project", {}).get("dependencies", [])
    versions: dict[str, str] = {}
    for dependency in dependencies:
        if not isinstance(dependency, str):
            continue
        match = PACKAGE_PATTERN.fullmatch(dependency.strip())
        if match and match.group(1) not in versions:
            versions[match.group(1)] = match.group(2)
    missing = {"torch", "torchaudio"} - versions.keys()
    if missing:
        names = ", ".join(sorted(missing))
        raise ValueError(f"pyproject.toml is missing exact dependencies for: {names}")
    if versions["torch"] != versions["torchaudio"]:
        raise ValueError("Torch and Torchaudio versions must match exactly.")
    return versions


def install_plan(
    project_file: Path, system: str | None = None
) -> dict[str, Any]:
    versions = declared_versions(project_file)
    system = system or platform.system()
    cpu_variant = system in ("Linux", "Windows")
    suffix = "+cpu" if cpu_variant else ""
    return {
        "requirements": [
            f"torch=={versions['torch']}{suffix}",
            f"torchaudio=={versions['torchaudio']}{suffix}",
        ],
        "extra_index": CPU_INDEX if cpu_variant else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project-file",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "pyproject.toml",
    )
    parser.add_argument(
        "--print-only",
        action="store_true",
        help="Print the selected requirements as JSON without installing.",
    )
    args = parser.parse_args()

    plan = install_plan(args.project_file)
    if args.print_only:
        print(json.dumps(plan, sort_keys=True))
        return 0

    command = [sys.executable, "-m", "pip", "install"]
    if plan["extra_index"]:
        command.extend(("--extra-index-url", plan["extra_index"]))
    command.extend(plan["requirements"])
    subprocess.run(command, check=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Torch installation failed: {error}") from error
