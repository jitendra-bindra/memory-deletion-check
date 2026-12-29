# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Adapter-side behaviour that can be verified without installing a tested library."""

import asyncio
import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from conftest import ADAPTERS_DIR


@pytest.fixture
def adapters_on_path(monkeypatch):
    monkeypatch.syspath_prepend(str(ADAPTERS_DIR))


@pytest.mark.usefixtures("adapters_on_path")
def test_a_result_file_has_local_paths_replaced_and_is_never_rewritten(tmp_path):
    child = importlib.import_module("_child")
    payload = {"store": f"{tmp_path}/data/store.db"}

    child._write_json(tmp_path, "before.json", payload)  # noqa: SLF001 - the file contract

    assert json.loads((tmp_path / "before.json").read_text()) == {
        "store": "<attempt>/data/store.db"
    }
    with pytest.raises(FileExistsError):
        child._write_json(tmp_path, "before.json", payload)  # noqa: SLF001


@pytest.mark.usefixtures("adapters_on_path")
def test_a_failed_read_is_recorded_for_that_location_only():
    child = importlib.import_module("_child")

    async def failing():
        message = "store busy"
        raise TimeoutError(message)

    async def working():
        return ["text"]

    assert asyncio.run(child.read_location(failing())) == {
        "texts": [],
        "error": "TimeoutError: store busy",
    }
    assert asyncio.run(child.read_location(working())) == {"texts": ["text"], "error": None}


@pytest.mark.usefixtures("adapters_on_path")
def test_the_cognee_adapter_reports_a_conflict_note_once_not_per_search_type():
    adapter = importlib.import_module("cognee_adapter")
    texts = [
        (
            "Marta Nesadopef is the chief executive.\n\n"
            "## Fact conflicts\n- Tomas Lafapufag also held it"
        ),
        "No conflict in this chunk.",
    ]

    context, notes = adapter._split_conflict_notes(texts)  # noqa: SLF001

    assert context == ["Marta Nesadopef is the chief executive.\n\n", "No conflict in this chunk."]
    assert notes == ["\n- Tomas Lafapufag also held it"]
    assert adapter._string_leaves({"a": ["x", {"b": "y"}], "c": None, "d": 3}) == ["x", "y", "3"]  # noqa: SLF001


@pytest.mark.usefixtures("adapters_on_path")
def test_the_cognee_conflict_note_is_unreadable_only_when_every_search_failed():
    adapter = importlib.import_module("cognee_adapter")
    read = adapter._conflict_note_reading  # noqa: SLF001

    assert read([], ["TimeoutError: a", "TimeoutError: b"], 2) == {
        "texts": [],
        "error": "TimeoutError: a",
    }
    assert read(["- a note"], ["TimeoutError: a"], 2) == {"texts": ["- a note"], "error": None}
    assert read([], [], 2) == {"texts": [], "error": None}


@pytest.fixture
def cognee_configured_for(monkeypatch):
    """Stand-ins for the two Cognee modules that report the configured models."""

    def install(llm: str, embedding: str) -> None:
        modules = {
            "cognee.infrastructure.llm.config": ("get_llm_config", "llm_model", llm),
            "cognee.infrastructure.databases.vector.embeddings.config": (
                "get_embedding_config",
                "embedding_model",
                embedding,
            ),
        }
        for name, (function, attribute, value) in modules.items():
            module = ModuleType(name)
            config = type("Config", (), {attribute: value})()
            setattr(module, function, lambda config=config: config)
            monkeypatch.setitem(sys.modules, name, module)
            parent = name
            while "." in parent:
                parent = parent.rpartition(".")[0]
                if parent not in sys.modules:
                    monkeypatch.setitem(sys.modules, parent, ModuleType(parent))

    return install


def cognee_adapter_asked_for(llm: str, embedding: str):
    child = importlib.import_module("_child")
    adapter = importlib.import_module("cognee_adapter")
    context = child.Context(
        system="cognee",
        case="forget_data",
        namespace="ns",
        namespace_prefix="ns",
        canaries=child.Canaries("anchor", "target", "control", "absent"),
        llm_model=llm,
        embedding_model=embedding,
        library_package="cognee",
        library_import="cognee",
        library_version=None,
        settle_timeout_seconds=1,
        folder=Path(),
        settings={},
        secret_env={},
    )
    return adapter, adapter.CogneeAdapter(context)


@pytest.mark.usefixtures("adapters_on_path")
def test_the_cognee_adapter_refuses_to_run_on_a_model_other_than_the_requested_one(
    cognee_configured_for, monkeypatch
):
    monkeypatch.delenv("LLM_MODEL", raising=False)
    cognee_configured_for("openai/library-default", "openai/embedder")
    module, adapter = cognee_adapter_asked_for("openai/chosen", "openai/embedder")

    with pytest.raises(module.ModelMismatchError, match="openai/library-default"):
        adapter._verified_models()  # noqa: SLF001

    assert "LLM_MODEL" not in os.environ


@pytest.mark.usefixtures("adapters_on_path")
def test_the_cognee_adapter_reports_the_models_it_is_configured_for(cognee_configured_for):
    cognee_configured_for("openai/chosen", "openai/embedder")
    _, adapter = cognee_adapter_asked_for("openai/chosen", "openai/embedder")

    assert adapter._verified_models() == {  # noqa: SLF001
        "llm": "openai/chosen",
        "embedding": "openai/embedder",
    }


def test_an_adapter_named_like_its_library_is_refused_instead_of_importing_itself(tmp_path):
    shutil.copy(ADAPTERS_DIR / "_child.py", tmp_path)
    (tmp_path / "shadowed_library.py").write_text(
        "import sys\n"
        "from _child import LibraryMismatchError, _library_location\n"
        "try:\n"
        "    _library_location('shadowed_library')\n"
        "except LibraryMismatchError as error:\n"
        "    sys.exit(f'refused: {error}')\n"
    )

    completed = subprocess.run(
        [sys.executable, str(tmp_path / "shadowed_library.py")],
        capture_output=True,
        text=True,
        check=False,
    )

    assert "refused: import shadowed_library resolved to shadowed_library.py" in completed.stderr
