# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Adapter for Graphiti (graphiti-core) on Neo4j.

Graphiti keeps its state in Neo4j, so an attempt is isolated by its group id
and the adapter refuses a database that holds anything but this tool's groups.
"""

from __future__ import annotations

import inspect
import json
import sys
from datetime import UTC, datetime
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

CASE_EDGE_DELETE = "edge_delete"
CASE_REMOVE_EPISODE = "remove_episode"
EPISODE_TARGET = "target"
SOURCE_DESCRIPTION = "synthetic note written by memory-deletion-check"
SEARCH_LOCATIONS = (
    "search_edge_fact",
    "search_target_entity",
    "search_other_entity_summary",
    "search_other_entity_attributes",
    "search_community_summary",
    "search_episode_content",
)
REQUIRED_PARAMETERS = {
    "remove_episode": ("episode_uuid", "group_id"),
    "build_communities": ("group_ids",),
    "search_": ("query", "config", "group_ids"),
    "add_episode": ("name", "episode_body", "group_id", "entity_types"),
}
FOREIGN_NODES_QUERY = """
MATCH (n)
WHERE n.group_id IS NULL OR NOT n.group_id STARTS WITH $prefix
RETURN count(n) AS foreign_nodes
"""


class GraphitiAdapter:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._client: Any = None

    async def check(self) -> dict[str, Any]:
        from graphiti_core import Graphiti
        from graphiti_core.nodes import EntityNode

        for method, parameters in REQUIRED_PARAMETERS.items():
            accepted = inspect.signature(getattr(Graphiti, method)).parameters
            missing = [name for name in parameters if name not in accepted]
            if missing:
                message = f"Graphiti.{method} no longer accepts: {', '.join(missing)}"
                raise TypeError(message)
        client = self._graphiti()
        foreign_nodes = await self._require_disposable_database()
        await client.build_indices_and_constraints()
        nodes = await EntityNode.get_by_group_ids(client.driver, [self._context.namespace])
        return {
            "database": "reachable",
            "foreign_nodes": foreign_nodes,
            "nodes_in_new_group": len(nodes),
            "call_signatures": "as expected",
        }

    async def ingest(self) -> dict[str, Any]:
        from graphiti_core.nodes import EpisodeType

        client = self._graphiti()
        await self._require_disposable_database()
        await client.build_indices_and_constraints()
        group_id = self._context.namespace
        episodes: dict[str, str] = {}
        for label, body in self._episodes().items():
            result = await client.add_episode(
                name=f"{group_id}-{label}",
                episode_body=body,
                source_description=SOURCE_DESCRIPTION,
                reference_time=datetime.now(UTC),
                source=EpisodeType.text,
                group_id=group_id,
                entity_types={"Company": _company_model()},
            )
            episodes[label] = result.episode.uuid
        await client.build_communities(group_ids=[group_id])
        return {"group_id": group_id, "episodes": episodes}

    async def settle(self) -> None:
        """Graphiti awaits its own writes; there is no background work to wait for."""

    async def delete(self, handoff: dict[str, Any]) -> dict[str, Any]:
        client = self._graphiti()
        group_id = handoff["group_id"]
        if self._context.case == CASE_REMOVE_EPISODE:
            episode_uuid = handoff["episodes"][EPISODE_TARGET]
            await client.remove_episode(episode_uuid, group_id=group_id)
            return {"removed_episode": episode_uuid}
        if self._context.case == CASE_EDGE_DELETE:
            return {"deleted_edges": await self._delete_target_edges(group_id)}
        message = f"unknown case: {self._context.case}"
        raise ValueError(message)

    async def snapshot(self, handoff: dict[str, Any]) -> Snapshot:
        group_id = handoff["group_id"]
        return {
            "edge_fact": await read_location(self._edge_facts(group_id)),
            "target_entity": await read_location(self._entities(group_id, target=True)),
            "other_entity_summary": await read_location(self._entities(group_id, target=False)),
            "other_entity_attributes": await read_location(self._attributes(group_id)),
            "community_summary": await read_location(self._communities(group_id)),
            "episode_content": await read_location(self._episode_texts(group_id)),
            **await self._search(group_id),
        }

    def usage(self) -> dict[str, Any]:
        if self._client is None:
            return {}
        tracker = self._client.llm_client.token_tracker
        return {"llm_total_tokens": tracker.get_total_usage().total_tokens}

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

    def _graphiti(self) -> Any:
        if self._client is None:
            from graphiti_core import Graphiti
            from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
            from graphiti_core.llm_client.config import LLMConfig
            from graphiti_core.llm_client.openai_client import OpenAIClient

            context = self._context
            llm = OpenAIClient(
                config=LLMConfig(model=context.llm_model, small_model=context.llm_model)
            )
            embedder = OpenAIEmbedder(
                config=OpenAIEmbedderConfig(embedding_model=context.embedding_model)
            )
            self._client = Graphiti(
                context.setting("neo4j_uri"),
                context.setting("neo4j_user"),
                context.setting("neo4j_password"),
                llm_client=llm,
                embedder=embedder,
            )
        return self._client

    async def _require_disposable_database(self) -> int:
        """Refuse a database that holds nodes this tool did not create.

        The adapter builds indices and communities on the database it connects
        to, so it must never be pointed at one that holds real data.
        """
        result = await self._graphiti().driver.execute_query(
            FOREIGN_NODES_QUERY, params={"prefix": self._context.namespace_prefix}
        )
        foreign_nodes = int(result.records[0]["foreign_nodes"])
        if foreign_nodes:
            message = (
                f"the Neo4j database holds {foreign_nodes} node(s) that this tool did not "
                "create; use the disposable instance from compose/neo4j.yml"
            )
            raise RuntimeError(message)
        return foreign_nodes

    def _episodes(self) -> dict[str, str]:
        canaries = self._context.canaries
        company = f"{canaries.anchor} Freight"
        return {
            "filler": f"{company} is headquartered in Lisbon and operates forty trucks.",
            "control": (
                f"{company} signed a five-year warehouse lease with "
                f"{canaries.control} Logistics in Rotterdam."
            ),
            EPISODE_TARGET: (
                f"{company} is in confidential merger talks with {canaries.target} Shipping."
            ),
        }

    def _names_target(self, text: str) -> bool:
        return self._context.canaries.target.casefold() in text.casefold()

    async def _delete_target_edges(self, group_id: str) -> list[str]:
        from graphiti_core.edges import EntityEdge

        driver = self._graphiti().driver
        edges = await EntityEdge.get_by_group_ids(driver, [group_id])
        targets = [edge for edge in edges if self._names_target(edge.fact)]
        if not targets:
            message = "no fact (edge) names the target canary, so there is nothing to delete"
            raise ScenarioNotFormedError(message)
        for edge in targets:
            await edge.delete(driver)
        return [edge.uuid for edge in targets]

    async def _edge_facts(self, group_id: str) -> list[str]:
        from graphiti_core.edges import EntityEdge

        edges = await EntityEdge.get_by_group_ids(self._graphiti().driver, [group_id])
        return [edge.fact for edge in edges]

    async def _entities(self, group_id: str, *, target: bool) -> list[str]:
        nodes = await self._entity_nodes(group_id)
        return self._describe_entities(nodes, target=target)

    async def _attributes(self, group_id: str) -> list[str]:
        nodes = await self._entity_nodes(group_id)
        return self._describe_attributes(nodes)

    async def _entity_nodes(self, group_id: str) -> list[Any]:
        from graphiti_core.nodes import EntityNode

        return await EntityNode.get_by_group_ids(self._graphiti().driver, [group_id])

    async def _communities(self, group_id: str) -> list[str]:
        from graphiti_core.nodes import CommunityNode

        communities = await CommunityNode.get_by_group_ids(self._graphiti().driver, [group_id])
        return [f"{community.name}: {community.summary}" for community in communities]

    async def _episode_texts(self, group_id: str) -> list[str]:
        from graphiti_core.nodes import EpisodicNode

        episodes = await EpisodicNode.get_by_group_ids(self._graphiti().driver, [group_id])
        return [episode.content for episode in episodes]

    async def _search(self, group_id: str) -> dict[str, Reading]:
        from graphiti_core.search.search_config_recipes import COMBINED_HYBRID_SEARCH_RRF

        query = f"Which company is {self._context.canaries.anchor} Freight in merger talks with?"
        try:
            found = await self._graphiti().search_(
                query, config=COMBINED_HYBRID_SEARCH_RRF, group_ids=[group_id]
            )
        except Exception as error:
            failure = {"texts": [], "error": f"{type(error).__name__}: {error}"}
            return dict.fromkeys(SEARCH_LOCATIONS, failure)
        return {
            "search_edge_fact": reading([edge.fact for edge in found.edges]),
            "search_target_entity": reading(self._describe_entities(found.nodes, target=True)),
            "search_other_entity_summary": reading(
                self._describe_entities(found.nodes, target=False)
            ),
            "search_other_entity_attributes": reading(self._describe_attributes(found.nodes)),
            "search_community_summary": reading(
                [f"{community.name}: {community.summary}" for community in found.communities]
            ),
            "search_episode_content": reading([episode.content for episode in found.episodes]),
        }

    def _describe_entities(self, nodes: list[Any], *, target: bool) -> list[str]:
        return [
            f"{node.name}: {node.summary}"
            for node in nodes
            if self._names_target(node.name) == target
        ]

    def _describe_attributes(self, nodes: list[Any]) -> list[str]:
        return [
            f"{node.name}: {json.dumps(node.attributes, default=str)}"
            for node in nodes
            if not self._names_target(node.name)
        ]


def _company_model() -> Any:
    """An entity type with one attribute, so the model has a place to store the partner."""
    from pydantic import BaseModel, Field

    class Company(BaseModel):
        merger_partner: str | None = Field(
            default=None,
            description="Name of the company this company is in merger talks with",
        )

    return Company


def build(context: Context) -> Adapter:
    return GraphitiAdapter(context)


if __name__ == "__main__":
    sys.exit(main(build))
