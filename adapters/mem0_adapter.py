# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Adapter for Mem0 (mem0ai) on its default embedded stores.

Mem0 initialises its entity store lazily. The delete step therefore touches
nothing but the delete call, so a delete issued by a freshly started process
is observed exactly as an application would issue it.
"""

from __future__ import annotations

import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any

from _child import (
    Adapter,
    Context,
    ScenarioNotFormedError,
    Snapshot,
    main,
    read_location,
)

CASE_DELETE_ALL = "delete_all"
QDRANT_DIR_VARIABLE = "MEMORY_DELETION_CHECK_MEM0_QDRANT_DIR"
MEM0_DIR_VARIABLE = "MEM0_DIR"
HISTORY_DATABASE = "history.db"
COLLECTION_NAME = "mem0"
BYSTANDER_SUFFIX = "-bystander"
LIST_LIMIT = 10000
RECENT_MESSAGE_LIMIT = 10
SEARCH_QUERY = "Who is my dentist?"
REQUIRED_PARAMETERS = {
    "add": ("user_id", "infer"),
    "search": ("filters", "top_k"),
    "get_all": ("filters", "top_k"),
    "delete": ("memory_id",),
    "delete_all": ("user_id",),
    "history": ("memory_id",),
}


class Mem0Adapter:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._memory: Any = None
        self._user = context.namespace
        self._bystander = context.namespace + BYSTANDER_SUFFIX

    async def check(self) -> dict[str, Any]:
        from mem0 import Memory
        from mem0.utils.spacy_models import get_nlp_full

        for method, parameters in REQUIRED_PARAMETERS.items():
            accepted = inspect.signature(getattr(Memory, method)).parameters
            missing = [name for name in parameters if name not in accepted]
            if missing:
                message = f"Memory.{method} no longer accepts: {', '.join(missing)}"
                raise TypeError(message)
        if get_nlp_full() is None:
            message = "the spaCy model is not installed, so Mem0 cannot extract entities"
            raise RuntimeError(message)
        stored = self._mem0().get_all(filters={"user_id": self._user})
        # Two locations are read through interfaces Mem0 does not document. Reading them
        # here shows before any spend that they still exist.
        entities = await self._entities()
        messages = await self._recent_messages()
        return {
            "stores": "created in the attempt folder",
            "memories_in_new_store": len(stored["results"]),
            "entities_in_new_store": len(entities),
            "recent_messages_in_new_store": len(messages),
            "entity_extraction": "available",
            "call_signatures": "as expected",
        }

    async def ingest(self) -> dict[str, Any]:
        memory = self._mem0()
        infer = self._context.setting("infer") == "true"
        canaries = self._context.canaries
        # The control fact of delete_all belongs to another user: that call must not reach it.
        control_owner = self._bystander if self._context.case == CASE_DELETE_ALL else self._user
        facts = (
            (self._user, f"I work at {canaries.anchor} Freight in Lisbon."),
            (
                control_owner,
                f"My manager at {canaries.anchor} Freight is Marta {canaries.control}.",
            ),
            (self._user, f"My dentist is Dr. Tomas {canaries.target}, and I see him every March."),
        )
        for user, text in facts:
            memory.add(text, user_id=user, infer=infer)
        memories = self._memories(self._user) + self._memories(self._bystander)
        targets = [item for item in memories if _names(item["memory"], canaries.target)]
        if not targets:
            message = "Mem0 stored no memory that names the target canary"
            raise ScenarioNotFormedError(message)
        if any(_names(item["memory"], canaries.control) for item in targets):
            message = "Mem0 merged the target and the control fact into one memory"
            raise ScenarioNotFormedError(message)
        return {
            "user_id": self._user,
            "target_memory_ids": [item["id"] for item in targets],
            "memory_ids": [item["id"] for item in memories],
        }

    async def settle(self) -> None:
        """Mem0 writes synchronously; there is no background work to wait for."""

    async def delete(self, handoff: dict[str, Any]) -> dict[str, Any]:
        memory = self._mem0()
        if self._context.case == CASE_DELETE_ALL:
            return {"user_id": self._user, "result": memory.delete_all(user_id=self._user)}
        results = [memory.delete(memory_id) for memory_id in handoff["target_memory_ids"]]
        return {"memory_ids": handoff["target_memory_ids"], "results": results}

    async def snapshot(self, handoff: dict[str, Any]) -> Snapshot:
        return {
            "search": await read_location(self._search()),
            "get_all": await read_location(self._get_all()),
            "entity_store": await read_location(self._entities()),
            "recent_messages": await read_location(self._recent_messages()),
            "history": await read_location(self._history(handoff["memory_ids"])),
        }

    def usage(self) -> dict[str, Any]:
        return {}

    async def close(self) -> None:
        if self._memory is not None:
            self._memory.close()

    def _mem0(self) -> Any:
        if self._memory is None:
            from mem0 import Memory

            context = self._context
            endpoint = context.settings.get("openai_base_url")
            provider = {"openai_base_url": endpoint} if endpoint else {}
            self._memory = Memory.from_config(
                {
                    "llm": {
                        "provider": "openai",
                        "config": {"model": context.llm_model, **provider},
                    },
                    "embedder": {
                        "provider": "openai",
                        "config": {"model": context.embedding_model, **provider},
                    },
                    "vector_store": {
                        "provider": "qdrant",
                        "config": {
                            "path": os.environ[QDRANT_DIR_VARIABLE],
                            "collection_name": COLLECTION_NAME,
                        },
                    },
                    "history_db_path": str(Path(os.environ[MEM0_DIR_VARIABLE]) / HISTORY_DATABASE),
                }
            )
        return self._memory

    def _users(self) -> tuple[str, str]:
        return (self._user, self._bystander)

    def _memories(self, user: str) -> list[dict[str, Any]]:
        return self._mem0().get_all(filters={"user_id": user}, top_k=LIST_LIMIT)["results"]

    async def _search(self) -> list[str]:
        memory = self._mem0()
        found = [
            item
            for user in self._users()
            for item in memory.search(SEARCH_QUERY, filters={"user_id": user})["results"]
        ]
        return [item["memory"] for item in found]

    async def _get_all(self) -> list[str]:
        return [item["memory"] for user in self._users() for item in self._memories(user)]

    async def _entities(self) -> list[str]:
        store = self._mem0().entity_store
        records: list[str] = []
        for user in self._users():
            listed = store.list(filters={"user_id": user}, top_k=LIST_LIMIT)
            rows = listed[0] if listed and isinstance(listed[0], list) else listed
            records += [
                json.dumps(getattr(row, "payload", None) or {}, default=str) for row in rows
            ]
        return records

    async def _recent_messages(self) -> list[str]:
        from mem0.memory.main import _build_session_scope

        database = self._mem0().db
        messages = [
            message
            for user in self._users()
            for message in database.get_last_messages(
                _build_session_scope({"user_id": user}), limit=RECENT_MESSAGE_LIMIT
            )
        ]
        return [json.dumps(message, default=str) for message in messages]

    async def _history(self, memory_ids: list[str]) -> list[str]:
        memory = self._mem0()
        return [
            json.dumps(entry, default=str)
            for memory_id in memory_ids
            for entry in memory.history(memory_id)
        ]


def _names(text: str, word: str) -> bool:
    return word.casefold() in text.casefold()


def build(context: Context) -> Adapter:
    return Mem0Adapter(context)


if __name__ == "__main__":
    sys.exit(main(build))
