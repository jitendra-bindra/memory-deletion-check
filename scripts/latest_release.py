# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Print the newest release of one system's library on the package index.

Usage: uv run python scripts/latest_release.py <system>
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from memory_deletion_check.manifest import ManifestError, load_manifest

ADAPTERS_DIR = Path(__file__).resolve().parents[1] / "adapters"
INDEX_URL = "https://pypi.org/pypi/{package}/json"
TIMEOUT_SECONDS = 30
USAGE_EXIT_CODE = 2
FAILURE_EXIT_CODE = 1


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        sys.stderr.write(__doc__ or "")
        return USAGE_EXIT_CODE
    try:
        manifest = load_manifest(ADAPTERS_DIR / f"{arguments[0]}.toml")
    except ManifestError as error:
        sys.stderr.write(f"error: {error}\n")
        return USAGE_EXIT_CODE
    package = manifest.library.package
    try:
        version = latest_release(package)
    except (OSError, ValueError, KeyError) as error:
        sys.stderr.write(f"error: no release found for {package}: {error}\n")
        return FAILURE_EXIT_CODE
    sys.stdout.write(version + "\n")
    return 0


def latest_release(package: str) -> str:
    url = INDEX_URL.format(package=package)
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - a fixed https address
        return str(json.load(response)["info"]["version"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
