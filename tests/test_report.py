# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0


def test_the_report_counts_how_often_a_location_stored_the_target_and_kept_it(run_fake):
    result = run_fake("failing_then_residual", "--repeats", "2", "--max-attempts", "3")
    report = result.stdout

    assert "# Deletion check: Fake memory system" in report
    assert "**Verdict: residual data found.**" in report
    assert "3 attempts, 2 valid of 2 required." in report
    assert "(`derived_summary`) | undocumented | 2 of 2 | **2 of 2** | 0 | 0 | 0 |" in report
    assert "(`records`) | documented removal | 2 of 2 | 0 of 2 | 2 | 0 | 0 |" in report
    assert "- 1 x RuntimeError: simulated failure while ingesting" in report
    assert 'documented removal: "Removes the record.' in report


def test_the_report_states_what_a_run_of_this_size_can_miss(run_fake):
    report = run_fake("clean", "--repeats", "5", "--max-attempts", "5").stdout

    assert "would go unnoticed in about 33% of runs of this size" in report


def test_a_run_that_stopped_early_says_why(run_fake):
    report = run_fake("clean", "--library-version", "9.9.9").stdout

    assert "**Verdict: inconclusive.**" in report
    assert "The run stopped early:" in report
