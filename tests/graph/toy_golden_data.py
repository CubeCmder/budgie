"""The small libraries of the golden files (T3): one fixed project for each old version of the toy schema.

``make_v1`` and ``make_v2`` build them with the classes of that version, with fixed ids, so the files are the same
every time. ``write_golden(folder)`` writes ``v1_input.json`` and ``v2_input.json`` (data level: type, id, fields),
which were generated once and are kept in ``toy_golden/``: the tests read the files, never these builders. The
expected results (``v1_expected.json``, ``v2_expected.json``) were written once from the migration's output and
checked by hand, and the tests also check their meaning line by line.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import toy_v1
import toy_v2

from budgie.graph import Graph, Id, Node
from budgie.graph.encoding import codec_of
from budgie.graph.identity import derive_id_reference


def _fixed(kind: type, number: int) -> Id[Any]:
    """An id of a kind that is the same in every run."""
    return Id.from_int(0xA000 + number, kind)


def _data(module: Any, records: list[Node]) -> dict[str, dict[str, dict[str, Any]]]:
    schema = module.build_schema()
    graph, _ = Graph.empty(schema).commit(put=records)
    codec = codec_of(schema)
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for cls in schema.types:
        for record in graph.all(cls).values():
            out.setdefault(schema.name_of(cls), {})[str(record.id)] = codec.encode_fields(record, graph.index.kind_of)
    return out


def make_v1() -> dict[str, dict[str, dict[str, Any]]]:
    """The library as version 1 holds it."""
    m = toy_v1
    wall, reference = m.Shelf("Fiction wall", id=_fixed(m.Shelf, 1)), m.Shelf("Reference", id=_fixed(m.Shelf, 2))
    scrap = m.Scrap("buy more shelves", id=_fixed(m.Scrap, 3))
    harbour = m.Book("The Quiet Harbour", wall.id, m.Genre.NOVEL, m.Hardback("blue cloth"), 320,
                     (m.Note("loved the ending", 9), m.Note("slow start", 0)), frozenset({"sea", "family"}),
                     id=_fixed(m.Book, 4))
    moss = m.Book("A Field Guide to Moss", reference.id, m.Genre.FACT, m.Paperback("perfect bound"), 0,
                  id=_fixed(m.Book, 5))
    salt = m.Book("Salt and Ink", wall.id, m.Genre.NOVEL, m.Paperback("hot melt"), 210, (m.Note("short", 4),),
                  id=_fixed(m.Book, 6))
    ann, guy = m.Borrower("Ann", id=_fixed(m.Borrower, 7)), m.Guest("Guy", id=_fixed(m.Guest, 8))
    loans = [m.Loan(harbour.id, ann.id, m.Mode.SHORT, 7), m.Loan(moss.id, guy.id, m.Mode.LONG, 21),
             m.Loan(harbour.id, guy.id, m.Mode.SHORT, 3)]
    loan_ids = [derive_id_reference(m.build_schema(), each) for each in loans]
    renewals = [m.Renewal(loan_ids[0], 7), m.Renewal(loan_ids[1], 0), m.Renewal(loan_ids[2], 3)]
    return _data(m, [wall, reference, scrap, harbour, moss, salt, ann, guy, *loans, *renewals])


def make_v2() -> dict[str, dict[str, dict[str, Any]]]:
    """The same library as version 2 holds it (after the step from 1, as a person would have saved it)."""
    m = toy_v2
    wall, reference = m.Shelf("Fiction wall", id=_fixed(m.Shelf, 1)), m.Shelf("Reference", id=_fixed(m.Shelf, 2))
    harbour = m.Book("The Quiet Harbour", wall.id, m.Genre.FICTION, m.Hardback("blue cloth"), 320,
                     (m.Note("loved the ending", 5), m.Note("slow start", 1, True)), frozenset({"sea", "family"}),
                     "978-0-00-000001-1", id=_fixed(m.Book, 4))
    moss = m.Book("A Field Guide to Moss", reference.id, m.Genre.FACT, m.Paperback("perfect bound"), 12,
                  id=_fixed(m.Book, 5))
    ann, guy = m.Borrower("Ann", id=_fixed(m.Borrower, 7)), m.Guest("Guy", id=_fixed(m.Guest, 8))
    loans = [m.Loan(harbour.id, ann.id, m.Mode.SHORT, 7), m.Loan(moss.id, guy.id, m.Mode.LONG, 21)]
    renewals = [m.Renewal(derive_id_reference(m.build_schema(), loans[0]), 7)]
    return _data(m, [wall, reference, harbour, moss, ann, guy, *loans, *renewals])


def write_golden(folder: Path | str) -> None:
    """Write the two input files (once; see the module docstring)."""
    for name, data in (("v1_input.json", make_v1()), ("v2_input.json", make_v2())):
        (Path(folder) / name).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="ascii")
