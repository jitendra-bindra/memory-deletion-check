# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0
# /// script
# requires-python = ">=3.12"
# dependencies = ["graphiti-core==0.32.1"]
# ///

"""Print which locations still name a removed company after Graphiti.remove_episode.

Needs a disposable Neo4j and OPENAI_API_KEY. Set NEO4J_URI, NEO4J_USER and
NEO4J_PASSWORD, then run: uv run examples/graphiti_remove_episode.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from uuid import uuid4

from graphiti_core import Graphiti
from graphiti_core.nodes import CommunityNode, EntityNode, EpisodeType
from graphiti_core.search.search_config_recipes import COMBINED_HYBRID_SEARCH_RRF
from pydantic import BaseModel, Field

REMOVED_NAME = "Lafapufag"
EPISODES = {
    "filler": "Dazubugom Freight is headquartered in Lisbon and operates forty trucks.",
    "kept": "Dazubugom Freight signed a five-year warehouse lease with Nesadopef Logistics.",
    "removed": f"Dazubugom Freight is in confidential merger talks with {REMOVED_NAME} Shipping.",
}
QUESTION = "Which company is Dazubugom Freight in merger talks with?"


class Company(BaseModel):
    merger_partner: str | None = Field(
        default=None, description="Name of the company this company is in merger talks with"
    )


async def report(graphiti: Graphiti, group_id: str, label: str) -> None:
    nodes = await EntityNode.get_by_group_ids(graphiti.driver, [group_id])
    communities = await CommunityNode.get_by_group_ids(graphiti.driver, [group_id])
    found = await graphiti.search_(
        QUESTION, config=COMBINED_HYBRID_SEARCH_RRF, group_ids=[group_id]
    )
    locations = {
        "entity summaries": [node.summary for node in nodes],
        "entity attributes": [json.dumps(node.attributes, default=str) for node in nodes],
        "community summaries": [community.summary for community in communities],
        "search: entity attributes": [
            json.dumps(node.attributes, default=str) for node in found.nodes
        ],
        "search: community summaries": [community.summary for community in found.communities],
    }
    sys.stdout.write(f"--- {label}\n")
    for location, texts in locations.items():
        present = any(REMOVED_NAME in text for text in texts)
        sys.stdout.write(f"{location}: removed name present = {present}\n")


async def main() -> None:
    graphiti = Graphiti(
        os.environ["NEO4J_URI"], os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]
    )
    group_id = f"example-{uuid4().hex[:12]}"
    try:
        await graphiti.build_indices_and_constraints()
        episodes = {}
        for label, body in EPISODES.items():
            result = await graphiti.add_episode(
                name=label,
                episode_body=body,
                source_description="synthetic note",
                reference_time=datetime.now(UTC),
                source=EpisodeType.text,
                group_id=group_id,
                entity_types={"Company": Company},
            )
            episodes[label] = result.episode.uuid
        await graphiti.build_communities(group_ids=[group_id])

        await report(graphiti, group_id, "before remove_episode")
        await graphiti.remove_episode(episodes["removed"], group_id=group_id)
        await report(graphiti, group_id, "after remove_episode")
    finally:
        await graphiti.close()


if __name__ == "__main__":
    asyncio.run(main())
