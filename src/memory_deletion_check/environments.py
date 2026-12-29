# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Where an adapter runs: its interpreter, its process environment, its guards.

Each library gets its own virtual environment, built once with ``uv`` and
reused. The adapter process itself sees a redirected home and temp folder, so
whatever the library writes lands inside the attempt folder.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from memory_deletion_check.manifest import BOOLEAN_VALUES, Provision, SettingKind

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from memory_deletion_check.manifest import Models, SystemManifest

READY_MARKER = ".provisioned"
VENV_CONFIG = "pyvenv.cfg"
PATH_DIGEST_CHARS = 12
VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*")
HOME_FOLDER = "home"
TEMP_FOLDER = "tmp"
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
CERTIFICATE_VARIABLES = ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")
PASSED_THROUGH = (
    "PATH",
    "LANG",
    "LC_ALL",
    "SYSTEMROOT",
    # Without these the library cannot reach its model provider from behind a proxy.
    *PROXY_VARIABLES,
    *(name.lower() for name in PROXY_VARIABLES),
    *CERTIFICATE_VARIABLES,
)
CHECK_API_KEY_PLACEHOLDER = "placeholder-key-for-check-only"
LOOPBACK_NAMES = frozenset({"localhost"})

type CommandRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class ProvisioningError(RuntimeError):
    """The environment for a library could not be built."""


class GuardError(ValueError):
    """A setting would let the run touch something outside its sandbox."""


class PinnedBy(StrEnum):
    """How the tested library version was fixed."""

    LOCK = "lock"
    FRESH_RESOLVE = "fresh-resolve"
    LOCAL_PATH = "local-path"
    HOST = "host"


@dataclass(frozen=True)
class LibrarySource:
    pinned_by: PinnedBy
    version: str | None
    path: Path | None = None


@dataclass(frozen=True)
class Interpreter:
    python: Path
    source: LibrarySource
    source_revision: str | None


@dataclass(frozen=True)
class ResolvedSettings:
    """Manifest settings resolved against the caller's environment."""

    plain: Mapping[str, str]
    secrets: Mapping[str, str]
    secret_env: Mapping[str, str]
    child_env: Mapping[str, str]


def resolve_source(
    manifest: SystemManifest,
    library_version: str | None,
    library_path: Path | None,
) -> LibrarySource:
    """Decide which build of the library a run tests."""
    library = manifest.library
    if library.provision is Provision.HOST:
        if library_path is not None:
            message = (
                f"system {manifest.name!r} runs on the host interpreter; "
                "--library-path does not apply"
            )
            raise GuardError(message)
        return LibrarySource(PinnedBy.HOST, library_version)
    if library_path is not None:
        if not library_path.is_dir():
            message = f"--library-path {library_path} is not a folder"
            raise GuardError(message)
        return LibrarySource(PinnedBy.LOCAL_PATH, None, library_path.resolve())
    if library_version is not None and library_version != library.default_version:
        if not VERSION_PATTERN.fullmatch(library_version):
            message = f"--library-version {library_version!r} is not a version number"
            raise GuardError(message)
        return LibrarySource(PinnedBy.FRESH_RESOLVE, library_version)
    return LibrarySource(PinnedBy.LOCK, library.default_version)


def provision(
    manifest: SystemManifest,
    source: LibrarySource,
    envs_dir: Path,
    run_command: CommandRunner | None = None,
) -> Interpreter:
    """Return an interpreter with the library installed, building it if needed.

    An environment is reused only while what it was built from is unchanged: the
    lock file's content, or the requirements of a fresh resolve. A working tree
    is reinstalled on every run, because its dependencies can change in place.
    """
    if source.pinned_by is PinnedBy.HOST:
        return Interpreter(Path(sys.executable), source, None)
    execute = run_command or _run_command
    folder = envs_dir / _environment_name(manifest, source)
    python = _python_in(folder)
    requirements = _requirements(manifest, source)
    fingerprint = _fingerprint(manifest, source, requirements)
    if fingerprint is None or _built_from(folder) != fingerprint:
        _require_own_folder(folder, envs_dir)
        _build(manifest, source, folder, python, execute, requirements, fingerprint)
    revision = _git_revision(source.path, execute) if source.path else None
    return Interpreter(python, source, revision)


def resolve_settings(manifest: SystemManifest, environ: Mapping[str, str]) -> ResolvedSettings:
    """Read the manifest's settings from the environment and apply their guards."""
    plain: dict[str, str] = {}
    secrets: dict[str, str] = {}
    secret_env: dict[str, str] = {}
    child_env: dict[str, str] = {}
    for setting in manifest.settings:
        value = environ.get(setting.env) or setting.default
        if value is None:
            if setting.required:
                message = f"{setting.env} is not set ({setting.description})"
                raise GuardError(message)
            continue
        if setting.kind is SettingKind.LOOPBACK_URI:
            require_loopback(value, setting.env)
        if setting.kind is SettingKind.BOOLEAN:
            value = _boolean(value, setting.env)
        child_env[setting.env] = value
        if setting.kind is SettingKind.SECRET:
            secrets[setting.name] = value
            secret_env[setting.name] = setting.env
        else:
            plain[setting.name] = value
    return ResolvedSettings(plain, secrets, secret_env, child_env)


def _boolean(value: str, name: str) -> str:
    normalised = value.strip().lower()
    if normalised not in BOOLEAN_VALUES:
        message = f"{name}={value!r} must be 'true' or 'false'"
        raise GuardError(message)
    return normalised


def require_loopback(uri: str, name: str) -> None:
    """Refuse a database address that is not on this machine."""
    host = urlsplit(uri).hostname
    if host is None:
        message = f"{name}={uri!r} has no host"
        raise GuardError(message)
    if host.lower() in LOOPBACK_NAMES:
        return
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        message = f"{name} points at {host!r}; only a database on this machine is allowed"
        raise GuardError(message)


def proxy_passwords(environ: Mapping[str, str]) -> dict[str, str]:
    """Passwords embedded in the proxy addresses that are passed to the adapter."""
    passwords: dict[str, str] = {}
    for name in (*PROXY_VARIABLES, *(name.lower() for name in PROXY_VARIABLES)):
        try:
            password = urlsplit(environ.get(name, "")).password
        except ValueError:
            continue
        if password:
            passwords[f"{name} password"] = password
    return passwords


def child_environment(
    manifest: SystemManifest,
    attempt_folder: Path,
    settings: ResolvedSettings,
    models: Models,
    api_key: str | None,
    environ: Mapping[str, str],
) -> dict[str, str]:
    """Build the adapter's environment and create the folders it points at."""
    root = attempt_folder.resolve()
    folders = {
        "HOME": HOME_FOLDER,
        "TMPDIR": TEMP_FOLDER,
        **manifest.child_environment.folders,
    }
    redirected: dict[str, str] = {}
    for variable, name in folders.items():
        target = (root / name).resolve()
        if not target.is_relative_to(root):
            message = f"{variable} would point outside the attempt folder: {name!r}"
            raise GuardError(message)
        target.mkdir(parents=True, exist_ok=True)
        redirected[variable] = str(target)
    credentials = dict.fromkeys(manifest.credentials.api_key_as, api_key) if api_key else {}
    return {
        **{name: environ[name] for name in PASSED_THROUGH if name in environ},
        "PYTHONDONTWRITEBYTECODE": "1",
        **manifest.child_environment.static,
        **{
            variable: models.named(role)
            for variable, role in manifest.child_environment.models.items()
        },
        **settings.child_env,
        **credentials,
        **redirected,
    }


def _environment_name(manifest: SystemManifest, source: LibrarySource) -> str:
    python_tag = "py" + manifest.library.python.replace(".", "")
    if source.pinned_by is PinnedBy.LOCAL_PATH:
        digest = hashlib.sha256(str(source.path).encode()).hexdigest()[:PATH_DIGEST_CHARS]
        return f"{manifest.name}-path-{digest}-{python_tag}"
    suffix = "" if source.pinned_by is PinnedBy.LOCK else "-fresh"
    return f"{manifest.name}-{source.version}-{python_tag}{suffix}"


def _fingerprint(
    manifest: SystemManifest,
    source: LibrarySource,
    requirements: Sequence[str],
) -> str | None:
    """What an environment was built from, or nothing if it must not be reused as built."""
    lock = manifest.library.lock
    if source.pinned_by is PinnedBy.LOCK and lock is not None:
        return f"lock sha256:{hashlib.sha256(lock.read_bytes()).hexdigest()}"
    if source.pinned_by is PinnedBy.FRESH_RESOLVE:
        return f"fresh-resolve {' '.join(requirements)}"
    return None


def _built_from(folder: Path) -> str | None:
    marker = folder / READY_MARKER
    return marker.read_text(encoding="utf-8").strip() if marker.is_file() else None


def _require_own_folder(folder: Path, envs_dir: Path) -> None:
    """Refuse to build over anything but an environment inside the environments folder."""
    if folder.resolve().parent != envs_dir.resolve():
        message = f"environment folder {folder.name!r} would lie outside {envs_dir}"
        raise GuardError(message)
    built_here = any((folder / name).is_file() for name in (VENV_CONFIG, READY_MARKER))
    if folder.is_dir() and not built_here and any(folder.iterdir()):
        message = f"{folder} exists and is not a virtual environment; remove it and run again"
        raise ProvisioningError(message)


def _build(
    manifest: SystemManifest,
    source: LibrarySource,
    folder: Path,
    python: Path,
    execute: CommandRunner,
    requirements: Sequence[str],
    fingerprint: str | None,
) -> None:
    if shutil.which("uv") is None:
        message = "uv is required to build library environments: https://docs.astral.sh/uv/"
        raise ProvisioningError(message)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / READY_MARKER).unlink(missing_ok=True)
    # A working tree keeps its environment and is reinstalled; anything else starts empty,
    # so no package of an earlier build is left behind.
    existing = "--allow-existing" if source.pinned_by is PinnedBy.LOCAL_PATH else "--clear"
    _checked(execute, ["uv", "venv", "--python", manifest.library.python, existing, str(folder)])
    install = ["uv", "pip", "install", "--python", str(python), "--compile-bytecode"]
    _checked(execute, [*install, *requirements])
    if fingerprint is not None:
        (folder / READY_MARKER).write_text(fingerprint + "\n", encoding="utf-8")


def _requirements(manifest: SystemManifest, source: LibrarySource) -> list[str]:
    library = manifest.library
    extras = f"[{','.join(library.extras)}]" if library.extras else ""
    if source.pinned_by is PinnedBy.LOCK:
        if library.lock is None or not library.lock.is_file():
            message = (
                f"lock file for {manifest.name!r} not found; run `make lock SYSTEM={manifest.name}`"
            )
            raise ProvisioningError(message)
        return ["--require-hashes", "-r", str(library.lock)]
    if source.pinned_by is PinnedBy.LOCAL_PATH:
        return ["-e", f"{source.path}{extras}", *library.extra_requirements]
    return [library.requirement(str(source.version)), *library.extra_requirements]


def _python_in(folder: Path) -> Path:
    if os.name == "nt":
        return folder / "Scripts" / "python.exe"
    return folder / "bin" / "python"


def _git_revision(path: Path, execute: CommandRunner) -> str | None:
    if shutil.which("git") is None:
        return None
    head = execute(["git", "-C", str(path), "rev-parse", "HEAD"])
    if head.returncode != 0:
        return None
    dirty = execute(["git", "-C", str(path), "status", "--porcelain"]).stdout.strip()
    return head.stdout.strip() + ("-dirty" if dirty else "")


def _checked(execute: CommandRunner, command: Sequence[str]) -> None:
    completed = execute(command)
    if completed.returncode != 0:
        output = (completed.stderr or completed.stdout or "").strip()
        message = f"`{' '.join(command[:4])} ...` failed:\n{output}"
        raise ProvisioningError(message)


def _run_command(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)
