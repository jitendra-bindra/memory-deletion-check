# What each delete call is documented to do

The verdict of a case depends on what its delete call is expected to remove. This page
records the basis for every expectation that is not the default. The same text lives in
the manifests under `adapters/` and is printed in each report; `memory-deletion-check
list --json` returns it in machine-readable form.

Quotes are taken from the docstrings of the pinned library version, as installed from
the package index. Hosted documentation was not used as a source. If a later release
changes a docstring, update the manifest, this page and the pinned version together.

A location that is not listed for a case has the default expectation `undocumented`:
the documentation does not say what happens to it, and residual data there decides the
verdict.

## Graphiti (`graphiti-core` 0.32.1)

### `edge_delete`: `EntityEdge.delete(driver)`

The method has no docstring in this release.

| Location | Expectation | Basis |
|---|---|---|
| `target_entity`, `search_target_entity` | out of scope | The call deletes one fact (edge). The entity node the fact pointed at is a separate object. |
| `episode_content`, `search_episode_content` | out of scope | The call deletes one fact (edge). The source episode is a separate object and was not deleted. |

### `remove_episode`: `Graphiti.remove_episode(episode_uuid, group_id=...)`

> Remove an episode and its related nodes and edges.

Source: `graphiti_core/graphiti.py`, `Graphiti.remove_episode` docstring.

| Location | Expectation | Basis |
|---|---|---|
| `episode_content`, `search_episode_content` | documented removal | The episode itself |
| `edge_fact`, `search_edge_fact` | documented removal | "its related ... edges" |
| `target_entity`, `search_target_entity` | documented removal | "its related nodes"; the node is mentioned by the removed episode only |

Summaries and attributes of other entities and community summaries are `undocumented`.
They are derived from the episode but are properties of nodes that remain.

## Cognee (`cognee` 1.6.15)

### `forget_data` and `forget_data_ingested_first`: `cognee.forget(data_id=..., dataset=...)`

> Cognee removes what was derived from the target with it: graph nodes/edges, vector
> embeddings, session memory that would keep replaying the removed content

Source: `cognee/api/v1/forget/forget.py`, `forget` docstring.

| Location | Expectation | Basis |
|---|---|---|
| `context_chunks`, `context_summaries`, `context_chunks_lexical`, `context_graph_completion`, `context_hybrid_completion`, `context_temporal` | documented removal | Search context is built from the graph nodes, edges and embeddings the docstring names |
| `conflict_note_in_search`, `list_conflicts` | documented removal | A fact-conflict note is derived from the target document |
| `answer_hybrid_completion` | informational | A model-generated answer |

The two cases differ only in ingestion order. In `forget_data_ingested_first` the target
document is processed alone before the others, so shared entities take their first
description from it.

## Mem0 (`mem0ai` 2.2.1)

### `delete` and `delete_after_restart`: `Memory.delete(memory_id)`

> Delete a memory by ID.

Source: `mem0/memory/main.py`, `Memory.delete` docstring.

### `delete_all`: `Memory.delete_all(user_id=...)`

> Delete all memories.

Source: `mem0/memory/main.py`, `Memory.delete_all` docstring.

| Location | Expectation | Basis |
|---|---|---|
| `search`, `get_all` | documented removal | The memory itself |
| `history` | documented retention | `Memory.history` is documented as "Get the history of changes for a memory by ID."; `Memory._delete_memory` writes the previous text to the history table as a `DELETE` event |

`entity_store` and `recent_messages` are `undocumented`.

`delete_after_restart` issues the delete call from a newly started process. In this
release `Memory._remove_memory_from_entity_store` returns without doing anything when
the entity store has not been initialised in the current process, which is why the
restart is tested as its own case.

In `delete_all` the control fact is stored under a second user id, because the call is
scoped to one user and must not reach another.
