# Budgeter Demos Diary

This document records ideas and issues for the work in `demos/`.
It has five parts: Rules, Structure, Horizon, Features, and Issues.

---

## 1. Rules

These rules control how this document is written and changed.
Follow them strictly.

**R1. Language.**
Write in ASD-STE100 Simplified Technical English.

**R2. Sentences.**
- Use 20 words or fewer in an instruction sentence.
- Use 25 words or fewer in a descriptive sentence.
- Put one idea in each sentence.
- Put one instruction in each sentence.

**R3. Verbs.**
- Use the active voice.
- Use the simple present tense for facts.
- Use the simple future tense for planned work.
- Use the imperative for instructions.
- Do not use contractions.

**R4. Words.**
- Use one word for one meaning. Do not change a word for style.
- Use the same name for the same thing in all parts of this document.
- Write the articles "a", "an", and "the".
- Write code names in `code format`. Write them as they are in the code.

**R5. Paragraphs.**
- Use 6 sentences or fewer in a paragraph.
- Use a list for steps and for groups of items.

**R6. Dates.**
Write dates in the form YYYY-MM-DD.

**R7. Permission.**
The AI must ask the user for permission before it changes this document.
This rule applies to all parts: the Rules, the Structure, and all entries.
The AI must not change this document until the user says yes.

**R8. Rule growth.**
The user adds new rules to this part when needed.
Add each new rule at the end of this part. Give it the next number.

---

## 2. Structure

The parts of this document come in this order:

1. **Rules.** The writing rules and the change rules.
2. **Structure.** This part. It describes the document.
3. **Horizon.** The work now, next, and later.
4. **Features.** The list of planned functions, in groups.
5. **Issues.** The log of known problems.

### Entries

Each feature and each issue is an entry. An entry has these fields:

- **ID.** `F-nnn` for a feature. `I-nnn` for an issue. A number is never used again.
- **Title.** A short name.
- **Status.** One value from the list below.
- **Date.** The date of the last status change.
- **Text.** Two to four short sentences. State what it is and why it matters.

### Status values

| Entry | Status | Meaning |
|---|---|---|
| Feature | Future | The idea is accepted. No work is planned. |
| Feature | Next | The work is planned for the near horizon. |
| Feature | Active | The work is in progress. |
| Feature | Done | The work is complete and has tests. |
| Feature | Dropped | The idea is rejected. The text gives the reason. |
| Issue | Open | The problem exists. |
| Issue | Closed | The problem is fixed. The text says how. |
| Issue | Accepted | The problem exists. The team decided to keep it. |

### Rules for entries

- Do not delete an entry. Change its status.
- Link entries by ID. Example: "This depends on F-010."
- Put a new entry at the end of its group.
- The Horizon part lists IDs only. It does not repeat entry text.

---

## 3. Horizon

### Now
- F-011.

### Next
- F-020, F-033.

### Later
- F-001, F-002, F-003, F-004, F-005, F-006, F-008, F-009, F-012, F-021, F-022, F-031, F-032.

---

## 4. Features

### 4.1 Transaction import and export

**F-001 Automatic sign convention** — Future — 2026-10-23
The importer will find the sign convention of a file from its data.
A credit card file has mostly positive amounts for expenses.
The user will confirm the result before the import.

**F-002 Debit and Credit columns** — Future — 2026-10-23
Some banks write money in and money out in two columns.
The layout will map both columns to one signed amount.
See also I-002.

**F-003 Category column in the import** — Future — 2026-10-23
The reader will accept a column of `Parent > Child` paths.
Each path will make a categorization with source `IMPORTED` and 90% confidence.
An unknown path will be a problem in the report. This feature depends on F-010.

**F-004 Transfers on import** — Future — 2026-10-23
The import will create the other side of a one-sided transfer.
The `transfer_id` field of the record holds the link.
The old function `expand_transfers` is the model.

**F-005 Saved layout for each account** — Future — 2026-10-23
The account will remember its column layout.
The user will not map the columns again for each file.
The account record has no field for this now.

**F-006 Lasting quarantine and row decisions** — Future — 2026-10-23
A quarantined run waits in the plan only. It is lost when the program stops.
The user will decide on one row at a time.
The decisions will stay between sessions.

**F-007 Direction markers CR and DR** — Dropped — 2026-10-23
The money parser read `CR` and `DR` in amounts. It no longer does.
No bank in use writes them, and the sign logic was not defined.
The parser now reports these cells as errors. Make the feature again when a bank needs it.

**F-008 Other file formats** — Future — 2026-10-23
The interchange code will read and write OFX and QIF files.
Each format is one `Format` class. The `Subject` classes do not change.

**F-009 Report export** — Future — 2026-10-23
The user will export a full transaction list and a list of categories.
The report will show a total for each category type, category, and subcategory.
The user will change the report after it exists. The change will not affect the session.

### 4.2 Categories

**F-010 Category subject** — Done — 2026-10-23
`CategorySubject` and `JsonCategoryFormat` import and export categories.
A path such as `Food > Groceries` is the identity of a category.
The rules of a category travel with it. See F-030 for the rules.

**F-011 Update known categories from a file** — Future — 2026-10-23
An import does not change a known category now. The report says when the file is different.
The user will choose which known categories the file overwrites.
This will extend `Verdict`.

**F-012 Check the category type names** — Future — 2026-10-23
The first level of the tree must be Income, Savings, Expense, or Transfer.
Nothing checks this now. A wrong name makes a new root.
The import will report a wrong name as a problem.

### 4.3 Rules and categorization

**F-030 Categorization engine** — Done — 2026-10-23
`categorize` finds the rules that match each transaction.
It returns a change for the session, with a report, a preview, and one undo.
It keeps the old ranking, `OverridePolicy`, and the sign fallback. See I-016 for the differences.

**F-031 More rule kinds** — Future — 2026-10-23
The old code has Amount, Date, and Account rules. The new model does not have them.
An Account rule that names a deleted account will never match.

**F-032 Richer rule file** — Future — 2026-10-23
The JSON category file holds plain patterns and keywords only.
Other rules need a richer format. See I-011.

**F-033 Rule editing through the nodes** — Future — 2026-10-23
A category node will list its rules.
The user will add, change, move, and delete a rule.
Each action will be a change with a preview.

**F-034 Faster categorization** — Done — 2026-10-23
The engine scores keywords in one batch with `numpy` and `cdist`.
A run takes 7 to 8 seconds for 50 000 transactions and 346 rules. It took 46 seconds at first and 11 seconds before the batch.
The batch gives the same decisions as the single comparisons. The regex rules are now the largest part of the time.
Numba was tested. It gave the same scores but was slower than `cdist` and needs more dependencies.

### 4.4 Quality and structure

**F-020 Mutation tests for the interchange code** — Active — 2026-10-23
Break the code in known ways and run the tests.
Each break must make a test fail.
The reader, the interchange code, the rules, and the link table passed this check.
New code must pass it too.

**F-021 Durable handles** — Future — 2026-10-23
A node is tied to one state. A `Ref(kind, id)` value will name an entity for a long time.
The user interface will keep a `Ref` between states.

**F-022 Incremental diff** — Future — 2026-10-23
The diff after a commit now compares whole maps.
It takes about 36 ms for 50 000 transactions.
The diff will use the deltas of the change instead.

**F-023 Link table** — Done — 2026-10-23
`demos/links.py` lists each reference between stores once.
The state reads it to check writes and to follow deletes.
A new connection is one entry. Tests lock the old behavior and the new one.

---

## 5. Issues

**I-001 Header detection on files with no header** — Open — 2026-10-23
`csv_has_header` can decide that a file has a header when it has none.
This happens when the first row has text and an ISO date.
Use `has_header=False` as a workaround.

**I-002 A blank amount is zero** — Open — 2026-10-23
`parse_money` returns 0 for a blank cell.
A missing amount can become a real transaction of 0.
A blank amount must be a row error. Change it when F-002 starts.

**I-003 The state does not check duplicates** — Accepted — 2026-10-23
Only `plan_batch` looks for duplicate transactions.
Code that calls `with_transactions` directly can add a duplicate.
The state does not check that `external_id` is unique in an account.

**I-004 Id types are not separate for the type checker** — Open — 2026-10-23
`demos/ids.py` uses `Annotated`. The type checker sees all ids as `UUID`.
It does not find an `AccountId` used in place of a `PersonId`.
The change was necessary because `NewType` failed on Python 3.14.

**I-005 Old text in the `ids.py` docstring** — Open — 2026-10-23
The docstring of `demos/ids.py` still describes `NewType`.
It says to create an id with `AccountId(uuid4())`. This call fails now.

**I-006 Dead code in `memo.py`** — Open — 2026-10-23
Nothing uses `demos/memo.py`.
Delete it, or use it, to remove the doubt.

**I-007 A short note above a wide table** — Open — 2026-10-23
A preamble row with 2 cells is not skipped above a table of 3 columns.
The reader then reports a `MappingError` that shows the columns it found.

**I-008 The type of `raw_row`** — Accepted — 2026-10-23
`ParsedTransaction.raw_row` is annotated `Sequence[str]`. The reader stores a list.
An existing test compares it to a list.

**I-009 A plan could be applied to a changed ledger** — Closed — 2026-10-23
A plan found duplicates against one state. Another change could happen before the user applied it.
The duplicate checks were then wrong.
A `Plan` now keeps its base state. A `Resolution` raises `StalePlanError` for any other state.

**I-010 The showcase script fails** — Open — 2026-10-23
`demos/showcase.py` calls `add_root`. The node API has no such method.
The script has not changed since 2026-10-09.
Update the script, or delete it.

**I-011 The JSON file cannot hold all rules** — Accepted — 2026-10-23
The file holds plain patterns and keywords only.
An export leaves out any other rule and lists a note for each one. See F-032.

**I-012 Detached rules stay** — Accepted — 2026-10-23
A rule stays when its category is deleted. The engine ignores it.
No tool lists detached rules yet.
The user can point a detached rule at a new category.

**I-013 Rule confidence differs from the old engine** — Accepted — 2026-10-23
Only the rule record sets a confidence limit. A part of `AllOf` has no confidence of its own.
A group that contains a keyword counts as fuzzy. The old code counted every group as exact.

**I-014 A weak keyword match is still a match** — Accepted — 2026-10-23
A keyword with threshold 0 matches any score above 0.
The minimum confidence of the engine removes weak matches. This is the old behavior.

**I-015 A child category before its parent** — Accepted — 2026-10-23
`CategorySubject.build_all` raises `ValueError` when a node comes before its parent.
The JSON reader always lists parents first. A flat format must do the same.

**I-016 The engine differs from the old engine** — Accepted — 2026-10-23
The new engine drops weak matches before it ranks them. The old engine ranked first.
It has no `below_confidence` outcome. The old statistics counted that case as no match.
It does not have the old `new rule` branch, which could replace a manual categorization.
Its default policy is `SAFE`. The old default was `AUTO_ONLY`.
