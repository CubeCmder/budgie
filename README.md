<p align="center">
  <img src="budgie/assets/budgie_no_bg.png" width="360" alt="Budgie, the mascot: a green budgerigar standing on a stack of gold coins">
</p>

---
# Budgie

A personal budgeting app that never changes your data behind your back.

Budgie reads your bank statements, sorts the transactions into categories with rules you write, and shows you **what a
change will do before it does it**. Every change can be undone, and your work is saved to a single file as you go.
Nothing leaves your computer.

Budgie has two faces that share one engine:

- **The desktop app** is for everyday use: import, review, categorize, explore.
- **The Python library** is for scripts and automation: the same operations, without a window.

---

## In the desktop app

Start it with `uv run budgie-ui`. It reopens the project you used last.

- **See where the money goes.** The Overview shows income, expenses, savings and net for any period, spending over
  time, the top categories, your latest transactions and how much of the ledger is categorized. Click a bar, a slice
  or a category to see the transactions behind it.
- **Browse and edit every transaction.** Search, multi-select and edit as many as you like, in a comfortable or a
  compact layout. The list stays fast with tens of thousands of rows.
- **Filter the way you think.** Filter by person, account, group, date, amount, status or category. Pick a week, a
  month, a quarter or a year with one click and step to the one before or after, or type any range. Save a filter
  under a name and call it back later.
- **Import any bank statement.** Pick a CSV file and map its columns once; Budgie remembers the layout for each
  account. It detects delimiters, encodings, date formats (`19 Jan. 2026`, `D/MM/YYYY`) and money formats
  (`1.234,56`). A bad row is reported with its line number instead of stopping the import.
- **Import twice without fear.** A row with a bank id that you already have is skipped. A run of rows you already have
  is held back for you to decide.
- **Several people, several accounts.** Keep accounts per person. Two people can each have a "Chequing" without a mix-up.
- **Categories and rules.** A three-level tree: type, category, subcategory. A rule is a regular expression or fuzzy
  keywords, combined with AND, OR and NOT, and can be limited by amount or date. The rule editor shows live samples
  of what it matches while you type. Load a whole tree with its rules from a JSON file, with a preview of what it
  would add. Or bring the categories you have up to date with a file: missing rules are added, a changed
  description is taken over, and rules the file lacks are removed only if you ask.
- **Auto-categorize with a preview.** The best match wins (subcategory over category, exact over fuzzy). Categories you
  set by hand are never replaced. You see the result before you keep it. Long work runs in the background with a
  progress bar and a cancel button.
- **Groups.** Collect transactions that belong together (a trip, a renovation) without changing how they are
  categorized. A group has its own totals and can be isolated on the Overview.
- **Audit.** Check the ledger for trouble: the same line imported into two accounts, runs of repeated lines, and
  transfers between your accounts that have no matching other side. Fixes are changes like any other, so you can undo them.
- **Export part of the ledger as a project of its own.** Choose it with the same filter panel as the Ledger: search, dates,
  persons and accounts, groups, status, amount and categories, and the saved filters. The transactions it lets through are
  exported, and so are the accounts and the categories it names. Tick what comes along (the transactions, their categories,
  the rules, the groups) and see what the file will hold before you write it. Without the transactions you can share a
  category tree with its rules and nothing private. The result is a normal Budgie project that you can open, hand on or
  keep as an archive. Your open project is never touched.
- **Undo and redo for everything.** A history list (Ctrl+H) names each step in words and jumps to any point in one click.
- **Autosave.** Every change is saved the moment you make it.

## In code only

Everything above also works from Python. Some things exist only here:

- **Excel report.** One workbook with an editable transactions table (category dropdowns) and a summary sheet per
  category type whose totals are live formulas (needs Excel 365). `ExcelReport().export(state, "report.xlsx")`.
- **Export of categories as JSON.** Write a category tree with its rules to a file, to move it to another project.
- **Export from a script.** `export_project(state, ExportSelection(Scope((DateRange(date(2026, 1, 1)),))), "part.budgie")` writes
  the same project file as the Export page, and `extract(state, selection)` gives the smaller ledger without writing.
- **Previews you can inspect.** `session.preview(change)` returns the new ledger and a diff without applying anything.
- **Ledger analysis.** Totals by any key, over any set of transactions, in exact `Decimal` arithmetic.

### Quickstart

```bash
uv sync --extra dev      # create .venv and install everything
uv run pytest            # run the tests
```

From nothing to a categorized, saved ledger (this code is run against the sample files):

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

The `samples/` folder holds made-up statements for two people and a category tree with about 350 rules, so you can try
Budgie without using your own data.

---

## How it works

| Idea | What it means |
|---|---|
| **Immutable ledger** | The ledger is a snapshot. A change makes a new snapshot and shares everything that did not change, which is what makes preview and undo cheap and safe. |
| **Everything is a change** | Imports, categorization, edits and audit fixes all go the same way: preview, then keep. Each has a label, which is the text of the history. |
| **One project file** | A small SQLite file, saved a little at a time, upgraded automatically (with a backup first), and safe in a synced folder such as OneDrive. |
| **Plain money** | Expenses are negative. Amounts are exact decimals, never floats. Dates are stored in UTC, so a statement date is always the day the bank printed. |
| **Private by design** | No account, no network. Your statements and your project file stay on your machine. |

---

## Project layout

```
budgie/                     the package
├── graph/                  the graph kernel: typed records, checks, deltas and the file format; knows nothing of money
├── ledger/                 the immutable model: schema, state, records, violations
├── analysis/               entries (a transaction with its account and category), scopes, totals, audit checks
├── matching/               rule matching and the categorization engine
├── session/                undo / redo, preview / commit, history
├── readers/                CSV parsing: delimiters, dates, money, column mapping
├── project/                the SQLite project file, autosave
├── interchange/            import and export: formats, subjects, plans
├── reports/                Excel report
├── app/                    the use cases without a screen: the open project, one command for each edit
├── gui/                    the desktop app (PyQt5)
└── utils/                  errors, progress callback, time helpers
tests/                      the test suite, in folders that mirror the packages
samples/                    made-up statements and categories, for demos and tests
```

A package imports only from the ones above it in the stack (`graph` and `utils`, `ledger`, `analysis`, then `matching`,
`session` and `readers`, then `project`, `interchange`, `reports`, `app` and `gui`), and a test checks it. Nothing outside `gui` knows
about Qt.

## Developing

```bash
uv run pytest                              # tests
uv run --with mypy mypy --strict budgie    # types
```

`CLAUDE.md` describes the architecture and conventions in detail. `budgie/DIARY.md` is the project's diary: ideas,
the plan ahead and known issues.

## License

GPL v3. See `LICENSE`.
