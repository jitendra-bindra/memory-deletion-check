# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""System manifests.

A manifest (``adapters/<system>.toml``) is the static description of one memory
system: which library to install, which delete calls are tested, which locations
are read afterwards, and what each delete call is expected to do to each location.
It can be read without installing the library.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NoReturn

if TYPE_CHECKING:
    from collections.abc import Mapping

SUPPORTED_SCHEMA = 1
MANIFEST_SUFFIX = ".toml"
HIDDEN_PREFIX = "_"
ADAPTERS_DIR_VARIABLE = "MEMORY_DELETION_CHECK_ADAPTERS_DIR"
BOOLEAN_VALUES = ("true", "false")

# A misspelt key would otherwise be ignored and its default used in silence.
MANIFEST_KEYS = frozenset(
    {
        "schema",
        "system",
        "library",
        "models",
        "credentials",
        "child_environment",
        "limits",
        "setting",
        "location",
        "case",
    }
)
SYSTEM_KEYS = frozenset({"name", "title", "homepage", "backend", "adapter"})
LIBRARY_KEYS = frozenset(
    {
        "package",
        "extras",
        "import_name",
        "default_version",
        "python",
        "provision",
        "lock",
        "extra_requirements",
    }
)
MODELS_KEYS = frozenset({"llm", "embedding"})
CREDENTIALS_KEYS = frozenset({"api_key_from", "api_key_as"})
CHILD_ENVIRONMENT_KEYS = frozenset({"static", "folders", "models"})
SETTING_KEYS = frozenset({"name", "env", "kind", "default", "required", "description"})
LIMITS_KEYS = frozenset({"process_timeout_seconds", "settle_timeout_seconds"})
LOCATION_KEYS = frozenset({"name", "title", "default_expectation"})
CASE_KEYS = frozenset(
    {"name", "title", "delete_call", "delete_in", "doc_quote", "doc_source", "rules"}
)
RULE_KEYS = frozenset({"expectation", "quote", "source", "reason"})


class ManifestError(ValueError):
    """A manifest is missing, malformed or inconsistent."""


class Expectation(StrEnum):
    """What a delete call is expected to do to a location."""

    DOCUMENTED_REMOVAL = "documented_removal"
    UNDOCUMENTED = "undocumented"
    DOCUMENTED_RETENTION = "documented_retention"
    OUT_OF_SCOPE = "out_of_scope"
    INFORMATIONAL = "informational"

    @property
    def decisive(self) -> bool:
        """Whether residual data in such a location decides the verdict."""
        return self in (Expectation.DOCUMENTED_REMOVAL, Expectation.UNDOCUMENTED)


class DeleteProcess(StrEnum):
    """Whether the delete call runs in the process that ingested the data or in a new one."""

    SAME_PROCESS = "same_process"
    NEW_PROCESS = "new_process"


class Provision(StrEnum):
    """How the interpreter that runs an adapter is obtained."""

    UV = "uv"
    HOST = "host"


class ModelRole(StrEnum):
    LLM = "llm"
    EMBEDDING = "embedding"


class SettingKind(StrEnum):
    PLAIN = "plain"
    SECRET = "secret"  # noqa: S105 - a kind of setting, not a credential
    LOOPBACK_URI = "loopback_uri"
    BOOLEAN = "boolean"


@dataclass(frozen=True)
class LocationRule:
    """The expectation for one location under one case, with its justification."""

    expectation: Expectation
    quote: str | None = None
    source: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Location:
    name: str
    title: str
    default_expectation: Expectation


@dataclass(frozen=True)
class Case:
    name: str
    title: str
    delete_call: str
    delete_in: DeleteProcess
    doc_quote: str | None
    doc_source: str | None
    rules: Mapping[str, LocationRule]


@dataclass(frozen=True)
class Library:
    package: str
    extras: tuple[str, ...]
    import_name: str
    default_version: str
    python: str
    provision: Provision
    lock: Path | None
    extra_requirements: tuple[str, ...]

    def requirement(self, version: str) -> str:
        extras = f"[{','.join(self.extras)}]" if self.extras else ""
        return f"{self.package}{extras}=={version}"


@dataclass(frozen=True)
class Models:
    llm: str
    embedding: str

    def named(self, role: ModelRole) -> str:
        return self.llm if role is ModelRole.LLM else self.embedding


@dataclass(frozen=True)
class Credentials:
    api_key_from: str | None
    api_key_as: tuple[str, ...]


@dataclass(frozen=True)
class Setting:
    """A value the adapter needs from the caller's environment."""

    name: str
    env: str
    kind: SettingKind
    default: str | None
    required: bool
    description: str


@dataclass(frozen=True)
class ChildEnvironment:
    """Environment variables given to the adapter process.

    ``static`` values are passed as written. ``folders`` values are folder names
    created inside the attempt folder; the variable receives the absolute path.
    ``models`` values name a model role; the variable receives the name of the
    model the run uses in that role.
    """

    static: Mapping[str, str]
    folders: Mapping[str, str]
    models: Mapping[str, ModelRole]


@dataclass(frozen=True)
class Limits:
    process_timeout_seconds: int
    settle_timeout_seconds: int


@dataclass(frozen=True)
class SystemManifest:
    name: str
    title: str
    homepage: str
    backend: str
    adapter: Path
    library: Library
    models: Models
    credentials: Credentials
    child_environment: ChildEnvironment
    settings: tuple[Setting, ...]
    limits: Limits
    locations: tuple[Location, ...]
    cases: tuple[Case, ...]

    @property
    def hidden(self) -> bool:
        return self.name.startswith(HIDDEN_PREFIX)

    def case(self, name: str) -> Case:
        for case in self.cases:
            if case.name == name:
                return case
        known = ", ".join(case.name for case in self.cases)
        message = f"system {self.name!r} has no case {name!r}; known cases: {known}"
        raise ManifestError(message)


def load_manifest(path: Path) -> SystemManifest:
    """Read and validate one manifest file."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        message = f"manifest not found: {path}"
        raise ManifestError(message) from error
    except tomllib.TOMLDecodeError as error:
        message = f"{path.name}: not valid TOML: {error}"
        raise ManifestError(message) from error
    return _Parser(path).parse(data)


def discover_manifests(adapters_dir: Path) -> dict[str, SystemManifest]:
    """Load every manifest in ``adapters_dir``, keyed by system name."""
    if not adapters_dir.is_dir():
        message = (
            f"adapters folder not found: {adapters_dir}. "
            f"Run the tool from a clone of the repository, or set {ADAPTERS_DIR_VARIABLE}."
        )
        raise ManifestError(message)
    manifests = [load_manifest(path) for path in sorted(adapters_dir.glob(f"*{MANIFEST_SUFFIX}"))]
    return {manifest.name: manifest for manifest in manifests}


class _Parser:
    """Turns the parsed TOML of one file into a validated manifest."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def parse(self, data: dict[str, Any]) -> SystemManifest:
        schema = data.get("schema")
        if schema != SUPPORTED_SCHEMA:
            self._fail(f"schema is {schema!r}; this version reads schema {SUPPORTED_SCHEMA}")
        self._known(data, MANIFEST_KEYS, "the manifest")
        system = self._table(data, "system")
        self._known(system, SYSTEM_KEYS, "[system]")
        name = self._string(system, "name", where="system.")
        if name != self._path.stem:
            self._fail(f"system.name {name!r} must match the file name {self._path.stem!r}")
        adapter = self._path.parent / self._string(system, "adapter", where="system.")
        if not adapter.is_file():
            self._fail(f"adapter script not found: {adapter.name}")
        locations = tuple(self._location(item) for item in self._tables(data, "location"))
        if not locations:
            self._fail("at least one [[location]] is required")
        cases = tuple(self._case(item, locations) for item in self._tables(data, "case"))
        if not cases:
            self._fail("at least one [[case]] is required")
        self._unique([location.name for location in locations], "location")
        self._unique([case.name for case in cases], "case")
        return SystemManifest(
            name=name,
            title=self._string(system, "title", where="system."),
            homepage=self._string(system, "homepage", where="system."),
            backend=self._string(system, "backend", where="system."),
            adapter=adapter,
            library=self._library(self._table(data, "library")),
            models=self._models(self._table(data, "models")),
            credentials=self._credentials(self._optional_table(data, "credentials")),
            child_environment=self._child_environment(
                self._optional_table(data, "child_environment")
            ),
            settings=tuple(self._setting(item) for item in self._tables(data, "setting")),
            limits=self._limits(self._table(data, "limits")),
            locations=locations,
            cases=cases,
        )

    def _library(self, table: dict[str, Any]) -> Library:
        self._known(table, LIBRARY_KEYS, "[library]")
        provision = self._enum(Provision, table, "provision", where="library.")
        lock_name = table.get("lock")
        lock = self._path.parent / lock_name if isinstance(lock_name, str) else None
        if provision is Provision.UV and lock is None:
            self._fail("library.lock is required when library.provision is 'uv'")
        return Library(
            package=self._string(table, "package", where="library."),
            extras=self._strings(table, "extras", where="library."),
            import_name=self._string(table, "import_name", where="library."),
            default_version=self._string(table, "default_version", where="library."),
            python=self._string(table, "python", where="library."),
            provision=provision,
            lock=lock,
            extra_requirements=self._strings(table, "extra_requirements", where="library."),
        )

    def _models(self, table: dict[str, Any]) -> Models:
        self._known(table, MODELS_KEYS, "[models]")
        return Models(
            llm=self._string(table, "llm", where="models."),
            embedding=self._string(table, "embedding", where="models."),
        )

    def _credentials(self, table: dict[str, Any]) -> Credentials:
        self._known(table, CREDENTIALS_KEYS, "[credentials]")
        source = table.get("api_key_from")
        targets = self._strings(table, "api_key_as", where="credentials.")
        if source is not None and not isinstance(source, str):
            self._fail("credentials.api_key_from must be a string")
        if bool(source) != bool(targets):
            self._fail("credentials.api_key_from and credentials.api_key_as go together")
        return Credentials(api_key_from=source or None, api_key_as=targets)

    def _child_environment(self, table: dict[str, Any]) -> ChildEnvironment:
        self._known(table, CHILD_ENVIRONMENT_KEYS, "[child_environment]")
        static = self._string_map(table.get("static", {}), "child_environment.static")
        folders = self._string_map(table.get("folders", {}), "child_environment.folders")
        for variable, folder in folders.items():
            relative = Path(folder)
            if relative.is_absolute() or ".." in relative.parts or not relative.parts:
                self._fail(
                    f"child_environment.folders.{variable} must be a folder name inside the "
                    f"attempt folder, got {folder!r}"
                )
        roles = dict(self._string_map(table.get("models", {}), "child_environment.models"))
        models = {
            variable: self._enum(ModelRole, roles, variable, where="child_environment.models.")
            for variable in roles
        }
        return ChildEnvironment(static=static, folders=folders, models=MappingProxyType(models))

    def _setting(self, table: dict[str, Any]) -> Setting:
        name = self._string(table, "name", where="setting.")
        self._known(table, SETTING_KEYS, f"setting {name!r}")
        default = table.get("default")
        if default is not None and not isinstance(default, str):
            self._fail(f"setting {name!r}: default must be a string")
        kind = self._enum(SettingKind, table, "kind", where="setting.")
        if kind is SettingKind.SECRET and default is not None:
            self._fail(f"setting {name!r}: a secret cannot have a default in the manifest")
        if kind is SettingKind.BOOLEAN and default is not None and default not in BOOLEAN_VALUES:
            self._fail(f"setting {name!r}: the default of a boolean must be 'true' or 'false'")
        required = table.get("required", False)
        if not isinstance(required, bool):
            self._fail(f"setting {name!r}: required must be true or false, without quotes")
        return Setting(
            name=name,
            env=self._string(table, "env", where="setting."),
            kind=kind,
            default=default,
            required=required,
            description=self._string(table, "description", where="setting."),
        )

    def _limits(self, table: dict[str, Any]) -> Limits:
        self._known(table, LIMITS_KEYS, "[limits]")
        return Limits(
            process_timeout_seconds=self._positive_int(
                table, "process_timeout_seconds", where="limits."
            ),
            settle_timeout_seconds=self._positive_int(
                table, "settle_timeout_seconds", where="limits."
            ),
        )

    def _location(self, table: dict[str, Any]) -> Location:
        self._known(table, LOCATION_KEYS, "[[location]]")
        default = (
            self._enum(Expectation, table, "default_expectation", where="location.")
            if "default_expectation" in table
            else Expectation.UNDOCUMENTED
        )
        if default not in (Expectation.UNDOCUMENTED, Expectation.INFORMATIONAL):
            self._fail(
                "location.default_expectation may only be 'undocumented' or 'informational'; "
                "other expectations belong to a case rule with its justification"
            )
        return Location(
            name=self._string(table, "name", where="location."),
            title=self._string(table, "title", where="location."),
            default_expectation=default,
        )

    def _case(self, table: dict[str, Any], locations: tuple[Location, ...]) -> Case:
        name = self._string(table, "name", where="case.")
        self._known(table, CASE_KEYS, f"case {name!r}")
        doc_quote = self._optional_string(table, "doc_quote")
        doc_source = self._optional_string(table, "doc_source")
        raw_rules = table.get("rules", {})
        if not isinstance(raw_rules, dict):
            self._fail(f"case {name!r}: rules must be a table")
        known = {location.name for location in locations}
        unknown = sorted(set(raw_rules) - known)
        if unknown:
            self._fail(f"case {name!r}: rules name unknown locations: {', '.join(unknown)}")
        rules = {
            location.name: self._rule(
                name, location, raw_rules.get(location.name), doc_quote, doc_source
            )
            for location in locations
        }
        return Case(
            name=name,
            title=self._string(table, "title", where="case."),
            delete_call=self._string(table, "delete_call", where="case."),
            delete_in=(
                self._enum(DeleteProcess, table, "delete_in", where="case.")
                if "delete_in" in table
                else DeleteProcess.SAME_PROCESS
            ),
            doc_quote=doc_quote,
            doc_source=doc_source,
            rules=MappingProxyType(rules),
        )

    def _rule(
        self,
        case: str,
        location: Location,
        table: dict[str, Any] | None,
        doc_quote: str | None,
        doc_source: str | None,
    ) -> LocationRule:
        if table is None:
            return LocationRule(expectation=location.default_expectation)
        where = f"case {case!r}, location {location.name!r}"
        if not isinstance(table, dict):
            self._fail(f"{where}: the rule must be a table")
        self._known(table, RULE_KEYS, where)
        expectation = self._enum(Expectation, table, "expectation", where=f"{where}: ")
        quote = self._optional_string(table, "quote") or doc_quote
        source = self._optional_string(table, "source") or doc_source
        reason = self._optional_string(table, "reason")
        needs_quote = expectation in (
            Expectation.DOCUMENTED_REMOVAL,
            Expectation.DOCUMENTED_RETENTION,
        )
        if needs_quote and not (quote and source):
            self._fail(f"{where}: {expectation.value} needs a quote and its source")
        if expectation is Expectation.OUT_OF_SCOPE and not reason:
            self._fail(f"{where}: out_of_scope needs a reason")
        return LocationRule(expectation=expectation, quote=quote, source=source, reason=reason)

    def _table(self, data: dict[str, Any], key: str) -> dict[str, Any]:
        value = data.get(key)
        if not isinstance(value, dict):
            self._fail(f"[{key}] table is required")
        return value

    def _optional_table(self, data: dict[str, Any], key: str) -> dict[str, Any]:
        value = data.get(key, {})
        if not isinstance(value, dict):
            self._fail(f"[{key}] must be a table")
        return value

    def _known(self, table: dict[str, Any], allowed: frozenset[str], where: str) -> None:
        unknown = sorted(set(table) - allowed)
        if unknown:
            self._fail(
                f"{where} has unknown keys: {', '.join(unknown)}; "
                f"allowed: {', '.join(sorted(allowed))}"
            )

    def _tables(self, data: dict[str, Any], key: str) -> list[dict[str, Any]]:
        value = data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            self._fail(f"[[{key}]] must be an array of tables")
        return value

    def _string(self, table: dict[str, Any], key: str, *, where: str) -> str:
        value = table.get(key)
        if not isinstance(value, str) or not value.strip():
            self._fail(f"{where}{key} is required and must be a non-empty string")
        return value

    def _optional_string(self, table: dict[str, Any], key: str) -> str | None:
        value = table.get(key)
        if value is None:
            return None
        if not isinstance(value, str):
            self._fail(f"{key} must be a string")
        return value.strip() or None

    def _strings(self, table: dict[str, Any], key: str, *, where: str) -> tuple[str, ...]:
        value = table.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            self._fail(f"{where}{key} must be a list of strings")
        return tuple(value)

    def _string_map(self, value: object, name: str) -> Mapping[str, str]:
        if not isinstance(value, dict) or not all(
            isinstance(key, str) and isinstance(item, str) for key, item in value.items()
        ):
            self._fail(f"[{name}] must map names to strings")
        return MappingProxyType(dict(value))

    def _positive_int(self, table: dict[str, Any], key: str, *, where: str) -> int:
        value = table.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            self._fail(f"{where}{key} must be a positive integer")
        return value

    def _enum[E: StrEnum](self, enum: type[E], table: dict[str, Any], key: str, *, where: str) -> E:
        raw = self._string(table, key, where=where)
        try:
            return enum(raw)
        except ValueError:
            allowed = ", ".join(member.value for member in enum)
            self._fail(f"{where}{key} is {raw!r}; allowed: {allowed}")

    def _unique(self, names: list[str], kind: str) -> None:
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            self._fail(f"duplicate {kind} names: {', '.join(duplicates)}")

    def _fail(self, message: str) -> NoReturn:
        full = f"{self._path.name}: {message}"
        raise ManifestError(full)
