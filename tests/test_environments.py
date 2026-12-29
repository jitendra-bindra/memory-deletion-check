# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import ADAPTERS_DIR
from memory_deletion_check.environments import (
    READY_MARKER,
    GuardError,
    PinnedBy,
    ProvisioningError,
    child_environment,
    provision,
    proxy_passwords,
    require_loopback,
    resolve_settings,
    resolve_source,
)
from memory_deletion_check.manifest import (
    ChildEnvironment,
    ModelRole,
    Models,
    Provision,
    Setting,
    SettingKind,
    load_manifest,
)


@pytest.fixture
def fake_manifest():
    return load_manifest(ADAPTERS_DIR / "_fake.toml")


@pytest.fixture
def library_manifest(fake_manifest, tmp_path):
    """The fake manifest, declared as a library that needs its own environment."""
    lock = tmp_path / "demo.lock.txt"
    lock.write_text("demo-library==1.2.3\n")
    library = replace(
        fake_manifest.library,
        package="demo-library",
        extras=("nlp",),
        default_version="1.2.3",
        provision=Provision.UV,
        lock=lock,
        extra_requirements=("extra-model==3.8.0",),
    )
    return replace(fake_manifest, name="demo", library=library)


class RecordingCommands:
    """Stands in for the shell: records commands and pretends they succeeded."""

    def __init__(self, returncode=0, stdout="abc123\n"):
        self.calls = []
        self._returncode = returncode
        self._stdout = stdout

    def __call__(self, command):
        self.calls.append(list(command))
        return subprocess.CompletedProcess(command, self._returncode, self._stdout, "boom")


def test_the_pinned_version_is_installed_from_the_lock_with_hashes(library_manifest, tmp_path):
    commands = RecordingCommands()
    source = resolve_source(library_manifest, None, None)

    interpreter = provision(library_manifest, source, tmp_path / "envs", commands)

    folder = tmp_path / "envs" / "demo-1.2.3-py312"
    assert source.pinned_by is PinnedBy.LOCK
    assert interpreter.python == folder / "bin" / "python"
    assert commands.calls[0][:2] == ["uv", "venv"]
    assert commands.calls[1][-3:] == ["--require-hashes", "-r", str(library_manifest.library.lock)]
    assert (folder / READY_MARKER).read_text().startswith("lock sha256:")


def test_a_built_environment_is_reused_without_running_anything(library_manifest, tmp_path):
    source = resolve_source(library_manifest, None, None)
    provision(library_manifest, source, tmp_path / "envs", RecordingCommands())
    second = RecordingCommands()

    provision(library_manifest, source, tmp_path / "envs", second)

    assert second.calls == []


def test_a_changed_lock_file_rebuilds_the_environment_from_empty(library_manifest, tmp_path):
    source = resolve_source(library_manifest, None, None)
    provision(library_manifest, source, tmp_path / "envs", RecordingCommands())
    library_manifest.library.lock.write_text("demo-library==1.2.3\nnew-dependency==2.0\n")
    rebuild = RecordingCommands()

    provision(library_manifest, source, tmp_path / "envs", rebuild)
    provision(library_manifest, source, tmp_path / "envs", unchanged := RecordingCommands())

    assert rebuild.calls[0][:2] == ["uv", "venv"]
    assert "--clear" in rebuild.calls[0]
    assert unchanged.calls == []


def test_a_folder_that_is_not_an_environment_is_never_cleared(library_manifest, tmp_path):
    source = resolve_source(library_manifest, None, None)
    folder = tmp_path / "envs" / "demo-1.2.3-py312"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("not an environment")
    commands = RecordingCommands()

    with pytest.raises(ProvisioningError, match="is not a virtual environment"):
        provision(library_manifest, source, tmp_path / "envs", commands)

    assert commands.calls == []


@pytest.mark.parametrize("version", ["../../elsewhere", "1.0/..", "", " 1.0"])
def test_a_version_that_is_not_a_version_number_is_refused(library_manifest, version):
    with pytest.raises(GuardError, match="is not a version number"):
        resolve_source(library_manifest, version, None)


def test_another_version_is_resolved_fresh_and_recorded_as_such(library_manifest, tmp_path):
    commands = RecordingCommands()
    source = resolve_source(library_manifest, "2.0.0", None)

    interpreter = provision(library_manifest, source, tmp_path / "envs", commands)

    assert source.pinned_by is PinnedBy.FRESH_RESOLVE
    assert interpreter.python.parent.parent.name == "demo-2.0.0-py312-fresh"
    assert commands.calls[1][-2:] == ["demo-library[nlp]==2.0.0", "extra-model==3.8.0"]


def test_a_working_tree_is_installed_editable_and_its_revision_recorded(library_manifest, tmp_path):
    tree = tmp_path / "checkout"
    tree.mkdir()
    commands = RecordingCommands()
    source = resolve_source(library_manifest, None, tree)

    interpreter = provision(library_manifest, source, tmp_path / "envs", commands)

    assert source.pinned_by is PinnedBy.LOCAL_PATH
    assert source.version is None
    assert commands.calls[1][-3:-1] == ["-e", f"{tree.resolve()}[nlp]"]
    assert interpreter.source_revision == "abc123-dirty"

    again = RecordingCommands()
    second = provision(library_manifest, source, tmp_path / "envs", again)

    assert second.python == interpreter.python
    assert "--allow-existing" in again.calls[0]
    assert again.calls[1][-3:-1] == ["-e", f"{tree.resolve()}[nlp]"]
    assert len(list((tmp_path / "envs").iterdir())) <= 1


def test_a_failed_install_is_reported_and_leaves_no_ready_marker(library_manifest, tmp_path):
    source = resolve_source(library_manifest, None, None)

    with pytest.raises(ProvisioningError, match="boom"):
        provision(library_manifest, source, tmp_path / "envs", RecordingCommands(1))

    assert not list((tmp_path / "envs").glob(f"*/{READY_MARKER}"))


def test_a_missing_lock_file_explains_how_to_create_it(library_manifest, tmp_path):
    library_manifest.library.lock.rename(tmp_path / "moved.txt")
    source = resolve_source(library_manifest, None, None)

    with pytest.raises(ProvisioningError, match="make lock SYSTEM=demo"):
        provision(library_manifest, source, tmp_path / "envs", RecordingCommands())


def test_a_host_system_uses_the_current_interpreter_and_takes_no_path(fake_manifest, tmp_path):
    source = resolve_source(fake_manifest, None, None)

    assert source.pinned_by is PinnedBy.HOST
    assert provision(fake_manifest, source, tmp_path).python.name.startswith("python")
    with pytest.raises(GuardError, match="--library-path does not apply"):
        resolve_source(fake_manifest, None, tmp_path)


def test_a_library_path_must_be_a_folder(library_manifest, tmp_path):
    with pytest.raises(GuardError, match="is not a folder"):
        resolve_source(library_manifest, None, tmp_path / "absent")


@pytest.mark.parametrize(
    "uri", ["bolt://127.0.0.1:7688", "bolt://localhost:7687", "neo4j://[::1]:7687"]
)
def test_a_database_on_this_machine_is_accepted(uri):
    require_loopback(uri, "DATABASE_URI")


@pytest.mark.parametrize("uri", ["bolt://db.example.com:7687", "bolt://10.0.0.5:7687", "not a uri"])
def test_a_database_elsewhere_is_refused(uri):
    with pytest.raises(GuardError):
        require_loopback(uri, "DATABASE_URI")


def with_settings(manifest, *settings):
    return replace(manifest, settings=tuple(settings))


def test_settings_come_from_the_environment_and_secrets_stay_out_of_the_context(fake_manifest):
    manifest = with_settings(
        fake_manifest,
        Setting("uri", "DB_URI", SettingKind.LOOPBACK_URI, "bolt://127.0.0.1:7688", False, "db"),
        Setting("password", "DB_PASSWORD", SettingKind.SECRET, None, True, "db password"),
        Setting("optional", "DB_OPTIONAL", SettingKind.PLAIN, None, False, "optional"),
    )

    settings = resolve_settings(manifest, {"DB_PASSWORD": "s3cret-value"})

    assert settings.plain == {"uri": "bolt://127.0.0.1:7688"}
    assert settings.secrets == {"password": "s3cret-value"}
    assert settings.secret_env == {"password": "DB_PASSWORD"}
    assert settings.child_env == {"DB_URI": "bolt://127.0.0.1:7688", "DB_PASSWORD": "s3cret-value"}


def test_a_missing_required_setting_and_a_remote_database_are_refused(fake_manifest):
    required = with_settings(
        fake_manifest,
        Setting("password", "DB_PASSWORD", SettingKind.SECRET, None, True, "database password"),
    )
    remote = with_settings(
        fake_manifest,
        Setting("uri", "DB_URI", SettingKind.LOOPBACK_URI, None, True, "database address"),
    )

    with pytest.raises(GuardError, match="DB_PASSWORD is not set"):
        resolve_settings(required, {})
    with pytest.raises(GuardError, match="only a database on this machine"):
        resolve_settings(remote, {"DB_URI": "bolt://db.example.com:7687"})


def test_the_adapter_environment_points_every_folder_inside_the_attempt(fake_manifest, tmp_path):
    settings = resolve_settings(fake_manifest, {})
    caller = {"PATH": "/usr/bin", "HOME": "/home/someone", "OPENAI_API_KEY": "sk-caller"}

    environment = child_environment(
        fake_manifest, tmp_path, settings, fake_manifest.models, None, caller
    )

    root = tmp_path.resolve()
    assert Path(environment["HOME"]) == root / "home"
    assert Path(environment["TMPDIR"]) == root / "tmp"
    assert Path(environment["MEMORY_DELETION_CHECK_FAKE_STORE_DIR"]).is_dir()
    assert environment["PATH"] == "/usr/bin"
    assert "OPENAI_API_KEY" not in environment


def test_the_api_key_reaches_the_adapter_only_under_the_declared_names(fake_manifest, tmp_path):
    credentials = replace(fake_manifest.credentials, api_key_from="KEY", api_key_as=("A", "B"))
    manifest = replace(fake_manifest, credentials=credentials)

    environment = child_environment(
        manifest, tmp_path, resolve_settings(manifest, {}), manifest.models, "sk-value", {}
    )

    assert environment["A"] == environment["B"] == "sk-value"
    assert "KEY" not in environment


def test_the_models_of_the_run_reach_the_adapter_under_the_declared_names(fake_manifest, tmp_path):
    declared = ChildEnvironment(
        static={"CHAT_MODEL": "overridden"},
        folders={},
        models={"CHAT_MODEL": ModelRole.LLM, "EMBEDDER": ModelRole.EMBEDDING},
    )
    manifest = replace(fake_manifest, child_environment=declared)
    models = Models(llm="chosen-llm", embedding="chosen-embedding")

    environment = child_environment(
        manifest, tmp_path, resolve_settings(manifest, {}), models, None, {}
    )

    assert environment["CHAT_MODEL"] == "chosen-llm"
    assert environment["EMBEDDER"] == "chosen-embedding"


def test_proxy_and_certificate_settings_reach_the_adapter(fake_manifest, tmp_path):
    caller = {
        "HTTPS_PROXY": "http://proxy.example:8080",
        "no_proxy": "localhost",
        "SSL_CERT_FILE": "/etc/ssl/corporate.pem",
        "AWS_SECRET_ACCESS_KEY": "not-passed",
    }

    environment = child_environment(
        fake_manifest,
        tmp_path,
        resolve_settings(fake_manifest, {}),
        fake_manifest.models,
        None,
        caller,
    )

    assert {name: environment.get(name) for name in caller} == {
        **caller,
        "AWS_SECRET_ACCESS_KEY": None,
    }


def test_a_password_in_a_proxy_address_is_a_value_the_output_scan_looks_for():
    caller = {"HTTPS_PROXY": "http://user:pr0xy-pass@proxy.example:8080", "NO_PROXY": "localhost"}

    assert proxy_passwords(caller) == {"HTTPS_PROXY password": "pr0xy-pass"}


def test_a_boolean_setting_accepts_only_true_or_false(fake_manifest):
    manifest = with_settings(
        fake_manifest, Setting("infer", "INFER", SettingKind.BOOLEAN, "true", False, "extract")
    )

    assert resolve_settings(manifest, {}).plain == {"infer": "true"}
    assert resolve_settings(manifest, {"INFER": " False "}).plain == {"infer": "false"}
    with pytest.raises(GuardError, match="INFER='flase' must be 'true' or 'false'"):
        resolve_settings(manifest, {"INFER": "flase"})
