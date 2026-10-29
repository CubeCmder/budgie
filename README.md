<p align="center">
  <img src="budgie/assets/budgie_no_bg.png" width="360" alt="Budgie, the mascot: a green budgerigar standing on a stack of gold coins">
</p>

# Budgie

Personal budgeting that never changes your data behind your back. Budgie imports bank statements, sorts
transactions into categories with rules, and shows **what a change will do before it does it**. Every change
can be undone, and your work is saved to one small file as you go.

> **Status: porting.** The new core described here is complete and tested, and the desktop app runs on it
> (`uv run budgie-ui`): Dashboard, Transactions, Accounts & Persons, Categories and Import are ported with
> their original look. The Export page and transfer expansion are still to come.

---

## What works today

- **Import bank statements (CSV)** with any column layout. Dates, amounts and delimiters are detected (`19 Jan. 2026`,
  `1.234,56`, `D/MM/YYYY` and more), a bad row is reported with its line number instead of stopping the import.
- **Safe re-imports.** A statement that overlaps one you already imported is recognised: rows with a bank id are
  certain duplicates, and a run of rows you already have is held back for you to decide.
- **Categories and rules.** Import and export a category tree as JSON. Rules are regular expressions and fuzzy
  keywords, combinable with `AND`, `OR` and `NOT`.
- **Auto-categorization with a preview.** The engine ranks matches (subcategory beats category beats type, exact
  beats fuzzy), respects what you categorized by hand, and returns a change you can look at, apply, or undo.
  50,000 transactions against 346 rules take about 7 seconds.
- **Excel report.** One workbook: an editable transactions table (category dropdowns) and a summary sheet per
  category type whose totals are live formulas. `ExcelReport().export(state, "report.xlsx")`.
- **A task list for long work.** Auto-categorize runs in the background with a progress bar; the sidebar shows what is
  running, and a click opens the full list with errors and a cancel button. The window stays usable.
- **Undo and redo for everything**, because every edit is a change applied to an immutable snapshot of the ledger.
- **One project file.** SQLite, saved incrementally (a one-row save takes milliseconds), versioned with automatic
  upgrades and a backup, safe in a synced folder such as OneDrive.

---

## Quickstart

```bash
uv sync --extra dev      # create .venv and install everything
uv run pytest            # run the tests
uv run budgie-ui         # the desktop app
```

The whole loop, from nothing to a categorized, saved ledger (this exact code is run against the sample files):

```python
from pathlib import Path
from uuid import uuid4

from budgie.matching.categorizer import categorize
from budgie.interchange import Import
from budgie.interchange.formats.csv_format import CsvFormat
from budgie.interchange.formats.json_format import JsonCategoryFormat
from budgie.interchange.subjects.categories import CategorySubject
from budgie.interchange.subjects.transactions import TransactionSubject
from budgie.project import AutoSave, ProjectFile
from budgie.readers.parsed import ColumnMapping
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.session.session import Session
from budgie.ledger.state import LedgerState

project = ProjectFile.create("household.budgie")      # a new project file
session = Session(LedgerState())                       # the working state, with undo and redo
AutoSave(session, project)                             # every change is saved as it is made

# Categories, with their rules, from a JSON file
plan = Import(CategorySubject(), JsonCategoryFormat()).prepare(session.state, Path("categories.json"))
session.apply(plan.verdict())

# An account, and a bank statement imported into it
account = AccountRecord(uuid4(), "Amex", AccountType.CREDIT_CARD)
session.apply(lambda state: state.with_accounts([account]), "Add account")
layout = ColumnMapping(date="Date", amount="Amount", description="Description", merchant="Merchant")
plan = Import(TransactionSubject(account.id), CsvFormat(layout)).prepare(session.state, Path("statement.csv"))
print(len(plan.fresh), "new,", len(plan.known), "known,", len(plan.suspected), "held back,", len(plan.problems), "problems")
session.apply(plan.verdict())

# Categorize with the rules: look first, then keep it
preview = session.preview(categorize(session.state, type_fallback=True))
print(preview.report)
session.commit(preview)
session.undo()                                         # ...or take it back
```

Reopen it later with `project, state = ProjectFile.open("household.budgie")`.

---

## Ideas the code is built on

| Idea | What it means |
|---|---|
| **Immutable ledger** | `LedgerState` is a snapshot of six stores. A change makes a new snapshot and shares everything that did not change. |
| **Session** | Holds the current snapshot with undo and redo. `preview` computes a change and its diff; `commit` applies it. |
| **Import / Export** | One vocabulary for every file format and kind of data: a **Format** (how bytes look), a **Subject** (what moves), a **Batch**, a **Plan** and a **Verdict** (your decision). |
| **Links** | Every reference between stores is declared once (`ledger/links.py`): what a delete cascades to, what is cleared, what is kept. |
| **Time** | Dates are timezone-aware and stored in UTC. A statement date is midnight UTC of that day, so `.date()` is always the day the bank printed. |

---

## Project layout

```
budgie/                     the package
├── ledger/                                 the immutable model: state, index, diff, links, ids, grouping
│   ├── records/                            frozen records: person, account, transaction, category, rules
│   └── graph/                              node API: rich, state-bound views over the records
├── analysis/                               entries (a transaction with its account and category) and scopes, for any reader
├── matching/                               rule matching (matcher.py) and the categorization engine
├── session/                                undo / redo, preview / commit, history
├── readers/                                CSV parsing: delimiters, dates, money, column mapping
├── project/                                the SQLite project file: tables, migrations, autosave
├── interchange/                            import and export: formats, subjects, plans
├── reports/                                Excel report
├── gui/                                    the desktop app (PyQt5)
│   ├── logic/  pages/  dialogs/  widgets/  Qt-free logic, then the screens, windows and small widgets
│   └── app.py  style.py  project_manager.py  tasks.py
├── utils/                                  errors, progress callback, time helpers, memo
├── assets/budgie.png                       the mascot
└── DIARY.md                                ideas and issues log
tools/                      resource builder and the showcase script
tests/                      the test suite, in folders that mirror the packages
samples/                    made-up statements for two people, plus categories (for demos and tests)
dev_files/                  sample statements and categories.json (not tracked)
```

---

## Developing

```bash
uv run pytest                              # tests
uv run --with mypy mypy --strict budgie    # types (memo.py is a known leftover, see the diary)
```

`budgie/DIARY.md` is the project's diary: planned features, the current horizon and known issues.
