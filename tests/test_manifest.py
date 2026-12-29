# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

import pytest

from conftest import ADAPTERS_DIR
from memory_deletion_check.manifest import (
    DeleteProcess,
    Expectation,
    ManifestError,
    ModelRole,
    discover_manifests,
    load_manifest,
)

BASE = (ADAPTERS_DIR / "_fake.toml").read_text()


def write_manifest(tmp_path, text, name="_fake"):
    (tmp_path / "_fake_adapter.py").write_text("")
    path = tmp_path / f"{name}.toml"
    path.write_text(text)
    return path


def test_the_fake_manifest_gives_every_location_an_expectation_per_case():
    manifest = load_manifest(ADAPTERS_DIR / "_fake.toml")
    case = manifest.case("delete_record")

    assert {name: rule.expectation for name, rule in case.rules.items()} == {
        "records": Expectation.DOCUMENTED_REMOVAL,
        "derived_summary": Expectation.UNDOCUMENTED,
        "audit_log": Expectation.DOCUMENTED_RETENTION,
        "answer": Expectation.INFORMATIONAL,
    }
    assert case.rules["records"].quote.startswith("Removes the record")
    assert case.delete_in is DeleteProcess.SAME_PROCESS
    assert manifest.case("delete_record_after_restart").delete_in is DeleteProcess.NEW_PROCESS
    assert manifest.hidden


def test_only_undocumented_and_documented_removal_decide_the_verdict():
    assert {expectation for expectation in Expectation if expectation.decisive} == {
        Expectation.UNDOCUMENTED,
        Expectation.DOCUMENTED_REMOVAL,
    }


def test_every_shipped_manifest_is_valid():
    manifests = discover_manifests(ADAPTERS_DIR)

    assert "_fake" in manifests
    for manifest in manifests.values():
        assert manifest.adapter.is_file()
        assert manifest.adapter.stem != manifest.library.import_name


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            'doc_quote = "Removes the record. The audit log keeps an entry for every change."\n',
            "",
            "needs a quote and its source",
        ),
        (
            'expectation = "documented_retention"',
            'expectation = "out_of_scope"',
            "out_of_scope needs a reason",
        ),
        ("[case.rules.records]", "[case.rules.unknown_location]", "unknown locations"),
        ('expectation = "documented_removal"', 'expectation = "gone"', "allowed:"),
        (
            'MEMORY_DELETION_CHECK_FAKE_STORE_DIR = "store"',
            'MEMORY_DELETION_CHECK_FAKE_STORE_DIR = "../outside"',
            "inside the attempt folder",
        ),
        (
            'default_expectation = "informational"',
            'default_expectation = "out_of_scope"',
            "may only be",
        ),
        (
            "[child_environment.folders]",
            '[child_environment.models]\nFAKE_MODEL = "chat"\n\n[child_environment.folders]',
            "child_environment.models.FAKE_MODEL is 'chat'; allowed: llm, embedding",
        ),
        ("schema = 1", "schema = 99", "schema"),
        (
            'delete_in = "new_process"',
            'delete_on = "new_process"',
            "case 'delete_record_after_restart' has unknown keys: delete_on",
        ),
        ('backend = "one JSON file"', 'backend = "one JSON file"\nbackand = "x"', "unknown keys"),
        (
            'kind = "plain"\ndefault = "residual"',
            'kind = "plain"\nrequired = "false"\ndefault = "residual"',
            "required must be true or false, without quotes",
        ),
        (
            'kind = "plain"\ndefault = "residual"',
            'kind = "boolean"\ndefault = "residual"',
            "the default of a boolean must be 'true' or 'false'",
        ),
        (
            'kind = "plain"\ndefault = "residual"',
            'kind = "secret"\ndefault = "residual"',
            "secret cannot have a default",
        ),
        ('adapter = "_fake_adapter.py"', 'adapter = "missing.py"', "adapter script not found"),
    ],
)
def test_an_inconsistent_manifest_is_rejected_with_a_specific_message(tmp_path, old, new, message):
    assert old in BASE
    path = write_manifest(tmp_path, BASE.replace(old, new))

    with pytest.raises(ManifestError, match=message):
        load_manifest(path)


def test_cognee_receives_its_model_names_through_the_environment():
    manifest = load_manifest(ADAPTERS_DIR / "cognee.toml")

    assert manifest.child_environment.models == {
        "LLM_MODEL": ModelRole.LLM,
        "EMBEDDING_MODEL": ModelRole.EMBEDDING,
    }


def test_the_system_name_must_match_the_file_name(tmp_path):
    path = write_manifest(tmp_path, BASE, name="other")

    with pytest.raises(ManifestError, match="must match the file name"):
        load_manifest(path)


def test_a_missing_adapters_folder_explains_how_to_fix_it(tmp_path):
    with pytest.raises(ManifestError, match="MEMORY_DELETION_CHECK_ADAPTERS_DIR"):
        discover_manifests(tmp_path / "absent")


def test_asking_for_an_unknown_case_names_the_known_ones():
    manifest = load_manifest(ADAPTERS_DIR / "_fake.toml")

    with pytest.raises(ManifestError, match="delete_record"):
        manifest.case("nonexistent")
