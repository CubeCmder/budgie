"""A commit writes the records that are new to the graph in one grouped step; the result must be the one-by-one result.

The grouped step (``IndexBuilder.add_many``) must give exactly the index that adding each record alone gives, also
when the same commit edits stored records into the same index buckets, and a reference given as a plain ``UUID`` must
be judged like an ``Id`` (its target's kind is the only thing to test).
"""
from typing import Any
from unittest import TestCase
from uuid import UUID, uuid4

from budgie.graph import CommitRejected, Graph, Node, Ref, Schema, node


@node
class Shop(Node):
    name: str


@node
class Visit(Node):
    shop: Ref[Shop]
    day: str


SCHEMA = Schema(nodes={"shop": Shop, "visit": Visit}, namespaces={"shop": UUID(int=0x61), "visit": UUID(int=0x62)})


def commit(graph: Graph, *records: Node) -> Graph:
    return graph.commit(put=list(records))[0]


class TestGroupedAdds(TestCase):
    def setUp(self) -> None:
        self.a, self.b = Shop("a"), Shop("b")
        self.stored = [Visit(self.a.id, f"d{i}") for i in range(3)]
        self.graph = commit(Graph.empty(SCHEMA), self.a, self.b, *self.stored)

    def one_by_one(self, records: list[Node]) -> Graph:
        graph = self.graph
        for record in records:
            graph = commit(graph, record)
        return graph

    def test_new_records_join_buckets_that_already_exist(self):
        new = [Visit(self.a.id, "n1"), Visit(self.b.id, "n2"), Visit(self.a.id, "n3")]
        grouped = commit(self.graph, *new)
        grouped.verify_index()
        self.assertEqual(self.one_by_one(new).index.snapshot(), grouped.index.snapshot())

    def test_an_edit_and_new_records_in_one_commit_share_a_bucket(self):
        edited = type(self.stored[0])(shop=self.b.id, day="moved", id=self.stored[0].id)
        new = [Visit(self.b.id, "n1"), Visit(self.b.id, "n2")]
        grouped = commit(self.graph, edited, *new)
        grouped.verify_index()
        self.assertEqual({edited.id, new[0].id, new[1].id}, set(grouped.index.lookup(Visit, "shop", self.b.id)))
        self.assertEqual({self.stored[1].id, self.stored[2].id}, set(grouped.index.lookup(Visit, "shop", self.a.id)))

    def test_a_big_bucket_becomes_a_map_and_stays_right(self):
        new = [Visit(self.a.id, f"n{i}") for i in range(200)]
        grouped = commit(self.graph, *new)
        grouped.verify_index()
        self.assertEqual(203, len(grouped.index.lookup(Visit, "shop", self.a.id)))

    def test_a_graph_is_untouched_by_a_later_commit(self):
        before = self.graph.index.snapshot()
        commit(self.graph, Visit(self.a.id, "n"))
        self.assertEqual(before, self.graph.index.snapshot())


class TestPlainUuidReferences(TestCase):
    def setUp(self) -> None:
        self.shop = Shop("a")
        self.graph = commit(Graph.empty(SCHEMA), self.shop)

    def test_a_plain_uuid_that_names_the_right_kind_is_accepted(self):
        plain: Any = UUID(int=self.shop.id.int)
        graph = commit(self.graph, Visit(plain, "mon"))
        graph.verify_index()

    def test_a_plain_uuid_that_names_nothing_is_refused(self):
        with self.assertRaises(CommitRejected):
            commit(self.graph, Visit(uuid4(), "mon"))

    def test_a_plain_uuid_that_names_the_wrong_kind_is_refused(self):
        visit = Visit(self.shop.id, "mon")
        graph = commit(self.graph, visit)
        with self.assertRaises(CommitRejected):
            commit(graph, Visit(UUID(int=visit.id.int), "tue"))
