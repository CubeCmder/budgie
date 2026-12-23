"""The application layer: the use cases of Budgie without Qt, for a desktop or a web front end.

* ``workspace``: the one open project, with undo, redo and events.
* ``commands``: one function for each edit a person can make.
* ``queries``: the questions a form asks (is this name free, what would a delete take).
* ``settings``: the machine's and the project's settings behind interfaces.
* ``violations``, ``events``: what is refused, and what listeners are told.

It imports the domain and nothing of a screen, and only ``ledger`` and ``project`` import the kernel (``tests/test_layout.py``).
"""
