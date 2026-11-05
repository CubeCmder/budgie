"""Distinct id types for every entity kind.

All of them are UUIDs at runtime (``NewType`` is free: the constructor is the identity
function and values stay plain ``UUID`` objects, so pydantic and JSON see ordinary UUIDs).
For a type checker they are different types, so passing an ``AccountId`` where a ``PersonId``
is expected, or looking a transaction up in the accounts Map, is an error instead of a silent bug.

Create one by wrapping a fresh UUID: ``AccountId(uuid4())``.
"""
from typing import NewType, Annotated
from uuid import UUID

PersonId = Annotated[UUID, "PersonId"]
AccountId = Annotated[UUID, "AccountId"]
TransactionId = Annotated[UUID, "TransactionId"]
CategoryId = Annotated[UUID, "CategoryId"]
RuleId = Annotated[UUID, "RuleId"]
GroupId = Annotated[UUID, "GroupId"]
MembershipId = Annotated[UUID, "MembershipId"]
GoalId = Annotated[UUID, "GoalId"]

__all__ = ["PersonId", "AccountId", "TransactionId", "CategoryId", "RuleId", "GroupId", "MembershipId", "GoalId"]
