"""Errors shared by the parts of ``budgie`` that compute a change before it is applied, and the one protocol of refusal.

A *refusal* is something the application declines to do for a reason a person can act on: an edit that would break a
reference, a plan made for a state that has moved on, a project file that cannot be used. Every refusal is a
``Refused`` that carries typed violations, so the top of an application needs one ``except Refused`` and one place that
shows it. Anything else that is raised is a bug and must look like one.

A violation follows a small protocol, structurally: no layer needs to import another's classes. It holds every fact
its sentence needs, ``render()`` reads only those fields, and ``code`` (a member of an enum that the layer owns)
says which kind it is without anyone parsing a sentence. The kernel (``budgie.graph``) imports nothing of Budgie,
so its violations satisfy this protocol without importing it.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar, Protocol, runtime_checkable


@runtime_checkable
class Violation(Protocol):
    """What a violation is, whichever layer made it.

    Attributes
    ----------
    code : Enum
        Which kind it is: stable, for a form, a test or a web client.
    """

    @property
    def code(self) -> Enum:
        """Which kind of violation it is."""
        ...

    def render(self) -> str:
        """One sentence for a person, made from the violation's own fields (never from a graph or a state)."""
        ...


class Refused(Exception):
    """The application declined to do something, and says why with typed violations.

    ``str(error)`` is the violations' sentences joined with ``"; "``. The violations are the data: a caller that wants to
    colour a field or count the problems reads ``violations``.

    Parameters
    ----------
    violations : Sequence[Violation]
        What is wrong, at least one.

    Attributes
    ----------
    violations : tuple[Violation, ...]
        The same, in the order given.

    Raises
    ------
    ValueError
        When no violation is given: a refusal that says nothing is a bug.
    """

    def __init__(self, violations: Sequence[Violation]) -> None:
        if not violations:
            raise ValueError("a refusal needs at least one violation")
        self.violations: tuple[Violation, ...] = tuple(violations)
        super().__init__(self.violations)

    def __str__(self) -> str:
        return "; ".join(each.render() for each in self.violations)


class StaleCode(Enum):
    """Which stale thing a ``PlanStale`` is about."""

    PLAN_STALE = "plan_stale"


class PlannedWork(Enum):
    """The work whose plan went stale; the value is the noun of the sentence."""

    IMPORT = "import"
    CATEGORY_UPDATE = "update"
    CATEGORIZATION = "categorization run"


@dataclass(frozen=True, slots=True)
class PlanStale:
    """A computed change was applied to a state other than the one it was computed for.

    Attributes
    ----------
    work : PlannedWork
        What was planned.
    """

    work: PlannedWork
    code: ClassVar[Enum] = StaleCode.PLAN_STALE

    def render(self) -> str:
        if self.work is PlannedWork.CATEGORIZATION:
            return "the ledger changed since this categorization run was computed; run it again"
        return f"the ledger changed since this {self.work.value} was planned; plan it again"


class StalePlanError(Refused, RuntimeError):
    """Raised when a computed change is applied to a state other than the one it was computed for.

    Imports and categorization runs decide things by looking at one state. Applying their result to
    a different state would act on facts that may no longer be true, so they refuse instead.

    Parameters
    ----------
    work : PlannedWork
        What was planned.
    """

    def __init__(self, work: PlannedWork) -> None:
        super().__init__([PlanStale(work)])
