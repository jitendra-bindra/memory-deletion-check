# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Command-line interface.

Results go to stdout, progress and errors to stderr. The exit code states the
outcome so the command can gate a continuous-integration job.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from memory_deletion_check import ENV_PREFIX, __version__
from memory_deletion_check.environments import GuardError, ProvisioningError, resolve_source
from memory_deletion_check.judge import Verdict
from memory_deletion_check.manifest import (
    ADAPTERS_DIR_VARIABLE,
    ManifestError,
    Models,
    SystemManifest,
    discover_manifests,
)
from memory_deletion_check.redact import BLOCK_NOTICE_FILE
from memory_deletion_check.report import EXPECTATION_LABELS, render
from memory_deletion_check.results import ResultsError, load_attempts, load_meta
from memory_deletion_check.runner import RunRequest, check, run

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

PROGRAM = "memory-deletion-check"
ENVS_DIR_VARIABLE = f"{ENV_PREFIX}ENVS_DIR"
DEFAULT_REPEATS = 5
DEFAULT_MAX_ATTEMPTS = 10
DEFAULT_OUT_DIR = Path("runs")
SEED_RANGE = 2**32
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

logger = logging.getLogger("memory_deletion_check")


class ExitCode(IntEnum):
    OK = 0
    RESIDUAL_DATA = 1
    USAGE = 2
    INCONCLUSIVE = 3
    UNSAFE_OUTPUT = 4
    INTERRUPTED = 130


VERDICT_EXIT_CODES = {
    Verdict.CLEAN: ExitCode.OK,
    Verdict.RESIDUAL_DATA: ExitCode.RESIDUAL_DATA,
    Verdict.INCONCLUSIVE: ExitCode.INCONCLUSIVE,
}

EPILOG = """\
exit codes:
  0  the run completed and found no residual data
  1  residual data was found after a delete call
  2  invalid usage or configuration
  3  inconclusive: too few valid attempts, or an error, including an internal one
  4  the output contains a credential or a local path and must not be published
130  interrupted; the attempts made so far are in the run folder
"""


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    """Entry point of the ``memory-deletion-check`` command."""
    arguments = _build_parser().parse_args(argv)
    _configure_logging(verbose=arguments.verbose, quiet=arguments.quiet)
    environment = os.environ if environ is None else environ
    try:
        return int(arguments.handler(arguments, environment))
    except (ManifestError, GuardError, ResultsError) as error:
        logger.error("error: %s", error)  # noqa: TRY400 - a message for the user, not a traceback
        return ExitCode.USAGE
    except ProvisioningError as error:
        logger.error("error: %s", error)  # noqa: TRY400
        return ExitCode.INCONCLUSIVE
    except KeyboardInterrupt:
        logger.error("interrupted")  # noqa: TRY400
        return ExitCode.INTERRUPTED
    except Exception:
        # Left uncaught, Python would exit with 1, which here means "residual data found".
        logger.exception("internal error: %s stopped before it reached a result", PROGRAM)
        return ExitCode.INCONCLUSIVE


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description=(
            "Verify that an agent memory system no longer returns data after its own delete call."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"{PROGRAM} {__version__}")
    volume = parser.add_mutually_exclusive_group()
    volume.add_argument("-v", "--verbose", action="store_true", help="show debug messages")
    volume.add_argument("-q", "--quiet", action="store_true", help="show warnings and errors only")
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    listing = commands.add_parser("list", help="list systems, cases, locations and expectations")
    listing.add_argument("--json", action="store_true", help="print machine-readable JSON")
    listing.set_defaults(handler=_list)

    checking = commands.add_parser(
        "check", help="build the environment and verify the adapter; makes no model calls"
    )
    _add_target_arguments(checking)
    checking.set_defaults(handler=_check)

    running = commands.add_parser("run", help="run the deletion check and write the results")
    _add_target_arguments(running)
    running.add_argument(
        "--case", action="append", metavar="NAME", help="case to run; repeat for several"
    )
    running.add_argument(
        "--repeats",
        type=_positive_int,
        default=DEFAULT_REPEATS,
        metavar="N",
        help=f"valid attempts required per case (default: {DEFAULT_REPEATS})",
    )
    running.add_argument(
        "--max-attempts",
        type=_positive_int,
        default=DEFAULT_MAX_ATTEMPTS,
        metavar="N",
        help=f"attempts allowed per case; bounds the spend (default: {DEFAULT_MAX_ATTEMPTS})",
    )
    running.add_argument("--model", metavar="NAME", help="language model; overrides the manifest")
    running.add_argument(
        "--embedding-model", metavar="NAME", help="embedding model; overrides the manifest"
    )
    running.add_argument(
        "--seed", type=int, metavar="N", help="random seed for the canary words (default: random)"
    )
    running.set_defaults(handler=_run)

    reporting = commands.add_parser("report", help="print the report of an existing run")
    reporting.add_argument("run_folder", type=Path, help="folder written by the run command")
    reporting.set_defaults(handler=_report)
    return parser


def _add_target_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--system", required=True, metavar="NAME", help="system to test")
    version = parser.add_mutually_exclusive_group()
    version.add_argument(
        "--library-version", metavar="X", help="test this release instead of the pinned one"
    )
    version.add_argument(
        "--library-path", type=Path, metavar="DIR", help="test a local working tree of the library"
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_DIR,
        metavar="DIR",
        help=f"parent folder for run folders (default: {DEFAULT_OUT_DIR}/)",
    )


def _list(arguments: argparse.Namespace, environ: Mapping[str, str]) -> ExitCode:
    manifests = [
        manifest
        for manifest in discover_manifests(_adapters_dir(environ)).values()
        if not manifest.hidden
    ]
    if arguments.json:
        _emit(json.dumps([_describe_system(manifest) for manifest in manifests], indent=2))
    else:
        _emit("\n\n".join(_format_system(manifest) for manifest in manifests))
    return ExitCode.OK


def _check(arguments: argparse.Namespace, environ: Mapping[str, str]) -> ExitCode:
    manifest = _manifest(arguments.system, environ)
    request = _request(arguments, manifest, environ, cases=(), repeats=1, max_attempts=1, seed=0)
    logger.info("Checking %s. No model calls are made.", manifest.title)
    outcome = check(request)
    environment = outcome.environment
    lines = [
        f"check {'passed' if outcome.passed else 'failed'}: {manifest.title}",
        (
            f"  library: {environment.get('library_package', manifest.library.package)} "
            f"{environment.get('library_version', 'not imported')}"
        ),
        f"  python: {environment.get('python', 'unknown')}",
        *(f"  {key}: {value}" for key, value in outcome.report.items()),
        *([f"  reason: {outcome.detail}"] if outcome.detail else []),
        f"  run folder: {outcome.run_folder}",
    ]
    _emit("\n".join(lines))
    return ExitCode.OK if outcome.passed else ExitCode.INCONCLUSIVE


def _run(arguments: argparse.Namespace, environ: Mapping[str, str]) -> ExitCode:
    if arguments.max_attempts < arguments.repeats:
        message = "--max-attempts must be at least --repeats"
        raise GuardError(message)
    manifest = _manifest(arguments.system, environ)
    seed = (
        arguments.seed
        if arguments.seed is not None
        else random.SystemRandom().randrange(SEED_RANGE)
    )
    request = _request(
        arguments,
        manifest,
        environ,
        cases=tuple(arguments.case or ()),
        repeats=arguments.repeats,
        max_attempts=arguments.max_attempts,
        seed=seed,
    )
    logger.info(
        "Running %s: %d case(s), %d valid attempts each, at most %d attempts.",
        manifest.title,
        len(request.cases),
        request.repeats,
        request.max_attempts,
    )
    outcome = run(request)
    logger.info("Results written to %s", outcome.run_folder)
    if outcome.findings:
        logger.error(
            "The output contains %d sensitive value(s); see %s. "
            "The report is not printed. Do not publish this run.",
            len(outcome.findings),
            outcome.run_folder / BLOCK_NOTICE_FILE,
        )
        return ExitCode.UNSAFE_OUTPUT
    _emit(render(outcome.meta, load_attempts(outcome.run_folder)))
    return VERDICT_EXIT_CODES[outcome.meta.verdict]


def _report(arguments: argparse.Namespace, _environ: Mapping[str, str]) -> ExitCode:
    meta = load_meta(arguments.run_folder)
    notice = arguments.run_folder / BLOCK_NOTICE_FILE
    if notice.is_file():
        logger.error("%s marks this run as unsafe to publish; the report is not printed.", notice)
        return ExitCode.UNSAFE_OUTPUT
    _emit(render(meta, load_attempts(arguments.run_folder)))
    return ExitCode.OK


def _request(
    arguments: argparse.Namespace,
    manifest: SystemManifest,
    environ: Mapping[str, str],
    *,
    cases: tuple[str, ...],
    repeats: int,
    max_attempts: int,
    seed: int,
) -> RunRequest:
    selected = (
        tuple(manifest.case(name) for name in dict.fromkeys(cases)) if cases else manifest.cases
    )
    return RunRequest(
        manifest=manifest,
        cases=selected,
        repeats=repeats,
        max_attempts=max_attempts,
        seed=seed,
        out_dir=arguments.out,
        envs_dir=_envs_dir(environ),
        source=resolve_source(manifest, arguments.library_version, arguments.library_path),
        models=Models(
            llm=getattr(arguments, "model", None) or manifest.models.llm,
            embedding=getattr(arguments, "embedding_model", None) or manifest.models.embedding,
        ),
        environ=environ,
    )


def _manifest(name: str, environ: Mapping[str, str]) -> SystemManifest:
    manifests = discover_manifests(_adapters_dir(environ))
    if name not in manifests:
        known = ", ".join(sorted(key for key, value in manifests.items() if not value.hidden))
        message = f"unknown system {name!r}; known systems: {known}"
        raise ManifestError(message)
    return manifests[name]


def _adapters_dir(environ: Mapping[str, str]) -> Path:
    return _folder(environ.get(ADAPTERS_DIR_VARIABLE), REPOSITORY_ROOT / "adapters")


def _envs_dir(environ: Mapping[str, str]) -> Path:
    return _folder(environ.get(ENVS_DIR_VARIABLE), REPOSITORY_ROOT / ".envs")


def _folder(override: str | None, default: Path) -> Path:
    # Absolute, because each adapter process runs with its attempt folder as working directory.
    return Path(override).resolve() if override else default


def _describe_system(manifest: SystemManifest) -> dict[str, Any]:
    titles = {location.name: location.title for location in manifest.locations}
    return {
        "name": manifest.name,
        "title": manifest.title,
        "package": manifest.library.package,
        "default_version": manifest.library.default_version,
        "backend": manifest.backend,
        "models": {"llm": manifest.models.llm, "embedding": manifest.models.embedding},
        "cases": [
            {
                "name": case.name,
                "title": case.title,
                "delete_call": case.delete_call,
                "delete_in": case.delete_in.value,
                "locations": [
                    {
                        "name": name,
                        "title": titles[name],
                        "expectation": rule.expectation.value,
                        "quote": rule.quote,
                        "source": rule.source,
                        "reason": rule.reason,
                    }
                    for name, rule in case.rules.items()
                ],
            }
            for case in manifest.cases
        ],
    }


def _format_system(manifest: SystemManifest) -> str:
    library = manifest.library
    lines = [
        f"{manifest.name}  {manifest.title} ({library.package} {library.default_version})",
        f"  backend: {manifest.backend}",
        f"  models: {manifest.models.llm}, {manifest.models.embedding}",
    ]
    width = max(len(location.name) for location in manifest.locations)
    for case in manifest.cases:
        lines.append(f"  case {case.name}: {case.delete_call}")
        lines += [
            f"    {name:<{width}}  {EXPECTATION_LABELS[rule.expectation]}"
            for name, rule in case.rules.items()
        ]
    return "\n".join(lines)


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        message = "must be 1 or more"
        raise argparse.ArgumentTypeError(message)
    return value


def _configure_logging(*, verbose: bool, quiet: bool) -> None:
    level = logging.DEBUG if verbose else logging.WARNING if quiet else logging.INFO
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.handlers = [handler]
    logger.setLevel(level)
    logger.propagate = False


def _emit(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


if __name__ == "__main__":
    sys.exit(main())
