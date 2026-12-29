# Copyright 2026 The memory-deletion-check authors
# SPDX-License-Identifier: Apache-2.0

import random

from memory_deletion_check.canaries import contains, make_canaries


def test_the_same_seed_coins_the_same_words():
    assert make_canaries(random.Random(11)) == make_canaries(random.Random(11))


def test_the_four_words_are_distinct_and_cannot_contain_one_another():
    canaries = make_canaries(random.Random(3))
    words = list(canaries.as_dict().values())

    assert len(set(words)) == 4
    assert len({len(word) for word in words}) == 1
    assert all(word.isalpha() and word[0].isupper() for word in words)


def test_no_role_is_tied_to_the_alphabetical_order_of_the_words():
    drawn = [make_canaries(random.Random(seed)) for seed in range(20)]

    first_roles = {
        role
        for canaries in drawn
        for role, word in canaries.as_dict().items()
        if word == min(canaries.as_dict().values())
    }
    assert first_roles == {"anchor", "target", "control", "absent"}


def test_search_is_literal_and_ignores_letter_case():
    assert contains(["partner: LAFAPUFAG shipping"], "Lafapufag")
    assert not contains(["partner: Lafapufa shipping"], "Lafapufag")
    assert not contains([], "Lafapufag")
