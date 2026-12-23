"""Hypothesis strategies that generate valid graph data for a version from its manifest alone (design 6.2, T2).

``graphs(manifest)`` draws a whole graph as data (``{type: {id: fields}}``): every node type, value type, union
tag and enum member the manifest has can appear, scalars obey their constraints, references point at records that
exist, derived ids are derived, and unique keys are respected (a record that would repeat a key is left out).
A required reference to a type that has no record means the referring type has none either, so a graph is always
valid for its manifest; the tests check that with ``validate_data``, which is also what keeps this generator honest.

The strategies use no class of the schema: they read the manifest the way ``datacheck`` does. Hypothesis is a
test-only dependency, so this module lives with the tests and the kernel never imports it.
"""
from __future__ import annotations

import atexit
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from hypothesis import strategies as st
from hypothesis.configuration import set_hypothesis_home_dir

from budgie.graph.datacheck import Data, derived_id
from budgie.graph.encoding import TAG, canonical_json, decode_scalar
from budgie.graph.fieldtypes import ScalarKind
from budgie.graph.manifest import Manifest, scalar_kind
from budgie.graph.normalizers import NORMALIZERS

# Hypothesis keeps caches (and, unless told not to, an example database) in ``.hypothesis`` under the working
# directory. The tests write files only to temporary folders, so its home is one of those, removed at exit.
_HOME = tempfile.TemporaryDirectory(prefix="hypothesis-home-")
atexit.register(_HOME.cleanup)
set_hypothesis_home_dir(_HOME.name)

_TEXT = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=8)
_NON_BLANK = st.text(alphabet=st.characters(blacklist_categories=("Cs", "Z", "Cc")), min_size=1, max_size=8)
_DEPTH = 2


def _bounds(constraints: list[dict[str, Any]]) -> tuple[Decimal | None, Decimal | None, bool]:
    """``(low, high, low_excluded)`` that the numeric constraints of a field allow (``None`` for no bound)."""
    low: Decimal | None = None
    high: Decimal | None = None
    excluded = False
    for each in constraints:
        name = each["name"]
        if name == "positive":
            low, excluded = Decimal(0), True
        elif name == "non_negative":
            low = Decimal(0) if low is None else max(low, Decimal(0))
        elif name == "range":
            lo, hi = each["params"]["lo"], each["params"]["hi"]
            if lo is not None:
                low = Decimal(str(lo)) if low is None else max(low, Decimal(str(lo)))
                excluded = False
            if hi is not None:
                high = Decimal(str(hi)) if high is None else min(high, Decimal(str(hi)))
    return low, high, excluded


def scalar_strategy(kind: ScalarKind, constraints: list[dict[str, Any]]) -> st.SearchStrategy[Any]:
    """The data values of one scalar kind that pass the given constraints.

    Parameters
    ----------
    kind : ScalarKind
        A scalar kind.
    constraints : list[dict[str, Any]]
        The field's constraints in manifest form.

    Returns
    -------
    SearchStrategy[Any]
        A strategy of JSON values (a decimal as its text, a datetime as ISO text).
    """
    low, high, excluded = _bounds(constraints)
    if kind is ScalarKind.STR:
        return _NON_BLANK if any(c["name"] == "non_blank" for c in constraints) else _TEXT
    if kind is ScalarKind.INT:
        floor = -20 if low is None else int(low) + (1 if excluded else 0)
        ceiling = max(floor, 20) if high is None else int(high)
        return st.integers(floor, ceiling)
    if kind is ScalarKind.FLOAT:
        return st.floats(float(low) if low is not None else -1e6, float(high) if high is not None else 1e6,
                         exclude_min=excluded and low is not None, allow_nan=False, allow_infinity=False)
    if kind is ScalarKind.DECIMAL:
        floor_d = None if low is None else (low + Decimal("0.01") if excluded else low)
        return st.decimals(floor_d if floor_d is not None else Decimal(-1000), high if high is not None else Decimal(1000),
                           allow_nan=False, allow_infinity=False, places=2).map(str)
    if kind is ScalarKind.BOOL:
        return st.booleans()
    if kind is ScalarKind.NONE:
        return st.none()
    if kind is ScalarKind.DATETIME:
        return st.datetimes(datetime(2000, 1, 1), datetime(2030, 1, 1), timezones=st.just(UTC)).map(
            lambda d: d.isoformat())
    if kind is ScalarKind.DATE:
        return st.dates().map(lambda d: d.isoformat())
    if kind is ScalarKind.UUID:
        return st.uuids().map(str)
    raise ValueError(f"unknown scalar kind {kind!r}")


class _Generator:
    """One draw of a graph: the state that the recursive drawing shares."""

    def __init__(self, draw: Any, manifest: Manifest, most: int) -> None:
        self.draw = draw
        self.manifest = manifest
        self.most = most
        self.data: Data = {}
        self.ids: set[str] = set()

    # ---- the order of the types -------------------------------------------------------------------

    def order(self) -> list[str]:
        """Node types so that the targets of references come before the types that refer to them."""
        nodes = self.manifest["nodes"]
        found: list[str] = []
        seen: set[str] = set()

        def visit(name: str) -> None:
            if name in seen:
                return
            seen.add(name)
            for entry in nodes[name]["fields"]:
                for target in _targets(entry["type"]):
                    visit(target)
            found.append(name)

        for name in sorted(nodes):
            visit(name)
        return found

    def satisfiable(self, name: str) -> bool:
        """True when every required reference of a type has a record to point at."""
        for entry in self.manifest["nodes"][name]["fields"]:
            note = entry["type"]
            if entry["optional"] or not isinstance(note, dict) or note["type"] != "ref":
                continue
            if not note["enums"] and not any(self.data.get(t) for t in note["to"]):
                return False
        return True

    # ---- values -----------------------------------------------------------------------------------

    def value(self, entry: dict[str, Any], depth: int, force: str | None = None) -> Any:
        """The value of one field. ``force`` is ``"set"`` or ``"none"`` when a class constraint decides."""
        if entry["optional"] and (force == "none" or force != "set" and self.draw(st.booleans())
                                  or not self.available(entry["type"])):
            return None
        return self.note(entry["type"], entry["constraints"], depth)

    def note(self, note: Any, constraints: list[dict[str, Any]], depth: int) -> Any:
        draw = self.draw
        kind = scalar_kind(note)
        if kind is not None:
            return draw(scalar_strategy(kind, constraints))
        what = note["type"]
        if what == "enum":
            return draw(st.sampled_from([m["name"] for m in self.manifest["enums"][note["name"]]["members"]]))
        if what == "ref":
            return self.ref(note)
        if what == "record":
            return self.object(note["name"], depth + 1, None)
        if what == "union":
            tag = draw(st.sampled_from(note["of"]))
            return self.object(tag, depth + 1, tag)
        items = note["items"]
        size = 0 if depth >= _DEPTH or not self.available(items) else draw(st.integers(0, 3))
        drawn = [self.note(items, [], depth) for _ in range(size)]
        if what == "set":
            drawn = sorted({canonical_json(item): item for item in drawn}.values(), key=canonical_json)
        return drawn

    def object(self, name: str, depth: int, tag: str | None) -> dict[str, Any]:
        out: dict[str, Any] = {} if tag is None else {TAG: tag}
        entries = self.manifest["values"][name]["fields"]
        for entry in entries:
            out[entry["name"]] = self.value(entry, depth)
        for entry in entries:
            for check in entry["constraints"]:
                if check["name"] == "ordered_before":
                    self.order_pair(out, entry, check["params"]["other"])
        return out

    def available(self, note: Any) -> bool:
        """False for a reference that has nothing to point at yet (an optional one is then left unset)."""
        if isinstance(note, dict) and note["type"] == "ref":
            return bool(note["enums"]) or any(self.data.get(t) for t in note["to"])
        return True

    def ref(self, note: dict[str, Any]) -> Any:
        """A reference to a record that exists (or to an enum member the field may hold)."""
        candidates: list[Any] = []
        single = len(note["to"]) + len(note["enums"]) == 1
        for target in note["to"]:
            for id in sorted(self.data.get(target, ())):
                candidates.append(id if single else {"kind": target, "id": id})
        for enum in note["enums"]:
            for member in self.manifest["enums"][enum]["members"]:
                candidates.append({"enum": enum, "member": member["name"]})
        return self.draw(st.sampled_from(candidates))

    # ---- records ----------------------------------------------------------------------------------

    def record(self, name: str) -> tuple[str, dict[str, Any]]:
        node = self.manifest["nodes"][name]
        forced: dict[str, str] = {}
        for check in node["constraints"]:
            if check["name"] == "exactly_one_of":
                names = check["params"]["fields"]
                required = [n for n in names if not _entry(node, n)["optional"]]
                chosen = required[0] if required else self.draw(st.sampled_from(names))
                forced.update({n: ("set" if n == chosen else "none") for n in names})
        fields = {e["name"]: self.value(e, 0, forced.get(e["name"])) for e in node["fields"]}
        for entry in node["fields"]:
            for check in entry["constraints"]:
                if check["name"] == "ordered_before":
                    self.order_pair(fields, entry, check["params"]["other"])
        id = derived_id(self.manifest, name, fields) if node["identity"] else str(self.draw(st.uuids()))
        return id, fields

    @staticmethod
    def order_pair(fields: dict[str, Any], entry: dict[str, Any], other: str) -> None:
        """Make ``fields[entry.name] <= fields[other]`` by swapping the two when they are the wrong way round."""
        mine, theirs = fields[entry["name"]], fields[other]
        kind = scalar_kind(entry["type"])
        if mine is None or theirs is None or kind is None:
            return
        if decode_scalar(kind, mine) > decode_scalar(kind, theirs):
            fields[entry["name"]], fields[other] = theirs, mine

    def keys_of(self, name: str, fields: dict[str, Any]) -> list[str]:
        out = []
        for key in self.manifest["nodes"][name]["unique"]:
            parts = []
            for part in key:
                value = fields[part["field"]]
                if part["normalizer"] is not None and isinstance(value, str):
                    value = NORMALIZERS[part["normalizer"]].apply(value)
                parts.append(value)
            out.append(canonical_json(parts))
        return out

    def run(self) -> Data:
        used: set[tuple[str, int, str]] = set()
        for name in self.order():
            if not self.satisfiable(name):
                continue
            records: dict[str, dict[str, Any]] = {}
            for _ in range(self.draw(st.integers(0, self.most))):
                id, fields = self.record(name)
                keys = [(name, n, text) for n, text in enumerate(self.keys_of(name, fields))]
                if id in self.ids or any(k in used for k in keys):
                    continue  # the same identity or key: leave this record out
                self.ids.add(id)
                used.update(keys)
                records[id] = fields
            if records:
                self.data[name] = records
        return self.data


def _targets(note: Any) -> list[str]:
    """The node types a field notation can point at."""
    if not isinstance(note, dict):
        return []
    if note["type"] == "ref":
        return list(note["to"])
    if note["type"] in ("array", "set"):
        return _targets(note["items"])
    return []


def _entry(node: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(e for e in node["fields"] if e["name"] == name)
    return found


@st.composite
def graphs(draw: Any, manifest: Manifest, most: int = 4) -> Data:
    """A valid graph for a manifest, as data.

    Parameters
    ----------
    draw : Any
        Supplied by Hypothesis.
    manifest : Manifest
        The version's manifest (a loaded snapshot).
    most : int
        The most records drawn for each type.

    Returns
    -------
    dict[str, dict[str, dict[str, Any]]]
        The graph as data: type name, id text, the record's fields.
    """
    return _Generator(draw, manifest, most).run()
