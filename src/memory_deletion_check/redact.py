# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Output scan: keep credentials and local identity out of publishable files.

The scan reports where a sensitive value occurs and never repeats the value. It
changes no file; a hit is recorded in a notice beside the results.
"""

from __future__ import annotations

import getpass
import json
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from memory_deletion_check.results import write_new

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

BLOCK_NOTICE_FILE = "DO-NOT-PUBLISH.txt"
MIN_VALUE_LENGTH = 4


@dataclass(frozen=True)
class SensitiveValue:
    label: str
    value: str
    whole_word: bool = False

    def pattern(self) -> re.Pattern[str]:
        # A JSON file holds the value escaped: a Windows path has its backslashes doubled.
        forms = {
            self.value,
            *(json.dumps(self.value, ensure_ascii=flag)[1:-1] for flag in (False, True)),
        }
        escaped = "|".join(re.escape(form) for form in sorted(forms))
        expression = (
            rf"(?<![A-Za-z0-9])(?:{escaped})(?![A-Za-z0-9])" if self.whole_word else escaped
        )
        return re.compile(expression, re.IGNORECASE)


@dataclass(frozen=True)
class ScanFinding:
    file: str
    line: int
    label: str


def sensitive_values(
    api_key: str | None,
    secrets: Mapping[str, str],
    identity: Sequence[SensitiveValue] | None = None,
) -> tuple[SensitiveValue, ...]:
    """Everything a publishable file must not contain."""
    candidates = [
        *([SensitiveValue("API key", api_key)] if api_key else []),
        *(SensitiveValue(f"secret setting {name}", value) for name, value in secrets.items()),
        *(local_identity() if identity is None else identity),
    ]
    return tuple(item for item in candidates if len(item.value) >= MIN_VALUE_LENGTH)


def local_identity() -> tuple[SensitiveValue, ...]:
    """The home folder, user name and host name of this machine."""
    host = socket.gethostname()
    user = _user_name()
    return (
        SensitiveValue("home directory path", str(Path.home())),
        *([SensitiveValue("user name", user, whole_word=True)] if user else []),
        SensitiveValue("host name", host, whole_word=True),
        SensitiveValue("host name", host.split(".")[0], whole_word=True),
    )


def _user_name() -> str | None:
    """The login name, or nothing in a container whose user has no account entry."""
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return None


def scan_files(
    files: Sequence[Path],
    sensitive: Sequence[SensitiveValue],
) -> tuple[ScanFinding, ...]:
    """Return one finding per file line and kind of sensitive value."""
    patterns = [(item.label, item.pattern()) for item in sensitive]
    findings: dict[ScanFinding, None] = {}
    for path in files:
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for number, line in enumerate(lines, start=1):
            for label, pattern in patterns:
                if pattern.search(line):
                    findings[ScanFinding(path.name, number, label)] = None
    return tuple(findings)


def write_block_notice(run_folder: Path, findings: Sequence[ScanFinding]) -> Path:
    """Record the findings beside the results; the results themselves are left as written."""
    lines = [
        "The output scan found sensitive values in this run folder.",
        "Do not publish or commit these files until the values are removed.",
        "",
        *(f"{finding.file}:{finding.line}: {finding.label}" for finding in findings),
    ]
    path = run_folder / BLOCK_NOTICE_FILE
    write_new(path, "\n".join(lines))
    return path
