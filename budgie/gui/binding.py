"""
budgie/gui/binding.py

The one adapter between a viewmodel and Qt. A view imports Qt and ``budgie.viewmodels`` and nothing else of Budgie, and
this module is what it uses to follow a viewmodel and to carry out an intent:

* ``Binding(viewmodel, owner)``: its ``changed`` signal is emitted whenever the viewmodel's snapshot changed, and the
  subscription ends with the owner widget (both ends: the viewmodel forgets the callback, and with it the workspace).
* ``acting(parent, viewmodel)``: wraps one intent that a slot calls. Afterwards it shows the prompt that the intent raised
  (a notice, or a question whose answer it gives back), never from a redraw; a bug that the intent raised is told to the
  person and printed, because an exception that leaves a Qt slot ends the process.
"""
from __future__ import annotations

import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtWidgets import QMessageBox, QWidget

from budgie.viewmodels.base import ViewModel
from budgie.viewmodels.prompts import ChoiceRole, Notice, Question, fault_notice

#: How a choice of a question sits in a box: a yes and a no, as the standard buttons are.
_ROLES = {ChoiceRole.ACCEPT: QMessageBox.ButtonRole.YesRole, ChoiceRole.REJECT: QMessageBox.ButtonRole.NoRole}


class Binding(QObject):
    """Turns the callback of a viewmodel into a Qt signal, for as long as a widget lives.

    Parameters
    ----------
    viewmodel : ViewModel[Any]
        What to follow.
    owner : QWidget
        The view. The binding is its child, and the subscription ends when it is destroyed.

    Attributes
    ----------
    changed : pyqtSignal()
        Emitted, on the thread that changed the viewmodel, after each change of its snapshot. Read ``viewmodel.state`` then.
        Connect it to a bound ``@pyqtSlot`` method, never to a lambda.
    """

    changed = pyqtSignal()

    def __init__(self, viewmodel: ViewModel[Any], owner: QWidget) -> None:
        super().__init__(owner)
        # A plain function ends it: it holds the viewmodel's subscription and no Qt object, so it may run as the owner dies.
        self.destroyed.connect(viewmodel.subscribe(self._relay))

    def _relay(self) -> None:
        """The viewmodel changed."""
        self.changed.emit()


@contextmanager
def acting(parent: QWidget, viewmodel: ViewModel[Any]) -> Iterator[None]:
    """Carry out one intent for a slot: show what it raised, and keep a bug from leaving the slot.

    Use it as ``with acting(self, self._vm): self._vm.delete_group()``.

    Parameters
    ----------
    parent : QWidget
        The window that the boxes open over.
    viewmodel : ViewModel[Any]
        The viewmodel whose prompt is shown afterwards.
    """
    try:
        yield
        settle(parent, viewmodel)
    except Exception as error:      # a bug of Budgie, not of the person: it must not leave the slot
        traceback.print_exc()
        notice = fault_notice(error)
        QMessageBox.warning(parent, notice.title, notice.text)


def settle(parent: QWidget, viewmodel: ViewModel[Any]) -> None:
    """Show the prompt that is waiting, give the answer back, and go on while the answer raised another.

    Parameters
    ----------
    parent : QWidget
        The window that the box opens over.
    viewmodel : ViewModel[Any]
        The viewmodel whose snapshot holds the prompt.
    """
    while (prompt := viewmodel.state.prompt) is not None:
        if isinstance(prompt, Notice):
            viewmodel.dismiss()
            QMessageBox.warning(parent, prompt.title, prompt.text)
        else:
            viewmodel.answer(_ask(parent, prompt))


def _ask(parent: QWidget, question: Question) -> int:
    """Ask a question in a box and return the index of the choice, or the default when the box was closed."""
    box = QMessageBox(QMessageBox.Icon.Question, question.title, question.text, QMessageBox.StandardButton.NoButton, parent)
    buttons = [box.addButton(f"&{choice.text}", _ROLES[choice.role]) for choice in question.choices]
    box.setDefaultButton(buttons[question.default])
    box.exec_()
    clicked = box.clickedButton()
    return buttons.index(clicked) if clicked in buttons else question.default
