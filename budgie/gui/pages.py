_VIEWS: list[tuple[str, str, str]] = [
    ("Dashboard",          "Overview and key metrics", 'dashboard'),
    ("Transactions",       "Browse, filter, and categorize", 'list'),
    ("Accounts & Persons", "Household accounts by owner", 'credit_card'),
    ("Categories",         "Spending categories", 'tag'),
    ("Groups",             "Sets of transactions, like a condo", 'group'),
]

_TOOLS: list[tuple[str, str, str]] = [
    ("Import",  "Import bank CSV files", 'import'),
    ("Export",  "Export reports", 'export'),
]