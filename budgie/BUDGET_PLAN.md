# Budgets and goals: plan

This document plans the budget feature: what it is for, what the person needs from it, the rules it follows, and how it is
built. It sits beside `DIARY.md`, whose entries F-094 to F-098 track the work. The figures in the examples are made up.

Status: **proposed**. The decisions in section 11 are open until the user confirms them.

---

## 1. Terminology

One word for one meaning, in this document, in the code and on screen.

| Term | Meaning | In the code |
|---|---|---|
| **Kind of money** (flow) | The cash-flow bucket of a transaction: Income, Expense, Savings or Transfer. It is the type of its category (the root of the tree), or its sign when it has none. On screen: "Expenses", "Income", "Savings". | `CategoryType`, `Entry.flow`, `flow_amount` |
| **Category** | A node of the category tree: a type (level one), a category (level two) or a subcategory (level three). It holds no budget data. | `CategoryRecord` |
| **Group** | A named set of transactions, a view over the ledger ("Wedding", "Renovation"). | `GroupRecord` |
| **Label** | Whether an expense category is **essential** or **discretionary**. A category without a label of its own follows the nearest label above it; a branch with none is discretionary. | `Necessity`, `necessity_of` |
| **Goal** | An amount per unit of time (per week, month, quarter or year), or a total with no unit (group subjects only). A value: it has no id and does not know what it is set on. | `Goal` |
| **Cap** / **target amount** | What a goal asks for, by the kind of money of its subject: a cap for an expense (spend no more), a target amount for income and savings (reach at least). | `GoalKind.CAP`, `GoalKind.TARGET` |
| **Limit** | The amount that applies to a budget in a range: its goal turned into dollars for the range, or, with no goal, the sum of the limits below it. | `BudgetNode.limit` |
| **Budget subject** | What a budget is set on: a category, a group, or a label (all essential or all discretionary expenses). Always written in full: "subject" alone is the import/export subject of `interchange`. | `BudgetSubject` (`CategorySubject`, `GroupSubject`, `LabelSubject`) |
| **Budget record** | The budget settings of one subject: at most one goal and, for a category, at most one label. One record per subject. | `BudgetRecord` |
| **Budget** | A budget record seen in a range: its limit, what was spent, what is left, its standing. | `BudgetNode` |
| **Budget report** | The answer for a range and a kind of money: the tree of budgets, the totals, the series, what is not counted. | `BudgetReport`, `budget_report` |
| **Range** | The days looked at, chosen with the period bar (a week, a month, a quarter, a year, all, or custom). | `Span` |
| **Period** | One unit of a goal inside a range (one month of a monthly goal). | `PeriodResult` |
| **Standing** | Where a budget is: on track, at risk (the pace would pass the cap or miss the target amount), over, reached, missed. | `Standing` |
| **Not counted** | A budget whose goal has no whole period in the range (a yearly goal in a month); it is left out of every total and listed with the reason. | `BudgetReport.not_counted` |
| **Shared** | A category whose subcategories carry both labels; a goal on it covers both and counts once. | `BudgetNode.shared` |

---

## 2. Context

### 2.1 What exists today

- **Goals.** A `GoalRecord` is an amount that a category or a group is held to, per week, month, quarter or year (a goal
  on a group may be a total, with no unit). It has its own store, index relations and links. The kind of money of the
  category decides whether it is a cap or a target amount.
- **The hierarchy.** A goal on a category also limits the goals below it: a $300 budget on Food holds Coffee to at most
  $300, whatever Coffee's own goal says. `limiting_goals` and `allowance` work this out.
- **The scaling rule.** A goal is a rate; a range turns it into dollars (`Span.units`). A goal of a shorter or equal unit
  is scaled up to the range. A goal of a longer unit is followed over its own period that holds the last day of the
  range ("2026 so far"). Over a free range, a goal is counted by the whole periods of its unit that lie in the range.
- **Where the person meets it.** The goal editor in the Categories page sets one goal per category. The Budget card on the
  Overview shows a bar per budget (or a tick per period), with the pace, what is left and the standing. No screen sets a
  goal on a group.
- **A label column.** Commit `41ce070` (local, not pushed) put `necessity` on `CategoryRecord`. This plan takes it off
  again (section 12, step 1): the label is a budgeting choice about expenses, not a fact about a category.

### 2.2 What is missing

- The person cannot tell **how much they should spend in a month** as one figure, nor how it breaks down.
- There is no distinction between **essential** and **discretionary** spending. That distinction is what a person cuts
  first.
- Budgets live in two places (the editor in Categories, the card on the Overview) and follow two slightly different
  rules (the card shows a yearly goal in a month as "2026 so far").
- The goal record carries its subject as two id fields, which leaves no room for a subject that is neither a category nor
  a group (all essential expenses), and no place for settings that belong to a budget rather than to a goal.
- Part of the budget logic (ordering rows, choosing the worst row inside a closed one) sits in the GUI.

---

## 3. Who it is for and what for

### 3.1 The person

One person or one household managing its own money. They import bank statements, categorize them, and want to know
whether their spending fits what they can afford. They are not accountants. They look at the budget:

- **At the start of a month**, to decide what they can spend.
- **During the month**, to see how much is left and whether they are on pace.
- **After a month, quarter or year**, to see which budgets they kept and which they keep missing.
- **When money is tight**, to see what can be cut: discretionary spending first.
- **Before an event** (a wedding, a move, a renovation), to set what it may cost and follow it as it happens.

### 3.2 The backend user

Someone who uses Budgie from Python, without the window (a script, a report, a test). Every task in section 4 is open to
them through the same functions the window uses. The window only makes the tasks convenient and the answers readable.

---

## 4. Use cases

| ID | The person wants to | Through | When |
|---|---|---|---|
| U1 | Set, change or remove the goal of a category or a subcategory, per week, month, quarter or year | `set_goal`, `remove_goal` on a category subject | now |
| U2 | Set a goal on all essential expenses, all discretionary expenses, or all expenses | `set_goal` on a label subject, or on the Expense root | now |
| U3 | Label a category essential or discretionary, or clear its own label | `set_label` | now |
| U4 | See, for a range, what they can spend: the limit of each level (set or summed), the sum of the limits below, what was spent, what is left, and the standing | `budget_report` | now |
| U5 | See the same by period: for each budget, the periods kept and missed | `budget_report` with `mode=BY_PERIOD` | now |
| U6 | Know which budgets do not count in the range, and why | `BudgetReport.not_counted` | now |
| U7 | Follow spent against the limit period by period, and in total | `BudgetReport.series` | now |
| U8 | Open the transactions behind a budget | drill keys in the report | now |
| U9 | Undo any budget edit, and read it in the history | `LabeledChange` | now |
| U10 | Keep budgets in an export of the project | `ExportSelection.keep_budgets` | now |
| U11 | Hold an event (a group) to a total or to an amount per unit, and follow it | `set_goal` on a group subject, `budget_report` for a group | next |
| U12 | Set target amounts for income and savings with the same tools | the same API, another kind of money | later |
| U13 | Count a yearly goal in a month, split down | an allowance policy (F-097) | later |

---

## 5. What information the person needs

- **One figure per level:** how much they can spend in the range for all expenses, for essentials, for discretionary.
- **Where the figure comes from:** set by them, or the sum of the limits below. When a level is set below that sum, the
  gap ("capped $81 below the sum of its rows: not every budget can be spent in full").
- **Spent and left**, in dollars, and the standing.
- **The breakdown:** each category and subcategory under its label, with its own goal, unit and spent amount.
- **History:** for each budget, which periods were kept ("5 of 6 months"), and a chart of spent against the limit.
- **Honesty about what is left out:** a yearly goal does not count in a month; the page says so and names it.
- **Shared categories** (Groceries essential, Restaurants discretionary under Food): a goal on Food appears under both
  labels, counts once, and says so.
- **For an event:** the total set for it, what is spent so far, what is left.

---

## 6. How it fits the workflow

```
import statements -> categorize -> label categories -> set goals -> review (page, card) -> drill into transactions
        ^                                                                    |
        +---------------------------- adjust goals and labels <-------------+
```

- **Categorize** is unchanged. A new category has no label and counts as discretionary until labelled.
- **The Budget page** is where the person plans: labels, goals, the summary, the chart, the per-period view. The goal
  editor moves there from the Categories page.
- **The Budget card** on the Overview is a summary of the page: the same report, the same rules, fewer rows, and a link to
  the page.
- **The range** is chosen with the same period bar as the filter panel.
- **Events** (next): a group gets its budget from the Groups page, and the report follows it.

---

## 7. How it guides the person's finances

- **Essentials are a floor.** The essential total is the least the household needs per month. Income below it is a
  warning no other figure gives.
- **Discretionary is the room to move.** When money is short, the discretionary rows are the ones to cut, and the page
  shows them apart.
- **A cap below the sum forces a choice.** Setting all expenses below the sum of the categories says "I cannot have all
  of these at once"; the page shows how far below, so the trade-off is explicit.
- **History shows habits.** "Shopping: 3 of 6 months" says more than one month over budget.
- **No false comfort.** A yearly goal is not spread over the months unless asked for (U13), so a month never looks better
  than it is because of money set aside for later.
- **Events are planned, not absorbed.** A wedding budgeted as a group does not hide inside the monthly categories.

---

## 8. Domain model

### 8.1 Elements

```
BudgetRecord
├── id        uuid5 of the subject: one record per subject
├── subject   BudgetSubject
│               CategorySubject(category_id)     a category, a subcategory, or a type (Expense = all expenses)
│               GroupSubject(group_id)           an event
│               LabelSubject(necessity)          all essential, or all discretionary, expenses
├── goal      Optional[Goal]
│               Goal(amount: Decimal, per: Optional[GoalUnit])
└── label     Optional[Necessity]              ESSENTIAL | DISCRETIONARY; category subjects only
```

- **One record per subject**, with at most one goal and at most one label. A record with neither is not stored.
- **A goal is a value.** It has no id and no store of its own; it lives in its record, as constraints live in a rule.
- **A category holds no budget data.** `CategoryRecord` stays as it was before `41ce070`.
- **The cap or target amount is not stored.** It follows from the kind of money of the subject: a category's type; an
  expense for a label subject; for a group subject, the kind of money of its transactions (decided with U11).
- **Settings that belong to a budget** (the U13 split option, later a note or a rollover) are fields of `BudgetRecord`.

### 8.2 Invariants

- A goal's amount is positive and finite.
- A goal on a category subject or a label subject has a unit. A goal on a group subject may have none: it is then a total
  for the event, whatever the dates.
- A label is set only on a category subject, and only on an expense category (the command checks the type, which needs the
  state).
- Deleting a category or a group deletes its record; an undo brings it back. A label subject is never deleted by a
  category change.

### 8.3 Traceability

Every element exists for a use case:

| Element | Needed by |
|---|---|
| `CategorySubject` | U1, U3, U4 to U8 |
| `LabelSubject` | U2, U4 |
| `GroupSubject` | U11 |
| `Goal.amount`, `Goal.per` | U1, U2, U4 to U7, U11 |
| `Goal.per = None` | U11 (a total for an event) |
| `BudgetRecord.label` | U3, U4 |
| one record per subject (derived id) | U1 (setting again edits), U9 |
| a record is a value in one store | U9 (undo), U10 (export) |
| room for more fields | U13 |

---

## 9. Acceptance criteria

Each criterion is checked by at least one test that fails when the behaviour is broken on purpose.

### 9.1 Domain

- **AC-1** A `Goal` is a value: an amount (positive, finite `Decimal`) and an optional unit. It has no id.
- **AC-2** A `BudgetRecord` holds one subject, at most one goal and at most one label. Its id is derived from the subject,
  so a subject has at most one record.
- **AC-3** A goal on a category or label subject needs a unit; a goal on a group subject may have none.
- **AC-4** A label is accepted only on a category subject whose type is Expense; anything else is refused with a clear
  error, before the change runs.
- **AC-5** A record with no goal and no label is not stored: removing the last setting deletes it.
- **AC-6** `CategoryRecord` has no budget field. Category import, export and sync do not change.

### 9.2 Rules

- **AC-7** A category without a label of its own takes the label of the nearest category above it that has one; a branch
  with none is discretionary. Money filed at a category itself takes that category's label.
- **AC-8** A level without a goal has the sum of the limits below it that count in the range as its limit. A level with a
  goal keeps it, even below that sum, and the report gives the gap.
- **AC-9** A goal on a shared category appears under both labels, marked as shared, and counts once in every total above
  it.
- **AC-10** A goal is never scaled down: a goal of a longer unit than the range does not count in it and is listed in
  `not_counted` with the reason. A goal of a shorter or equal unit is scaled up to the range as today.
- **AC-11** By period, each budget is counted by the whole periods of its own unit in the range, kept or missed, with the
  same rules as `goal_periods` today.
- **AC-12** A goal on an expense subject is a cap; on income or savings it is a target amount ("kept" means reached).
- **AC-13** The Budget card and the Budget page give the same figures for the same range and filter (one test compares
  them).

### 9.3 Backend API

- **AC-14** Every task of section 4 marked "now" is available from Python without Qt, through `ledger/budgets.py`
  (commands) and `analysis/budget.py` (queries).
- **AC-15** Commands return a `LabeledChange` whose label says what it did ("Set Food budget to $700 a month"). A command
  is built from the state it reads, like the node API, so it can name what it changes. An undo restores the state before.
- **AC-16** Queries are pure: everything they read is in the `BudgetRequest` (state, entries, range, `as_of`, kind of
  money, mode, policy). The same request gives the same report.
- **AC-17** The allowance rule is a policy passed in; adding a policy (U13) changes no code of the tree builder.
- **AC-18** A new kind of subject adds a subject class and a matcher; it changes no code of the tree builder.

### 9.4 Frontend

- **AC-19** The GUI computes no money, orders no rows by a business rule and decides no standing; it maps report values to
  words, colours and layout. Ordering, the worst row inside a closed row and drill keys come from the report.
- **AC-20** A test fails when a module of `budgie.gui` imports budget logic from anywhere but `analysis.budget` and
  `ledger.budgets`.
- **AC-21** The page takes its queries and its command sink as narrow protocols, so tests drive it with fakes.
- **AC-22** The page uses the period bar of the filter panel; it keeps no range of its own.
- **AC-23** The shared and "no label yet" notes are an "i" icon with a tooltip, not a chip.

### 9.5 File

- **AC-24** Schema version 8 replaces the `goals` table with a `budgets` table (`id`, `subject_kind`, `subject_id`,
  `label`, `amount`, `per`; no goal is an empty `amount`).
- **AC-25** Opening a version 7 file moves every goal into the record of its subject, after a backup, all or nothing.
  Where a file gave one subject several goals, the record keeps the one `goal_of` picks today (the shortest unit, a total
  first) and the upgrade reports how many were dropped. Tested with category goals, group goals, and a subject with two
  goals.
- **AC-26** Deleting a category or a group removes its record; an undo brings it back.
- **AC-27** Before the user opens their project with the new version, the migration runs on a copy of it and reports
  counts only (goals before, records after, goals dropped).
- **AC-28** An export with `keep_budgets` takes the records of the exported categories and groups, and the label subjects
  when at least one expense category is exported.

---

## 10. Design

### 10.1 Components

| Module | One responsibility |
|---|---|
| `ledger/records/budgets.py` | `Goal`, the subjects, `BudgetRecord`, `Necessity`, with their invariants |
| `ledger/budgets.py` | commands (`set_goal`, `remove_goal`, `set_label`) and questions about one record (`budget_of`, `necessity_of`) |
| `analysis/allowance.py` | what a goal allows over a range, behind an `AllowancePolicy` protocol; "no scaling down" is the default policy |
| `analysis/budget.py` | `BudgetRequest`, `BudgetReport`, `budget_report`: the tree, the sums, the shared goals, the order, the worst row, the drill keys, the series, `not_counted` |
| `analysis/goal_progress.py` | keeps period counting (`goal_window`, `goal_periods`); the rest moves to the two modules above |
| `interchange/exporter.py` | `keep_budgets` in place of `keep_goals` |
| `gui/pages/budget_page.py` | renders a `BudgetReport`; sends commands; depends on `BudgetQueries` and `CommandSink` |
| the Budget card | renders the same report, fewer rows |

### 10.2 Dependencies

- `budget_report` depends on an `AllowancePolicy` and on one `SubjectMatcher` per kind of subject (which entries a subject
  counts), passed in through the request. Defaults are wired in one place.
- The page depends on two protocols: `BudgetQueries.report(request) -> BudgetReport` and `CommandSink.apply(change)`.
  `ProjectManager` satisfies the second; tests pass fakes.
- Layering is unchanged: `ledger < analysis < ... < gui`. `tests/test_layout.py` keeps checking it.

---

## 11. Open decisions

1. Goals become values inside `BudgetRecord.goal`, one per record, with no ids and no goal store. (Agreed: one goal per
   record.)
2. Essential, Discretionary and all expenses can carry a goal: `LabelSubject` for the first two, the Expense root as a
   category subject for the third.
3. Names: `BudgetRecord`, `BudgetSubject` and `budget_report`. "Target" stays the word for what income asks for, so the
   thing a budget is set on is a "budget subject".
4. Permission to run the migration on a copy of the real project (AC-27).
5. For U11 (next): which kind of money a group subject follows, since a group can hold income and expenses.

---

## 12. Order of work

Test first: each step writes failing tests, makes them pass, runs the full suite and mypy, and is committed.

1. Take `necessity` off `CategoryRecord` and drop version 8 as it is now; keep the inheritance tests for the new store.
2. The values, the subjects and the record (AC-1 to AC-3, AC-5).
3. The budgets store, its links, index, diff and history name. The old goal functions stay as a thin adapter over the new
   store so that analysis and the GUI keep working. One spike: check that `Link` accepts a key derived from the subject.
4. The table and the version 8 migration (AC-24 to AC-26), then the dry run on a copy (AC-27).
5. The commands, with label subjects and the refusals (AC-4, AC-7, AC-15).
6. The allowance policy (AC-10, AC-17).
7. `budget_report`, with the figures of the page sketch as an acceptance fixture (AC-8, AC-9, AC-11, AC-12, AC-16,
   AC-18) and the card and page comparison (AC-13).
8. Move ordering, notes and drill keys from `gui/logic/budget_card.py` into the report; the card renders it (F-098);
   delete the goal adapter and `GoalId` (AC-19, AC-20).
9. The Budget page on the two protocols; the goal editor moves onto it (F-096; AC-21 to AC-23).
10. Export (AC-28), then `CLAUDE.md` and the diary.

## 13. Later

- U11, event budgets on groups: the Groups page sets them; the report follows a group.
- U12, income and savings target amounts in the page.
- U13 (F-097): split a goal of a longer unit across shorter periods, as an allowance policy and a field of the record.
- Rollover of what is left from one period to the next.
