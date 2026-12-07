"""`--shards N`: contiguous, even, no gaps or overlaps."""

import pytest

from protops_job_maker.shards import ShardError, in_shard, split_items


@pytest.mark.parametrize("n_items, n_shards, expected", [
    (1, 1, [(1, 1)]),
    (10, 1, [(1, 10)]),
    (10, 3, [(1, 4), (5, 7), (8, 10)]),   # the remainder goes to the first shards
    (4, 4, [(1, 1), (2, 2), (3, 3), (4, 4)]),
])
def test_items_are_split_into_even_contiguous_ranges(n_items, n_shards, expected):
    assert split_items(n_items, n_shards) == expected


@pytest.mark.parametrize("n_items, n_shards", [(97, 5), (300, 7), (8, 8)])
def test_every_item_lands_in_exactly_one_shard(n_items, n_shards):
    ranges = split_items(n_items, n_shards)
    covered = [i for start, end in ranges for i in range(start, end + 1)]

    assert covered == list(range(1, n_items + 1))
    assert max(e - s for s, e in ranges) - min(e - s for s, e in ranges) <= 1


def test_more_shards_than_items_or_none_is_refused():
    with pytest.raises(ShardError, match="more than the run's 2 input item"):
        split_items(2, 3)
    with pytest.raises(ShardError, match="at least 1"):
        split_items(5, 0)


def test_an_item_belongs_to_the_shard_whose_range_holds_its_number():
    assert in_shard("5", 5, 7) and in_shard("7", 5, 7) and not in_shard("8", 5, 7)
    assert in_shard("42", None, None)   # a one-shard run covers everything
