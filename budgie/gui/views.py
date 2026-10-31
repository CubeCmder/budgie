_VIEWS: list[tuple[str, str, str]] = [
    ("Ledger",             "Overview and transactions of one filter", 'dashboard'),
    ("Accounts & Persons", "Household accounts by owner", 'credit_card'),
    ("Categories",         "Spending categories", 'tag'),
    ("Groups",             "Sets of transactions, like a condo", 'group'),
]

_TOOLS: list[tuple[str, str, str]] = [
    ("Import",  "Import bank CSV files", 'import'),
    ("Export",  "Export reports", 'export'),
    ("Audit",   "Checks on the ledger, with fixes", 'audit'),
]