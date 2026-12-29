# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Run orchestration: attempts, adapter processes and the files they leave.

One attempt is one folder and two or three adapter processes. The core passes
the attempt's context as a file and reads the results back as files, so a
library that logs to stdout cannot corrupt them.
"""

from __future__ import annotations

import json
import logging
import random
import secrets
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from memory_deletion_check import NAMESPACE_PREFIX, __version__
from memory_deletion_check.canaries import Canaries, make_canaries
from memory_deletion_check.environments import (
    CHECK_API_KEY_PLACEHOLDER,
    GuardError,
    Interpreter,
    LibrarySource,
    ResolvedSettings,
    child_environment,
    provision,
    proxy_passwords,
    resolve_settings,
)
from memory_deletion_check.judge import (
    JudgedAttempt,
    Verdict,
    case_verdict,
    judge_attempt,
    overall_verdict,
    unjudged_attempt,
)
from memory_deletion_check.manifest import DeleteProcess
from memory_deletion_check.redact import (
    ScanFinding,
    scan_files,
    sensitive_values,
    write_block_notice,
)
from memory_deletion_check.report import render
from memory_deletion_check.results import (
    PUBLISHABLE_FILES,
    REPORT_FILE,
    AttemptRecord,
    CaseSummary,
    LibrarySummary,
    LocationSummary,
    ProcessRecord,
    RunMeta,
    append_attempt,
    snapshot_from_json,
    write_meta,
    write_new,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path

    from memory_deletion_check.manifest import Case, Models, SystemManifest

logger = logging.getLogger(__name__)

RUN_ID_FORMAT = "%Y%m%dT%H%M%SZ"
RUN_ID_RANDOM_BYTES = 3
ATTEMPTS_FOLDER = "attempts"
PREFLIGHT_FOLDER = "preflight"
CHECK_FOLDER = "check"
CONTEXT_SCHEMA = 1
STATUS_OK = "ok"
STATUS_ERROR = "error"
STEP_CHECK = "check"
PROCESS_PLANS: Mapping[DeleteProcess, tuple[tuple[str, ...], ...]] = {
    DeleteProcess.SAME_PROCESS: (("ingest", "delete"), ("observe",)),
    DeleteProcess.NEW_PROCESS: (("ingest",), ("delete",), ("observe",)),
}

type Clock = Callable[[], datetime]


@dataclass(frozen=True)
class RunRequest:
    manifest: SystemManifest
    cases: tuple[Case, ...]
    repeats: int
    max_attempts: int
    seed: int
    out_dir: Path
    envs_dir: Path
    source: LibrarySource
    models: Models
    environ: Mapping[str, str]


@dataclass(frozen=True)
class RunOutcome:
    run_folder: Path
    meta: RunMeta
    findings: tuple[ScanFinding, ...]


@dataclass(frozen=True)
class CheckOutcome:
    run_folder: Path
    passed: bool
    detail: str | None
    report: Mapping[str, Any]
    environment: Mapping[str, Any]


@dataclass(frozen=True)
class _Session:
    request: RunRequest
    run_id: str
    run_folder: Path
    interpreter: Interpreter
    settings: ResolvedSettings
    api_key: str | None


@dataclass(frozen=True)
class _ProcessResult:
    record: ProcessRecord
    environment: Mapping[str, Any]


def run(request: RunRequest, *, clock: Clock | None = None) -> RunOutcome:
    """Run every requested case and write results, metadata and the report."""
    now = clock or _utc_now
    started = now()
    api_key = _required_api_key(request)
    session = _open_session(request, started, api_key, check_only=False)
    preflight = _run_check(session, session.run_folder / PREFLIGHT_FOLDER)
    attempts: list[AttemptRecord] = []
    try:
        if preflight.record.status == STATUS_OK:
            rng = random.Random(request.seed)  # noqa: S311 - canary words, not cryptography
            for case in request.cases:
                for record in _run_case(session, case, rng):
                    attempts.append(record)  # noqa: PERF402 - kept one by one if the run stops
    except BaseException as error:
        # The attempts made so far were paid for; they stay reportable.
        _finish(session, preflight, attempts, started, now(), stopped_by=error)
        raise
    return _finish(session, preflight, attempts, started, now(), stopped_by=None)


def _finish(
    session: _Session,
    preflight: _ProcessResult,
    attempts: list[AttemptRecord],
    started: datetime,
    finished: datetime,
    *,
    stopped_by: BaseException | None,
) -> RunOutcome:
    """Write metadata and the report, then scan what was written."""
    meta = _build_meta(session, preflight, attempts, started, finished, stopped_by)
    write_meta(session.run_folder, meta)
    write_new(session.run_folder / REPORT_FILE, render(meta, attempts))
    secret_values = {**session.settings.secrets, **proxy_passwords(session.request.environ)}
    findings = scan_files(
        [session.run_folder / name for name in PUBLISHABLE_FILES],
        sensitive_values(session.api_key, secret_values),
    )
    if findings:
        write_block_notice(session.run_folder, findings)
    return RunOutcome(session.run_folder, meta, findings)


def check(request: RunRequest, *, clock: Clock | None = None) -> CheckOutcome:
    """Build the environment and run the adapter's check step. No model calls."""
    started = (clock or _utc_now)()
    api_key = _api_key(request) or CHECK_API_KEY_PLACEHOLDER
    session = _open_session(request, started, api_key, check_only=True)
    folder = session.run_folder / CHECK_FOLDER
    result = _run_check(session, folder)
    report_path = folder / "check.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
    return CheckOutcome(
        run_folder=session.run_folder,
        passed=result.record.status == STATUS_OK,
        detail=result.record.detail,
        report=report,
        environment=result.environment,
    )


def _open_session(
    request: RunRequest,
    started: datetime,
    api_key: str | None,
    *,
    check_only: bool,
) -> _Session:
    settings = resolve_settings(request.manifest, request.environ)
    # The random part keeps two runs started in the same second out of one namespace.
    run_id = f"{started.strftime(RUN_ID_FORMAT)}-{secrets.token_hex(RUN_ID_RANDOM_BYTES)}"
    interpreter = provision(request.manifest, request.source, request.envs_dir)
    label = f"{request.manifest.name}-check" if check_only else request.manifest.name
    run_folder = _new_run_folder(request.out_dir, f"{label}-{run_id}")
    return _Session(request, run_id, run_folder, interpreter, settings, api_key)


def _new_run_folder(out_dir: Path, name: str) -> Path:
    """Create a folder that did not exist before; an earlier run is never reused."""
    # Absolute, because each adapter process runs with its attempt folder as working directory.
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = 1
    while True:
        folder = out_dir / (name if suffix == 1 else f"{name}-{suffix}")
        try:
            folder.mkdir()
        except FileExistsError:
            suffix += 1
        else:
            return folder


def _run_check(session: _Session, folder: Path) -> _ProcessResult:
    folder.mkdir()
    case = session.request.cases[0]
    canaries = make_canaries(random.Random(session.request.seed))  # noqa: S311
    _write_context(session, folder, case, canaries, f"{NAMESPACE_PREFIX}{session.run_id}-check")
    return _launch(session, folder, (STEP_CHECK,), 1)


def _run_case(session: _Session, case: Case, rng: random.Random) -> Iterator[AttemptRecord]:
    request = session.request
    valid = 0
    for number in range(1, request.max_attempts + 1):
        if valid >= request.repeats:
            break
        record = _run_attempt(session, case, number, make_canaries(rng))
        append_attempt(session.run_folder, record)
        valid += record.judged.valid
        logger.info(
            "%s attempt %d: %s (%d of %d valid)",
            case.name,
            number,
            _describe_attempt(record),
            valid,
            request.repeats,
        )
        yield record


def _run_attempt(session: _Session, case: Case, number: int, canaries: Canaries) -> AttemptRecord:
    label = f"{case.name}-{number:02d}"
    folder = session.run_folder / ATTEMPTS_FOLDER / label
    folder.mkdir(parents=True)
    _write_context(session, folder, case, canaries, f"{NAMESPACE_PREFIX}{session.run_id}-{label}")
    processes: list[ProcessRecord] = []
    for index, steps in enumerate(PROCESS_PLANS[case.delete_in], start=1):
        processes.append(_launch(session, folder, steps, index).record)
        if processes[-1].status != STATUS_OK:
            break
    before = _read_snapshot(folder / "before.json")
    after = _read_snapshot(folder / "after.json")
    last = processes[-1]
    judged: JudgedAttempt
    if last.status == STATUS_OK:
        expectations = {name: rule.expectation for name, rule in case.rules.items()}
        judged = judge_attempt(expectations, before, after, canaries)
    else:
        judged = unjudged_attempt(last.detail or f"adapter process ended as {last.status}")
    return AttemptRecord(
        case=case.name,
        attempt=number,
        folder=f"{ATTEMPTS_FOLDER}/{label}",
        canaries=canaries,
        judged=judged,
        error=last.detail if last.status == STATUS_ERROR else None,
        before=before,
        after=after,
        deletion=_read_json(folder / "delete.json"),
        processes=tuple(processes),
    )


def _launch(session: _Session, folder: Path, steps: tuple[str, ...], index: int) -> _ProcessResult:
    manifest = session.request.manifest
    command = [
        str(session.interpreter.python),
        str(manifest.adapter),
        "--folder",
        str(folder),
        "--steps",
        ",".join(steps),
        "--process-index",
        str(index),
    ]
    request = session.request
    environment = child_environment(
        manifest, folder, session.settings, request.models, session.api_key, request.environ
    )
    log_name = f"process-{index}.log"
    timeout = manifest.limits.process_timeout_seconds
    with (folder / log_name).open("x", encoding="utf-8") as log:
        try:
            completed = subprocess.run(
                command,
                cwd=folder,
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return _failed_process(steps, f"adapter process timed out after {timeout} seconds")
    data = _read_json(folder / f"process-{index}.json")
    if not data:
        detail = (
            f"adapter process exited with code {completed.returncode} and left no record; "
            f"see {log_name}"
        )
        return _failed_process(steps, detail)
    return _ProcessResult(ProcessRecord.from_json(data), data.get("environment") or {})


def _failed_process(steps: tuple[str, ...], detail: str) -> _ProcessResult:
    return _ProcessResult(ProcessRecord(steps, STATUS_ERROR, detail, {}), {})


def _write_context(
    session: _Session,
    folder: Path,
    case: Case,
    canaries: Canaries,
    namespace: str,
) -> None:
    request = session.request
    library = request.manifest.library
    source = session.interpreter.source
    context = {
        "schema": CONTEXT_SCHEMA,
        "system": request.manifest.name,
        "case": case.name,
        "namespace": namespace,
        "namespace_prefix": NAMESPACE_PREFIX,
        "canaries": canaries.as_dict(),
        "models": {"llm": request.models.llm, "embedding": request.models.embedding},
        "library": {
            "package": library.package,
            "import_name": library.import_name,
            "version": source.version,
        },
        "limits": {"settle_timeout_seconds": request.manifest.limits.settle_timeout_seconds},
        "settings": dict(session.settings.plain),
        "secret_env": dict(session.settings.secret_env),
    }
    write_new(folder / "context.json", json.dumps(context, indent=1))


def _build_meta(
    session: _Session,
    preflight: _ProcessResult,
    attempts: list[AttemptRecord],
    started: datetime,
    finished: datetime,
    stopped_by: BaseException | None,
) -> RunMeta:
    request = session.request
    manifest = request.manifest
    titles = {location.name: location.title for location in manifest.locations}
    cases = tuple(
        _summarise_case(case, titles, attempts, request.repeats) for case in request.cases
    )
    environment = preflight.environment
    source = session.interpreter.source
    return RunMeta(
        tool_version=__version__,
        run_id=session.run_id,
        system=manifest.name,
        system_title=manifest.title,
        backend=manifest.backend,
        library=LibrarySummary(
            package=manifest.library.package,
            requested_version=source.version,
            installed_version=environment.get("library_version"),
            pinned_by=source.pinned_by.value,
            source_revision=session.interpreter.source_revision,
        ),
        python=environment.get("python"),
        llm_model=request.models.llm,
        embedding_model=request.models.embedding,
        seed=request.seed,
        repeats=request.repeats,
        max_attempts=request.max_attempts,
        settings=dict(session.settings.plain),
        cases=cases,
        verdict=overall_verdict([case.verdict for case in cases]),
        error=_stop_reason(preflight, stopped_by),
        started_at=started.isoformat(timespec="seconds"),
        finished_at=finished.isoformat(timespec="seconds"),
        packages=tuple(environment.get("packages", ())),
    )


def _stop_reason(preflight: _ProcessResult, stopped_by: BaseException | None) -> str | None:
    if preflight.record.status != STATUS_OK:
        return preflight.record.detail
    if stopped_by is None:
        return None
    return f"interrupted by {type(stopped_by).__name__}: {stopped_by}".removesuffix(": ")


def _summarise_case(
    case: Case,
    titles: Mapping[str, str],
    attempts: list[AttemptRecord],
    repeats: int,
) -> CaseSummary:
    own = [attempt.judged for attempt in attempts if attempt.case == case.name]
    locations = tuple(
        LocationSummary(
            name=name,
            title=titles[name],
            expectation=rule.expectation,
            quote=rule.quote,
            source=rule.source,
            reason=rule.reason,
        )
        for name, rule in case.rules.items()
    )
    return CaseSummary(
        name=case.name,
        title=case.title,
        delete_call=case.delete_call,
        delete_in=case.delete_in,
        locations=locations,
        verdict=case_verdict(own, repeats) if own else Verdict.INCONCLUSIVE,
        attempts=len(own),
        valid_attempts=sum(attempt.valid for attempt in own),
    )


def _required_api_key(request: RunRequest) -> str | None:
    variable = request.manifest.credentials.api_key_from
    key = _api_key(request)
    if variable and not key:
        message = f"{variable} is not set; it is required to run {request.manifest.title}"
        raise GuardError(message)
    return key


def _api_key(request: RunRequest) -> str | None:
    variable = request.manifest.credentials.api_key_from
    return request.environ.get(variable) or None if variable else None


def _describe_attempt(record: AttemptRecord) -> str:
    if not record.judged.valid:
        return f"not counted, {record.error or record.judged.invalid_reason}"
    return "valid"


def _read_snapshot(path: Path) -> dict[str, Any]:
    return snapshot_from_json(_read_json(path).get("locations") or {})


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _utc_now() -> datetime:
    return datetime.now(UTC)
