# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Entry point shared by every adapter script.

Runs inside the tested library's environment, where this tool's package is
not installed, so it uses the standard library only. Results travel as JSON
files created once in the attempt folder; stdout and stderr are only a log.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import importlib.metadata
import json
import os
import platform
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

SCHEMA = 1
ATTEMPT_PLACEHOLDER = "<attempt>"
MAX_DETAIL_CHARS = 2000

STEP_CHECK = "check"
STEP_INGEST = "ingest"
STEP_DELETE = "delete"
STEP_OBSERVE = "observe"
STEPS = (STEP_CHECK, STEP_INGEST, STEP_DELETE, STEP_OBSERVE)

STATUS_OK = "ok"
STATUS_NOT_FORMED = "not_formed"
STATUS_ERROR = "error"

type Reading = dict[str, Any]
type Snapshot = dict[str, Reading]


class ScenarioNotFormedError(Exception):
    """The system did not store the scenario in a shape this case can test.

    Raising it marks the attempt as not valid rather than as an error: the
    library worked, but there is nothing meaningful to delete or to observe.
    """


class LibraryMismatchError(Exception):
    """The installed library is not the one the run asked for."""


@dataclass(frozen=True)
class Canaries:
    anchor: str
    target: str
    control: str
    absent: str


@dataclass(frozen=True)
class Context:
    """Everything the core tells an adapter about the attempt."""

    system: str
    case: str
    namespace: str
    namespace_prefix: str
    canaries: Canaries
    llm_model: str
    embedding_model: str
    library_package: str
    library_import: str
    library_version: str | None
    settle_timeout_seconds: int
    folder: Path
    settings: Mapping[str, str]
    secret_env: Mapping[str, str]

    def setting(self, name: str) -> str:
        """Return a setting declared in the manifest; secrets are read from the environment."""
        if name in self.settings:
            return self.settings[name]
        variable = self.secret_env.get(name)
        if variable is None:
            message = f"setting {name!r} is not declared in the manifest"
            raise KeyError(message)
        value = os.environ.get(variable)
        if not value:
            message = f"environment variable {variable} is not set"
            raise KeyError(message)
        return value


class Adapter(Protocol):
    """What a memory system has to implement.

    ``ingest`` returns a handoff: the identifiers later steps need. It is stored
    as ``handoff.json`` because the delete call and the final snapshot may run
    in new processes.
    """

    async def check(self) -> dict[str, Any]:
        """Verify imports, call signatures and an empty store. No model calls."""
        ...

    async def ingest(self) -> dict[str, Any]:
        """Store the scenario for ``context.case`` and return the handoff."""
        ...

    async def settle(self) -> None:
        """Block until the library has finished its background work."""
        ...

    async def delete(self, handoff: dict[str, Any]) -> dict[str, Any]:
        """Run the delete call under test and return what it was given and returned."""
        ...

    async def snapshot(self, handoff: dict[str, Any]) -> Snapshot:
        """Read every location declared in the manifest."""
        ...

    def usage(self) -> dict[str, Any]:
        """Token counts or other spend figures, when the library exposes them."""
        ...

    async def close(self) -> None:
        """Release clients and connections."""
        ...


def reading(texts: list[str]) -> Reading:
    """A location that was read successfully."""
    return {"texts": texts, "error": None}


async def read_location(call: Awaitable[list[str]]) -> Reading:
    """Read one location; a failure is recorded for that location only."""
    try:
        return reading(await call)
    except Exception as error:
        return {"texts": [], "error": _describe(error)}


def main(build_adapter: Callable[[Context], Adapter]) -> int:
    """Run the steps named on the command line. Called by each adapter script."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--steps", required=True, help="comma-separated: " + ", ".join(STEPS))
    parser.add_argument("--process-index", required=True, type=int)
    arguments = parser.parse_args()
    steps = tuple(arguments.steps.split(","))
    unknown = [step for step in steps if step not in STEPS]
    if unknown:
        parser.error(f"unknown steps: {', '.join(unknown)}")
    folder = arguments.folder.resolve()
    return asyncio.run(_run_process(build_adapter, folder, steps, arguments.process_index))


async def _run_process(
    build_adapter: Callable[[Context], Adapter],
    folder: Path,
    steps: tuple[str, ...],
    process_index: int,
) -> int:
    status, detail = STATUS_OK, None
    environment: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    adapter: Adapter | None = None
    try:
        context = _load_context(folder)
        environment = _describe_environment(context)
        _verify_library(context, environment)
        adapter = build_adapter(context)
        for step in steps:
            await _run_step(adapter, folder, step)
    except ScenarioNotFormedError as error:
        status, detail = STATUS_NOT_FORMED, str(error)
    except Exception as error:
        traceback.print_exc()
        status, detail = STATUS_ERROR, _describe(error)
    finally:
        if adapter is not None:
            usage = _safely(adapter.usage) or {}
            await _close(adapter)
    record = {
        "schema": SCHEMA,
        "steps": list(steps),
        "status": status,
        "detail": detail,
        "environment": environment,
        "usage": usage,
    }
    _write_json(folder, f"process-{process_index}.json", record)
    return 1 if status == STATUS_ERROR else 0


async def _run_step(adapter: Adapter, folder: Path, step: str) -> None:
    if step == STEP_CHECK:
        _write_json(folder, "check.json", await adapter.check())
    elif step == STEP_INGEST:
        handoff = await adapter.ingest()
        _write_json(folder, "handoff.json", handoff)
        await adapter.settle()
        _write_json(folder, "before.json", {"locations": await adapter.snapshot(handoff)})
    elif step == STEP_DELETE:
        deleted = await adapter.delete(_read_json(folder / "handoff.json"))
        await adapter.settle()
        _write_json(folder, "delete.json", deleted)
    elif step == STEP_OBSERVE:
        handoff = _read_json(folder / "handoff.json")
        _write_json(folder, "after.json", {"locations": await adapter.snapshot(handoff)})


def _load_context(folder: Path) -> Context:
    data = _read_json(folder / "context.json")
    if data.get("schema") != SCHEMA:
        message = f"context.json has schema {data.get('schema')!r}; this adapter reads {SCHEMA}"
        raise ValueError(message)
    library = data["library"]
    return Context(
        system=data["system"],
        case=data["case"],
        namespace=data["namespace"],
        namespace_prefix=data["namespace_prefix"],
        canaries=Canaries(**data["canaries"]),
        llm_model=data["models"]["llm"],
        embedding_model=data["models"]["embedding"],
        library_package=library["package"],
        library_import=library["import_name"],
        library_version=library["version"],
        settle_timeout_seconds=data["limits"]["settle_timeout_seconds"],
        folder=folder,
        settings=data["settings"],
        secret_env=data["secret_env"],
    )


def _describe_environment(context: Context) -> dict[str, Any]:
    packages = sorted(
        f"{distribution.metadata['Name']}=={distribution.version}"
        for distribution in importlib.metadata.distributions()
        if distribution.metadata["Name"]
    )
    return {
        "python": platform.python_version(),
        "platform": sys.platform,
        "library_package": context.library_package,
        "library_version": importlib.metadata.version(context.library_package),
        "library_location": _library_location(context.library_import),
        "models": {"llm": context.llm_model, "embedding": context.embedding_model},
        "packages": packages,
    }


def _library_location(import_name: str) -> str:
    """Report where the library was imported from, and refuse a shadowed import.

    The script folder is first on the import path, so a file there named like
    the library would be imported instead of the library itself.
    """
    module = importlib.import_module(import_name)
    module_file = Path(module.__file__ or "").resolve()
    script_folder = Path(__file__).resolve().parent
    if module_file.is_relative_to(script_folder):
        message = (
            f"import {import_name} resolved to {module_file.name} in the adapters folder, "
            "not to the installed library"
        )
        raise LibraryMismatchError(message)
    return "environment" if module_file.is_relative_to(Path(sys.prefix).resolve()) else "external"


def _verify_library(context: Context, environment: dict[str, Any]) -> None:
    requested = context.library_version
    installed = environment["library_version"]
    if requested is not None and installed != requested:
        message = (
            f"{context.library_package} {installed} is installed, but {requested} was requested"
        )
        raise LibraryMismatchError(message)


async def _close(adapter: Adapter) -> None:
    try:
        await adapter.close()
    except Exception:
        traceback.print_exc()


def _safely(call: Callable[[], dict[str, Any]]) -> dict[str, Any] | None:
    try:
        return call()
    except Exception:
        traceback.print_exc()
        return None


def _describe(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"[:MAX_DETAIL_CHARS]


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(folder: Path, name: str, payload: object) -> None:
    """Write a result file once, with local paths replaced by a placeholder."""
    text = json.dumps(payload, indent=1, default=str, ensure_ascii=False)
    for local_path in {str(folder), os.path.realpath(folder)}:
        text = text.replace(local_path, ATTEMPT_PLACEHOLDER)
    with (folder / name).open("x", encoding="utf-8") as handle:
        handle.write(text + "\n")
