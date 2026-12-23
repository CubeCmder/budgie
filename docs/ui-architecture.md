# UI architecture: a view layer that knows nothing of the domain

Status: **decided, one page done** (2026-12-23). The application layer (`budgie/app`) and the pattern (§7, the Groups page) are
built. **The other pages are not being moved now** (the owner, 2026-12-23): they edit through the API's commands, and move onto a
viewmodel when there is a second front end or when they are reworked anyway. This note answers the owner's rule:

> A classic UI split. The view layer of the app has no idea of the domain. Everything is built on top of this
> principle. A web app could be built on top of it without changing it.

"It" is everything below the views. So the layer the views talk to must be free of Qt *and* of the domain's
types, and a second front end (a web app) must be able to drive the same layer unchanged.

## 1. Where we are

- `gui/logic/` is already Qt-free (a test checks it), but it imports the domain (`ledger`, `analysis`,
  `matching`, ...) and returns domain types (`Entry`, `CategoryId`, `Span`, `LedgerState`).
- Pages, widgets and dialogs import the domain directly: about 100 imports of `ledger`, `analysis`,
  `interchange`, `matching`, `readers` and `session` across 31 files.
- Change notification, threading and the shared filter are Qt objects (`ProjectManager` signals,
  `TaskManager` on `QThreadPool`, `FilterHub`), so no other front end could reuse them.
- Settings live in `project/file.py` (`saved_filters`, `view.*`, `last_filter`) and `gui/settings.py`
  (`QSettings`).

## 2. Proposed layers

```
 views        budgie/gui/          Qt widgets only. Import Qt and budgie.viewmodels, nothing else of Budgie.
   │ binds to
 viewmodels   budgie/viewmodels/   One per screen and per reusable part. Plain Python: no Qt, no domain types
   │ calls                         in what it exposes. Holds presentation logic (today's gui/logic).
 application  budgie/app/          Use cases over the domain: open/save a project, session (undo/redo, history),
   │ calls                         commands ("file these transactions under X"), queries, background work, the
   │                               settings stores (owner tables, per-machine settings) behind interfaces.
 domain       graph, schema, analysis, matching, interchange, reports, readers ...
```

`tests/test_layout.py` enforces it: `gui` may import only `viewmodels` (and `utils` for nothing domain-
related, if at all); `viewmodels` may import `app` and the domain but no Qt; `app` imports no Qt and no
`viewmodels`. A web app would be a sibling of `gui/`, importing only `viewmodels`.

## 3. The contract between a view and its viewmodel

1. **State out, as one immutable snapshot.** A viewmodel exposes `state`, a frozen dataclass of plain values
   (text, numbers, booleans, tuples, presentation enums), and notifies when it changes. A view redraws from
   the snapshot. Nothing in it is a domain object.
2. **Intents in, as methods.** `vm.select(key)`, `vm.set_order(Order.CATEGORY)`, `vm.file_under(keys, key)`.
   A view never builds a change, a scope or a query.
3. **Opaque keys.** Rows, categories and accounts are named by `Key` values (opaque, hashable, serialisable
   as text for a web client). Only the viewmodel maps a key to a domain id.
4. **Display-ready values, plus raw numbers where a view draws.** Text is formatted in the viewmodel (money,
   dates, "on pace for $X"), so two front ends say the same thing; a chart also gets plain floats and a
   presentation `Tone` (positive, negative, warning, neutral), never a colour.
5. **Notification without Qt.** A tiny observable in `viewmodels` (`subscribe(callback) -> unsubscribe`).
   The Qt views wrap it in a signal once, in one adapter, and deliver on the interface thread.
6. **Long lists by key and index.** A list viewmodel exposes the ordered keys and `row(key)`, so the
   Transactions tab's `CardWindow` keeps its windowing and a web client can page.
7. **Navigation as intents and events.** "Drill into Food", "show the Overview" are viewmodel intents; the
   shell viewmodel holds the current route; the Qt shell (and a web router) maps routes to pages.
8. **Background work behind an interface.** The application layer runs long work through an `Executor`
   interface (Qt provides one on `QThreadPool`, a web server another). Today's rule stays: a worker reads an
   immutable graph and returns a value; the commit happens on the owner's thread.
9. **Dialogs are viewmodels too.** A dialog viewmodel validates as the person types and returns an intent; a
   confirmation ("this deletes 120 categorizations") is a question the viewmodel raises from `plan_delete`,
   and the view only shows it.

## 4. Settings under this split

- **Project settings** (saved filters, dashboard layout): the application layer defines a `ProjectSettings`
  interface; its implementation uses the kernel container's owner tables (`ui_saved_filters`,
  `ui_settings`). Viewmodels use the interface. Qt never touches the file.
- **Machine settings** (recent projects, reopen on start, import layouts): a `MachineSettings` interface;
  the desktop implements it with `QSettings` (through `gui/settings.py`, so the test redirection stays), a web
  app with whatever it has.

## 5. How it fits the backend plan

`docs/graph-design.md`, phase 6: 6.1 typed violations and `Refused`; 6.2 one write path; 6.3 `budgie/app`; 6.4 the views.
In 6.4 `gui/logic/` moves into `viewmodels/` page by page, and an allow-list in `tests/test_layout.py` names the files not
yet moved and shrinks to nothing. A page is done when its view imports nothing of the domain. Phase 7 (new shapes for
categories and goals) comes after, so it changes viewmodels and not pages.

## 6. Decisions (the owner, 2026-12-23)

1. **One immutable snapshot for each viewmodel**, not one observable for each property. After any change the viewmodel makes a
   new snapshot and the view redraws from it, so nothing on screen is half updated. The cost is redrawing more than needed: a
   long list (the Transactions tab) compares its rows by key and redraws those that changed.
2. **The viewmodel writes the text**, so two front ends say the same thing. Two additions: raw numbers go along where a view
   draws or sorts (a chart, the column of a table), and text about *using the device* ("Right-click transactions…") belongs to
   the view, because it is not true on every front end.
3. **A page viewmodel is made of smaller ones** (the filter panel, each Overview card); a small page has just one. The two
   Ledger tabs hold the **same** filter viewmodel, so `FilterHub`, which copies the state between two panels, goes.
4. **The viewmodel asks "are you sure?"** An intent that needs an answer (`delete_group()`) puts a question in the snapshot, as
   data: its text and its choices. The view shows it as it likes and gives the answer back; nothing is changed before that. The
   rule about when to ask lives in one place and is tested without a window.
5. **The application layer is a layer of its own** (`budgie/app`), so a web server can run the same use cases.
6. **Order:** the API, one page as the pattern, the other pages one at a time.

## 7. The pattern (stage 1: the Groups page)

What every page will copy. It is judged on the Groups page before any other page moves.

**One open project.** `ProjectManager` becomes a thin Qt adapter over `budgie.app.Workspace`: the same public methods and
signals for the pages that have not moved, no logic of its own (each event is one signal; a `Refused` is the text of
`last_error` or `saveFailed`). `gui/settings.py` `QtMachineSettings` gives `MachineSettings` its Qt implementation, with the keys
the app always used. Viewmodels take the `Workspace` (`projects.workspace`), never the manager. *Found in use:* `Workspace`
lacked a `label` on `preview` and `run` (the history labels of the old `apply`) and a `session` for the adapter, which still
hands the `Session` to the older pages; both were added.

**`budgie/viewmodels/`** (plain Python; imports `app` and the domain, never Qt, `gui` or `budgie.graph`):

- `base.py`, `ViewModel[S]`: `state -> S`, the immutable snapshot, **built when it is read** after something changed and kept
  until the next change (a snapshot built from another version of the ledger is never served, subscribed or not); `subscribe(callback) -> unsubscribe`, where the callback is told *that* something changed, not what.
  So a hidden page costs nothing: it is told, and reads the snapshot when it is shown (what `ReloadingPage` does now).
  *Found in use:* a viewmodel follows the workspace (`WATCHES`: the events that change its snapshot) only while it has a
  subscriber, so a window that is deleted leaves no listener behind; a dialog's viewmodel watches nothing.
- `keys.py`, `Key`: the opaque text a view names things by. Only a viewmodel turns it into an id. A key that names nothing any
  more is ignored by an intent that only looks, and refused by one that edits.
- `prompts.py`: `Notice(title, text)` ("this could not be done") and `Question(title, text, choices, default)`, both data in the
  snapshot (`prompt`); a `Choice` has its words and a role (accept or reject), and `default` is the safe one. A `Refused` from a
  command becomes a `Notice` in one place, `ViewModel._attempt`. Any other exception is a bug and goes through: `gui/binding.py`
  `acting` catches it, tells the person (`prompts.fault_notice` says whether the change was made all the same) and prints the
  traceback, as `apply_or_warn` does. `acting` also shows the prompt the intent raised, after the intent and never from a redraw.
- One module for a page (`groups.py`), one class for each dialog that a page opens (`GroupForm`, `TransactionPicker`): an intent that
  needs a dialog returns the dialog's viewmodel, and the view shows it. *Found in use:* the dialog's viewmodel does the edit
  itself on `submit` (the view only hands over what was typed), because the other way (the dialog returns values and the page
  edits) would leave the refusal with nobody to show it to. A refused form stays open with what was typed. The Transactions page
  uses the same `GroupForm` with the keys of its selection. The new group is chosen on the page through a callback the form is
  given and calls just before the group is made.
- Words shared by pages (`money.py`, `text.py`) move here from `gui/logic/`, where a one-line re-export stays for the pages that have
  not moved.

A view holds its viewmodel as `_vm` and calls it only inside `with acting(self, self._vm):`, opening a dialog included; `state` may be
read anywhere. A test checks every moved view, because a forgotten `acting` would drop a refusal without a word.

**What is whose.**

| The viewmodel | The view |
|---|---|
| which group is chosen, what is checked in the picker, the search text | which table rows are highlighted, scroll position, focus |
| every sentence about the data, formatted money and dates | words about using the device ("Right-click ..."), button captions, tooltips |
| raw values beside the text where a view colours or sorts (`amount`) | the colour of a sign, fonts, spacing |
| the colour a person's data holds (a group's dot), from the list of colours it was given | the palette that list comes from |

**The Qt side.** One adapter (`gui/binding.py`: `Binding`, `acting`) turns a viewmodel's callback into a signal (delivered at once, on
the thread that changed it), ends the subscription with the widget, and shows prompts. A page that is only a view derives from
`ReloadingPage` unchanged; a table of texts is `TransactionTable.set_rows`. A page is given its viewmodel in its constructor; `gui/app.py`, the composition root, makes
both. Going to another page is a callback the composition root gives the viewmodel, until there is a shell viewmodel.

**What keeps it so.** `tests/test_layout.py`: `viewmodels` imports no Qt, no `gui`, no kernel; a file of `gui/` imports nothing of the
domain or of `app` unless it is on the list of files not yet moved, and that list must be exact, so it can only shrink.
A viewmodel is tested without Qt; the page keeps its smoke tests and must look the same, pixel for pixel.
