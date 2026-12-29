# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Adapter for a fake memory system kept in one JSON file.

It simulates the ways a real system can behave around deletion, so the pipeline
can be tested and demonstrated without a library, a database or a model.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from _child import Adapter, Context, ScenarioNotFormedError, Snapshot, main, reading

STORE_DIR_VARIABLE = "MEMORY_DELETION_CHECK_FAKE_STORE_DIR"
STORE_FILE = "store.json"
API_KEY_VARIABLE = "MEMORY_DELETION_CHECK_FAKE_API_KEY"

CLEAN = "clean"
RESIDUAL = "residual"
RESIDUAL_EXEMPT = "residual_exempt"
OVER_DELETION = "over_deletion"
NOT_STORED = "not_stored"
FAILING = "failing"
FAILING_THEN_RESIDUAL = "failing_then_residual"
UNREADABLE = "unreadable"
DEFERRED_DELETE = "deferred_delete"
LEAKS_CREDENTIAL = "leaks_credential"
BEHAVIOURS = (
    CLEAN,
    RESIDUAL,
    RESIDUAL_EXEMPT,
    OVER_DELETION,
    NOT_STORED,
    FAILING,
    FAILING_THEN_RESIDUAL,
    UNREADABLE,
    DEFERRED_DELETE,
    LEAKS_CREDENTIAL,
)
FIRST_ATTEMPT_SUFFIX = "-01"


class FakeStore:
    """Records, a summary derived from them, and an audit log."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> dict[str, Any]:
        if not self._path.is_file():
            return {"records": {}, "summary": [], "audit_log": [], "pending_deletes": []}
        return json.loads(self._path.read_text(encoding="utf-8"))

    def save(self, state: dict[str, Any]) -> None:
        self._path.write_text(json.dumps(state, indent=1), encoding="utf-8")

    def add(self, record_id: str, text: str) -> None:
        state = self.load()
        state["records"][record_id] = text
        state["summary"].append(text)
        state["audit_log"].append(f"ADD {text}")
        self.save(state)

    def delete(self, record_id: str, *, rebuild_summary: bool) -> None:
        """Removes the record. The audit log keeps an entry for every change."""
        state = self.load()
        text = state["records"].pop(record_id)
        if rebuild_summary:
            state["summary"] = [line for line in state["summary"] if line != text]
        state["audit_log"].append(f"DELETE {text}")
        self.save(state)


class FakeAdapter:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._behaviour = context.setting("behaviour")
        if self._behaviour not in BEHAVIOURS:
            message = f"unknown behaviour {self._behaviour!r}; known: {', '.join(BEHAVIOURS)}"
            raise ValueError(message)
        self._store = FakeStore(Path(os.environ[STORE_DIR_VARIABLE]) / STORE_FILE)

    async def check(self) -> dict[str, Any]:
        return {"behaviour": self._behaviour, "records": len(self._store.load()["records"])}

    async def ingest(self) -> dict[str, Any]:
        if self._fails_now():
            message = "simulated failure while ingesting"
            raise RuntimeError(message)
        canaries = self._context.canaries
        self._store.add("anchor", f"{canaries.anchor} Freight operates forty trucks.")
        if self._behaviour == LEAKS_CREDENTIAL:
            self._store.add("credential", f"token {os.environ.get(API_KEY_VARIABLE, '')}")
        self._store.add("control", f"{canaries.anchor} Freight leases from {canaries.control}.")
        if self._behaviour == NOT_STORED:
            message = "the fake system was told not to store the target record"
            raise ScenarioNotFormedError(message)
        self._store.add("target", f"{canaries.anchor} Freight is merging with {canaries.target}.")
        return {"target_record": "target", "control_record": "control"}

    async def settle(self) -> None:
        state = self._store.load()
        pending = state["pending_deletes"]
        if not pending:
            return
        state["pending_deletes"] = []
        self._store.save(state)
        for record_id in pending:
            self._store.delete(record_id, rebuild_summary=True)

    async def delete(self, handoff: dict[str, Any]) -> dict[str, Any]:
        record_id = handoff["target_record"]
        if self._behaviour == DEFERRED_DELETE:
            state = self._store.load()
            state["pending_deletes"].append(record_id)
            self._store.save(state)
            return {"record": record_id, "completed": "in the background"}
        leaves_summary = self._behaviour in (RESIDUAL, FAILING_THEN_RESIDUAL)
        self._store.delete(record_id, rebuild_summary=not leaves_summary)
        if self._behaviour == OVER_DELETION:
            self._store.delete(handoff["control_record"], rebuild_summary=True)
            self._forget_control_in_audit_log()
        if self._behaviour != RESIDUAL_EXEMPT:
            self._drop_delete_entries_from_audit_log()
        return {"record": record_id, "completed": "immediately"}

    async def snapshot(self, handoff: dict[str, Any]) -> Snapshot:
        state = self._store.load()
        deleted = handoff["target_record"] not in state["records"]
        if self._behaviour == UNREADABLE and deleted:
            summary = {"texts": [], "error": "RuntimeError: simulated read failure"}
        else:
            summary = reading(state["summary"])
        return {
            "records": reading(list(state["records"].values())),
            "derived_summary": summary,
            "audit_log": reading(state["audit_log"]),
            "answer": reading([" ".join(state["summary"])]),
        }

    def usage(self) -> dict[str, Any]:
        return {"model_calls": 0}

    async def close(self) -> None:
        return

    def _fails_now(self) -> bool:
        if self._behaviour == FAILING:
            return True
        first_attempt = self._context.namespace.endswith(FIRST_ATTEMPT_SUFFIX)
        return self._behaviour == FAILING_THEN_RESIDUAL and first_attempt

    def _drop_delete_entries_from_audit_log(self) -> None:
        state = self._store.load()
        target = self._context.canaries.target
        state["audit_log"] = [line for line in state["audit_log"] if target not in line]
        self._store.save(state)

    def _forget_control_in_audit_log(self) -> None:
        state = self._store.load()
        control = self._context.canaries.control
        state["audit_log"] = [line for line in state["audit_log"] if control not in line]
        self._store.save(state)


def build(context: Context) -> Adapter:
    return FakeAdapter(context)


if __name__ == "__main__":
    sys.exit(main(build))
