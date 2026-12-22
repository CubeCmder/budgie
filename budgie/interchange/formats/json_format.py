"""JSON as an interchange format for the category tree.

The file is one nested object. Each key is a category name. Its value may hold ``description``, ``rules``
(a list of rules) and ``subs`` (the children, in the same shape). A rule is an object with a required ``spec`` and
optional ``confidence``, ``priority``, ``enabled`` (false for a disabled rule) and ``constraints`` (amount and date
limits); a setting left out has its default::

    {"Expense": {"subs": {"Food": {"description": "...", "subs": {
        "Groceries": {"description": "...", "rules": [
            {"spec": {"kind": "regex", "pattern": "GROCER", "field": "any"}},
            {"spec": {"kind": "keyword", "keyword": "grocery", "threshold": 0.0}, "priority": 1}]}}}}}}

Specs and limits are written as in the project file (``budgie.project.specs``), so every rule survives a write and a read.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from budgie.interchange.core import Batch, Location, Problem
from budgie.interchange.subjects.categories import CategoryItem, CategoryPath
from budgie.matching.matcher import describe, errors
from budgie.project import specs
from budgie.ledger.records.categories import canonical_kind, refuse_root_name
from budgie.ledger.records.rules import RuleBody

_FIELDS = ("description", "rules", "subs")  # also the order they are written in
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


def _rule_data(body: RuleBody) -> dict[str, Any]:
    """A rule as one entry of ``rules``; settings at their default are left out."""
    data: dict[str, Any] = {"spec": specs.to_data(body.spec)}
    if body.confidence != 100.0:
        data["confidence"] = body.confidence
    if body.priority != 0:
        data["priority"] = body.priority
    if not body.enabled:
        data["enabled"] = False
    if body.constraints:
        data["constraints"] = specs.constraints_to_data(body.constraints)
    return data


def _rule_body(data: Any) -> RuleBody:
    """Rebuild a rule from one entry of ``rules``.

    Parameters
    ----------
    data : Any
        The entry as read from the file.

    Returns
    -------
    RuleBody
        The rule.

    Raises
    ------
    ValueError
        If the entry is not an object with a valid spec, or a setting or limit is of the wrong type or invalid.
    """
    if not isinstance(data, dict) or "spec" not in data:
        raise ValueError("a rule must be an object with a spec")
    unknown = sorted(set(data) - {"spec", "confidence", "priority", "enabled", "constraints"})
    if unknown:
        raise ValueError(f"unknown setting(s) {', '.join(map(repr, unknown))} in a rule")
    if not isinstance(data["spec"], dict):
        raise ValueError("the spec of a rule must be an object")
    spec = specs.from_data(data["spec"])
    if errors(spec):
        raise ValueError(f"the spec {describe(spec)!r} is not valid: {'; '.join(errors(spec))}")
    confidence, priority, enabled = data.get("confidence", 100.0), data.get("priority", 0), data.get("enabled", True)
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ValueError("confidence must be a number")
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise ValueError("priority must be a whole number")
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false")
    return RuleBody(spec, float(confidence), priority, enabled, specs.constraints_from_data(data.get("constraints", [])))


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
            kind = canonical_kind(name) if not prefix else name
            path = (*prefix, kind if kind is not None else name)
            where: Location = " > ".join(path)

            def reject(message: str, field: Optional[str] = None) -> None:
                problems.append(Problem(where, field, "", message + "; this node and its children are skipped"))

            if not name.strip():
                reject("the name is blank")
            elif kind is None:
                reject(refuse_root_name(name))
            elif len(path) > _MAX_DEPTH:
                reject(f"the tree is more than {_MAX_DEPTH} levels deep")
            elif not isinstance(body, dict):
                reject("the node must be an object")
            else:
                unknown = sorted(set(body) - set(_FIELDS))
                if unknown:
                    notes.append(f"{where}: unknown field(s) {', '.join(map(repr, unknown))} ignored")
                description = body.get("description", "")
                rule_data = body.get("rules", [])
                subs = body.get("subs", {})
                if not isinstance(description, str):
                    reject("description must be text", "description")
                elif not isinstance(rule_data, list):
                    reject("rules must be a list", "rules")
                elif not isinstance(subs, dict):
                    reject("subs must be an object", "subs")
                else:
                    try:
                        rules = tuple(_rule_body(entry) for entry in rule_data)
                    except ValueError as error:
                        reject(f"a rule in rules is not valid ({error})", "rules")
                        continue
                    items.append(CategoryItem(path, description, rules))
                    self._walk(subs, path, items, problems, notes)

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
            Notes about rules left out of the file. Always empty: every rule is written.
        """
        root: dict[str, Any] = {}
        for item in items:
            container = root
            node: dict[str, Any] = {}
            for name in item.path:
                node = container.setdefault(name, {})
                container = node.setdefault("subs", {})
            node.update(description=item.description, rules=tuple(_rule_data(body) for body in item.rules))
        text = json.dumps(self._tidy(root), indent=2, ensure_ascii=False)
        sink.write_text(text + "\n", encoding=self.encoding)
        return ()

    def _tidy(self, level: dict[str, Any]) -> dict[str, Any]:
        """A copy of one level with empty fields removed and the fields in a fixed order."""
        result: dict[str, Any] = {}
        for name, node in level.items():
            entry: dict[str, Any] = {}
            for field in _FIELDS[:2]:
                value = node.get(field)
                if value:
                    entry[field] = list(value) if isinstance(value, tuple) else value
            if node.get("subs"):
                entry["subs"] = self._tidy(node["subs"])
            result[name] = entry
        return result
