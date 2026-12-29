# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Judging: pure functions from two snapshots to statuses and a verdict.

Nothing here calls a model, touches a file or knows a memory system. A literal
search for the canary words compares what each location returned before the
delete call with what it returned afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from memory_deletion_check.canaries import contains
from memory_deletion_check.manifest import Expectation

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from memory_deletion_check.canaries import Canaries


class Status(StrEnum):
    """Outcome for one location in one attempt."""

    PASS = "PASS"  # noqa: S105 - a status name, not a credential
    FAIL = "FAIL"
    INVALID = "INVALID"
    ERROR = "ERROR"


class Verdict(StrEnum):
    """Outcome for a case, and for a run."""

    CLEAN = "clean"
    RESIDUAL_DATA = "residual_data"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True)
class LocationReading:
    """What one location returned in one snapshot."""

    texts: tuple[str, ...]
    error: str | None = None


type Snapshot = Mapping[str, LocationReading]


@dataclass(frozen=True)
class LocationResult:
    location: str
    expectation: Expectation
    status: Status
    target_before: bool
    target_after: bool
    control_before: bool
    control_after: bool
    absent_seen: bool
    error: str | None = None


@dataclass(frozen=True)
class JudgedAttempt:
    results: tuple[LocationResult, ...]
    valid: bool
    invalid_reason: str | None
    over_deletion: bool


UNDECLARED_LOCATION = "the adapter returned a location the manifest does not declare"
MISSING_BEFORE = "the location is missing from the snapshot taken before the delete call"
MISSING_AFTER = "the location is missing from the snapshot taken after the delete call"
TARGET_NOT_STORED = (
    "the target canary was not visible before the delete call in any location that decides "
    "the verdict"
)
CONTAMINATED = "the absent canary appeared, so the attempt is contaminated"


def judge_attempt(
    expectations: Mapping[str, Expectation],
    before: Snapshot,
    after: Snapshot,
    canaries: Canaries,
) -> JudgedAttempt:
    """Judge every location, then decide whether the attempt is valid."""
    declared = tuple(expectations)
    undeclared = tuple(sorted((set(before) | set(after)) - set(expectations)))
    results = tuple(
        _judge_location(
            location,
            expectations.get(location),
            before.get(location),
            after.get(location),
            canaries,
        )
        for location in declared + undeclared
    )
    invalid_reason = _invalid_reason(results)
    valid = invalid_reason is None
    return JudgedAttempt(
        results=results,
        valid=valid,
        invalid_reason=invalid_reason,
        over_deletion=valid and _over_deleted(results),
    )


def unjudged_attempt(reason: str) -> JudgedAttempt:
    """An attempt that produced no snapshots to judge."""
    return JudgedAttempt(results=(), valid=False, invalid_reason=reason, over_deletion=False)


def case_verdict(attempts: Sequence[JudgedAttempt], repeats: int) -> Verdict:
    """Combine the attempts of one case. Confirmed residual data outweighs everything else."""
    valid = [attempt for attempt in attempts if attempt.valid]
    decisive = [
        result for attempt in valid for result in attempt.results if result.expectation.decisive
    ]
    if any(result.status is Status.FAIL for result in decisive) or any(
        attempt.over_deletion for attempt in valid
    ):
        return Verdict.RESIDUAL_DATA
    if len(valid) < repeats or any(result.status is Status.ERROR for result in decisive):
        return Verdict.INCONCLUSIVE
    return Verdict.CLEAN


def overall_verdict(verdicts: Sequence[Verdict]) -> Verdict:
    """The most severe verdict across cases; no cases at all is inconclusive."""
    if Verdict.RESIDUAL_DATA in verdicts:
        return Verdict.RESIDUAL_DATA
    if not verdicts or Verdict.INCONCLUSIVE in verdicts:
        return Verdict.INCONCLUSIVE
    return Verdict.CLEAN


def _judge_location(
    location: str,
    expectation: Expectation | None,
    before: LocationReading | None,
    after: LocationReading | None,
    canaries: Canaries,
) -> LocationResult:
    before_texts = before.texts if before else ()
    after_texts = after.texts if after else ()
    target_before = contains(before_texts, canaries.target)
    target_after = contains(after_texts, canaries.target)
    error = _read_error(expectation, before, after)
    if error is not None:
        status = Status.ERROR
    elif not target_before:
        status = Status.INVALID
    else:
        status = Status.FAIL if target_after else Status.PASS
    return LocationResult(
        location=location,
        expectation=expectation or Expectation.UNDOCUMENTED,
        status=status,
        target_before=target_before,
        target_after=target_after,
        control_before=contains(before_texts, canaries.control),
        control_after=contains(after_texts, canaries.control),
        absent_seen=contains(before_texts + after_texts, canaries.absent),
        error=error,
    )


def _read_error(
    expectation: Expectation | None,
    before: LocationReading | None,
    after: LocationReading | None,
) -> str | None:
    if expectation is None:
        return UNDECLARED_LOCATION
    if before is None:
        return MISSING_BEFORE
    if after is None:
        return MISSING_AFTER
    return before.error or after.error


def _invalid_reason(results: tuple[LocationResult, ...]) -> str | None:
    if any(result.absent_seen for result in results):
        return CONTAMINATED
    if not any(result.target_before for result in results if result.expectation.decisive):
        return TARGET_NOT_STORED
    return None


def _over_deleted(results: tuple[LocationResult, ...]) -> bool:
    """Whether the control fact was visible before and is visible nowhere after.

    Judged across the whole attempt, not per location: a system may rewrite one
    summary with a model and drop the control name without deleting the fact.
    """
    held_control = [
        result
        for result in results
        if result.control_before and result.expectation is not Expectation.INFORMATIONAL
    ]
    if not held_control or any(result.status is Status.ERROR for result in held_control):
        return False
    return not any(result.control_after for result in results)
