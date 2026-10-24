"""JSON as an interchange format for the category tree.

The file is one nested object. Each key is a category name. Its value may hold ``description``,
``regex`` (a list of patterns), ``keys`` (a list of keywords) and ``subs`` (the children, in the same shape).
Each pattern and each keyword becomes one rule of the category::

    {"Expense": {"subs": {"Food": {"description": "...", "subs": {
        "Groceries": {"description": "...", "regex": ["GROCER"], "keys": ["grocery"]}}}}}}
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from budgie.interchange.core import Batch, Location, Problem
from budgie.interchange.subjects.categories import CategoryItem, CategoryPath
from budgie.matching import describe, errors
from budgie.records.rules import KeywordSpec, MatchField, RegexSpec, RuleBody

_FIELDS = ("description", "regex", "keys", "subs")  # also the order they are written in
_MAX_DEPTH = 3


def _reject_repeated_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build a JSON object, refusing a key that appears twice (``json`` would keep the last one silently).

    Parameters
    ----------
    pairs : list[tuple[str, Any]]
        The key and value pairs of one JSON object, in file order.

    Returns
    -------
    dict[str, Any]
        The object.

    Raises
    ------
    ValueError
        If a key repeats.
    """
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"the key {key!r} appears twice in the same object")
        result[key] = value
    return result


def _strings(value: Any) -> Optional[tuple[str, ...]]:
    """``value`` as a tuple of strings, or ``None`` when it is not a list of strings."""
    if isinstance(value, list) and all(isinstance(entry, str) for entry in value):
        return tuple(value)
    return None


@dataclass(frozen=True)
class JsonCategoryFormat:
    """Category trees in a JSON file.

    Attributes
    ----------
    encoding : str
        Encoding of the file when reading (a byte order mark is accepted) and writing. Default UTF-8.
    """

    encoding: str = "utf-8"

    def read(self, source: Path) -> Batch[CategoryItem]:
        """Read a category tree, reporting bad nodes instead of raising on them.

        Parameters
        ----------
        source : Path
            The JSON file.

        Returns
        -------
        Batch[CategoryItem]
            One item per good node, parents before children, in file order. Each bad node is a
            ``Problem`` located by its path, and its children are skipped. Unknown fields are
            ignored and named in the notes.

        Raises
        ------
        ValueError
            If the file is not JSON, repeats a key, or is not an object at the top.
        OSError
            If the file cannot be read.
        """
        text = source.read_text(encoding="utf-8-sig" if self.encoding == "utf-8" else self.encoding)
        try:
            tree = json.loads(text, object_pairs_hook=_reject_repeated_keys)
        except ValueError as error:
            raise ValueError(f"{source} is not a valid category file: {error}") from error
        if not isinstance(tree, dict):
            raise ValueError(f"{source} is not a valid category file: the top level must be an object")

        items: list[CategoryItem] = []
        problems: list[Problem] = []
        notes: list[str] = []
        self._walk(tree, (), items, problems, notes)
        return Batch(tuple(items), tuple(problems), tuple(notes), tuple(" > ".join(i.path) for i in items))

    def _walk(
        self, level: dict[str, Any], prefix: CategoryPath,
        items: list[CategoryItem], problems: list[Problem], notes: list[str],
    ) -> None:
        """Read the nodes of one level, then their children, appending to the result lists."""
        for name, body in level.items():
            path = (*prefix, name)
            where: Location = " > ".join(path)

            def reject(message: str, field: Optional[str] = None) -> None:
                problems.append(Problem(where, field, "", message + "; this node and its children are skipped"))

            if not name.strip():
                reject("the name is blank")
            elif len(path) > _MAX_DEPTH:
                reject(f"the tree is more than {_MAX_DEPTH} levels deep")
            elif not isinstance(body, dict):
                reject("the node must be an object")
            else:
                unknown = sorted(set(body) - set(_FIELDS))
                if unknown:
                    notes.append(f"{where}: unknown field(s) {', '.join(map(repr, unknown))} ignored")
                description = body.get("description", "")
                keys = _strings(body.get("keys", []))
                patterns = _strings(body.get("regex", []))
                subs = body.get("subs", {})
                if not isinstance(description, str):
                    reject("description must be text", "description")
                elif keys is None:
                    reject("keys must be a list of text", "keys")
                elif patterns is None:
                    reject("regex must be a list of text", "regex")
                elif not isinstance(subs, dict):
                    reject("subs must be an object", "subs")
                else:
                    broken = self._first_broken_pattern(patterns)
                    if broken is not None:
                        problems.append(Problem(where, "regex", broken, "not a valid regular expression; "
                                                "this node and its children are skipped"))
                        continue
                    rules = (*(RuleBody(RegexSpec(pattern)) for pattern in patterns),
                             *(RuleBody(KeywordSpec(keyword)) for keyword in keys))
                    items.append(CategoryItem(path, description, rules))
                    self._walk(subs, path, items, problems, notes)

    @staticmethod
    def _first_broken_pattern(patterns: Sequence[str]) -> Optional[str]:
        """The first pattern that does not compile, or ``None`` when all do."""
        for pattern in patterns:
            if errors(RegexSpec(pattern)):
                return pattern
        return None

    def write(self, sink: Path, items: Sequence[CategoryItem]) -> tuple[str, ...]:
        """Write category nodes as a nested tree.

        Parameters
        ----------
        sink : Path
            The file to write, replaced if it exists.
        items : Sequence[CategoryItem]
            The nodes. A parent missing from ``items`` is written as an empty node so that its
            children keep their place. Empty fields are left out.

        Returns
        -------
        tuple[str, ...]
            One note for each rule the file cannot hold, which is left out. The file holds a plain
            pattern as ``regex`` and a plain keyword as ``keys``; a rule with a particular text
            field, a keyword threshold, a combination, a lowered confidence, a priority, or one
            that is disabled needs a richer format.
        """
        root: dict[str, Any] = {}
        notes: list[str] = []
        for item in items:
            container = root
            node: dict[str, Any] = {}
            for name in item.path:
                node = container.setdefault(name, {})
                container = node.setdefault("subs", {})
            patterns: list[str] = []
            keywords: list[str] = []
            for body in item.rules:
                kind = self._plain_kind(body)
                if kind == "regex":
                    patterns.append(describe(body.spec))
                elif kind == "keys":
                    keywords.append(describe(body.spec))
                else:
                    notes.append(f"{' > '.join(item.path)}: the rule {describe(body.spec)!r} is not written "
                                 "(this format holds only plain patterns and keywords)")
            node.update(description=item.description, regex=tuple(patterns), keys=tuple(keywords))
        text = json.dumps(self._tidy(root), indent=2, ensure_ascii=False)
        sink.write_text(text + "\n", encoding=self.encoding)
        return tuple(notes)

    @staticmethod
    def _plain_kind(body: RuleBody) -> Optional[str]:
        """``"regex"`` or ``"keys"`` when the file can hold the rule exactly, otherwise ``None``."""
        if (body.confidence, body.priority, body.enabled) != (100.0, 0, True):
            return None
        spec = body.spec
        if isinstance(spec, RegexSpec) and spec.field is MatchField.ANY:
            return "regex"
        if isinstance(spec, KeywordSpec) and spec.threshold == 0.0:
            return "keys"
        return None

    def _tidy(self, level: dict[str, Any]) -> dict[str, Any]:
        """A copy of one level with empty fields removed and the fields in a fixed order."""
        result: dict[str, Any] = {}
        for name, node in level.items():
            entry: dict[str, Any] = {}
            for field in _FIELDS[:3]:
                value = node.get(field)
                if value:
                    entry[field] = list(value) if isinstance(value, tuple) else value
            if node.get("subs"):
                entry["subs"] = self._tidy(node["subs"])
            result[name] = entry
        return result
