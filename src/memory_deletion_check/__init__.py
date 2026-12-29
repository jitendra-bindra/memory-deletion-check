# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Verify that an agent memory system no longer returns data after its own delete call."""

from importlib.metadata import version

DISTRIBUTION_NAME = "memory-deletion-check"
ENV_PREFIX = "MEMORY_DELETION_CHECK_"
NAMESPACE_PREFIX = "mdcheck-"

__version__ = version(DISTRIBUTION_NAME)
