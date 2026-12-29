# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

import json

from memory_deletion_check.redact import (
    BLOCK_NOTICE_FILE,
    SensitiveValue,
    local_identity,
    scan_files,
    sensitive_values,
    write_block_notice,
)

IDENTITY = (
    SensitiveValue("home directory path", "/Users/someone"),
    SensitiveValue("user name", "someone", whole_word=True),
    SensitiveValue("host name", "ab", whole_word=True),
)


def test_a_key_and_a_home_path_are_found_with_file_and_line(tmp_path):
    results = tmp_path / "results.jsonl"
    results.write_text('{"row": 1}\n{"path": "/Users/someone/project/store"}\n')
    meta = tmp_path / "meta.json"
    meta.write_text('{"key": "sk-test-0123456789"}\n')
    sensitive = sensitive_values("sk-test-0123456789", {}, IDENTITY)

    findings = {
        (item.file, item.line, item.label) for item in scan_files([results, meta], sensitive)
    }

    assert findings == {
        ("results.jsonl", 2, "home directory path"),
        ("results.jsonl", 2, "user name"),
        ("meta.json", 1, "API key"),
    }


def test_a_user_name_inside_a_longer_word_is_not_a_finding(tmp_path):
    path = tmp_path / "RESULTS.md"
    path.write_text("someoneelse wrote this; awesomeone too\n")

    assert scan_files([path], sensitive_values(None, {}, IDENTITY)) == ()


def test_values_too_short_to_be_distinctive_are_not_searched_for():
    labels = [item.value for item in sensitive_values(None, {"pin": "12"}, IDENTITY)]

    assert "ab" not in labels
    assert "12" not in labels


def test_secret_settings_are_searched_for_and_missing_files_are_skipped(tmp_path):
    path = tmp_path / "meta.json"
    path.write_text('{"password": "neo4j-local-password"}\n')
    sensitive = sensitive_values(None, {"neo4j_password": "neo4j-local-password"}, ())

    (finding,) = scan_files([path, tmp_path / "absent.md"], sensitive)

    assert finding.label == "secret setting neo4j_password"


def test_the_notice_names_the_location_but_never_the_value(tmp_path):
    path = tmp_path / "meta.json"
    path.write_text('{"key": "sk-test-0123456789"}\n')
    findings = scan_files([path], sensitive_values("sk-test-0123456789", {}, ()))

    notice = write_block_notice(tmp_path, findings)

    assert notice.name == BLOCK_NOTICE_FILE
    assert "meta.json:1: API key" in notice.read_text()
    assert "sk-test" not in notice.read_text()
    assert path.read_text() == '{"key": "sk-test-0123456789"}\n'


def test_a_path_is_found_in_the_escaped_form_a_json_file_holds_it_in(tmp_path):
    home = "C:\\Users\\someone"
    path = tmp_path / "results.jsonl"
    path.write_text(json.dumps({"store": home + "\\data"}) + "\n")
    sensitive = sensitive_values(None, {}, (SensitiveValue("home directory path", home),))

    (finding,) = scan_files([path], sensitive)

    assert finding.label == "home directory path"


def test_a_user_without_an_account_entry_does_not_stop_the_scan(monkeypatch):
    def no_entry():
        message = "getpwuid(): uid not found: 1001"
        raise OSError(message)

    monkeypatch.setattr("getpass.getuser", no_entry)

    assert "user name" not in {item.label for item in local_identity()}
