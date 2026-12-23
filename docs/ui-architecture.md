# UI architecture: a view layer that knows nothing of the domain

Status: **agreed in outline** (2026-12-23). The application layer (`budgie/app`) is being built now, backend only
(`docs/graph-design.md`, phase 6.3). The viewmodels and the pages wait: **the questions of §6 are answered with the
owner first**, then one page (Groups) is moved as the pattern. This note answers the owner's rule:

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

## 6. Questions for the owner

1. **Snapshot or fine-grained properties?** Proposed: one immutable state snapshot per viewmodel (simple,
   testable, easy to send to a web client), with views redrawing only what changed (the Transactions list
   compares by key). The alternative is one observable per property (closer to Qt's model).
2. **Who formats text?** Proposed: the viewmodel (both front ends say the same thing). The alternative is
   typed values formatted by each view.
3. **One viewmodel per page, or per part?** Proposed: a page viewmodel composed of part viewmodels (filter
   panel, each Overview card), with the shared filter as one viewmodel that both Ledger tabs hold.
4. ~~Is the `app/` layer wanted as a separate layer?~~ Yes (2026-12-23).
5. ~~Order?~~ The API, then one page as the pattern, then the others (2026-12-23).
