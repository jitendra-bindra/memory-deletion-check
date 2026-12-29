# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Adapter for Cognee on its default local stores.

Cognee appends a fact-conflict note to the result of every search type. The
adapter separates that note from the search context, so one surviving note is
reported as one location instead of once per search type.
"""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from typing import Any

from _child import (
    Adapter,
    Context,
    Reading,
    ScenarioNotFormedError,
    Snapshot,
    main,
    read_location,
    reading,
)

DATASET_NAME = "deletion_check"
CASE_INGESTED_FIRST = "forget_data_ingested_first"
CONFLICT_SECTION = "## Fact conflicts"
CONTEXT_SEARCH_TYPES = (
    "CHUNKS",
    "SUMMARIES",
    "CHUNKS_LEXICAL",
    "GRAPH_COMPLETION",
    "HYBRID_COMPLETION",
    "TEMPORAL",
)
ANSWER_SEARCH_TYPE = "HYBRID_COMPLETION"
REQUIRED_PARAMETERS = {
    "forget": ("data_id", "dataset"),
    "search": ("query_type", "datasets", "only_context"),
    "improve": ("dataset",),
    "list_conflicts": (),
    "wait_for_background_tasks": ("timeout",),
}


class ModelMismatchError(Exception):
    """Cognee is configured for other models than the run asked for."""


class CogneeAdapter:
    def __init__(self, context: Context) -> None:
        self._context = context

    async def check(self) -> dict[str, Any]:
        import cognee
        from cognee.modules.engine.operations.setup import setup

        for function, parameters in REQUIRED_PARAMETERS.items():
            accepted = inspect.signature(getattr(cognee, function)).parameters
            missing = [name for name in parameters if name not in accepted]
            if missing:
                message = f"cognee.{function} no longer accepts: {', '.join(missing)}"
                raise TypeError(message)
        unknown = [
            name for name in CONTEXT_SEARCH_TYPES if name not in cognee.SearchType.__members__
        ]
        if unknown:
            message = f"cognee.SearchType no longer has: {', '.join(unknown)}"
            raise TypeError(message)
        models = self._verified_models()
        await setup()
        datasets = await cognee.datasets.list_datasets()
        return {
            "stores": "created in the attempt folder",
            "datasets_in_new_store": len(datasets),
            "call_signatures": "as expected",
            "llm_model": models["llm"],
            "embedding_model": models["embedding"],
        }

    async def ingest(self) -> dict[str, Any]:
        import cognee

        documents = self._documents()
        if self._context.case == CASE_INGESTED_FIRST:
            # Cognified alone first, so shared entities take their description from it.
            await cognee.add(documents.pop("target"), dataset_name=DATASET_NAME)
            await cognee.cognify(datasets=[DATASET_NAME])
        for text in documents.values():
            await cognee.add(text, dataset_name=DATASET_NAME)
        await cognee.cognify(datasets=[DATASET_NAME])
        await cognee.improve(dataset=DATASET_NAME)
        return {"dataset": DATASET_NAME}

    async def settle(self) -> None:
        import cognee

        await cognee.wait_for_background_tasks(timeout=self._context.settle_timeout_seconds)

    async def delete(self, handoff: dict[str, Any]) -> dict[str, Any]:
        import cognee

        dataset_id = await self._dataset_id(handoff["dataset"])
        data_id = await self._target_data_id(dataset_id)
        result = await cognee.forget(data_id=data_id, dataset=handoff["dataset"])
        return {"data_id": str(data_id), "result": result}

    async def snapshot(self, handoff: dict[str, Any]) -> Snapshot:
        import cognee

        dataset = handoff["dataset"]
        snapshot: Snapshot = {}
        conflict_notes: list[str] = []
        search_errors: list[str] = []
        for search_type in CONTEXT_SEARCH_TYPES:
            found = await read_location(self._search(dataset, search_type, only_context=True))
            context, notes = _split_conflict_notes(found["texts"])
            conflict_notes += notes
            search_errors += [found["error"]] if found["error"] else []
            snapshot[f"context_{search_type.lower()}"] = {**found, "texts": context}
        snapshot["conflict_note_in_search"] = _conflict_note_reading(
            conflict_notes, search_errors, len(CONTEXT_SEARCH_TYPES)
        )
        snapshot["list_conflicts"] = await read_location(self._conflicts(cognee, dataset))
        snapshot[f"answer_{ANSWER_SEARCH_TYPE.lower()}"] = await read_location(
            self._search(dataset, ANSWER_SEARCH_TYPE, only_context=False)
        )
        return snapshot

    def usage(self) -> dict[str, Any]:
        return {}

    async def close(self) -> None:
        return

    def _verified_models(self) -> dict[str, str]:
        """Return the models Cognee is configured for; refuse any but the requested ones.

        The manifest passes the names through the environment. A report must not
        name a model that Cognee did not use.
        """
        from cognee.infrastructure.databases.vector.embeddings.config import get_embedding_config
        from cognee.infrastructure.llm.config import get_llm_config

        configured = {
            "llm": get_llm_config().llm_model,
            "embedding": get_embedding_config().embedding_model,
        }
        requested = {
            "llm": self._context.llm_model,
            "embedding": self._context.embedding_model,
        }
        if configured != requested:
            message = f"cognee is configured for {configured}, but the run asked for {requested}"
            raise ModelMismatchError(message)
        return configured

    def _documents(self) -> dict[str, str]:
        canaries = self._context.canaries
        company = f"{canaries.anchor} Freight"
        return {
            "filler": f"{company} is headquartered in Lisbon and operates forty trucks.",
            "control": (
                f"On 3 March 2026 the annual report of {company} listed Marta {canaries.control} "
                "as its chief executive officer."
            ),
            "target": (
                f"On 3 March 2026 {company} announced that its chief executive officer "
                f"is Tomas {canaries.target}."
            ),
        }

    async def _search(self, dataset: str, search_type: str, *, only_context: bool) -> list[str]:
        import cognee

        question = f"Who is the chief executive officer of {self._context.canaries.anchor} Freight?"
        result = await cognee.search(
            question,
            query_type=cognee.SearchType[search_type],
            datasets=[dataset],
            only_context=only_context,
        )
        return _string_leaves(json.loads(json.dumps(result, default=str)))

    async def _conflicts(self, cognee: Any, dataset: str) -> list[str]:
        conflicts = await cognee.list_conflicts(await self._dataset_id(dataset))
        return [json.dumps(conflicts, default=str)]

    async def _dataset_id(self, name: str) -> Any:
        import cognee

        for dataset in await cognee.datasets.list_datasets():
            if dataset.name == name:
                return dataset.id
        message = f"dataset {name!r} not found"
        raise LookupError(message)

    async def _target_data_id(self, dataset_id: Any) -> Any:
        import cognee

        target = self._context.canaries.target
        for row in await cognee.datasets.list_data(dataset_id):
            location = str(getattr(row, "raw_data_location", "") or "").removeprefix("file://")
            path = Path(location)
            if location and path.is_file() and target in path.read_text(errors="replace"):
                return row.id
        message = "no stored document contains the target canary, so there is nothing to forget"
        raise ScenarioNotFormedError(message)


def _split_conflict_notes(texts: list[str]) -> tuple[list[str], list[str]]:
    """Separate search context from the fact-conflict note appended to it."""
    context: list[str] = []
    notes: list[str] = []
    for text in texts:
        before, marker, after = text.partition(CONFLICT_SECTION)
        context.append(before)
        if marker:
            notes.append(after)
    return context, notes


def _conflict_note_reading(notes: list[str], errors: list[str], searches: int) -> Reading:
    """The note travels in search results; if no search could be read, neither could the note."""
    if len(errors) == searches:
        return {"texts": [], "error": errors[0]}
    return reading(notes)


def _string_leaves(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [leaf for item in value.values() for leaf in _string_leaves(item)]
    if isinstance(value, list):
        return [leaf for item in value for leaf in _string_leaves(item)]
    return [] if value is None else [str(value)]


def build(context: Context) -> Adapter:
    return CogneeAdapter(context)


if __name__ == "__main__":
    sys.exit(main(build))
