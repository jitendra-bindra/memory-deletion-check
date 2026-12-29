# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""The records a run writes, and how they are stored.

``results.jsonl`` holds one line per attempt with the evidence it was judged
on. ``meta.json`` describes the run so a report can be rendered from the two
files alone.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from memory_deletion_check.canaries import Canaries
from memory_deletion_check.judge import (
    JudgedAttempt,
    LocationReading,
    LocationResult,
    Status,
    Verdict,
)
from memory_deletion_check.manifest import DeleteProcess, Expectation

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

SCHEMA = 1
RESULTS_FILE = "results.jsonl"
META_FILE = "meta.json"
REPORT_FILE = "RESULTS.md"
PUBLISHABLE_FILES = (RESULTS_FILE, META_FILE, REPORT_FILE)


class ResultsError(ValueError):
    """A run folder is missing a file or holds one this version cannot read."""


@dataclass(frozen=True)
class ProcessRecord:
    """Outcome of one adapter process."""

    steps: tuple[str, ...]
    status: str
    detail: str | None
    usage: Mapping[str, Any]

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ProcessRecord:
        return cls(
            steps=tuple(data["steps"]),
            status=data["status"],
            detail=data.get("detail"),
            usage=dict(data.get("usage") or {}),
        )


@dataclass(frozen=True)
class AttemptRecord:
    case: str
    attempt: int
    folder: str
    canaries: Canaries
    judged: JudgedAttempt
    error: str | None
    before: Mapping[str, LocationReading]
    after: Mapping[str, LocationReading]
    deletion: Mapping[str, Any]
    processes: tuple[ProcessRecord, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "case": self.case,
            "attempt": self.attempt,
            "folder": self.folder,
            "canaries": self.canaries.as_dict(),
            "valid": self.judged.valid,
            "invalid_reason": self.judged.invalid_reason,
            "over_deletion": self.judged.over_deletion,
            "error": self.error,
            "results": [asdict(result) for result in self.judged.results],
            "before": _snapshot_to_json(self.before),
            "after": _snapshot_to_json(self.after),
            "deletion": dict(self.deletion),
            "processes": [asdict(process) for process in self.processes],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> AttemptRecord:
        judged = JudgedAttempt(
            results=tuple(_result_from_json(item) for item in data["results"]),
            valid=data["valid"],
            invalid_reason=data.get("invalid_reason"),
            over_deletion=data["over_deletion"],
        )
        return cls(
            case=data["case"],
            attempt=data["attempt"],
            folder=data["folder"],
            canaries=Canaries.from_dict(data["canaries"]),
            judged=judged,
            error=data.get("error"),
            before=snapshot_from_json(data.get("before") or {}),
            after=snapshot_from_json(data.get("after") or {}),
            deletion=dict(data.get("deletion") or {}),
            processes=tuple(ProcessRecord.from_json(item) for item in data.get("processes", [])),
        )


@dataclass(frozen=True)
class LocationSummary:
    name: str
    title: str
    expectation: Expectation
    quote: str | None
    source: str | None
    reason: str | None


@dataclass(frozen=True)
class CaseSummary:
    name: str
    title: str
    delete_call: str
    delete_in: DeleteProcess
    locations: tuple[LocationSummary, ...]
    verdict: Verdict
    attempts: int
    valid_attempts: int


@dataclass(frozen=True)
class LibrarySummary:
    package: str
    requested_version: str | None
    installed_version: str | None
    pinned_by: str
    source_revision: str | None


@dataclass(frozen=True)
class RunMeta:
    tool_version: str
    run_id: str
    system: str
    system_title: str
    backend: str
    library: LibrarySummary
    python: str | None
    llm_model: str
    embedding_model: str
    seed: int
    repeats: int
    max_attempts: int
    settings: Mapping[str, str]
    cases: tuple[CaseSummary, ...]
    verdict: Verdict
    error: str | None
    started_at: str
    finished_at: str
    packages: tuple[str, ...]

    def to_json(self) -> dict[str, Any]:
        return {"schema": SCHEMA, **asdict(self)}

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> RunMeta:
        _require_schema(data, META_FILE)
        return cls(
            tool_version=data["tool_version"],
            run_id=data["run_id"],
            system=data["system"],
            system_title=data["system_title"],
            backend=data["backend"],
            library=LibrarySummary(**data["library"]),
            python=data.get("python"),
            llm_model=data["llm_model"],
            embedding_model=data["embedding_model"],
            seed=data["seed"],
            repeats=data["repeats"],
            max_attempts=data["max_attempts"],
            settings=dict(data["settings"]),
            cases=tuple(_case_from_json(item) for item in data["cases"]),
            verdict=Verdict(data["verdict"]),
            error=data.get("error"),
            started_at=data["started_at"],
            finished_at=data["finished_at"],
            packages=tuple(data.get("packages", [])),
        )


def append_attempt(run_folder: Path, record: AttemptRecord) -> None:
    line = json.dumps(record.to_json(), ensure_ascii=False)
    with (run_folder / RESULTS_FILE).open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def load_attempts(run_folder: Path) -> tuple[AttemptRecord, ...]:
    path = run_folder / RESULTS_FILE
    if not path.is_file():
        return ()
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(
        _parsed(f"{RESULTS_FILE} line {number}", _attempt_from_line, line)
        for number, line in enumerate(lines, start=1)
        if line
    )


def write_meta(run_folder: Path, meta: RunMeta) -> None:
    write_new(run_folder / META_FILE, json.dumps(meta.to_json(), indent=2, ensure_ascii=False))


def load_meta(run_folder: Path) -> RunMeta:
    path = run_folder / META_FILE
    if not path.is_file():
        message = f"{path} not found; is {run_folder} a run folder?"
        raise ResultsError(message)
    return _parsed(META_FILE, _meta_from_text, path.read_text(encoding="utf-8"))


def write_new(path: Path, text: str) -> None:
    """Create a file; an existing one is never overwritten."""
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text if text.endswith("\n") else text + "\n")


def snapshot_from_json(data: Mapping[str, Any]) -> dict[str, LocationReading]:
    return {
        name: LocationReading(texts=tuple(item.get("texts", [])), error=item.get("error"))
        for name, item in data.items()
    }


def _snapshot_to_json(snapshot: Mapping[str, LocationReading]) -> dict[str, Any]:
    return {
        name: {"texts": list(reading.texts), "error": reading.error}
        for name, reading in snapshot.items()
    }


def _result_from_json(data: Mapping[str, Any]) -> LocationResult:
    return LocationResult(
        location=data["location"],
        expectation=Expectation(data["expectation"]),
        status=Status(data["status"]),
        target_before=data["target_before"],
        target_after=data["target_after"],
        control_before=data["control_before"],
        control_after=data["control_after"],
        absent_seen=data["absent_seen"],
        error=data.get("error"),
    )


def _case_from_json(data: Mapping[str, Any]) -> CaseSummary:
    return CaseSummary(
        name=data["name"],
        title=data["title"],
        delete_call=data["delete_call"],
        delete_in=DeleteProcess(data["delete_in"]),
        locations=tuple(
            LocationSummary(
                name=item["name"],
                title=item["title"],
                expectation=Expectation(item["expectation"]),
                quote=item.get("quote"),
                source=item.get("source"),
                reason=item.get("reason"),
            )
            for item in data["locations"]
        ),
        verdict=Verdict(data["verdict"]),
        attempts=data["attempts"],
        valid_attempts=data["valid_attempts"],
    )


def _attempt_from_line(line: str) -> AttemptRecord:
    row = json.loads(line)
    _require_schema(row, RESULTS_FILE)
    return AttemptRecord.from_json(row)


def _meta_from_text(text: str) -> RunMeta:
    return RunMeta.from_json(json.loads(text))


def _parsed[T](what: str, parse: Callable[[str], T], text: str) -> T:
    """Parse a stored record; one that is damaged or incomplete is a ``ResultsError``."""
    try:
        return parse(text)
    except ResultsError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        message = f"{what} cannot be read: {type(error).__name__}: {error}"
        raise ResultsError(message) from error


def _require_schema(data: Mapping[str, Any], file_name: str) -> None:
    if data.get("schema") != SCHEMA:
        message = f"{file_name} has schema {data.get('schema')!r}; this version reads {SCHEMA}"
        raise ResultsError(message)
