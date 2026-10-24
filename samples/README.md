# Sample data

Made-up statements for tests and demos. They come from real statements that were scrambled once, so they look and behave like the real thing without
being it.

Two made-up people share the data. Each has a chequing account and one or two credit cards:

| Person | Account | File | Looks like |
|---|---|---|---|
| Alex Morin | Alex Chequing | `alex/debit.csv` | a bank chequing export (French headers): pay, transfers, card payments |
| Alex Morin | Alex Amex | `alex/amex.csv` | a credit card export; positive amounts are expenses |
| Alex Morin | Alex Visa | `alex/visa.csv` | a bank credit card export (French headers); negative amounts are expenses |
| Sam Roy | Sam Chequing | `sam/debit.csv` | the same bank's chequing export, with a different account number |
| Sam Roy | Sam Cash-back Card | `sam/cibc.csv` | a short credit card export |

Also here:

- `categories.json`: a category tree with about 350 patterns. Import it first.
- `manifest.json`: the people and accounts above, with the column mapping of each file, the sign convention, and
  the description fragments of the rows to skip on import (card payments appear in the card file and in the bank
  file, so an import keeps only one side). Tests and demo scripts read it instead of hard-coding the layout.

What was kept: columns, quoting, encoding, date and money formats, merchants that are chains (Tim Hortons is still
Tim Hortons), and the pairs that link files: a card payment in a bank file has the same amount, on the same day, as
the payment row in the card file, and both belong to the same person.

What was changed: every date moved by the same number of days; every amount was scaled (the same amount is always
scaled the same way); store numbers, phone numbers, reference codes, account and card numbers were replaced; names of
people, employers, places and local shops were replaced with made-up ones. The rows of the shared bank file were
shared out between the two people (card payments stay with the owner of the card; pay deposits alternate).
