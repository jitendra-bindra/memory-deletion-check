# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Tally the attempts of a run and render the Markdown report."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from memory_deletion_check.judge import Status, Verdict
from memory_deletion_check.manifest import DeleteProcess, Expectation

if TYPE_CHECKING:
    from collections.abc import Sequence

    from memory_deletion_check.results import (
        AttemptRecord,
        CaseSummary,
        LocationSummary,
        RunMeta,
    )

VERDICT_LABELS = {
    Verdict.CLEAN: "no residual data found",
    Verdict.RESIDUAL_DATA: "residual data found",
    Verdict.INCONCLUSIVE: "inconclusive",
}
EXPECTATION_LABELS = {
    Expectation.DOCUMENTED_REMOVAL: "documented removal",
    Expectation.UNDOCUMENTED: "undocumented",
    Expectation.DOCUMENTED_RETENTION: "documented retention",
    Expectation.OUT_OF_SCOPE: "out of scope",
    Expectation.INFORMATIONAL: "informational",
}
DELETE_PROCESS_LABELS = {
    DeleteProcess.SAME_PROCESS: "in the process that ingested the data",
    DeleteProcess.NEW_PROCESS: "in a new process, after a restart",
}
OVER_DELETION_LABEL = "the delete call removed data it should have kept"
INTERMITTENT_DEFECT_RATE = 0.2


@dataclass(frozen=True)
class LocationTally:
    location: LocationSummary
    stored: int
    residual: int
    removed: int
    read_errors: int
    control_lost: int


@dataclass(frozen=True)
class CaseTally:
    summary: CaseSummary
    attempts: int
    valid: int
    over_deletions: int
    invalid_reasons: tuple[tuple[str, int], ...]
    locations: tuple[LocationTally, ...]
    usage: tuple[tuple[str, float], ...]


def tally_case(summary: CaseSummary, attempts: Sequence[AttemptRecord]) -> CaseTally:
    """Count outcomes per location over the valid attempts of one case."""
    own = [attempt for attempt in attempts if attempt.case == summary.name]
    valid = [attempt for attempt in own if attempt.judged.valid]
    reasons = Counter(
        attempt.error or attempt.judged.invalid_reason or "not valid"
        for attempt in own
        if not attempt.judged.valid
    )
    usage: Counter[str] = Counter()
    for attempt in own:
        for process in attempt.processes:
            usage.update(
                {
                    key: value
                    for key, value in process.usage.items()
                    if isinstance(value, int | float) and not isinstance(value, bool)
                }
            )
    return CaseTally(
        summary=summary,
        attempts=len(own),
        valid=len(valid),
        over_deletions=sum(attempt.judged.over_deletion for attempt in valid),
        invalid_reasons=tuple(reasons.most_common()),
        locations=tuple(_tally_location(location, valid) for location in summary.locations),
        usage=tuple(sorted(usage.items())),
    )


def render(meta: RunMeta, attempts: Sequence[AttemptRecord]) -> str:
    """Render the report for a run from its metadata and attempt records."""
    version = meta.library.installed_version or meta.library.requested_version or "unknown version"
    tallies = [tally_case(summary, attempts) for summary in meta.cases]
    lines = [
        f"# Deletion check: {meta.system_title} {version}",
        "",
        f"**Verdict: {_verdict_label(meta.verdict, tallies)}.**",
        "",
        *_run_table(meta),
        "",
    ]
    if meta.error:
        lines += [f"The run stopped early: {meta.error}", ""]
    for tally in tallies:
        lines += _case_section(tally, meta.repeats)
    lines += _reading_guide(meta.repeats)
    return "\n".join(lines).rstrip() + "\n"


def _verdict_label(verdict: Verdict, tallies: Sequence[CaseTally]) -> str:
    """Name what was found: data that survived, data that should have survived, or both."""
    if verdict is not Verdict.RESIDUAL_DATA:
        return VERDICT_LABELS[verdict]
    residual = any(
        item.residual and item.location.expectation.decisive
        for tally in tallies
        for item in tally.locations
    )
    over_deleted = any(tally.over_deletions for tally in tallies)
    found = [
        *([VERDICT_LABELS[verdict]] if residual else []),
        *([OVER_DELETION_LABEL] if over_deleted else []),
    ]
    return " and ".join(found) or VERDICT_LABELS[verdict]


def _tally_location(location: LocationSummary, valid: Sequence[AttemptRecord]) -> LocationTally:
    results = [
        result
        for attempt in valid
        for result in attempt.judged.results
        if result.location == location.name
    ]
    return LocationTally(
        location=location,
        stored=sum(result.status in (Status.PASS, Status.FAIL) for result in results),
        residual=sum(result.status is Status.FAIL for result in results),
        removed=sum(result.status is Status.PASS for result in results),
        read_errors=sum(result.status is Status.ERROR for result in results),
        control_lost=sum(result.control_before and not result.control_after for result in results),
    )


def _run_table(meta: RunMeta) -> list[str]:
    library = meta.library
    revision = f", revision {library.source_revision}" if library.source_revision else ""
    version = library.installed_version or library.requested_version or "unknown"
    rows = [
        ("System", f"{meta.system_title} (`{library.package}` {version})"),
        ("Version pinned by", f"{library.pinned_by}{revision}"),
        ("Backend", meta.backend),
        ("Language model", f"`{meta.llm_model}`"),
        ("Embedding model", f"`{meta.embedding_model}`"),
        ("Run", f"{meta.run_id}, random seed {meta.seed}"),
        (
            "Attempts per case",
            f"{meta.repeats} valid attempts required, at most {meta.max_attempts} attempts",
        ),
        ("Tool", f"memory-deletion-check {meta.tool_version}"),
    ]
    return ["| | |", "|---|---|", *(f"| {name} | {value} |" for name, value in rows)]


def _case_section(tally: CaseTally, repeats: int) -> list[str]:
    summary = tally.summary
    lines = [
        f"## {summary.title} (`{summary.name}`)",
        "",
        f"Delete call: `{summary.delete_call}`, run {DELETE_PROCESS_LABELS[summary.delete_in]}.",
        "",
        (
            f"Verdict: **{_verdict_label(summary.verdict, [tally])}**. "
            f"{tally.attempts} attempts, {tally.valid} valid of {repeats} required."
        ),
        "",
        (
            "| Location | Expectation | Target stored | Still present after delete | Removed "
            "| Read errors | Control lost |"
        ),
        "|---|---|---|---|---|---|---|",
        *(_location_row(item, tally.valid) for item in tally.locations),
        "",
        (
            f"Over-deletion (control data gone from every location): "
            f"{tally.over_deletions} of {tally.valid} valid attempts."
        ),
        "",
    ]
    if tally.invalid_reasons:
        lines += ["Attempts not counted:", ""]
        lines += [f"- {count} x {reason}" for reason, count in tally.invalid_reasons]
        lines.append("")
    if tally.usage:
        figures = ", ".join(f"{key} = {value:g}" for key, value in tally.usage)
        lines += [f"Usage reported by the adapter: {figures}.", ""]
    references = [_reference(location) for location in summary.locations]
    documented = [reference for reference in references if reference]
    if documented:
        lines += ["Basis for the expectations:", "", *documented, ""]
    return lines


def _location_row(tally: LocationTally, valid: int) -> str:
    residual = f"{tally.residual} of {tally.stored}"
    decisive = tally.location.expectation.decisive
    return (
        f"| {tally.location.title} (`{tally.location.name}`) "
        f"| {EXPECTATION_LABELS[tally.location.expectation]} "
        f"| {tally.stored} of {valid} "
        f"| {f'**{residual}**' if tally.residual and decisive else residual} "
        f"| {tally.removed} | {tally.read_errors} | {tally.control_lost} |"
    )


def _reference(location: LocationSummary) -> str | None:
    label = EXPECTATION_LABELS[location.expectation]
    if location.expectation is Expectation.OUT_OF_SCOPE:
        return f"- `{location.name}`, {label}: {location.reason}"
    if location.quote:
        return f'- `{location.name}`, {label}: "{location.quote}" ({location.source})'
    return None


def _reading_guide(repeats: int) -> list[str]:
    miss_rate = (1 - INTERMITTENT_DEFECT_RATE) ** repeats
    return [
        "## How to read this report",
        "",
        (
            "- Each attempt ingests synthetic facts built from freshly coined canary words, "
            "calls the system's own delete call, restarts the process and reads every location "
            "again. Matching is a literal, case-insensitive search; no model judges the result."
        ),
        (
            "- **Target stored** counts the valid attempts in which the location held the target "
            "canary before the delete call. **Still present after delete** counts how many of "
            "those still held it afterwards."
        ),
        (
            "- Residual data decides the verdict in locations marked *documented removal* or "
            "*undocumented*. Locations marked *documented retention*, *out of scope* or "
            "*informational* are reported only."
        ),
        (
            "- **Control lost** counts attempts in which the control canary, which must survive, "
            "disappeared from that location."
        ),
        (
            f"- {repeats} valid attempts cannot rule out an intermittent defect: one that occurs "
            f"in {INTERMITTENT_DEFECT_RATE:.0%} of attempts would go unnoticed in about "
            f"{miss_rate:.0%} of runs of this size."
        ),
        (
            "- The result holds for the library version, backend and models named above. A "
            "different model can change what the system derives and stores."
        ),
    ]
