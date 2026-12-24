# Budgets: design

Status: **a direction, not final** (2026-12-24). Nothing here is built, and it is being reconsidered: a group (an event) may need
categories of its own, which this version does not have. The file format was frozen without it, so budgets come later with a migration
step, after group rules and categories of a group have been tried in use. Read §6 and §7 with that in mind. It replaces the storage part (sections 8, 11 and 12)
of the November plan (`budgie/BUDGET_PLAN.md` on the branch `wip/budget-plan`). What that plan says about the Budget page, the
figures it shows and the essential/discretionary labels stands, and comes later (§7). All figures are made up.

## 1. The idea

Small parts, each useful alone, none knowing more than it needs to.

| Part | Answers | Knows about | Stored? |
|---|---|---|---|
| Category | What kind of money is this? | its parent | yes, as today |
| Group | Which transactions belong together? | its transactions | yes, as today |
| Selection | Which transactions am I looking at? | groups | in the budget |
| Goal | How much, for this category? | its budget and a category | yes |
| Budget | What am I holding myself to? | one selection | yes |
| Report | How is it going? | any selection, with or without goals | no, always worked out |

**A group is what you track; a budget is what you hold it to.** Tracking never needs a budget.

| Example | Made of | Shows |
|---|---|---|
| A condo | a group | income, expenses, net |
| A condo with a limit | a group, and a budget on it | the same, and "repairs: $2,100 of $3,000" |
| A wedding | a group, and a budget with totals | spent and left |
| Everyday | a budget on everything except some groups | this month's budgets |

## 2. What is stored

```
BudgetRecord        name (unique), note, selects: EXCEPT | ONLY
BudgetGroupRecord   budget, group                   identity: (budget, group)
BudgetGoalRecord    budget, category, amount, unit  identity: (budget, category)
```

- **`EXCEPT`**: every transaction, except those in the budget's groups. **`ONLY`**: only those in them.
- **The unit** is a week, month, quarter or year, or none. None is a total over everything the budget selects, whatever the date.
- **The amount** is positive. Whether it is a limit or a target follows from the category, as today: an expense is limited, income and
  savings have a target, a transfer takes no goal.
- **"All expenses" is a goal on the Expense category.** It also counts expenses that are not categorized, as today.

`CategoryGoalRecord` and `GroupGoalRecord` go. A limit on a group is a budget on that group with a goal on Expense.

## 3. Rules

1. **Budgets are independent.** A budget names groups, never another budget. Deleting or changing one changes no figure of another. A
   transaction may count in several.
2. **One goal for a category in a budget**, by construction. The same category may have another goal in every other budget.
3. **A goal above limits the goals below it**, as today, but only inside one budget. Goals with a unit are compared with each other,
   and totals with totals; a total and a monthly goal are not compared.
4. **A new group counts in `EXCEPT` budgets until it is excluded**, so spending never disappears from Everyday unnoticed.
5. **A transaction in several groups:** `ONLY` counts it once if any of its groups is listed. `EXCEPT` leaves it out if any of its groups is
   listed, even when another of its groups counts.
6. **Deleting a category** deletes its goals in every budget. **Deleting a group** takes it out of the budgets that name it:
   - an `EXCEPT` budget counts those transactions again;
   - an `ONLY` budget with no group left selects nothing, never everything. The budget and its goals stay.

   The delete question says which budgets are touched. An undo brings everything back.
7. **Deleting a budget** deletes its goals and its choice of groups, and nothing else.

## 4. What the person sees at first

- **The Categories page and the Budget card look and work as today.** They use one budget, the *budget in use*, which is a setting of
  the project (not of the ledger, so it has no undo step). With no setting, or when that budget is gone, it is the first by name.
- **Setting the first goal in a project with no budget** creates one named "Everyday" (`EXCEPT`, no groups) in the same undo step.
- Switching the card to another budget, and creating and editing budgets, come with the screens of §7.

## 5. The report

It takes a selection, the goals to hold it to (possibly none) and a range of days, and gives the figures. It does not know which budget
asked. A goal with a unit is worked out over the range as today; a total ignores the range. A filter on the Overview narrows what
is *viewed*, as today, and never changes what a budget selects.

## 6. Moving the real project

- The conversion tool learns to read format version 8. A label (`necessity`) that is set stops it, since there is nowhere to put one
  yet; an empty one is dropped. In the owner's file all are empty.
- Every category goal becomes a goal of a budget named "Everyday".
- A goal on a group becomes a budget on that group, named after it, with a goal on Expense. A group with several goals stops the tool,
  because one budget holds one goal for Expense. The owner's file has none.
- The proof compares every goal, as it does now.

## 7. Order of work

**Before the format is frozen:** the three records with their commands, the calculations and the export; the Categories page and the card
on the budget in use, looking the same; the conversion tool. Then the freeze, and the real project.

**After, each on its own:**
- the Budget page, and a way to switch the card to another budget;
- asking "Leave this group out of Everyday?" when a budget is made for a group;
- rules that put transactions in a group (F-061), which a condo needs more than it needs limits;
- groups side by side, to compare the condos;
- essential and discretionary labels, and goals on them.

## 8. Left out on purpose

- **Selecting by account, person or date.** No example needs it.
- **Start and end dates on a budget.** A unit or a total covers every example.
- **Several goals for one category in one budget** (a monthly limit and a total). One is enough for now. Allowing more after the freeze
  is a format change with a migration step; it is a safe one, because nothing refers to a goal by its id.
- **Splitting one transaction between groups.** A bill for all three condos counts in full in each of their groups. This is already so
  today, and budgets do not change it.
