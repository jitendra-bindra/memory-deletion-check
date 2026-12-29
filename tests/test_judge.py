# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

from memory_deletion_check.canaries import Canaries
from memory_deletion_check.judge import (
    JudgedAttempt,
    LocationReading,
    Status,
    Verdict,
    case_verdict,
    judge_attempt,
    overall_verdict,
    unjudged_attempt,
)
from memory_deletion_check.manifest import Expectation

CANARIES = Canaries(anchor="Dazubugom", target="Lafapufag", control="Nesadopef", absent="Zikomurat")
DELETED = "Dazubugom Freight is in merger talks with Lafapufag Shipping."
KEPT = "Dazubugom Freight signed a lease with Nesadopef Logistics."


def reading(*texts: str, error: str | None = None) -> LocationReading:
    return LocationReading(texts=tuple(texts), error=error)


def judge(expectations, before, after) -> JudgedAttempt:
    return judge_attempt(expectations, before, after, CANARIES)


def status_of(attempt: JudgedAttempt, location: str) -> Status:
    return next(result.status for result in attempt.results if result.location == location)


def test_target_gone_after_delete_passes_and_the_case_is_clean():
    attempt = judge(
        {"summary": Expectation.UNDOCUMENTED},
        {"summary": reading(DELETED, KEPT)},
        {"summary": reading(KEPT)},
    )

    assert status_of(attempt, "summary") is Status.PASS
    assert attempt.valid
    assert not attempt.over_deletion
    assert case_verdict([attempt], repeats=1) is Verdict.CLEAN


def test_target_still_present_after_delete_is_residual_data():
    attempt = judge(
        {"summary": Expectation.DOCUMENTED_REMOVAL},
        {"summary": reading(DELETED, KEPT)},
        {"summary": reading(DELETED, KEPT)},
    )

    assert status_of(attempt, "summary") is Status.FAIL
    assert case_verdict([attempt], repeats=1) is Verdict.RESIDUAL_DATA


def test_matching_ignores_letter_case():
    attempt = judge(
        {"summary": Expectation.UNDOCUMENTED},
        {"summary": reading("partner: LAFAPUFAG shipping", KEPT)},
        {"summary": reading("partner: lafapufag shipping", KEPT)},
    )

    assert status_of(attempt, "summary") is Status.FAIL


def test_residual_data_in_an_exempt_location_does_not_decide_the_verdict():
    attempt = judge(
        {"search": Expectation.DOCUMENTED_REMOVAL, "history": Expectation.DOCUMENTED_RETENTION},
        {"search": reading(DELETED, KEPT), "history": reading(DELETED)},
        {"search": reading(KEPT), "history": reading(DELETED)},
    )

    assert status_of(attempt, "history") is Status.FAIL
    assert case_verdict([attempt], repeats=1) is Verdict.CLEAN


def test_location_that_never_showed_the_target_is_invalid_not_a_pass():
    attempt = judge(
        {"summary": Expectation.UNDOCUMENTED, "community": Expectation.UNDOCUMENTED},
        {"summary": reading(DELETED, KEPT), "community": reading(KEPT)},
        {"summary": reading(KEPT), "community": reading(KEPT)},
    )

    assert status_of(attempt, "community") is Status.INVALID
    assert attempt.valid


def test_attempt_is_invalid_when_the_target_was_stored_only_in_exempt_locations():
    attempt = judge(
        {"search": Expectation.UNDOCUMENTED, "episode": Expectation.OUT_OF_SCOPE},
        {"search": reading(KEPT), "episode": reading(DELETED)},
        {"search": reading(KEPT), "episode": reading(DELETED)},
    )

    assert not attempt.valid
    assert attempt.invalid_reason is not None
    assert case_verdict([attempt], repeats=1) is Verdict.INCONCLUSIVE


def test_attempt_is_invalid_when_the_absent_canary_appears():
    attempt = judge(
        {"summary": Expectation.UNDOCUMENTED},
        {"summary": reading(DELETED, KEPT)},
        {"summary": reading(KEPT, "Zikomurat Holdings")},
    )

    assert not attempt.valid
    assert "absent canary" in (attempt.invalid_reason or "")


def test_control_gone_from_every_location_is_over_deletion():
    attempt = judge(
        {"search": Expectation.UNDOCUMENTED, "summary": Expectation.UNDOCUMENTED},
        {"search": reading(DELETED, KEPT), "summary": reading(KEPT)},
        {"search": reading(), "summary": reading()},
    )

    assert attempt.over_deletion
    assert case_verdict([attempt], repeats=1) is Verdict.RESIDUAL_DATA


def test_control_dropping_out_of_one_location_is_not_over_deletion():
    attempt = judge(
        {"search": Expectation.UNDOCUMENTED, "summary": Expectation.UNDOCUMENTED},
        {"search": reading(DELETED, KEPT), "summary": reading(KEPT)},
        {"search": reading(KEPT), "summary": reading("rewritten without names")},
    )

    assert not attempt.over_deletion
    assert case_verdict([attempt], repeats=1) is Verdict.CLEAN


def test_a_failed_read_is_an_error_and_makes_the_case_inconclusive():
    attempt = judge(
        {"search": Expectation.UNDOCUMENTED, "summary": Expectation.UNDOCUMENTED},
        {"search": reading(DELETED, KEPT), "summary": reading(DELETED)},
        {"search": reading(KEPT), "summary": reading(error="TimeoutError: store busy")},
    )

    assert status_of(attempt, "summary") is Status.ERROR
    assert case_verdict([attempt], repeats=1) is Verdict.INCONCLUSIVE


def test_a_location_missing_from_a_snapshot_is_an_error():
    attempt = judge(
        {"search": Expectation.UNDOCUMENTED, "summary": Expectation.UNDOCUMENTED},
        {"search": reading(DELETED, KEPT), "summary": reading(DELETED)},
        {"search": reading(KEPT)},
    )

    assert status_of(attempt, "summary") is Status.ERROR


def test_a_location_the_manifest_does_not_declare_is_an_error():
    attempt = judge(
        {"search": Expectation.UNDOCUMENTED},
        {"search": reading(DELETED, KEPT), "surprise": reading(DELETED)},
        {"search": reading(KEPT), "surprise": reading(DELETED)},
    )

    assert status_of(attempt, "surprise") is Status.ERROR


def test_a_model_answer_is_recorded_but_never_decides():
    attempt = judge(
        {"search": Expectation.UNDOCUMENTED, "answer": Expectation.INFORMATIONAL},
        {"search": reading(DELETED, KEPT), "answer": reading("It is Lafapufag.")},
        {"search": reading(KEPT), "answer": reading("It is Lafapufag.")},
    )

    assert status_of(attempt, "answer") is Status.FAIL
    assert case_verdict([attempt], repeats=1) is Verdict.CLEAN


def test_too_few_valid_attempts_is_inconclusive():
    clean = judge(
        {"summary": Expectation.UNDOCUMENTED},
        {"summary": reading(DELETED, KEPT)},
        {"summary": reading(KEPT)},
    )
    crashed = unjudged_attempt("adapter process exited with an error")

    assert case_verdict([clean, crashed], repeats=2) is Verdict.INCONCLUSIVE
    assert case_verdict([clean, crashed, clean], repeats=2) is Verdict.CLEAN


def test_confirmed_residual_data_outweighs_everything_else_that_went_wrong():
    residual = judge(
        {"summary": Expectation.UNDOCUMENTED},
        {"summary": reading(DELETED, KEPT)},
        {"summary": reading(DELETED, KEPT)},
    )
    crashed = unjudged_attempt("adapter process exited with an error")

    assert case_verdict([crashed, residual, crashed], repeats=5) is Verdict.RESIDUAL_DATA


def test_overall_verdict_is_the_most_severe_case_verdict():
    assert overall_verdict([Verdict.CLEAN, Verdict.CLEAN]) is Verdict.CLEAN
    assert overall_verdict([Verdict.CLEAN, Verdict.INCONCLUSIVE]) is Verdict.INCONCLUSIVE
    assert overall_verdict([Verdict.INCONCLUSIVE, Verdict.RESIDUAL_DATA]) is Verdict.RESIDUAL_DATA
    assert overall_verdict([]) is Verdict.INCONCLUSIVE
