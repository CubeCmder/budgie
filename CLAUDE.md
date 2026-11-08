# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

The project is called **Budgie** (mascot: a budgerigar on a stack of coins, `budgie/assets/budgie.png`). The package is `budgie/`. The desktop UI is in `budgie/gui/` (the Ledger page with its Overview and Transactions tabs, Accounts & Persons, Categories, Groups, Import, Export, Audit are done).

## Commands

Dependencies and the virtual environment are managed with [uv](https://docs.astral.sh/uv/). Run `uv sync --extra dev` once to create `.venv` and install everything (core deps plus `pytest`/`ofxparse`/`pyqtdarktheme`).

```bash
# Run tests (pytest.ini sets pythonpath=. and testpaths=tests)
uv run pytest

# Run a single test file / a single test
uv run pytest tests/matching/test_categorizer.py
uv run pytest tests/matching/test_categorizer.py::TestRanking::test_priority_breaks_a_tie_of_equal_kind

# Type-check (the package is checked with --strict; memo.py is a known leftover, see the diary)
uv run --with mypy mypy --strict budgie
```

There is no build step. The desktop app is `uv run budgie-ui` (or `uv run python -m budgie.gui.app`); it reopens the last project.
After changing an icon, run `uv run python tools/build_resources.py` to rebuild `budgie/gui/resources_rc.py`.

## Architecture

**Layout.** `utils` (errors, progress, timeutil) < `ledger` (state, index, diff, links, ids, grouping, `records/`, `graph/`) < `analysis` (`Entry`: a transaction with its account, category and groups; `Scope`: criteria that pick entries; `Span`: a closed range of days that knows the span before it (the whole unit before for a month, quarter or year, its own length back for a free range; `previous_like(as_of)` compares like with like, 12 days of March with 12 days of February; `units(Period)` scales an amount per unit to the span; `DateRange.resolve` turns the filter into one; `Period` is a calendar unit, day to year); `aggregate.group_by` adds entries up by any key; `measures` answers the dashboard's questions in `Decimal`, and `flow_amount` is the one rule for what a bucket counts for (an expense is the money out net of refunds, savings the money that moved either way); `compare` sets a span against the part of the one before it that matches (`compare`, `movers`; entries are passed whatever their date and cut by span there); `goal_progress` measures a goal over a span (`goal_progress`, `goals_progress`: cap or target from the category type, the viewed figure of the filters beside the household's, the allowance in dollars for the span by `Span.units` and lowered by the goals above whatever their unit, `allowance`, a standing judged on the pace once a quarter of the span is over); no UI words) < `matching` (specs and the categorization engine), `session` (Session, history), `readers` < `project` < `interchange` < `reports` < `gui`. A package imports only from the ones before it (`tests/test_layout.py` checks it). `gui/` has `logic/` (Qt-free), `pages/`, `dialogs/`, `widgets/`, and at its top the app, `project_manager`, `tasks`, `style`, `views` (the sidebar entries), `welcome` (the frameless window shown while no project is open, and the `Launcher` that swaps it with the main window; the app reopens the last project at startup unless the user turned that off). A project opens in the background (`ProjectManager.open_project_async`: the file is read on a worker through the task manager, then made active on the interface thread) while `widgets/busy.py` shows a spinner (`pyqtspinner`, in the logo's green) over the visible window and a message when the file cannot be opened; `open_project` is the blocking form that tests use) and the icon resources.

Budgie keeps the whole ledger as one **immutable snapshot** and changes it only through **changes** that can be previewed and undone:

```
LedgerState ──(a Change: LedgerState -> LedgerState)──▶ new LedgerState
     │                                                     Session     current state, undo/redo, preview/commit
     ├─ index (derived, rebuilt or carried forward)        ProjectFile SQLite project file, incremental saves
     └─ graph/ nodes (rich, state-bound views)             AutoSave    saves after every change
```

- **`budgie/ledger/state.py`** — `LedgerState`: nine immutable `immutables.Map`s (persons, accounts, transactions, categories, categorizations, rules, groups, memberships, goals). Every mutation is a pure `with_*` / `without_*` method that returns a new state, or `self` when nothing changes. States compare by identity, so "is it saved?" is `state is saved_state`.
- **`budgie/ledger/links.py`** — every reference between stores is declared once (`LINKS`): whether a write needs its parent, and whether deleting a parent cascades, clears or keeps its children. `state.py` reads it; a new connection is one `Link`, no mutation method is edited.
- **`budgie/ledger/index.py`, `diff.py`** — persistent reverse-relation index (ids only, maintained incrementally) and `diff(before, after)`, which also drives incremental saves.
- **`budgie/session/session.py`** — `Session` holds the current state with undo/redo. `preview(change)` computes the new state and its diff without applying it; `commit` applies it. A change may carry a `label` and a `report`. `session.history()` (`budgie/session/history.py`) lists the commits kept (label, what changed, when, undone or not) and `session.jump_to(n)` goes to any of them in one step with one notification; the sidebar's undo/redo buttons, their drop-downs, the History popup (Ctrl+H) and the note after a step (`gui/widgets/history_widgets.py`, wording in the Qt-free `gui/logic/history_rows.py`) are built on them. Give every edit a label that says what it did: it is the text of the history.
- **`budgie/ledger/records/`** — frozen record dataclasses. `TransactionRecord.date` is timezone-aware and always UTC (`budgie/utils/timeutil.py`: a statement date is midnight UTC of that day).
- **`budgie/ledger/graph/`** — the node API (`state.ledger`): snapshot-bound handles that add relationships and change builders to records.
- **`budgie/readers/`** — strict CSV parsing: delimiter/encoding detection, date format inference, money parsing, column mapping. Bad rows are reported with their line numbers, not raised.
- **`budgie/interchange/`** — one vocabulary for all import and export: a **Format** (how bytes look: CSV, JSON), a **Subject** (what moves: transactions, categories), a **Batch**, a **Plan** and a **Verdict**. `Import(subject, format).prepare(state, path)` returns a `Plan`; `plan.verdict(...)` returns a `Resolution`, which is a change with a report. `Export(subject, format).run(...)` is the mirror. Importing categories only adds (a known path is never touched); `interchange/category_sync.py` (`plan_sync`) is the other half: it brings existing categories up to date with a file (adds missing rules, takes a changed description, removes rules the file lacks only when asked) as one undoable change. `interchange/exporter.py` is the other direction for a whole part of the ledger. An `ExportSelection` is one `Scope` (the same conditions that filter the transactions on the Ledger) plus five switches (`keep_transactions`, `keep_categorizations`, `keep_rules`, `keep_groups`, `keep_goals`), and the scope decides three things at once: the transactions it lets through, the accounts it names (`Scope.named_accounts`, from `InAccounts`; an account stays when the other conditions leave it no transaction) and the category definitions it names (`categories_named_by`, from `InCategories` and `UnderCategory`; the parents of a named category come too). No criterion on accounts or categories means all of them. So there is one choice of accounts and one of categories, never a transaction whose account or category is missing. The pure `extract(state, selection) -> Extraction` (the smaller `LedgerState`, `ExportCounts` and `notes`) adds what the records need (the owners of the accounts, the parents of a category) and unlinks what would point at something left out (a categorization loses its link to a rule that is not exported; a goal on a group that is left out is left out with a note, a goal on an exported category comes like its rules). `export_project(state, selection, sink, overwrite=, protect=)` writes the result with `ProjectFile.create` (whole or not at all; never over a `protect`ed file such as the open project; no saved filters or layouts, they are the person's and the machine's). Ids are kept, so a record in the export is the same record as in the source. The default selection returns the ledger itself.
- **`budgie/matching/`** (`matcher.py` compiles and describes specs, `categorizer.py` is the engine; the `Categorization` record is `ledger/records/categorization.py`) — rules (regex and fuzzy keyword specs, combinable) and the categorization engine. `categorize(state, ...)` returns a change with a report; `OverridePolicy` says which existing categorizations it may replace.
- **`budgie/reports/`** — `ExcelReport().export(state, path, accounts, date_range)` writes the Excel workbook (needs Excel 365 for `XLOOKUP`): an editable transactions table plus formula-driven summary sheets per category type. `build_rows` is the testable data layer. It never changes the state.
- **`budgie/project/`** — the project file (SQLite): tables declared in one registry, versioned with migrations (backup first), revision check against outside changes, `AutoSave`.
- **`budgie/gui/`** — the PyQt5 desktop app. `style.py` holds the look (palette tokens, QSS, icons). `ProjectManager` owns the open project (a `Session` + `ProjectFile` + `AutoSave`) and emits `projectChanged` / `stateChanged`; **pages never hold data, they redraw from `projects.state` on `stateChanged` and edit only through `projects.apply(change, label)`**, so every edit is saved and undoable (Ctrl+Z / Ctrl+Y). A page that shows the ledger derives from `widgets/lazy.py` `ReloadingPage`: connect the signals to `_request_reload` and write `_reload`; a page that is not visible only notes that it is stale and redraws when it is shown (`MainWindow._switch_page` also refreshes it). `build_entries` keeps the entries of the last state it served, so the pages share one result. Logic that needs no Qt lives in `gui/logic/` and is unit-tested (a test checks it imports no Qt); the `Entry` rows come from `budgie/analysis/entries.py` and the filter panel becomes a `Scope` through `filter_state.py`. The wording of an entry (`presentation.py`) stays in the GUI. The card list of the Transactions tab is a `CardWindow` (`widgets/card_window.py`, a scroll area that the page gives rows to with `rebuild(ids, anchor, keep_heights, spacing, empty_text)` and that asks the page's `make_card(index)` for a card): it keeps a *window* of cards (`_FIRST`, `_CHUNK`, `_MAX_DRAWN`; a card is a widget tree whose layout cost grows with the number of cards in the list), adds a few when the view nears an end of the window (`_adjust_window`), drops the cards far from the view, and the rows without a card keep their room in a blank above (`_top`) and one below (`_bottom`), sized from the measured height of each row (`_heights`, `sizeHint`) or the average, so the scrollbar stands for the whole list (its range and handle stay put) and dragging the handle moves the window (`_rewindow`, after the drag has paused for `_SETTLE_MS`). Positions are worked out from the heights, never read from the geometry of a card that was just added (the layout has not run yet). A rebuild (an edit, a change of the filter or of the density) brings the view back to the same transaction (`Anchor`, `CardWindow.anchor()`, `_surviving_row`: the next one that is left when it is gone; the measured heights are kept by transaction id); a new sort, a drill and another project (`TransactionsPage._top_next`) start from the top. So `CardWindow.cards` holds only the cards of the window (`cards[0].index == _lo`) while the page's `_visible` holds every row; code that acts on all rows (select all, shift-click ranges) goes through `_visible` and `_selected_ids`, never the cards. Where the pieces live: `widgets/filter_panel.py` (`FilterPanel`, shared by the two tabs; its Date section has chips (Week, Month, Quarter, Year, All, Custom) and a `‹ ›` stepper above the two date boxes, `widgets/period_bar.py` `PeriodBar` in a sideways-scrolling `widgets/chip_strip.py` `ChipStrip` that fades at an edge with more chips behind it; the two boxes stay the truth, the bar only names the range they hold and moves it in one click, with the Qt-free `logic/period_choice.py` (`choice_of`, `pick`, `step`, `label`) built on `analysis/span.py`; a step never goes where the ledger has no data), `widgets/transaction_card.py` (`TransactionCard` and its small widgets), `dialogs/transaction_editor.py`, the Overview's `widgets/dashboard_cards.py` (the frames), `dashboard_charts.py` and `category_pie.py`, and its cards: a card is an `OverviewCard` (`widgets/overview_card.py`: it builds itself in its constructor, keeps its own options, draws in `refresh(CardContext(entries, view, undated, span, data_span, as_of))` (`entries` are what every filter lets through; `undated` is what every filter but the dates lets through, with `span` the date filter as a `Span` and `as_of` today, for a card that sets one span against another), is known by its entry in the Qt-free registry `logic/card_registry.py` (`CardInfo`: a stable `id` such as `"biggest_movers"` that a saved layout will hold and that never changes once released, the `title`, a one-sentence `description` and a `group` for a gallery, and the default `columns`; `CARDS` is the default layout in order, `card_info(id)` finds one; a test pins every released id), takes `columns` of a 2-column grid placed by `logic/card_grid.py` `place`, and asks for transactions only by its signals `showCategories`, `showPeriod` and `showAll`, which the page relays; `choice_menu` gives its options button a menu), the cards are in `overview_cards.py` (`MoversCard` "Biggest movers", two lists side by side, what grew and what shrank against the matching part of the span before, each row a category with its change and a click that drills into it; its options button has two groups, the bucket (expenses or income) and the rows per list, through `choice_menu(..., menu=)`; the data is `analysis.compare.rose_and_fell`, the words and tone of a row are in the Qt-free `logic/movers_card.py`, the list is `widgets/mover_list.py` and the colour of a tone `widgets/tone.py`; the stat cards above the grid are not cards of it: they show their figure and, under it, how it moved against the matching part of the span before (`StatCard.set_change`; Income, Expenses and Net, not Savings, whose card adds with signs where the comparison counts the money that moved either way; words and tone in the Qt-free `logic/stat_changes.py`, "was $1,000 in February 2026" in the tooltip); the date selector says what the range is compared with under its stepper (`period_choice.compared_with`); the page builds the context with `filter_state.undated_scope`, `span_of` and `data_span`) and `CARD_TYPES` finds a card by id and `build_cards(ids)` makes them in the order of the ids (the registry's order by default; an unknown or repeated id is skipped), so a new card is one entry in the registry, one class with `info = card_info("the_id")` and one name in `CARD_TYPES`, and the page edits nothing (a test checks that the registry and `CARD_TYPES` list the same ids). The modules written with this interface are checked with mypy `--strict` through an override in `pyproject.toml`; a module joins them when it is written or reviewed, and the Categories page's `widgets/category_rows.py`, `category_detail.py` (`CategoryDetail`, the editor on the right; it tells the page what to show through `openRequested` and `willSelect`; its Goal section is a widget of its own, `goal_editor.py` `GoalEditor`, which sets, edits and removes the goal of the category (an amount and a unit list) with the changes of `ledger/goals.py` and says "Held to $300 a month by Food" (or "Held to about $69 a week by Food ($300 a month)" for another unit) when a goal above holds it down, with the words and the typing of an amount in the Qt-free `logic/goal_form.py`; the heading and the icon button it shares with `CategoryDetail` are `section_head.py` and `icon_button.py`) and `dialogs/category_dialogs.py`; the Export page is `pages/export_page.py`: it filters with the Ledger's panel (`widgets/export_panel.py` `ExportFilterPanel`, a `FilterPanel` with `SHARED = False`, so it keeps a filter of its own, `KEEP_EMPTY_ACCOUNTS = True` and one more section, "Include", added through the `_add_sections` hook), turns the panel and the boxes into an `ExportSelection` with the Qt-free `logic/export_form.py` (`export_scope` drops the limits that limit nothing, so an untouched panel gives the default selection), shows what `extract` says after a short pause, and writes with `export_project` on a worker through the task manager. A page with a widget of its own on the left uses `master_detail.widget_detail`. Beside them: (a transaction with its account, categorization and category), `import_flow.py` (read, plan and describe an import), `category_ops.py` (rules, names, new categories), `dashboard_data.py` (what the dashboard plots: labels, floats and caps over the `analysis` figures). The accounts of the same panels are grouped under the person who owns them (`widgets/account_filter.py`, model in `logic/account_filter.py`): a person is a tri-state header that folds, and the panel reports only a set of account ids (`FilterState.accounts`), so there is no separate person filter. The Dashboard and the Transactions page are the two tabs ("Overview" and "Transactions") of one page, `LedgerPage` (`pages/ledger_page.py`; the sidebar entry is "Ledger", and `MainWindow._pages` still has "Dashboard" and "Transactions" for the two tabs). A click on a card of the Overview (a ranked category, a slice, a group of bars) is a *drill* (`logic/drill.py`): the Transactions tab shows what was clicked on top of the filter, which is not changed (`LedgerPage.drill_into_categories` / `drill_into_period`, `TransactionsPage._drill`). The tabs give way to a "← Overview" button, the panel stays and still filters; the drill ends on that button, on the sidebar, on another page, on a project change and on `show_view("overview")`, and it is never kept or shared (it is no part of `FilterState`). "Analyze" on the Groups page isolates one group on the Overview. The two panels are kept equal by `FilterHub` (`app.filters`): `apply_state` copies a state without a signal, and the page of the other panel redraws when it is next shown. Filters can be kept: the "Saved filters" menu of the panel stores named filters in the project file (table `saved_filters`, schema version 6; `ProjectFile.save_filter` and friends), outside the ledger, so there is no undo step and no revision change. `logic/saved_filter.py` encodes a filter as the things *taken away* (unchecked accounts, statuses, categories, groups; a date or an amount only when narrowed), so what arrives later is in the filter and a deleted id is dropped on load. `FilterMemory` (`filter_memory.py`) writes the filter in use (after a pause) and, when the per-machine setting `remember_filter` is on (off by default), the project opens with it; `FilterHub.set_pending` hands a waiting filter to each panel when it gets its data, and a project always opens with a clean filter otherwise. The category filter of the Transactions and Dashboard panels is a button that opens a tree window (`gui/dialogs/category_filter_dialog.py`: type > category > subcategory, tri-state boxes, search, counts); its model is the Qt-free `category_filter.py`. A selection is a set of *leaf keys* (`Row.filter_key`: `"uncat"`, `("type", name)`, `("cat", id)`, `("sub", id)`); the roll-up keys other pages send (`("cat", id)` = the category and everything below it) are expanded with `expand_keys`.
- **Goals** (`budgie/ledger/records/goals.py`, `budgie/ledger/goals.py`; schema version 7, table `goals`): a `GoalRecord` is an amount (`Decimal`, positive, in absolute value) that a category *or* a group is held to, per a `GoalUnit` (week, month, quarter, year; a goal on a group may have none, and is then a total). Like a rule it is data beside the ledger, with its own store, index relations (`goals_by_category`, `goals_by_group`) and `LINKS` (a goal goes with its category or group; an undo brings it back). The record does not say cap or target: that follows from the type of the category (an Expense is capped, Income and Savings are targets; Transfer gets none), which the analysis knows. **One goal for a category** (an amount and a unit; setting it again edits that goal, its amount or its unit, and keeps its id; a file may give a category more, `goal_of` takes the first and the next edit leaves one). **The hierarchy:** a goal on a category also limits the goals below it, whatever their unit, so a budget for Food holds Groceries and Coffee to at most its amount though they need not add up to it. The record keeps what the person typed; `limiting_goals(state, goal)` lists the goals above (nearest first). **The scaling rule:** a goal is a rate, and a span turns every rate into dollars (`Span.units`), so goals of different units meet in the dollars of the span looked at: `analysis.goal_progress.allowance(state, goal, span)` is the smallest of the goal's dollars and those of every goal above, and names the goal that lowers it. A weekly $70 under a monthly $300 is free in a 28-day February (280) and held to $300 in a 31-day March (310). Where no span is looked at (the editor) `typical_cap` compares by the average length of a unit (a month is 30.4375 days) and the note says "about". Changes: `set_category_goal` (replaces the goal of the category), `set_group_goal` (edits the goal that exists for that group and unit, never a second one), `remove_goal`. How much of a goal is used up is for `analysis`, not the ledger.
- **Audit** (`gui/pages/audit_page.py`, checks in `analysis/audit.py`): a Tools page with the checks on the left and the result of the chosen one on the right. A check only reads the entries; a fix is a change that the page applies with a label (undoable). Now: `find_duplicate_pairs` (the same date, signed amount and description in more than one account, grouped by the accounts that share them; the user picks the account the lines belong to, the suggestion is the one with fewer transactions; fix `remove_copies`) `find_repeated_runs` (a stretch of days in one account where several different lines (at least `MIN_RUN_DESCRIPTIONS` descriptions) are each seen a multiple of a prime p times; a day counts only when *every* line of it does, so one ordinary expense (seen once) or a count p does not divide ends the run: counts 3 4 2 2 2 give the run 4 2 2 2, and a daily coffee with other expenses between is no run; the factor is the gcd of the counts, the fix `remove_surplus` keeps count/factor copies of each line, hand-filed ones first) and `match_transfers` (transfers paired by opposite amount, two accounts, within 5 days or by `transfer_id`; the rest are listed, no fix). A new check is a function in `analysis/audit.py`, an entry in `AuditPage._make_checks` and a `_draw_*` method.
- **Groups** (`budgie/ledger/records/groups.py`, `budgie/ledger/grouping.py`, `gui/pages/groups_page.py`): a `GroupRecord` is a named set of transactions ("Condo"), a *view* over the ledger that changes nothing about its transactions. A transaction can be in many groups; `MembershipRecord` is one transaction in one group, with an id derived from the pair (so it cannot be in a group twice) and a source (`MANUAL`; `RULE` is reserved for the later rules layer, F-061). Deleting a group or a transaction removes its memberships and nothing else. A group has no flag that hides it: the filter panel has a Groups section instead (a box for each group and one for "No group", and an "only" link on a row), and the `InGroups` criterion of `analysis/scope.py` shows a transaction when it is in at least one checked group (a union, so one in two checked groups counts once). `analysis/groups.py` has the totals of a group. Changes and questions are in `budgie/ledger/grouping.py` (`add_to_group`, `remove_from_group`, `create_group_with`, `members_of`, `groups_of`, `hidden_transactions`). Picking happens on the Transactions page (right-click: Add to group, Remove from group, New group…) and in the Groups page ("Add transactions…").
- **`budgie/utils/progress.py`** — `Cancelled` and the `progress(done, total)` callback shape. A long function (`categorize`) takes an optional `progress` callback; the caller stops it by raising `Cancelled` from the callback. Nothing is changed by a stopped run.
- **`budgie/gui/tasks.py`, `gui/widgets/task_widgets.py`** — the task manager: long work runs on a `QThreadPool`. **A worker never touches the `Session` or a widget**: it reads an immutable `LedgerState` and returns a value (usually a change); `on_done` runs on the interface thread, where it previews/commits (a stale change fails the task instead of applying). `TaskManager` (`app.tasks`) lists tasks, cancels them, cancels project-scoped ones when the project changes, and refuses a second task with the same `exclusive` key. The sidebar pill (`TaskPill`) shows what runs; its popup lists every task with progress, errors and cancel. Auto-categorize is the first user (`categorize_preview.auto_categorize`).
- **`samples/`** — made-up statements (two people, each with a chequing account and one or two cards), scrambled once from real files; `manifest.json` gives each file's mapping, sign convention and rows to skip. Tests use them (`tests/test_samples.py`).
- **`budgie/DIARY.md`** — ideas, the horizon and known issues. It has its own writing rules (ASD-STE100 Simplified Technical English). **Do not change it without the user's permission** (its rule R7), and follow its rules when you do.

## Key Domain Concepts

**Category hierarchy (3 levels):** `CategoryLevel` One → Two → Three (type, category, subcategory). Level One roots are `Income`, `Savings`, `Expense`, `Transfer`. A transaction can be categorized at any level.

**Rules are entities.** A `RuleRecord` has a target category, a spec (`RegexSpec`, `KeywordSpec`, `AllOf`, `AnyOf`, `Not`), optional amount and date limits (`constraints`: `AmountConstraint`, `DateConstraint`), confidence, priority and `enabled`. The spec is required and the limits are a separate field, so a rule always has text to match and cannot be made of limits alone. An amount limit compares the size without its sign (`Direction` picks expenses or income); a date limit reads the UTC day. The engine caches the text matches per description and merchant, then filters them by each rule's limits for each transaction (`categorizer._within_limits`). Show or identify a rule with `describe_rule(rule)`, never `describe(rule.spec)`: two rules that differ only by their limits would look the same (the category sync key and the JSON export depend on it). Deleting a category keeps its rules (detached, never used, can be re-pointed). Deleting a rule clears `matched_rule_id` on the categorizations it made.

**Categorization engine.** Matches weaker than the minimum confidence are dropped *before* ranking, so a weak fuzzy hit cannot hide a strong exact one. Ranking is `(precision, exactness, priority, confidence)`. Manual and imported categorizations are never replaced by `OverridePolicy.SAFE` (the default). `type_fallback=True` files what is left under Income (amount >= 0) or Expense by the sign.

**Sign convention.** Expenses are stored negative. `AccountType.get_sign_convention()` says how an account's files write them; `TransactionSubject` flips the sign for `PositiveIsExpense` (credit cards, loans). `CR`/`DR` markers are not supported.

**Importing and duplicates.** Rows inside one file are never duplicates of each other. A row whose bank id (`external_id`) exists is a certain duplicate (`plan.known`). Without an id, a run of at least `min_run` (3) adjacent rows that already exist is quarantined (`plan.suspected`) until a `Verdict` releases it. A plan is only valid for the state it was made for (`StalePlanError`).

**Account names.** A name is unique for one owner (`ledger/accounts.py`: `account_name_taken`), so two people can each have a "Chequing". Never show or look up an account by its name alone: show `Entry.account_label` (or `account_labels(state)[id]`, which adds the owner when a name is shared), and select, key or save by account id (the import layouts are saved per id).

**Everything is a change.** To edit the ledger, build a change (a function `LedgerState -> LedgerState`, usually from the node API or an `Import`/`categorize` result), `session.preview` it, then `commit`.

## Test Suite

`tests/` mirrors the packages (`tests/ledger`, `tests/matching`, `tests/gui`, ...; `test_layout.py` and `test_samples.py` sit at the top). About 1,140 tests plus subtests, about 30 s in all; `tests/gui/test_gui_smoke.py` drives the real pages on Qt's offscreen platform and is marked `integration`). There is no shared `conftest.py`: each file builds small ledgers itself. Conventions that matter:
- Map iteration order is arbitrary (hash order). Never depend on it in a test; pick records by a property, not with `next(iter(...))`.
- New behavior is checked by *breaking it on purpose*: change the code in a known way and confirm a test fails. Tests that pass either way are not tests.
- Smoke tests read pages they never show: `GuiCase` sets `ReloadingPage.lazy = False`; `tests/gui/test_lazy_pages.py` covers the lazy path.
- Settings (recent projects, startup option, import layouts) come from `gui/settings.py` `app_settings()`; `tests/conftest.py` points it at a temporary file, so a test run never touches the real ones. Never write `QSettings("Budgie", "Budgie")` directly.
- Tests that need `dev_files/categories.json` skip when it is absent (`dev_files/` is not tracked).

Test markers defined in `pytest.ini`: `slow`, `integration`.

Tests may need to be extended in order to lock in some features/behaviors/invariants.

## Working Notes

- **Privacy.** The repo holds only the scrambled `samples/`: no real names, places, shops or amounts, in code, tests, docs or screenshots. Real statements, `categories.json` and project files stay outside git (`dev_files/` is ignored). Analyse a real project file through a copy, and write to one only when the user asks, with the app closed and a backup first.
- **Environment.** Python 3.14, PyQt5. If the repo sits on a synced folder (OneDrive), set `UV_LINK_MODE=copy` and use `uv run --no-sync`, or uv fails with "Access is denied".
- **Screenshots.** Use the real platform plugin (`QT_QPA_PLATFORM=windows`) and the samples. `processEvents` can leave stale widgets in a grab; flush deferred deletes first.
- **Qt traps.** Never call `setUpdatesEnabled(False)` on a page (or anything that can be inside its show event) around a reload: `ReloadingPage` reloads in `showEvent`, and the repaint after re-enabling never came, so the Transactions tab was black and blank on Windows (the offscreen platform does not show it). Never show (`setVisible(True)`, `show()`) a widget that has no parent yet: it becomes a window of its own and flashes on screen (add it to its layout first); `tests/gui/test_ledger_page.py` `TestNoStrayWindows` watches for it. A bare stylesheet on a widget leaks into its tooltips (select by a property, or use `make_transparent`). **Page parts are shared:** a page heading with its subtitle is `widgets/master_detail.py` `page_header` (a page never writes `"page-title"` itself), a page with a list on the left and the chosen item on the right (Groups, Audit) takes its two columns from `master_detail`, its rows derive from `SelectableRow`, and an empty column says why with `hint_label`. **One table for transactions:** every list of transactions as rows is a `widgets/transaction_table.py` `TransactionTable` (cells as text; Description stretches, Amount is right-aligned and green or red) or its `EntryTable` (`set_entries(entries, name=..., checked=...)` for `Entry` rows); a page or dialog never builds a `QTableWidget` of its own (a test checks it). A stylesheet `padding` on `QTableWidget::item` only widens the cell on the right, so the room between columns comes from `widgets/padded_table.py` (a delegate the table installs). A `QPushButton` ignores inner layouts for sizing (use a `QFrame` row). Clear nested layouts recursively, and with `widgets/layouts.py` `clear_layout` (a widget that is only taken out and given to `deleteLater` keeps painting until the event loop deletes it: a ghost for a frame). Give dialogs a default button with `make_default`. Connect to the shared `ProjectManager` with bound `@pyqtSlot` methods, never lambdas: PyQt keeps a lambda (and the widget it captures) connected after the widget is gone, and a slot that touches a deleted widget aborts the process. `GuiCase` deletes each test's window for the same reason; a window left alive is redrawn by every later edit (the smoke tests took six minutes).
- **Edits.** Give every change a label that says what it did: it is the text of the undo history. A hand-made category is `Categorization(target_id)` (source MANUAL), so auto-categorize never replaces it.
- **Known issues.** Two equal exact rules are tie-broken by a random rule id, so the result can differ between runs.
- **Private handoff.** If `dev_files/HANDOFF.md` exists, read it first: it holds the state of the user's real project and open tasks. It is not tracked; never copy its content into the repo.
- **Diary.** Read the Horizon part of `budgie/DIARY.md` for what is next. Do not change the diary without the user's permission.

## End Goal
A personal finance or budgeting app for tracking expenses across categories.

## Features

   - Automatic categorisation:
     - Different layers of categorisation (CategoryType, Category, SubCategory)
   - Loading from csv:
     - Support custom header shapes
     - Automatically or manually resolve transaction type (credit or debit) and adjust transaction sign accordingly
     - Support manual inputs for category through the importer
   - Exporting to report
     - Full transaction list
     - Categories list
     - Per CategoryType/Category/SubCategory breakdown
     - Be able to alter the report post generation (changing a transaction's category) without impacting budgeter session (independently)
   - Support user profiles
     - Remember column mapping per account (for importing csv)
## UI
### 1. Aesthetic Principles

The design follows one governing idea: data is the hero, chrome stays invisible.

**Color palette.** The app background is a very slightly warm off-white (`#F7F6F3`) rather than pure white — softer on the eye for long sessions, and it lets pure-white (`#FFFFFF`) surface cards read as elevated without needing any drop shadow. The sidebar is near-black (`#1C1C1A`), grounding the app and keeping navigation visually separate from content. Three semantic colors carry meaning throughout: a deep green for income (`#1D9E75`), a coral-red for expenses (`#D85A30`), a deep purple for savings (`#7F77DD`). Amber (`#BA7517`) is reserved exclusively for "needs attention" — uncategorized cards, low-confidence badges, warning pills — so it never has to be reinterpreted per screen. A neutral blue accent (`#378ADD`, the same one used for selection and focus) marks manual categorization. CSV-sourced categorization stays neutral gray. Borders sit at a barely-there `#E8E6E0`, primary text at `#1A1A18`, muted text at `#78766E`, and hint text at `#B0AEA6`. Account identity, where it appears as a dot-tag, follows the per-account-type mapping defined alongside the palette tokens.

**Typography.** A single typeface — Figtree — is used everywhere, paired with a structured size scale: small uppercase tracked labels for section headers, a default body size for most content, slightly elevated sizes for subtitles and toolbar labels, and two heading sizes for card titles and page titles. Weights are limited to four steps (regular, medium, semibold, bold) and used sparingly: semibold or bold reserved for headings and amounts, medium for navigation and primary actions, regular everywhere else. Financial figures use tabular numerals so columns align cleanly. Amounts read larger and bolder than the surrounding description text — the eye should land on money first.

**Density.** Compact but not cramped. Transactions render as cards (see §2) with a comfortable variant and a denser compact variant, toggled from the list's density control. Filter panels and stat-card rows avoid wasted vertical space, since both are used constantly during a session.

**Sidebar.** A dark, persistent sidebar suits a desktop tool that stays open for long stretches. Navigation buttons follow a role-based stylesheet pattern (`role="nav"`), with subdued resting text, a brightened hover state, and a clearly distinct active state. Section labels sit above grouped nav items in a small tracked uppercase style. An account balance strip at the sidebar's base gives a glanceable net position at all times — one row per account, colored dot, name, current balance.

**Categorization feedback.** The source badge — auto / manual / csv / needs-review — stays persistent and visible without being loud: green for auto, blue for manual, neutral gray for csv, amber for needs-review. Cards needing attention get a faint amber background wash, just enough for the eye to pick them out while scanning. The primary workflow is the Status checklist's "Needs review" checkbox inside the filter panel (see §2.4): check it, work through the amber cards, uncheck when done.

**No decorative elements.** Corner rounding stays subtle (small, medium, and large radii tokens, used purposefully — small for inputs, medium for buttons, large for cards). No gradients, no colored section headers, no drop shadows. Borders are 1px and barely visible. Charts reuse the same three semantic colors rather than introducing new ones. Color is reserved for meaning, not decoration.

---

### 2. Transactions View

#### 2.1 Layout

A persistent left filter panel sits between the navigation sidebar and the content area. The topbar carries the page title, a subtitle (transaction count, accounts in scope), a filter-panel toggle, and two actions: **Auto-categorize** and **Import CSV** — the same title-plus-actions topbar pattern used on every page.

Below the topbar, a thin subheader row shows the live count ("142 txns · 18 need review") on the left and two icon toggles on the right: sort and density.

#### 2.2 Transaction cards

Each transaction renders as a rounded card with a 1px border. The card emphasizes density on its primary row, with secondary information falling to a second row only when present:

- **Row 1 (always shown)** — checkbox, a colored icon bubble for the category type, the raw bank description (merchant data is sparse and unreliable across institutions, so the description is the dependable identifier), the category pill (`Food › Groceries`, or a dashed italic "Uncategorized" placeholder), the source badge, the date, the amount (bold, colored — coral-red for expenses, green for income), and an edit icon that only appears on hover.
- **Row 2 (conditional)** — dot-tags carrying secondary metadata when applicable: account identity (color per institution), and the merchant name when one was successfully extracted. The row is omitted entirely when neither applies, so simple transactions stay single-line.

Cards needing review get a faint amber background wash. Selected cards get a left border accent and a light tint in the selection-accent blue.

#### 2.3 Multi-select and context menu

- Click selects a card and clears any other selection.
- Ctrl+click toggles a single card's selection without affecting the rest.
- Shift+click selects a contiguous range from the last-selected card.
- Right-click opens a context menu: **Edit Item…** (only when exactly one card is selected), **Categorize Selected**, **Clear Category**, **Delete N Item(s)**, **Select All**, **Deselect All**.

The context menu gets a light skin to match the rest of the app — white background, 1px border in the same tone as card borders, small corner radius, Qt's default heavy drop-shadow suppressed where possible.

#### 2.4 Filter panel (Transactions)

A 280px animated panel (slide + fade via `QPropertyAnimation`), containing:

- **Search** — free-text match against description and merchant.
- **Accounts** — a checklist (default Qt checkbox styling), with a small colored dot-tag beneath each account label indicating institution identity.
- **Status** — a checklist for Auto-categorized / Manual / Needs review, using the same colored dot-tag convention (green / blue / amber).
- **Amount** — a custom-painted dual-handle range slider; flat gray track, solid blue fill between handles, white handles with a blue border, min/max labels above.
- **Categories** — a scrollable checklist with `All` / `None` ghost mini-buttons and a muted count per row.
- **Reset all filters** — a ghost link at the panel's base.

#### 2.5 Category picker

A search-plus-tree popup rather than a flat dropdown — necessary once the hierarchy grows past a couple of dozen subcategories:

- An "Uncategorized" row at the top, followed by a divider.
- Category groups, each with a bold header and indented subcategory rows showing a count.
- Category headers are themselves clickable (an "assign to category" hint appears on hover), supporting category-level assignment per the `CategorizationTarget` precision spectrum — not every transaction needs to be forced down to a subcategory.
- The selected subcategory is highlighted with a blue tint and a checkmark.
- Footer buttons: `Clear`, `Cancel`, `Select`.

---

### 3. Dashboard View

The dashboard is read-only — nothing here is directly editable. It answers "how did this period go?" at a glance.

#### 3.1 Topbar and filters

The topbar carries a filter-panel toggle, the page title, a subtitle (transaction count and categorization percentage for the loaded period), and two actions: **Auto-categorize** and **Re-run**.

The dashboard's filter panel applies to every card on the page. It is the same panel as the Transactions page has, and the two share one state (`gui/filter_hub.py`: a change in one panel is copied to the other, so both pages study the same set). Both pages show a line with the count and the totals of that set (`widgets/set_line.py`). The panel has these dimensions:

- **Persons & accounts** — accounts grouped under the person who owns them; a person is a tri-state header, and the panel reports a set of account ids.
- **Groups** — which groups to include, with a "No group" row for the transactions that are in none.
- **Date range** — From and To dates (the whole span of the data by default; there are no presets).
- **Search, status, amount, categories** — as on the Transactions page.

#### 3.2 Stat cards

Four cards in a row — Income, Expenses, Savings, Net — each a single large number in its semantic color (green, coral-red, purple, and plain near-black for Net, since it can move either direction). A small muted line below each adds context: source count, transaction count, account names.

#### 3.3 Card grid

Every card in the grid shares the same chrome: subtle rounded corners, a 1px border, and a topbar split from the card body by a thin divider line in the same tone as the border, so the two merge cleanly. The topbar's right-hand slot is reserved for card-level controls — typically an options button (gear/ellipsis) for cards with configurable settings, or a "view all" link for cards that pass through to another page. Card type determines what goes there; the slot's exact contract is left open at this stage of the design.

**Grid layout (forward-looking).** The grid should ultimately be responsive and adjust to the application window size, with cards taking the space they need rather than living in fixed slots. The long-term target is a drag-and-drop flow layout: cards can be reordered, closed (removed from the dashboard), and new cards added as more card types are built. The initial implementation can use a fixed-size grid to sidestep the complexity of dynamic layout work; the dynamic version is a later iteration, not a v1 requirement.

#### 3.4 Card types

- **Periodic spending chart** — bar or line chart grouped by Income, Expenses, and Savings across the filtered period, using the same three semantic colors as the stat cards. The options button toggles periodization (daily/weekly/monthly).
- **Top expense categories** — a ranked list: name, proportional bar, dollar amount. No percentages, no pie chart. Five categories by default; the options button adjusts the count.
- **Recent transactions** — minimal: four or five most recent entries, each with a colored category icon, the subcategory label, and the amount. Read-only, with a "view all" link in the topbar slot linking to the Transactions page.
- **Categorization health** — four progress bars showing the source breakdown: auto-categorized (green), manual override (blue), from CSV column (neutral gray), uncategorized (amber). Below the bars, a chip cluster surfaces the most common unmatched description strings.

---

### 4. Open Questions

**Static period label vs. adjustable date filter.** If the sidebar carries a period label, it can fall out of sync with the Dashboard's adjustable date-range filter. Decide whether the sidebar label should track the active dashboard filter dynamically, or whether sidebar and dashboard date scopes should be treated as independent — and, in the latter case, surface the distinction somewhere visible.



## Comments / Docstrings
Every relevant piece of code needs to be properly documented. 
Docstrings should be written in numpy format.
Function docstrings should document all inputs as well as output format/shape.
Class docstrings can be kept concise and document intent and expectations.

Comment lines when the technique or its purpose is not trivially obvious.
In other words, only when the code is trivially obvious that we can omit comments.

Always provide extensive but clean type hints.