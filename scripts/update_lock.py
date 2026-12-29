# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Regenerate the hash-pinned lock file of one system from its manifest.

Usage: uv run python scripts/update_lock.py <system>
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from memory_deletion_check.manifest import ManifestError, Provision, load_manifest

ADAPTERS_DIR = Path(__file__).resolve().parents[1] / "adapters"
USAGE_EXIT_CODE = 2


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        sys.stderr.write(__doc__ or "")
        return USAGE_EXIT_CODE
    try:
        manifest = load_manifest(ADAPTERS_DIR / f"{arguments[0]}.toml")
    except ManifestError as error:
        sys.stderr.write(f"error: {error}\n")
        return USAGE_EXIT_CODE
    library = manifest.library
    if library.provision is not Provision.UV or library.lock is None:
        sys.stderr.write(f"error: system {manifest.name!r} has no lock file\n")
        return USAGE_EXIT_CODE
    requirements = [library.requirement(library.default_version), *library.extra_requirements]
    command = [
        "uv",
        "pip",
        "compile",
        "--universal",
        "--generate-hashes",
        "--python-version",
        library.python,
        "--no-header",
        "--quiet",
        "--output-file",
        str(library.lock),
        "-",
    ]
    completed = subprocess.run(  # noqa: S603 - arguments come from a validated manifest
        command, input="\n".join(requirements) + "\n", text=True, check=False
    )
    return completed.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
