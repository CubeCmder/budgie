"""The viewmodels: what a screen shows and what a person can do there, in plain Python, for any front end.

A viewmodel is built on a ``budgie.app.workspace.Workspace`` and gives a view one immutable snapshot (``state``), a way to be
told that it changed (``subscribe``) and its intents as methods. It imports the application layer and the domain, and
nothing of a screen: no Qt (``tests/viewmodels`` proves it in a process of its own), no ``budgie.gui``, no kernel.

* ``base``: ``ViewModel``, the snapshot that is built when it is read, the notification, the refusals as notices.
* ``keys``: ``Key``, the opaque text a view names a record by, and the only place that turns it into an id.
* ``prompts``: ``Notice`` and ``Question``, the two things a viewmodel can say that need an answer or an eye.
* ``groups``: the Groups page and its two dialogs, the pattern of the others.
* ``money``, ``text``, ``presentation``: the words that pages share.
"""
