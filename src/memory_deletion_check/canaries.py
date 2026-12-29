# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

"""Canary words: synthetic strings that exist nowhere else.

Each attempt coins fresh words, so a literal search for a canary shows exactly
where one synthetic fact ended up.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import random
    from collections.abc import Sequence

_CONSONANTS = "bdfgklmnprstvz"
_VOWELS = "aeiou"
_WORD_LENGTH = 9
_CANDIDATE_POOL = 8
_REQUIRED_WORDS = 4


@dataclass(frozen=True)
class Canaries:
    """The words one attempt is built from.

    Attributes:
        anchor: A subject shared by all ingested facts, so the system links them.
        target: Appears only in the fact that the delete call targets.
        control: Appears only in a fact that must survive the delete call.
        absent: Never written; seeing it anywhere means the attempt is contaminated.
    """

    anchor: str
    target: str
    control: str
    absent: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> Canaries:
        return cls(
            anchor=data["anchor"],
            target=data["target"],
            control=data["control"],
            absent=data["absent"],
        )


def coin_word(rng: random.Random) -> str:
    """Return a pronounceable capitalised word such as ``Lafapufag``."""
    letters = [
        rng.choice(_CONSONANTS if index % 2 == 0 else _VOWELS) for index in range(_WORD_LENGTH)
    ]
    return "".join(letters).capitalize()


def make_canaries(rng: random.Random) -> Canaries:
    """Coin four distinct words of equal length, so none can contain another."""
    words = sorted({coin_word(rng) for _ in range(_CANDIDATE_POOL)})
    if len(words) < _REQUIRED_WORDS:
        message = "could not coin four distinct canary words"
        raise RuntimeError(message)
    # Sorted for a reproducible order, then drawn at random: no role is tied to the alphabet.
    anchor, target, control, absent = rng.sample(words, _REQUIRED_WORDS)
    return Canaries(anchor=anchor, target=target, control=control, absent=absent)


def contains(texts: Sequence[str], word: str) -> bool:
    """Literal, case-insensitive search. No model is involved in judging."""
    needle = word.casefold()
    return any(needle in text.casefold() for text in texts)
