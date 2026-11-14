# Budgie Diary

This document records ideas and issues for the work in `budgie/`.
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
- F-040, F-095, F-096.

### Next
- F-059, F-058, F-020, F-033, F-046, F-055.

### Later
- F-001, F-002, F-003, F-004, F-005, F-006, F-008, F-012, F-021, F-022, F-031.
- F-041, F-042, F-043, F-044, F-045, F-047, F-050, F-051, F-052, F-053, F-054, F-056.
- F-061, F-062, F-063, F-064, F-067, F-068.
- F-072, F-073, F-074.
- F-087, F-088, F-089, F-090, F-091.
- F-092, F-093, F-097, F-098.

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

**F-009 Report export** — Done — 2026-10-24
`ExcelReport` in `budgie/reports/excel.py` writes one workbook.
It has an editable table of transactions and a summary sheet for each category type.
The totals are formulas, so a change in the table does not affect the session.
The workbook needs Excel 365 for `XLOOKUP`. No test computed the formulas. The page for it is F-046.

### 4.2 Categories

**F-010 Category subject** — Done — 2026-10-23
`CategorySubject` and `JsonCategoryFormat` import and export categories.
A path such as `Food > Groceries` is the identity of a category.
The rules of a category travel with it. See F-030 for the rules.

**F-011 Update known categories from a file** — Done — 2026-10-25
`plan_sync` in `budgie/interchange/category_sync.py` brings the known categories up to date with a file.
It adds the missing rules and takes a changed description. It removes the rules that the file lacks only when the user asks.
The result is one change with a preview and one undo. The import dialog of the Categories page offers it.

**F-012 Check the category type names** — Future — 2026-10-23
The first level of the tree must be Income, Savings, Expense, or Transfer.
Nothing checks this now. A wrong name makes a new root.
The import will report a wrong name as a problem.

**F-094 A label on a category** — Done — 2026-11-14
A category can carry the label essential or discretionary. `set_necessity` in `budgie/ledger/necessity.py` sets or removes it.
A category without a label follows the nearest label above it. A tree without a label is discretionary.
The project file keeps the label in schema version 8.

### 4.3 Rules and categorization

**F-030 Categorization engine** — Done — 2026-10-23
`categorize` finds the rules that match each transaction.
It returns a change for the session, with a report, a preview, and one undo.
It keeps the old ranking, `OverridePolicy`, and the sign fallback. See I-016 for the differences.

**F-031 More rule kinds** — Future — 2026-10-23
The old code has Amount, Date, and Account rules. The new model has amount and date limits (F-069).
An Account rule will follow with F-062. An Account rule that names a deleted account will never match.

**F-032 Richer rule file** — Done — 2026-10-28
The JSON category file holds every rule in a `rules` list.
An entry has a `spec`. It can also have `confidence`, `priority`, `enabled`, and `constraints`.
A file read returns the rules that a file write saved. No rule is lost. See I-011.

**F-033 Rule editing through the nodes** — Future — 2026-10-23
A category node will list its rules.
The user will add, change, move, and delete a rule.
Each action will be a change with a preview.
The Categories page already edits rules through changes in `category_ops.py`.

**F-034 Faster categorization** — Done — 2026-10-23
The engine scores keywords in one batch with `numpy` and `cdist`.
A run takes 7 to 8 seconds for 50 000 transactions and 346 rules. It took 46 seconds at first and 11 seconds before the batch.
The batch gives the same decisions as the single comparisons. The regex rules are now the largest part of the time.
Numba was tested. It gave the same scores but was slower than `cdist` and needs more dependencies.

**F-069 Amount and date limits for rules** — Done — 2026-10-27
A rule can have limits on the amount and the date of a transaction.
The limits are a field of the rule, beside its text spec, so a rule of limits alone cannot exist.
The JSON category file holds these rules too (see F-032).
A limit on the account or the person will follow.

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
`budgie/ledger/links.py` lists each reference between stores once.
The state reads it to check writes and to follow deletes.
A new connection is one entry. Tests lock the old behavior and the new one.

**F-070 Analysis layer** — Done — 2026-10-29
`budgie/analysis/` answers questions about the ledger and has no user interface code.
An `Entry` is a transaction with its account, category, and groups.
A `Scope` is a list of criteria that pick entries. `group_by` adds entries up by any key.
The dashboard, the Transactions page, the Groups page, and the Excel report use it.
A test checks that this package imports no Qt and no `gui` code.

**F-087 Smaller classes in the desktop app** — Future — 2026-11-05
Four classes have 29 to 46 methods each: `ProjectManager`, `TransactionsPage`, `FilterPanel`, and `CategoryDetail`.
Each class will give its separate parts to widgets or to modules in `gui/logic`.
A new part, such as the goal editor, starts as a widget of its own.

**F-088 Typed project tables** — Future — 2026-11-05
A `Table` in `budgie/project/tables.py` takes `Any` for its record and its key.
The type checker cannot find a codec that does not match its record. Only tests find this fault now.
A `Table` will take the type of its record as a parameter.

**F-089 Smaller style sheet code** — Future — 2026-11-05
`build_stylesheet` in `budgie/gui/style.py` is one function of 622 lines.
Each new widget role adds lines to it.
The function will split into one function for each area of the interface.

**F-090 Open spec types** — Future — 2026-11-05
`budgie/matching/matcher.py` has 19 `isinstance` branches on spec types.
A new spec type needs a change in each branch.
Each spec type will carry its own compile and describe functions. No new spec type is planned now.

**F-091 Check the broad exception handlers** — Future — 2026-11-05
The package has 7 handlers for `Exception` or a bare `except`. No one has checked them.
The check will list each handler. It will narrow the handler, or give the reason that it stays broad.

### 4.5 Desktop app

**F-040 Desktop app port** — Active — 2026-10-24
The app is in `budgie/gui/`. It keeps the look of the old app.
The Dashboard, Transactions, Accounts and Persons, Categories, Groups, and Import pages are done.
The Export page is still a placeholder. See F-046.
A page holds no data. It draws from `projects.state` and changes it with `projects.apply`.

**F-041 Categorized import preview** — Future — 2026-10-24
The import preview will run the rules on the new rows.
It will show a count for each category before the user imports.
A bad rule will show before it affects the ledger.

**F-042 Skip rules for each account** — Future — 2026-10-24
The user will save a list of descriptions to skip, such as `PAYMENT RECEIVED`.
The preview will show how many rows the list skips.
The old script had this list in its code.

**F-043 Sign check in the import wizard** — Future — 2026-10-24
The wizard will warn when the file disagrees with the sign convention of the account.
An example is a card file where most amounts are negative. This depends on F-001.

**F-044 Rule test before save** — Future — 2026-10-24
The rule editor will show the transactions that the new rule takes.
It will also show the categorizations that the rule changes.
The user will see the effect before the user saves the rule.

**F-045 Preview of a category delete or merge** — Future — 2026-10-24
The dialog will list the affected transactions and rules.
It will offer to point the rules at another category.
This will reduce the number of detached rules. See I-012.

**F-046 Export page** — Next — 2026-10-24
The page will let the user choose the accounts and the dates.
It will show the totals of each sheet before the file is written.
It will use `ExcelReport` and `Export`. See F-009.

**F-047 Transfer review** — Future — 2026-10-24
The app will propose pairs of transfers between accounts.
The user will confirm each pair before the app creates it. This depends on F-004.

**F-048 History panel and undo message** — Done — 2026-10-25
The session keeps a label for each change. After a change, a short note names it and offers an undo.
The History popup (Ctrl+H) lists the commits and jumps to any of them in one step.
The sidebar has undo and redo buttons with drop-down lists.

**F-049 Task manager for background work** — Done — 2026-10-24
`TaskManager` in `budgie/gui/tasks.py` runs long work in worker threads.
Each task has a progress bar, an error with its traceback, and a cancel button.
A line in the sidebar shows the running tasks. It opens a list of all tasks.
A worker never touches the session or a widget. Only categorization uses it now. Large imports and the report are next.

**F-050 Import settings in the project file** — Future — 2026-10-24
The layout of an account will move from the settings of the machine to the project file.
The project will also record the source file and the date of each import.
The user will inspect an import batch or undo it as one unit. See F-005.

**F-051 Balance check** — Future — 2026-10-24
The user will enter the closing balance of a statement.
The app will compare it with the sum of the imported rows.

**F-052 Import of old project files** — Future — 2026-10-24
The app cannot open the `.sqlite` files of the old program.
A reader will convert them to a `.budgie` file.

**F-053 Screen for detached rules** — Future — 2026-10-24
The screen will list the rules that have no category.
The user will point a rule at a category or delete it. See I-012.

**F-054 Drag and drop for import** — Future — 2026-10-24
The user will drop a file on the window to start an import.
The app will find the kind of file from its content, for example a CSV statement or a JSON category file.
A dropped CSV file will open the import wizard with the file loaded. A dropped JSON file will show the category preview.
A drop of several files will start one import for each file.

**F-055 Stale mark for automatic categorizations** — Next — 2026-10-24
An automatic categorization will keep a fingerprint of the rule set it came from.
The fingerprint is a hash of each rule and of the level of each category. Manual and imported categorizations have none.
The app will compare it with the current rule set. A difference means the result may be out of date.
The dashboard and the Categories page will show the count and open the preview of a new run. This needs a new schema version.

**F-056 Separate store for automatic categorizations** — Future — 2026-10-24
Automatic results will move to their own store with their fingerprint. Manual and imported results stay in `categorizations`.
The effective category will be the manual one, or else the automatic one.
This makes a full recompute simple and can remove most of `OverridePolicy`. It changes the link table, the diff, the save format, and the pages.

**F-057 Auto-save switch and manual save** — Done — 2026-10-24
The user can turn auto-save off in the project switcher. The setting stays on the machine.
While it is off, an amber dot marks the project name and the window title. Ctrl+S or Save now writes the changes.
A prompt to save, discard, or cancel appears before the user opens, creates, or closes a project, or quits, with unsaved changes.
This also catches an automatic save that failed.

**F-058 Rule check** — Next — 2026-10-24
A report on the Categories page will list the problems of the rule set. It will offer a fix for each problem, with a preview.
- Redundant: a regex that is plain text and a keyword on the same category covers it. The fix keeps the keyword.
- Conflicting: the same pattern on two categories. The engine picks one by rule identifier now, so the result is arbitrary. The user decides.
- Invalid or unreachable: an invalid regex, a disabled rule, or a detached rule.
- Plain text: a regex that is plain text. This is information only. See F-059.
A test on the sample rules found 164 plain-text regexes in 166. It found 92 of them as duplicates of a keyword. Removing the 92 changed 1.6% of the results.
Converting a regex to a keyword is slower than a plain-text test and changes more results (2.5%). Offer it only to gain typo tolerance.

**F-059 Fast path for plain-text regexes** — Next — 2026-10-24
The engine will run a regex that is plain text as a lowercase substring test. A case-insensitive plain-text regex matches in exactly the same cases.
A test of 164 patterns on 30 000 texts took 1.74 s with `re.search` and 0.23 s with a substring test. The matches were the same.
The regex rules cost about 2.8 s of a 5.5 s run in the full engine. The change must give the same decisions. A test will compare both paths.
This depends on no other entry. F-058 uses the same test for plain text.

**F-065 Same account name for different people** — Done — 2026-10-30
Two people can have an account with the same name, for example "Chequing". The name is unique for one person only.
Accounts with no owner share one space. Case and the spaces around a name do not count.
The check is `account_name_taken` in `budgie/ledger/accounts.py`. The Accounts page uses it to add, edit and assign an account.
The ledger itself does not refuse a duplicate name.

**F-066 Person in account dialogs** — Done — 2026-10-30
Two accounts can have the same name, so the name alone does not tell them apart.
`account_labels` gives "Name (Person)" when a name is shared, and "Unassigned" for an account with no owner. `Entry.account_label` holds it.
The cards, the account lists, the import wizard and the Excel report show the label. The import layouts are saved by account id.
This depends on F-065.

**F-067 Match transfers between accounts** — Future — 2026-10-25
The old program expanded a transfer. It made the other side in the target account and linked both with one `transfer_id`.
Budgie will match the two sides of a transfer to each other, also when both sides exist in two imported files.
A pair has opposite amounts, close dates, and two different accounts. The user will confirm a pair before the app links it.
A one-sided transfer will get a new counterpart, as in F-004. This extends F-004 and F-047.

**F-068 Transactions of a rule** — Future — 2026-10-25
The Categories page shows the rules of a category. It does not show the transactions that each rule matched.
The user will select a rule and open the list of its transactions. The Transactions page can show the list with its filters.
An automatic categorization keeps `matched_rule_id`, and the index has this link. A manual categorization has no rule.
The list can be out of date after a rule change. See F-055.

**F-071 Welcome window** — Done — 2026-10-29
The app shows a floating window when no project opens by itself. The logo is on the left. The actions are on the right.
The actions are New project, Open project, and the list of recent projects.
The user can remove a project from the list or show its folder. A missing file shows in grey.
The user can drop a project file on the window. The window closes when a project opens and returns when the user closes the project.
An option, "Reopen the last project at startup", is on by default. The code is `budgie/gui/welcome.py`.

**F-072 Sample project** — Future — 2026-10-29
The welcome window will have a button that builds a project from the files in `samples/`.
A new user will see the app with data before the user imports any file.
The project will use a new file that the user names.

**F-073 Facts about a recent project** — Future — 2026-10-29
Each recent project will show a second line with its number of transactions and accounts.
The window must read the file without a change and without a delay for a large file.
A file that cannot be read must not stop the list.

**F-074 Settings window** — Future — 2026-10-29
The app will have one window for the settings of the user. Today the settings have no common place.
The first setting to move there is "Reopen the last project at startup" from the welcome window (F-071).
The user can change this setting only after the user closes the project and the welcome window returns.
Auto-save and other options of the machine can move there later.

**F-075 Spinner while a project opens** — Done — 2026-10-29
The app reads a project file on a worker thread. A spinner in the green of the logo shows over the window.
A line under the spinner gives the name of the project. A message gives the reason when the file does not open.
The spinner uses the `pyqtspinner` library. The page redraws still run on the interface thread, so the spinner stops for a short time.

**F-076 Faster project opening** — Done — 2026-10-29
A page that is not visible does not redraw. It marks itself as stale and redraws when the user shows it.
`build_entries` keeps the result for the last state, so the pages share one result.
A project with 30 000 transactions opened in 1.6 seconds. It now opens in 0.9 seconds.

**F-077 Accounts under their person in the filter panel** — Done — 2026-10-30
The filter panel lists each account under the person who owns it. Accounts with no owner are in a group "Unassigned".
A person is a header with a box that has three states. A click on the header checks or unchecks all their accounts. A chevron folds the group.
The panel reports a set of account ids only. It has no separate filter for persons.

**F-078 One filter for the Dashboard and the Transactions page** — Done — 2026-10-30
The two pages have a filter panel each. A change in one panel goes to the other, so both pages study the same set of transactions.
The code is `budgie/gui/filter_hub.py`. A date or an amount that the user chose stays when the data reloads.
Each page shows a line with the number of transactions and their totals: income, expenses, savings and net.
The set line is `budgie/gui/widgets/set_line.py`. This depends on F-077.

**F-079 Groups in the filter panel** — Done — 2026-10-30
The filter panel has a Groups section. Each group has a box, and a row "No group" holds the transactions that are in no group.
A transaction shows when it is in at least one checked group. A transaction in two checked groups counts once.
The link "only" on a row checks that row and unchecks the others. The criterion is `InGroups` in `analysis/scope.py`.
The group flag `hide_from_totals` is removed, with the `NotHidden` criterion. Project file version 5 drops the column.
The user unchecks a group in the filter to keep it out of the figures. The user can save the filter. See F-082.

**F-080 One page for the Dashboard and the Transactions** — Done — 2026-10-30
The Dashboard and the Transactions page are the two tabs of one page, "Overview" and "Transactions". The code is `budgie/gui/pages/ledger_page.py`.
The title of each tab is the tab control (`widgets/view_tabs.py`). The keys Ctrl+1 and Ctrl+2 switch the tab.
The filter panel and the set line stay on both tabs. The sidebar has one entry, "Ledger", in place of "Dashboard" and "Transactions".
The page opens on the Overview. This depends on F-078 and F-079. F-081 and F-083 build on it.

**F-081 Click-through from the Overview** — Done — 2026-10-30
A click on a row of "Top expense categories", on a slice of the breakdown, or on a group of bars of "Cash flow" is a drill.
The Transactions tab shows what the user clicked, inside the active filter. The filter does not change, and the Overview stays as it was.
The tab control gives way to the button "← Overview". The filter panel stays, and the user can narrow the list more.
A slice shows its own subcategory, or only the transactions filed at the category itself. The link "View transactions" shows the whole category.
The drill ends with the button, the sidebar, another page, or a project change. The links from the Categories page still clear the filter. This depends on F-080.

**F-082 Saved filters** — Done — 2026-10-31
The user names a filter and opens it again from the button "Saved filters" at the bottom of the filter panel.
A saved filter keeps what the user took away, not what the user left in. An account, a group, or a category that arrives later is in the filter. The filter drops an id that no longer exists.
The filter keeps a date or an amount only when the user narrowed it. The filter does not support a relative date, such as "last 30 days".
The project file holds the filters (version 6). A saved filter is not a ledger change, so it has no undo step.
An option in the menu opens a project with the filter it had when it closed. The option is off by default. A project always opens with a clean filter when the option is off.
The code is `gui/logic/saved_filter.py` and `gui/filter_memory.py`.

**F-083 Analyze a group** — Done — 2026-10-30
The Groups page has a button "Analyze" in place of the cards of its detail pane. The button clears the filter, checks only this group, and shows the Overview.
The Groups page no longer imports cards from the Dashboard module. This closes the known issue in the notes of `CLAUDE.md`. This depends on F-080.

**F-084 A window of cards in the Transactions list** — Done — 2026-10-31
The list draws 30 cards at first, then a few more when the view nears the end. It drops the cards that are far from the view.
A blank above and a blank below keep the room of the rows that have no card. The scrollbar then stands for the whole list, and its handle does not change size.
The first load takes about 0.1 s for 429 transactions. A drag of the handle shows blank space until the user stops for a moment.
A row that never had a card has the average height until the list draws it.

**F-085 The Transactions list keeps its place** — Done — 2026-10-31
After an edit or a change of the filter, the list shows the same transaction at the top of the view.
When that transaction is no longer in the list, the view goes to the next one that is left.
A new sort, a drill, or another project starts at the top. A change of density keeps the transaction but not the exact distance. This depends on F-084.

**F-086 Remove a recent project from a list** — Done — 2026-10-31
A small x shows next to the recent project under the mouse. A click on the x takes the project off the list.
The file stays on the disk. The project switcher of the sidebar shows no x for the open project. The welcome window shows it for every row.
The menu item "Remove from list" of the welcome window stays.

**F-092 Lazy and shared card computing** — Future — 2026-11-06
Each card of the Overview draws again after every change of the filter, also when no one sees it. Two cards that need the same figure compute it twice.
A card will draw only when it is on screen. The shared figures will be computed once for all cards.
A card with nothing to show, such as a goal card in a project without goals, will hide itself or say how to fill it.

**F-093 A dashboard that the person arranges** — Future — 2026-11-06
The Overview shows the same cards in the same order to every person.
A customize mode will show or hide a card, move it, and add one from a gallery that describes each card.
The project file will keep the layout as one value of its `meta` table, outside the ledger, so the layout has no undo step. Drag and drop and card sizes will follow.

**F-095 A budget model** — Active — 2026-11-14
`budgie/analysis/budget.py` will answer what a person can spend in a span, for one kind of money.
Expenses will split into essential and discretionary, then into categories and subcategories. A level without a limit takes the sum of the limits below it.
A limit on a level can be lower than that sum. The model reads the goals of every kind of money, so income goals fit later.

**F-096 The Budget page** — Active — 2026-11-14
A new page shows the budget model for the range of the period bar. It has a summary table, a chart by period, and a section for each label.
A switch changes each row between the total and one tick for each period. The goal editor moves from the Categories page to this page.

**F-097 Split an allowance across shorter periods** — Future — 2026-11-14
A goal of a longer unit shows only in a span that holds its period. An option will split such a goal across smaller periods.
The option will be off by default.

**F-098 The Budget card follows the budget model** — Future — 2026-11-14
The Budget card on the Overview will summarize the Budget page and use the same model. A goal of a longer unit will not show in a shorter span.
The card will drop the text `2026 so far`. It will offer the same chart by period and in total.

### 4.6 Groups

**F-060 Groups** — Done — 2026-10-25
A group is a named set of transactions, for example the costs of a condo.
A transaction can be in many groups. A group changes nothing in its transactions.
The user picks the transactions by hand. The filter panel can leave a group out of the figures. See F-079.
The group page shows the total, the types of category, and the transaction list.

**F-061 Rules for groups** — Future — 2026-10-25
A rule will put transactions in a group. It uses the same specs and the same matcher as a category rule.
A transaction can match many groups, so the engine does not rank the rules.
A rule never removes a membership that the user made by hand. This depends on F-060.

**F-062 Account limit for rules** — Future — 2026-10-25
A rule will have a limit on the account or the person of a transaction.
The amount and date limits exist (F-069). They are a field of the rule, not specs.
F-063 needs the account limit.

**F-063 Statements as groups** — Future — 2026-10-25
A statement is a group that a period and an account define.
The export will make the statement on demand from these two criteria.
This depends on F-061 and F-062. F-051 can use a statement for the balance check.

**F-064 Planned amount for a group** — Future — 2026-10-25
A group will have a planned amount.
The group page will show the planned amount and the actual amount.
This depends on F-060.

---

## 5. Issues

**I-001 Header detection on files with no header** — Open — 2026-10-23
`csv_has_header` can decide that a file has a header when it has none.
This happens when the first row has text and an ISO date.
Use `has_header=False` as a workaround.

**I-002 A blank amount is zero** — Open — 2026-10-24
`parse_money` returns 0 for a blank cell. A test locks this behavior.
A missing amount can become a real transaction of 0. A wrong column mapping can hide in this way.
A blank amount must be a row error. Change it when F-002 starts.

**I-003 The state does not check duplicates** — Accepted — 2026-10-23
Only `plan_batch` looks for duplicate transactions.
Code that calls `with_transactions` directly can add a duplicate.
The state does not check that `external_id` is unique in an account.
The desktop app always imports through a plan, so it is not affected.

**I-004 Id types are not separate for the type checker** — Open — 2026-10-23
`budgie/ledger/ids.py` uses `Annotated`. The type checker sees all ids as `UUID`.
It does not find an `AccountId` used in place of a `PersonId`.
The change was necessary because `NewType` failed on Python 3.14.

**I-005 Old text in the `ids.py` docstring** — Open — 2026-10-23
The docstring of `budgie/ledger/ids.py` still describes `NewType`.
It says to create an id with `AccountId(uuid4())`. This call fails now.

**I-006 Dead code in `memo.py`** — Open — 2026-10-23
Nothing uses `budgie/utils/memo.py`.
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
`tools/showcase.py` calls `add_root`. The node API has no such method.
The script has not changed since 2026-10-09.
Update the script, or delete it.

**I-011 The JSON file cannot hold all rules** — Closed — 2026-10-28
The file once held plain patterns and keywords only.
It now holds every rule in a `rules` list. An export leaves out no rule. See F-032.

**I-012 Detached rules stay** — Accepted — 2026-10-23
A rule stays when its category is deleted. The engine ignores it.
No screen lists detached rules yet. See F-053.
The user can point a detached rule at a new category in code.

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

**I-017 Categorization blocks the window** — Closed — 2026-10-24
The app ran `categorize` on the thread of the interface. The window did not respond for about 7 seconds.
The app now runs it as a task (F-049). Large imports and the report still run on the interface thread.

**I-018 Old interface faults kept on purpose** — Accepted — 2026-10-24
The label "Accounts Persons" lost its `&` mnemonic character. Some scroll areas have a gray background.
The port kept both faults to keep the look identical to the old app.

**I-019 Old names in the scripts** — Closed — 2026-10-29
The `scripts/` directory and `.claude/settings.local.json` are not in the repository now.
Only a comment in `budgie/gui/style.py` names the old program `budgeter`. It points to the old theme file.

**I-020 Test runs erased the recent projects** — Closed — 2026-10-29
The smoke tests cleared the real settings of the app. Each test run erased the list of recent projects of the user.
The app and the tests now get the settings from `app_settings()`. `tests/conftest.py` points it at a temporary file.
Two tests fail if a test run uses the real settings again.

**I-021 The desktop app is not type-checked** — Open — 2026-11-05
`pyproject.toml` sets `ignore_errors` for `budgie.gui.*`. The type checker with `--strict` does not report faults in the interface code.
73 functions of the package lack a full annotation.
New interface modules will pass `--strict`. The old modules will follow, page by page.

**I-022 Savings counted in two ways** — Open — 2026-11-07
The Savings stat card adds its entries with their signs.
The cash-flow chart and `compare` count the money that moved either way (`flow_amount`).
A saving written as money out of one account and money into another shows $0 on the card.
The chart can count the same saving twice when both accounts are in the ledger.
The Overview will show a change for Savings when one rule counts it.
