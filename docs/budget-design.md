# Tracking and goals: design

Status: **proposed** (2026-12-24), for the owner to judge. Nothing here is built. It replaces the earlier version of this note, which had a
stored "budget". All figures and examples are made up.

## 1. What it has to do

Track expenses and income, and set goals on them, for three kinds of thing:

| | Everyday | An event (a wedding) | Something ongoing (three condos) |
|---|---|---|---|
| Question | Am I overspending this month? | Is it within the total? | What does it bring in and cost? |
| Goals | per month | totals | none needed, possible |
| Categories | the normal ones | some of its own ("Live band") | the normal ones, shared by all three |

And: a year's overview counts every transaction once, under a normal category.

## 2. Designs compared

1. **Budgets.** A stored budget selects transactions and holds goals; a group has its own list of items.
2. **Separate books.** Everyday, the wedding and each condo has its own category tree; a transaction is in exactly one book.
3. **Groups that can do more.** No budget and no book. A group may have goals and a few categories of its own.

| | 1. Budgets | 2. Separate books | 3. Groups |
|---|---|---|---|
| Choices to sort a wedding payment | 3 (group, category, item) | 1 | **1** |
| Choices to sort a condo payment | 2 | 1 | 2 (a rule can make both, §5) |
| Lists to keep | one per event | one per book: the condo list three times | one per event that wants it |
| Comparing the condos | direct, same categories | by matching names | **direct, same categories** |
| Can contradict itself | yes: item "Live band", category "Food" | no | **no** |
| New ideas to learn | budget, selection, item | book | **none** |

The counts come from sorting one made-up scenario on paper. They compare effort; they do not prove that a design is pleasant to use.

**Proposed: 3.** Design 1 asks for the same fact twice. Design 2 is the least work for each payment, but it splits what the condos share, and
comparing them is the point of having three.

## 3. The design

A group is still a set of transactions. It gains three things, each optional and useful alone.

**a. Goals.** On the whole group ("at most $5,000"), or on one category inside it ("repairs: at most $3,000 a year"). Each is per week, month,
quarter or year, or a total. Whether a goal is a limit or a target follows from the category, as today.

**b. Categories of its own.** "Live band" belongs to the Wedding and *counts as* a normal category, Entertainment.
- Choosing "Live band" is the only choice: it puts the payment in the Wedding, and in Entertainment for the year.
- It is offered only when sorting something for the Wedding, never in the everyday lists.

**c. "Keep apart from everyday goals": yes or no.**
- Yes (the wedding): its restaurant dinner does not use up the everyday Restaurants goal.
- No (a weekend trip): it does.
- It changes only how everyday goals are measured. Income, expenses and net always count everything.

Everyday goals stay where they are, on the normal categories. "Everyday" needs no record: it is everything that is not kept apart.

This also answers "several goals for one category": Restaurants can have an everyday goal, and another inside each group.

## 4. What the person would see

```
Wedding                         kept apart from everyday goals
Spent $4,040 of $5,000                            $960 left
  Venue        (Events)          $2,500  of $2,600
  Live band    (Entertainment)   $1,150  of $1,200
  Food         (Restaurants)       $300
  Not sorted                        $90

Condos, 2026        Condo 1     Condo 2     Condo 3
Rental income       $18,000     $18,000     $18,000
Condo fees          -$3,600     -$3,600     -$3,600
Repairs               -$700     -$1,400     -$2,100
Net                 $13,700     $13,000     $12,300
```

## 5. Sorting by itself

An ongoing group is not worth much if every payment is added by hand. A rule may name a group as well as a category: "fees of exactly
$300.00 → Condo fees, and Condo 2". Rules can already look at the amount.

That matters: when groups share a kind of payment, the description is often the same for all of them, and the amount tells them apart. When
even that is not enough (two condos with the same fee), the rule must not guess: it sorts the category and leaves the group for the person.

## 6. Rules for the odd cases

- **A transaction in two groups** counts in full in each, and is kept apart if either group is.
- **A payment that covers three condos** still counts in full in each. Splitting a transaction is a feature of its own and is not part of this.
- **Taking a payment out of a group** when it has one of the group's own categories puts it back in the normal category that one counts as.
- **Deleting a group** does the same for all of its payments. No payment loses its normal category.
- **Goals inside a group** limit each other as they do today (a goal above holds the ones below), and never touch everyday goals.

## 7. In steps, each one usable

| Step | Gives | File format |
|---|---|---|
| 1. A group's page shows income, expenses, net and categories; groups side by side | the condos, answered | unchanged |
| 2. Rules that name a group | condos that sort themselves | one new optional field on a rule |
| 3. Goals on a group, and "keep apart" | events with a limit | new fields and a new goal type |
| 4. A group's own categories | the live band | one new optional field on a category |

Step 1 needs nothing new in the file, so it can be tried on real data first. The later steps can still change after it is used.

To check before step 4: two groups may both want "Food" under Restaurants, so the rule "a name is unique under its parent" must also take the
group into account, and the migration engine has no operation that changes such a rule yet.

## 8. Left out on purpose

A stored budget, start and end dates, selecting by account or person, splitting a transaction, and the essential/discretionary labels. Each can
be added later without undoing this.
