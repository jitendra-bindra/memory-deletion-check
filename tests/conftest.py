# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from memory_deletion_check.cli import main

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ADAPTERS_DIR = REPOSITORY_ROOT / "adapters"
BEHAVIOUR_VARIABLE = "MEMORY_DELETION_CHECK_FAKE_BEHAVIOUR"
ADAPTERS_DIR_VARIABLE = "MEMORY_DELETION_CHECK_ADAPTERS_DIR"


@dataclass(frozen=True)
class Invocation:
    exit_code: int
    stdout: str
    stderr: str
    out_dir: Path

    @property
    def run_folder(self) -> Path:
        (folder,) = sorted(self.out_dir.iterdir())
        return folder

    @property
    def attempts(self) -> list[dict]:
        lines = (self.run_folder / "results.jsonl").read_text().splitlines()
        return [json.loads(line) for line in lines]

    @property
    def meta(self) -> dict:
        return json.loads((self.run_folder / "meta.json").read_text())


@pytest.fixture
def invoke(tmp_path, capsys):
    """Call the command the way a user would, with an explicit environment."""

    def call(*arguments: str, behaviour: str | None = None, env: dict | None = None) -> Invocation:
        out_dir = tmp_path / "runs"
        environ = {**({BEHAVIOUR_VARIABLE: behaviour} if behaviour else {}), **(env or {})}
        takes_out = arguments[0] in ("run", "check")
        argv = [*arguments, *(["--out", str(out_dir)] if takes_out else [])]
        exit_code = main(argv, environ)
        captured = capsys.readouterr()
        return Invocation(exit_code, captured.out, captured.err, out_dir)

    return call


@pytest.fixture
def run_fake(invoke):
    """Run one case of the fake system with a given behaviour."""

    def call(behaviour: str, *extra: str, case: str = "delete_record") -> Invocation:
        defaults = [] if "--repeats" in extra else ["--repeats", "1", "--max-attempts", "2"]
        return invoke(
            "run", "--system", "_fake", "--case", case, *defaults, *extra, behaviour=behaviour
        )

    return call


@pytest.fixture
def adapters_copy(tmp_path):
    """A private adapters folder holding the fake system under another name."""

    def make(name: str, extra_toml: str = "") -> Path:
        folder = tmp_path / "adapters"
        folder.mkdir()
        shutil.copy(ADAPTERS_DIR / "_child.py", folder)
        shutil.copy(ADAPTERS_DIR / "_fake_adapter.py", folder)
        text = (
            (ADAPTERS_DIR / "_fake.toml").read_text().replace('name = "_fake"', f'name = "{name}"')
        )
        (folder / f"{name}.toml").write_text(text + extra_toml)
        return folder

    return make
