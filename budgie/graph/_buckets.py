"""Buckets: the sets of ids that an index keeps for one value (private to the kernel).

A bucket is a *persistent* set of ids. Small ones are ``frozenset`` (cheap to copy, cheap in memory: most
values name one record). Once a bucket grows past ``SMALL`` it becomes an ``immutables.Map`` used as a set, so
adding or removing one id in a bucket of ``n`` costs O(log n), never O(n): the bucket of "every categorization
filed under EXPENSE" is about as large as the ledger.
"""
from __future__ import annotations

from collections.abc import Collection
from uuid import UUID

from immutables import Map

#: Up to this many ids a bucket is a ``frozenset``; above it, a ``Map``.
SMALL = 24

type Bucket = frozenset[UUID] | Map[UUID, None]

EMPTY: Bucket = frozenset()


def apply(bucket: Bucket | None, adds: set[UUID], removes: set[UUID]) -> Bucket | None:
    """Change a bucket by a set of ids to add and a set to remove, in one step.

    Parameters
    ----------
    bucket : Bucket | None
        The current bucket; ``None`` for a value that has none yet.
    adds : set[UUID]
        Ids to add (none of them is in the bucket).
    removes : set[UUID]
        Ids to remove (every one is in the bucket).

    Returns
    -------
    Bucket | None
        The new bucket, or ``None`` when it is empty (the caller drops the value). The same object is
        never returned for a changed bucket.
    """
    size = (0 if bucket is None else len(bucket)) - len(removes) + len(adds)
    if size <= 0:
        return None
    if size <= SMALL:
        members = set(bucket) if bucket is not None else set()
        members -= removes
        members |= adds
        return frozenset(members)
    if isinstance(bucket, Map):
        mutation = bucket.mutate()
        for each in removes:
            del mutation[each]  # a KeyError here means the index was out of step with the records
        for each in adds:
            mutation[each] = None
        return mutation.finish()
    members = set(bucket) if bucket is not None else set()
    members -= removes
    members |= adds
    return Map(dict.fromkeys(members))


def ids_of(bucket: Collection[UUID] | None) -> frozenset[UUID]:
    """A bucket (or ``None``) as a plain ``frozenset`` of ids, for results handed to callers."""
    if bucket is None:
        return EMPTY  # type: ignore[return-value]
    return bucket if isinstance(bucket, frozenset) else frozenset(bucket)
