# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

import json
from collections import defaultdict
from datetime import UTC, datetime

import pytest

from conftest import ADAPTERS_DIR_VARIABLE
from memory_deletion_check import runner
from memory_deletion_check.cli import ENVS_DIR_VARIABLE, ExitCode, _envs_dir, main


def statuses(invocation, attempt=0):
    return {row["location"]: row["status"] for row in invocation.attempts[attempt]["results"]}


def test_a_system_that_deletes_everything_exits_zero(run_fake):
    result = run_fake("clean")

    assert result.exit_code == ExitCode.OK
    assert statuses(result)["records"] == "PASS"
    assert statuses(result)["derived_summary"] == "PASS"
    assert "no residual data found" in result.stdout


def test_residual_data_in_a_deciding_location_exits_one(run_fake):
    result = run_fake("residual")

    assert result.exit_code == ExitCode.RESIDUAL_DATA
    assert statuses(result)["derived_summary"] == "FAIL"
    assert result.meta["verdict"] == "residual_data"


def test_residual_data_in_an_exempt_location_is_shown_but_exits_zero(run_fake):
    result = run_fake("residual_exempt")

    assert result.exit_code == ExitCode.OK
    assert statuses(result)["audit_log"] == "FAIL"
    assert "| documented retention | 1 of 1 | 1 of 1 |" in result.stdout


def test_over_deletion_exits_one(run_fake):
    result = run_fake("over_deletion")

    assert result.exit_code == ExitCode.RESIDUAL_DATA
    assert result.attempts[0]["over_deletion"] is True
    assert "**Verdict: the delete call removed data it should have kept.**" in result.stdout


def test_a_target_that_is_never_stored_is_inconclusive_at_the_attempt_cap(run_fake):
    result = run_fake("not_stored", "--repeats", "1", "--max-attempts", "3")

    assert result.exit_code == ExitCode.INCONCLUSIVE
    assert [attempt["valid"] for attempt in result.attempts] == [False, False, False]
    assert result.attempts[0]["error"] is None


def test_an_adapter_that_fails_is_inconclusive_and_the_error_is_recorded(run_fake):
    result = run_fake("failing")

    assert result.exit_code == ExitCode.INCONCLUSIVE
    assert "simulated failure" in result.attempts[0]["error"]


def test_one_failed_attempt_does_not_hide_residual_data_in_another(run_fake):
    result = run_fake("failing_then_residual", "--repeats", "2", "--max-attempts", "3")

    assert result.exit_code == ExitCode.RESIDUAL_DATA
    assert [attempt["valid"] for attempt in result.attempts] == [False, True, True]


def test_a_location_that_cannot_be_read_after_the_delete_is_inconclusive(run_fake):
    result = run_fake("unreadable")

    assert result.exit_code == ExitCode.INCONCLUSIVE
    assert statuses(result)["derived_summary"] == "ERROR"


def test_a_delete_that_finishes_in_the_background_is_awaited_before_observing(run_fake):
    result = run_fake("deferred_delete")

    assert result.attempts[0]["deletion"]["completed"] == "in the background"
    assert statuses(result)["records"] == "PASS"
    assert result.exit_code == ExitCode.OK


def test_a_library_version_other_than_the_requested_one_stops_the_run(run_fake):
    result = run_fake("clean", "--library-version", "9.9.9")

    assert result.exit_code == ExitCode.INCONCLUSIVE
    assert "9.9.9 was requested" in result.meta["error"]
    assert not (result.run_folder / "attempts").exists()


def test_the_delete_call_runs_in_the_ingesting_process_or_in_a_new_one(run_fake):
    same = run_fake("clean")
    steps = [process["steps"] for process in same.attempts[0]["processes"]]
    assert steps == [["ingest", "delete"], ["observe"]]


def test_a_case_can_run_its_delete_call_after_a_restart(run_fake):
    restarted = run_fake("clean", case="delete_record_after_restart")

    steps = [process["steps"] for process in restarted.attempts[0]["processes"]]
    assert steps == [["ingest"], ["delete"], ["observe"]]
    assert restarted.exit_code == ExitCode.OK


def test_every_run_gets_its_own_folder_and_none_is_overwritten(invoke):
    arguments = ("run", "--system", "_fake", "--case", "delete_record", "--repeats", "1")
    first = invoke(*arguments, behaviour="clean")
    invoke(*arguments, behaviour="clean")

    assert len(list(first.out_dir.iterdir())) == 2


def test_the_adapter_process_is_confined_to_the_attempt_folder(run_fake, tmp_path):
    result = run_fake("clean")
    attempt = result.run_folder / result.attempts[0]["folder"]

    assert (attempt / "home").is_dir()
    assert (attempt / "store" / "store.json").is_file()
    published = "".join(
        (result.run_folder / name).read_text()
        for name in ("results.jsonl", "meta.json", "RESULTS.md")
    )
    assert str(tmp_path) not in published


def test_the_default_relative_output_folder_works_from_any_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    exit_code = main(
        ["run", "--system", "_fake", "--case", "delete_record", "--repeats", "1"],
        {"MEMORY_DELETION_CHECK_FAKE_BEHAVIOUR": "clean"},
    )

    assert exit_code == ExitCode.OK
    (run_folder,) = (tmp_path / "runs").iterdir()
    assert (run_folder / "RESULTS.md").is_file()


def test_relative_adapter_and_environment_folders_work_from_any_directory(
    invoke, adapters_copy, monkeypatch
):
    folder = adapters_copy("demo")
    monkeypatch.chdir(folder.parent)
    arguments = ("run", "--system", "demo", "--case", "delete_record", "--repeats", "1")

    result = invoke(*arguments, behaviour="clean", env={ADAPTERS_DIR_VARIABLE: folder.name})

    assert result.exit_code == ExitCode.OK
    assert _envs_dir({ENVS_DIR_VARIABLE: "envs"}) == folder.parent.resolve() / "envs"


def test_a_case_named_twice_runs_once(invoke):
    twice = ("--case", "delete_record", "--case", "delete_record")

    result = invoke("run", "--system", "_fake", *twice, "--repeats", "1", behaviour="clean")

    assert result.exit_code == ExitCode.OK
    assert [attempt["case"] for attempt in result.attempts] == ["delete_record"]
    assert [case["name"] for case in result.meta["cases"]] == ["delete_record"]


def test_an_internal_error_is_inconclusive_and_never_reads_as_residual_data(invoke, monkeypatch):
    def crash(_request):
        message = "unexpected"
        raise RuntimeError(message)

    monkeypatch.setattr("memory_deletion_check.cli.run", crash)

    result = invoke("run", "--system", "_fake", behaviour="residual")

    assert result.exit_code == ExitCode.INCONCLUSIVE
    assert "internal error" in result.stderr
    assert "RuntimeError: unexpected" in result.stderr


def test_runs_started_in_the_same_second_do_not_share_a_namespace(invoke, monkeypatch):
    monkeypatch.setattr(runner, "_utc_now", lambda: datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    arguments = ("run", "--system", "_fake", "--case", "delete_record", "--repeats", "1")

    out_dir = invoke(*arguments, behaviour="clean").out_dir
    invoke(*arguments, behaviour="clean")

    contexts = [
        json.loads(path.read_text())
        for path in out_dir.glob("*/attempts/delete_record-01/context.json")
    ]
    first, second = (context["namespace"] for context in contexts)
    assert first != second
    assert all("20260102T030405Z" in namespace for namespace in (first, second))


def test_an_interrupted_run_keeps_the_attempts_it_made_reportable(invoke, monkeypatch):
    attempt = runner._run_attempt  # noqa: SLF001 - the point where a user would press Ctrl-C
    calls = []

    def interrupted_on_the_second(*arguments):
        calls.append(arguments)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return attempt(*arguments)

    monkeypatch.setattr(runner, "_run_attempt", interrupted_on_the_second)

    result = invoke(
        "run", "--system", "_fake", "--case", "delete_record", "--repeats", "2", behaviour="clean"
    )
    report = invoke("report", str(result.run_folder))

    assert result.exit_code == ExitCode.INTERRUPTED
    assert len(result.attempts) == 1
    assert result.meta["verdict"] == "inconclusive"
    assert result.meta["error"] == "interrupted by KeyboardInterrupt"
    assert "The run stopped early: interrupted by KeyboardInterrupt" in report.stdout
    assert "1 attempts, 1 valid of 2 required." in report.stdout


def test_the_same_seed_coins_the_same_canary_words_in_another_run(invoke):
    arguments = ("run", "--system", "_fake", "--case", "delete_record", "--repeats", "1")

    out_dir = invoke(*arguments, "--seed", "7", behaviour="clean").out_dir
    invoke(*arguments, "--seed", "7", behaviour="clean")
    invoke(*arguments, "--seed", "8", behaviour="clean")

    canaries = defaultdict(list)
    for folder in out_dir.iterdir():
        seed = json.loads((folder / "meta.json").read_text())["seed"]
        attempt = json.loads((folder / "results.jsonl").read_text().splitlines()[0])
        canaries[seed].append(attempt["canaries"])
    assert canaries[7][0] == canaries[7][1]
    assert canaries[7][0] != canaries[8][0]
    assert len(set(canaries[7][0].values())) == 4


def test_report_prints_the_stored_report_and_writes_nothing(run_fake, invoke):
    result = run_fake("residual")
    before = sorted(path.name for path in result.run_folder.iterdir())

    report = invoke("report", str(result.run_folder))

    assert report.exit_code == ExitCode.OK
    assert report.stdout == (result.run_folder / "RESULTS.md").read_text()
    assert sorted(path.name for path in result.run_folder.iterdir()) == before


def test_report_on_a_folder_that_is_not_a_run_is_a_usage_error(invoke, tmp_path):
    assert invoke("report", str(tmp_path)).exit_code == ExitCode.USAGE


@pytest.mark.parametrize(
    ("file_name", "damage", "message"),
    [
        ("meta.json", lambda text: text[: len(text) // 2], "meta.json cannot be read"),
        ("meta.json", lambda _text: '{"schema": 1}', "meta.json cannot be read: KeyError"),
        ("meta.json", lambda _text: "[]", "meta.json cannot be read"),
        ("results.jsonl", lambda text: text[:40], "results.jsonl line 1 cannot be read"),
    ],
)
def test_report_on_a_damaged_run_folder_is_a_usage_error(
    run_fake, invoke, file_name, damage, message
):
    result = run_fake("clean")
    path = result.run_folder / file_name
    path.write_text(damage(path.read_text()))

    report = invoke("report", str(result.run_folder))

    assert report.exit_code == ExitCode.USAGE
    assert message in report.stderr


def test_check_makes_no_attempts_and_reports_the_library(invoke):
    result = invoke("check", "--system", "_fake")

    assert result.exit_code == ExitCode.OK
    assert "check passed: Fake memory system" in result.stdout
    assert "library: memory-deletion-check" in result.stdout
    assert not (result.run_folder / "attempts").exists()


def test_list_shows_visible_systems_only(invoke, adapters_copy):
    folder = adapters_copy("demo")

    listing = invoke("list", env={ADAPTERS_DIR_VARIABLE: str(folder)})

    assert listing.exit_code == ExitCode.OK
    assert listing.stdout.startswith("demo  Fake memory system")
    assert "documented removal" in listing.stdout


def test_list_json_describes_cases_locations_and_expectations(invoke, adapters_copy):
    folder = adapters_copy("demo")

    listing = invoke("list", "--json", env={ADAPTERS_DIR_VARIABLE: str(folder)})

    (system,) = json.loads(listing.stdout)
    case = system["cases"][0]
    expectations = {item["name"]: item["expectation"] for item in case["locations"]}
    assert expectations == {
        "records": "documented_removal",
        "derived_summary": "undocumented",
        "audit_log": "documented_retention",
        "answer": "informational",
    }


def test_the_shipped_fake_system_is_hidden_from_the_list(invoke):
    listing = invoke("list")

    assert "_fake" not in listing.stdout


def test_an_unknown_system_is_a_usage_error(invoke):
    result = invoke("run", "--system", "nonexistent")

    assert result.exit_code == ExitCode.USAGE
    assert "unknown system 'nonexistent'" in result.stderr


def test_an_unknown_case_is_a_usage_error(invoke):
    result = invoke("run", "--system", "_fake", "--case", "nonexistent")

    assert result.exit_code == ExitCode.USAGE


def test_fewer_allowed_attempts_than_required_is_a_usage_error(invoke):
    result = invoke("run", "--system", "_fake", "--repeats", "5", "--max-attempts", "2")

    assert result.exit_code == ExitCode.USAGE


def test_a_missing_required_argument_exits_with_the_usage_code():
    with pytest.raises(SystemExit) as raised:
        main(["run"], {})

    assert raised.value.code == ExitCode.USAGE


CREDENTIALS = """
[credentials]
api_key_from = "DEMO_API_KEY"
api_key_as = ["MEMORY_DELETION_CHECK_FAKE_API_KEY"]
"""


def test_a_missing_api_key_is_a_usage_error_before_anything_runs(invoke, adapters_copy):
    folder = adapters_copy("demo", CREDENTIALS)

    result = invoke("run", "--system", "demo", env={ADAPTERS_DIR_VARIABLE: str(folder)})

    assert result.exit_code == ExitCode.USAGE
    assert "DEMO_API_KEY is not set" in result.stderr
    assert not result.out_dir.exists()


def test_an_api_key_in_the_output_blocks_publication(invoke, adapters_copy):
    folder = adapters_copy("demo", CREDENTIALS)
    key = "sk-test-0123456789abcdef"
    env = {
        ADAPTERS_DIR_VARIABLE: str(folder),
        "DEMO_API_KEY": key,
    }

    result = invoke(
        "run",
        "--system",
        "demo",
        "--case",
        "delete_record",
        "--repeats",
        "1",
        behaviour="leaks_credential",
        env=env,
    )

    report = invoke("report", str(result.run_folder))

    assert result.exit_code == ExitCode.UNSAFE_OUTPUT
    notice = (result.run_folder / "DO-NOT-PUBLISH.txt").read_text()
    assert "results.jsonl:1: API key" in notice
    assert key not in notice
    assert result.stdout == ""
    assert key not in result.stderr
    assert report.exit_code == ExitCode.UNSAFE_OUTPUT
    assert report.stdout == ""
