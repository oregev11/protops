"""How `submit --shards N` splits a run: fixed at submit, so a run's layout
never changes after it is queued.

    split_items(10, 3)          # [(1, 4), (5, 7), (8, 10)] — item numbers, inclusive, sizes 4/3/3
    in_shard("6", 5, 7)         # True — does input item "6" belong to that shard?
"""


class ShardError(ValueError):
    pass


def split_items(n_items: int, n_shards: int) -> list[tuple[int, int]]:
    """Split the run's items 1..n_items into `n_shards` contiguous ranges `(item_from, item_to)`,
    inclusive, as even as possible (the first ones one larger). Raises `ShardError` for fewer
    items than shards (a shard with nothing to do) or a shard count below 1.

    Example:
        >>> split_items(5, 2)
        [(1, 3), (4, 5)]
    """
    if n_shards < 1:
        raise ShardError(f"--shards must be at least 1, not {n_shards}")
    if n_items < n_shards:
        raise ShardError(f"--shards {n_shards} is more than the run's {n_items} input item(s)")
    size, extra = divmod(n_items, n_shards)
    ranges, start = [], 1
    for index in range(n_shards):
        end = start + size + (1 if index < extra else 0) - 1
        ranges.append((start, end))
        start = end + 1
    return ranges


def in_shard(item_id: str, item_from: int | None, item_to: int | None) -> bool:
    """Whether input item `item_id` (the job maker numbers them "1".."n") is in the shard's range;
    a shard with no range covers every item.

    Example:
        >>> in_shard("6", 5, 7), in_shard("9", 5, 7), in_shard("9", None, None)
        (True, False, True)
    """
    if item_from is None:
        return True
    return item_from <= int(item_id) <= item_to
