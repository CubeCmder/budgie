"""A small populated graph of the test schema, shared by the graph tests (each test makes its own copy)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from graph_testmodel import (
    Account, AccountType, Categorization, Category, CategoryGoal, CategoryKind, Group, GoalUnit, Membership,
    Person, RegexSpec, Rule, Transaction, build_schema,
)

from budgie.graph import Graph, Schema


@dataclass
class World:
    """The records of one populated graph, by the names the tests use."""

    schema: Schema
    graph: Graph
    person: Person
    account: Account
    shared: Account
    food: Category
    groceries: Category
    t1: Transaction
    t2: Transaction
    t3: Transaction
    rule: Rule
    c1: Categorization
    c2: Categorization
    group: Group
    member: Membership
    goal: CategoryGoal


def day(n: int) -> datetime:
    """A date at midnight UTC, ``n`` days into 2026."""
    return datetime(2026, 1, 1, tzinfo=UTC).replace(day=1 + n % 28, month=1 + n // 28)


def make_world() -> World:
    """Two accounts (one owned, one shared), a two-level category tree, three transactions, a rule, two
    categorizations, a group with one member and a goal."""
    schema = build_schema()
    person = Person("Ana", "#111")
    account = Account("Chequing", AccountType.CHEQUING, True, None, person.id)
    shared = Account("Joint", AccountType.CARD, True, None, None)
    food = Category("Food", "", CategoryKind.EXPENSE)
    groceries = Category("Groceries", "", food.id)
    t1 = Transaction(account.id, day(0), Decimal("-10"), "market", "ext-1")
    t2 = Transaction(account.id, day(1), Decimal("-20"), "bakery", "ext-2")
    t3 = Transaction(shared.id, day(2), Decimal("-30"), "bus")
    rule = Rule(groceries.id, RegexSpec("market"))
    c1 = Categorization(t1.id, groceries.id, rule.id)
    c2 = Categorization(t2.id, CategoryKind.EXPENSE)
    group = Group("Trip")
    member = Membership(group.id, t1.id)
    goal = CategoryGoal(food.id, GoalUnit.MONTH, Decimal(100))
    records = [person, account, shared, food, groceries, t1, t2, t3, rule, c1, c2, group, member, goal]
    graph, _delta = Graph.empty(schema).commit(put=records)
    return World(schema, graph, person, account, shared, food, groceries, t1, t2, t3, rule,
                 graph.get(Categorization, c1.id if c1.id.assigned else schema.derive_id(c1)),
                 graph.get(Categorization, schema.derive_id(c2)), group,
                 graph.get(Membership, schema.derive_id(member)), graph.get(CategoryGoal, schema.derive_id(goal)))
