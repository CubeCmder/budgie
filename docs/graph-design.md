# Graph kernel: design and migration plan

Status: **built** (2026-12-23): phases 0 to 8 are done on the branch `graph-kernel`, and the file format is frozen as version 1. What is
left on purpose is in §12. The text below keeps the plan as it was carried out. Revision 4 (2026-12-21): includes the first architecture review,
decision B (four fixed category kinds), a check of the persistence and migration design against prior art
(§15), the second review (§16), and the one-time conversion that replaces in-app migration of the old format (§17).
Package: `budgie/graph` (called "the kernel" below).

## 1. Goals

- **One source of truth.** A node type's fields, references, identity and uniqueness are declared once.
  Integrity checks, the reverse index, the diff, persistence and migration checks are all derived from it.
- **Adding a store** means one class, one registration line and one migration step. No other code is edited.
- **No hand-written integrity rules in scattered places.** Rules that are written by hand today
  (`LINKS`, `SPECS`, `StateIndex`, `StateDiff._parts`, `tables.py`, `account_name_taken`,
  `sibling_name_taken`, "edit the goal that exists") become declarations.
- **Domain-agnostic.** The kernel imports nothing from Budgie. Every feature must make sense for an app
  that is not about finance. This is a constraint on the design, not a reuse plan.
- **Strict migrations with few mechanisms.** No file is corrupted silently, every failure is named, and the
  safety comes from a small number of mechanisms used again and again (§6).
- **Closed sets described as data.** Wherever the kernel would otherwise accept arbitrary code (codecs, key
  functions, the transforms in a manifest), it offers a closed set, named and versioned, that a manifest can
  describe. Correctness can then be checked from data, without old code.

What the kernel does not do: querying for the UI (filters stay in the frontend), history (`Session` keeps
it), and UI settings (owned by the GUI, see §9).

## 2. Modelling recipe (for the schema author)

Apply the steps in order. Each answer comes from the data, not from taste.

0. **Node or value?** A thing is a *node* only if something references it, or if it is added and removed on
   its own. Anything else is a *value*: a frozen dataclass inside a field. Values hold no references.
   Examples: a rule spec is a value; a categorization is a node.
1. **Cardinality.** Put the reference on the "many" side. A many-to-many relationship becomes a *link node*.
2. **Existence.** The record that cannot exist alone holds the reference.
3. **Change.** The reference goes in the record whose history the change belongs to.
4. **Layer.** Interpretations point at facts. A fact never points at an interpretation.
5. **Conflict.** When the tests above disagree, *reify*: make the relationship a node.
6. **Lifecycle.** Do not declare it. It follows from the field (§3.4).
7. **Cycles.** A legitimate mutual relationship is always reified. The stored graph is acyclic.

Navigation is free in both directions through the index. Never add a back-reference so that something can be
read.

## 3. Kernel concepts

### 3.1 Node types, value types and the schema

```python
@node                                   # frozen, slotted dataclass; positional construction allowed
class Membership(Node, identity=("group", "transaction")):
    group: Ref[Group]
    transaction: Ref[Transaction]
    source: MembershipSource = MembershipSource.MANUAL

BUDGIE = Schema(
    nodes={"person": Person, "account": Account, ...},          # stable names of node types
    values={"regex_spec": RegexSpec, "keyword_spec": KeywordSpec, ...},  # stable names of value types
    enums={"category_kind": CategoryKind, "account_type": AccountType, ...},  # every enum used in a field
    indexes={"transaction": ("external_id",)},                  # extra value indexes (§3.7)
    rules=(),
)
```

- A class declares domain facts only: its fields, references, `identity=` and `unique=`. It holds **no
  persistence hints**: no table names, no aliases, no union tags, no codecs.
- `Schema(...)` gives a **stable name** to every node type, every value type and every enum that appears in
  a field. A renamed or moved class keeps its stored name, so a refactor is not a migration. A union of value
  types is tagged by these stable names, never by class names.
- The schema is validated **when it is built**, and an error is raised there. It checks that:
  - every reference targets a registered node type or enum;
  - every value type and enum used in a field is registered;
  - every identity field is a reference, an enum or a `str` (§3.2);
  - every `unique=` key uses registered normalizers (§3.5);
  - every policy override is valid (for example, `UNLINK` on a required field is refused).

  The same pass computes the cycles in the type graph (§3.6) and the manifest (§4.2).

### 3.2 Ids

- `Id[T]` is a **subclass of `UUID`** that also carries its kind, which is the registered node type.
  - Equality and hashing are the UUID's. So per-type `Map`s keyed by UUID accept an `Id`, and so does the
    code that exists today.
  - The kernel refuses one UUID in two types: an index of all ids is checked on insert. So ids of
    different kinds never collide in practice, and correctness does not depend on equality.
  - The kind is used for union references (§3.3), for error messages and for stored union values.
- A **random** id: `Id.new(Account)` (uuid4).
- A **derived** id: a type with `identity=(f1, f2, ...)` gets `uuid5(namespace, canonical(values))`.
  - **Identity fields are restricted to references, enums and `str`.** Numbers, dates and values are not
    allowed, so no general canonicalizer is needed (`Decimal("1.0")` and `Decimal("1.00")` never meet one).
  - The **canonical form** is a JSON array with one element per identity field, in declaration order, so
    two tuples can never run together:
    - a reference: `[<namespace of the target type>, <uuid>]` (the namespace, not the name, so renaming the
      target type changes nothing);
    - an enum member: `[<namespace of the enum>, <member name>]`;
    - a string: its exact text; `None`: `null`.
  - Every node type and every enum has a **namespace**: a UUID declared in the `Schema(...)` registration
    (the snapshot tool writes it there when the type is created) and recorded in the manifest. It never
    changes, so `rename_type` and `rename_enum` change no derived id. Renaming an enum *member* that appears
    in an identity does change ids; the operation then derives them again automatically (§6.1).
  - The kernel computes the id and refuses a record whose id disagrees.
  - Identity fields are immutable by definition. Changing one makes a different node, so it is a delete
    plus an add.
  - A record with the same identity as a stored one *is* that node, so a put is an edit. This replaces every
    "find the one that exists and edit it" rule.
  - **Two puts with the same identity in one commit are rejected**, never "last one wins". A merge that
    would put two goals on one category must decide which one stays.

### 3.3 References

- `Ref[A]`, `Ref[A] | Ref[B]`, `Ref[A] | SomeEnum`, each optionally `| None`.
- A union reference stores the stable kind name together with the UUID. A single-target reference stores
  the UUID only, because the field gives the kind.
- An enum member is a valid target. This is how fixed sets (the category kinds) are referenced without
  seeded nodes.

### 3.4 Delete policy: derived from the field

| The field is | Meaning | Policy | In the delete question |
|---|---|---|---|
| part of `identity=` | the node *is* partly the target | cascade | not listed (a part of the target) |
| required | cannot exist without the target | cascade | listed |
| optional | can live without the target | unlink (set to `None`, or remove from a collection) | listed |

- An override is allowed: `field: Ref[A] | None = ref(on_delete=CASCADE)`, or `RESTRICT`. Use it rarely.
  Each override is a hint that the model may be wrong (see the `owner` field in §5).
- Deletion is a worklist closure in one commit. When a record is both cascaded and unlinked, the cascade
  wins.
- The kernel has `plan_delete(ids) -> DeletePlan(cascaded, unlinked, blocked)`, so the GUI can ask before it
  commits. *When* to ask is GUI policy: today the rule is "always, except the parts that are identity".

### 3.5 Uniqueness

`unique=` takes field tuples. A field can be passed through a **normalizer from a closed, named registry**
in the kernel. Lambdas are not allowed.

```python
class Account(Node, unique=[("owner", norm("name", Normalize.CASEFOLD_STRIP))]): ...
```

- A normalizer has a stable name and a version (`casefold_strip.v1`). The manifest records which one a key
  uses. Changing what a normalizer does means a new version and a migration step, which can call the same
  versioned normalizer, because it is kernel code, not schema code.
- Uniqueness is checked at the end of each commit through the index, so a swap of two names in one commit
  passes. It also gives lookups (`g.find(Account, owner=..., name=...)`).
- The difference from identity: unique fields can change (a rename keeps the id). Identity fields cannot
  change.

### 3.6 Acyclicity

The stored graph is acyclic across all edges. The schema finds the strongly connected components of its
*type* graph when it is built. Only edges inside such a component need a check at run time, and the search
stays within the types of that component. In Budgie the only one is `Category.parent`.

### 3.7 Index

- **Field index**, built eagerly: for each indexed field, `value -> set of ids`.
- Every reference is indexed, every field used by `unique=` is indexed, and so is every field named in
  `Schema(indexes=...)`.
- An enum target is a plain value, so "categorizations filed under EXPENSE" is an index lookup.
- Persistent `Map`s: unchanged buckets are shared, and an update costs O(changes · log n).
- Eager has to pass the benchmark gate (§10). If it fails, fall back to building the index lazily and
  carrying it forward by deltas, as `LedgerState` does today.

### 3.8 Graph (a version of the data)

- An immutable value: one persistent `Map[UUID, record]` per type, plus the index. History is kept by `Session`,
  not by the graph: a graph only remembers the delta of the commit that made it and a **weak** reference to the
  graph it was made from, so `g.changes_since(base)` can answer from what the commits recorded and never keeps an old
  version alive (phase 6.2).
- **The unit of writing is a transaction.** `tx = g.begin()`; `tx.put(...)`, `tx.delete(...)`; reads on
  `tx` (`get`, `referrers`, `find`, ...) see the pending state; `tx.commit() -> (Graph, Delta)`. All checks
  run once, at the end, over the whole transaction. A user-level change (a `Change` in Budgie) builds **one**
  transaction, so it yields one graph, one delta, and one set of checks: a name swap or a re-pointing spread
  over several calls is checked as a whole. `g.commit(put=..., delete=...)` is a one-batch transaction.
- On commit:
  - The end state is checked: references, identity (including duplicate identities in the transaction),
    uniqueness, field constraints (§3.12), acyclicity, then the rules.
  - Puts that are equal to what is stored are skipped.
  - If nothing changed, **the same graph is returned** with an empty delta, and a type that was not touched
    keeps **the same `Map` object**.
  - The **delta** is exactly what the commit did, per type: added, removed, changed (old, new). It costs
    nothing extra, because the commit computes it anyway.
  - A failure raises `CommitRejected(violations)`. Each violation is a type of its own (§3.13).
- Queries: see §14.
- **Derived values** are never stored (§3.10). A derived function is declared with `@derived` and memoized
  per graph in a **bounded** cache keyed weakly by graph, safe across threads. It is never cached *on* the
  graph, because `Session` keeps up to 200 graphs alive for undo.

### 3.9 Deltas, diff and rules

Two ways to know what changed, each with one job:

- **Delta** (from `commit`): exact and cheap. `Session` keeps it beside each preview. Used for history text,
  rules and, later, for invalidating derived views and pages.
- **Structural `diff(a, b)`**: works between *any* two graphs. A type whose `Map` is the same object is
  skipped; a type that changed costs **O(n) for that type**, because `immutables.Map` has no structural
  diff (about 100 ms for one change in a map of 200k entries, the same as today). Used for **saving**:
  a save compares the graph with the last *saved* graph. That stays correct across undo, redo and `jump_to`,
  where composing deltas would be the place for corruption to come from.
- Rules: `rule(before, after, delta)`. They run after the built-in checks. After this design, no rule
  remains in Budgie. The hook stays because it costs little.

### 3.10 What counts as derived

*Derived* means computable from the **current** graph: a category's depth and kind, a balance, a level.
Never store it. *Provenance* records what was true when it happened (`matched_pattern`, `confidence`), and it
is not derived: store it.

### 3.11 Encoding: a closed set described by the manifest

There is **no codec registry** and no custom codec. Every field type is one of a closed set, and each has
one fixed encoding (canonical JSON):

| Field type | Encoding |
|---|---|
| `str`, `int`, `bool`, `None` | JSON scalar |
| `float` | JSON number |
| `Decimal` | string, exactly as stored; finite only (NaN and infinities are refused by the encoding) |
| `datetime` (aware, UTC) | ISO 8601 string in UTC |
| `date` | ISO 8601 string |
| `UUID`, `Ref[T]` | UUID string |
| union reference | `{"kind": <stable name>, "id": <uuid>}`; an enum member as `{"enum": <stable name>, "member": <name>}` |
| enum | member *name* (an alias resolves to its canonical member) |
| value type | JSON object of its fields |
| union of value types | object with a `"type"` tag holding the stable name |
| `tuple[T, ...]`, `frozenset[T]` | JSON array (a frozenset sorted by its encoding) |
| `X \| None` | the encoding of `X`, or `null` |

Because the set is closed and the manifest describes every type recursively (§4.2), **any version's data can
be decoded and checked from its manifest alone**, without the code of that version. A field type outside the
set is refused when the schema is built. Adding a new field type means a new version of the encoding format
(the `format` field of the manifest), which is a kernel change, not a schema change.

### 3.12 Field constraints: a closed vocabulary

Checks on single records are part of validity, so they must be in the manifest: otherwise tightening one
changes what files may hold without any migration step, and generated tests (T2) produce records the classes
refuse. They are declared on fields from a closed vocabulary, which is a domain fact, not a persistence hint:

```python
amount: Decimal = field(check=positive)
min_amount: Decimal | None = field(check=ordered_before("max_amount"))
```

| Constraint | Meaning |
|---|---|
| `positive`, `non_negative` | numbers |
| `non_blank` | strings with text other than spaces |
| `range(lo, hi)` | numbers within bounds |
| `ordered_before(other)` | this field ≤ the other field, when both are set |
| `exactly_one_of(f1, f2, ...)` (on the class) | one and only one of the fields is set |

- Each constraint has a stable name and a version; the manifest records them. Tightening one is a schema
  change: T1 asks for a step, which repairs or refuses old data.
- `__post_init__` may still normalize (a date to UTC) and may still check what the vocabulary cannot say.
  Such a check is outside the manifest, so T2 tolerates it: a generated record that the class refuses must
  give a named refusal, never corrupt data (§6.2). Keep these checks rare; when one becomes common, add it
  to the vocabulary.

### 3.13 Violations: the kernel's primitives and the layer above

The kernel says what is wrong **in the graph's terms** and nothing more: it does not know what an owner is, so it
cannot write "Ana already has an account called 'Chequing'". The layer above catches the primitives and turns them
into its own. Both follow one small protocol, structurally, with no import between them:

```python
class Violation(Protocol):
    @property
    def code(self) -> Enum: ...      # stable: for a form, a test, a web client
    def render(self) -> str: ...     # one sentence, made from the violation's own fields
```

A violation holds every fact its sentence needs. `render()` never looks at a graph or a state, so it can be drawn later,
elsewhere, or after the state is gone. Text is never parsed and never the only place a fact lives.

**The kernel's primitives** (frozen dataclasses in `budgie/graph/violations.py`, one class for each thing that can be
wrong, each with only the fields that make sense for it):

| Class | Says | Carries, beside the type and the id of the record |
|---|---|---|
| `ConstraintBroken` | a field or a record fails a declared constraint | the path of the field (none for a class check), the constraint's name, what it says |
| `ReferenceMissing` | a required reference is `None` | the field |
| `ReferenceDangling` | a reference to a record that does not exist | the field, the target |
| `ReferenceWrongType` | a reference to a record of a type the field cannot hold | the field, the target, the target's type |
| `ReferenceInvalid` | a value that is not an id, or an enum member the field cannot hold | the field, the value |
| `DuplicateKey` | two or more records hold one unique key | the fields, the normalized key, **every** holder, split into those the commit wrote (in the order written) and those already there |
| `ReferenceCycle` | references form a circle | the field, the members in order |
| `DeleteRestricted` | a delete that a referrer forbids | the referrer, its field, the target |
| `IdentityMismatch` | an id that is missing, or is not the one the identity gives | the id expected, when there is one |
| `IdReused` | one id for records of two types | the other type |
| `ConflictingWrites` | one transaction writes one record twice, differently, or writes and deletes it | which of the two |
| `TypeUnknown` | a type the schema does not have | |

- **One violation for one fact.** `DuplicateKey` is reported once for a clash and names every holder; today's kernel
  reports it once per record written, and the ledger has to undo that (`_comes_later`).
- The last four are mistakes of the *caller* (or a damaged file), not of a person. They stay violations, because a load
  and a migration must list them like the rest, and `is_misuse` tells them apart. From an edit of the ledger they are a bug:
  the ledger raises `LedgerMisused`, which is **not** a `Refused`.
- **A schema rule yields the domain's own violations** (subclasses of the kernel's `RuleBroken`), typed from the start: the
  ledger's `LevelInconsistent` and `RootNotAKind`.
- Raw data that cannot be decoded (`DataProblem`: a bad type, an unknown member) is another thing, found before there is a
  record. It keeps its class and follows the same protocol, with `DataCode` for its kinds.

**The ledger's side** (`budgie/ledger/violations.py`): `AccountNameTaken(owner, held, asked)`,
`CategoryNameTaken(parent, held, asked)`, `RecordMissing(what, ids)`, ... `refusals.py` maps each kernel primitive to one
of these, with a total `match` that ends in `assert_never`, so a new primitive that nobody translated fails mypy. No
kernel type passes the ledger.

**One exception for all of it:** `Refused(violations)` in `budgie/utils/errors.py`. A refused edit, a stale plan, and a project
file that cannot be used are all `Refused`; `str(error)` is the violations rendered. The top of an application needs one
`except Refused`. Anything else that is raised is a bug and must look like one.

## 4. Persistence

### 4.1 Container

One SQLite file, using the rollback journal (as today), marked with `PRAGMA application_id` (as today):

```sql
nodes(type TEXT, id TEXT, fields TEXT, PRIMARY KEY (type, id))  -- fields: canonical JSON (§3.11)
graph_meta(key TEXT PRIMARY KEY, value TEXT)                    -- version, manifest hash, revision, last migration report
```

- No table per type and no DDL when the schema changes: the layout never changes.
- **Save:** a structural diff against the last saved graph, written as upserts and deletes by `(type, id)` in
  one transaction. Before writing, a save checks both the **revision** (changes made outside the app, as
  today) and the **version** (a migration made by another copy of the app, for example on another machine
  of a synced folder).
- **Fencing older writers:** every migration raises the revision, and `PRAGMA user_version` only ever
  increases, so an older build refuses the file at its header check and an open session refuses to save.
  (Today's build already refuses any file above its version 7, so it cannot open a new-format file.)
- **New whole files** (`save_as`, export) are written from the graph in memory to a temporary file and renamed
  into place (as today), so `save_as` keeps working as the way out when the file changed outside the app or is
  gone. `save_as` then copies the owner tables by name from the open file when it still can. An export of part
  of the ledger does not copy owner tables.
- **Development builds:** the app refuses to write a file when the manifest derived from its classes is not
  a committed snapshot, so a file never holds a shape that no release knows.
- **Owner tables** (§9): the container lets a named owner create and read its own tables in the same file,
  in the same transaction discipline. The kernel never reads them and never counts them in the revision.
  Because migrations run in place (§6.3), owner tables are never dropped by a migration.

### 4.2 Manifests

A manifest is the full structural description of a schema, as data. It is derived from the classes and never
written by hand. Its notation follows the Avro schema notation (named records, enums, unions, logical types
for decimals and timestamps), with kernel attributes added:

- `format`: the version of the encoding (§3.11) and of the manifest notation itself. It exists from the
  first file, so the notation can change later without breaking every stored manifest.
- `version`: the schema version number.
- For each node type (by stable name): its fields with their types (recursive) and constraints (§3.12), its
  reference targets, `identity` and its `namespace`, `unique` keys with their normalizers and versions, extra
  indexes.
- For each value type (by stable name): its fields and constraints. For each enum: its namespace and member
  names.
- **The hash** that a file records (P1) covers only what decides encoding and validity: types, fields and
  their types, references, identity and namespaces, uniqueness and normalizer versions, constraints, enum
  member names. Extra indexes, defaults, field order, enum values and aliases are not in it, so changing them
  needs no new file version.

**Manifests are committed as generated snapshots**, one file per version, in the repository
(`budgie/schema_versions/v12.json`). A tool writes the snapshot of the current schema. Nobody edits them.
They are data, not code, so keeping them costs nothing to maintain, and they make every version's shape
reviewable in a diff. From v1 (phase 8) on, a snapshot is locked (T4) when it is committed, not at a release,
because the app is also run from source.

## 5. Budgie's schema in the final notation

This is the consistency check of the design: every line can be written. Policies are derived unless marked
*override*.

**What was built differs in one point (phase 7, revised 2026-12-23):** the four kinds stay records, the roots of the tree, so there is no
`CategoryKind` and no `Bucket`; `parent`, `target` and `category` are references to a category. The rest stands.

```python
class CategoryKind(Enum): INCOME; SAVINGS; EXPENSE; TRANSFER      # fixed (decision B); colours and labels are UI

Bucket = Ref[Category] | CategoryKind                               # "any level of the tree"

class Person(Node):
    name: str; color: str

class Account(Node, unique=[("owner", norm("name", Normalize.CASEFOLD_STRIP))]):
    name: str; type: AccountType; institution: str; last4: str; description: str
    is_active: bool; sign_convention: SignConvention | None
    owner: Ref[Person] | None = ref(on_delete=CASCADE)              # override: None means "shared", not "detached"

class Category(Node, unique=[("parent", norm("name", Normalize.CASEFOLD_STRIP))]):
    name: str; description: str
    parent: Bucket                                                  # required -> cascade; acyclic; depth and kind derived

class Transaction(Node):
    account: Ref[Account]                                           # required -> cascade
    date: datetime; amount: Decimal; description: str; merchant: str = ""; notes: str = ""
    transfer_id: str | None = None; external_id: str | None = None  # external_id indexed in Schema(indexes=)

class Categorization(Node, identity=("transaction",)):
    transaction: Ref[Transaction]                                   # identity -> silent cascade
    target: Bucket                                                  # required -> cascade (un-files; listed)
    source: CategorizationSource = MANUAL; confidence: float = 100.0
    matched_pattern: str | None = None                              # provenance, stored
    matched_rule: Ref[Rule] | None = None                           # optional -> unlink

class Rule(Node):
    category: Bucket | None                                         # optional -> unlink; None = detached
    spec: Spec                                                      # value union: RegexSpec | KeywordSpec | AllOf | AnyOf | Not
    constraints: tuple[Constraint, ...] = (); confidence: float; priority: int; enabled: bool

class Group(Node):
    name: str; color: str | None; note: str

class Membership(Node, identity=("group", "transaction")):
    group: Ref[Group]; transaction: Ref[Transaction]                # identity -> silent cascade
    source: MembershipSource = MANUAL

class CategoryGoal(Node, identity=("target",)):                     # one goal per category, by construction
    target: Bucket; amount: Decimal = field(check=positive); per: GoalUnit

class GroupGoal(Node, identity=("group", "per")):                   # one goal per group and unit (per: enum or None)
    group: Ref[Group]; amount: Decimal = field(check=positive); per: GoalUnit | None
```

- **Fixed kinds (decision B).** A top-level category is a `Category` whose `parent` is a `CategoryKind`.
  There is no stored record for a kind, and no top-level category can exist outside the four kinds.
  The importer refuses any other root from phase 3 on, and it matches a kind name without
  regard to case. The existing project is converted once by the tool (§10.1).
- **Identity of `GroupGoal`:** `per` is an enum or `None`. `None` is a valid identity value (a total).
- **Overrides:** one, on `Account.owner`. It points at a modelling question: an `Ownership` link node
  (account × person) would make a shared account "two owners" and remove the override. Deferred.
- **Checks:** single-record checks use the constraint vocabulary (§3.12): positive goal amounts, the order of
  a rule's amount and date limits, and (until phase 7) `exactly_one_of("category_id", "group_id")` on the
  one goal type. `__post_init__` keeps only normalization (a date to UTC). The only graph-level rule is the
  four-roots rule of phases 3 to 6.
- **Depth:** unlimited in the model. The change functions and the importer cap it at 3 until the Categories
  page, the category filter, the picker and the Budget card show any depth.

## 6. Migrations

### 6.1 Steps

A migration step goes from version N-1 to N. Both ends are described by their committed snapshots
(§4.2). A step is a list of operations from a closed set, applied to **generic records** (dicts by field
name), never to classes.

**Each operation transforms the manifest as well as the data**, the same way Django's operations carry a
state transform beside their database transform. The operations of a step are applied in order to the
manifest of N-1. The manifest *between* two operations is what the knock-on effects read: "every field of
this enum" includes a field added earlier in the same step, and `rederive_ids` reads the identity and
namespace of a type that only N has. T1 checks that applying a step's transforms to snapshot N-1 gives
exactly snapshot N, so a step cannot declare one thing and do another, even for a type that holds no
records in a test. The snapshots stay as the reviewable target; the transforms are small because the
operation set is closed. Operations:

| Operation | Data | Knock-on effects the kernel applies |
|---|---|---|
| `add_type(name)` / `drop_type(name)` | none / delete all (counted in the report) | refused while references to it remain |
| `add_field(type, name, default)` | fill the default | none |
| `drop_field(type, name)` | remove; count the non-default values lost | none |
| `rename_field(type, old, new)` | move | none |
| `rename_type(old, new)` | move | union references that hold the old kind name are rewritten |
| `add_value_field(value_type, name, default)` / `drop_value_field(value_type, name)` | fill or remove inside every occurrence of the value type, recursively (through unions and tuples) | dropped non-default values counted |
| `rename_value_field(value_type, old, new)` | move, inside every occurrence, recursively | none |
| `convert_value_field(value_type, name, fn)` | convert, inside every occurrence, recursively | none |
| `rename_value_type(old, new)` | union tags rewritten | everywhere the value type appears |
| `add_member(enum, name)` | none | none |
| `rename_member(enum, old, new)` | member name rewritten | in every field of that enum, including union references to an enum member; ids derived again where the member is in an identity |
| `drop_member(enum, name, replacement)` | each use becomes `replacement`, or the file is refused when `replacement` is `None` and the member is used | ids derived again where the member is in an identity |
| `rename_enum(old, new)` | none (the stable name changes; the namespace does not) | union references that name the enum are rewritten |
| `set_constraint(type, field, constraint)` | none; records that break it refuse the file unless an earlier operation of the step repaired them | none |
| `convert_field(type, name, fn)` | convert each value with a pure function | none |
| `rederive_ids(type)` | derive the ids again from the identity fields | every reference to a changed id is rewritten, and every type whose identity includes such a reference is derived again, transitively |
| `map_records(fn, manifest_change)` | custom function from the whole migrated graph (dicts) to records of one or more types | declares its manifest change explicitly; the output is checked against the manifest after it |
| `delete_where(type, predicate)` | the only way a record may disappear | counted in the report |

**Steps hold no schema code.** A step module may not import schema classes or domain modules (a layout test
checks it). When a step needs domain logic, for example to read an old spec format, it carries **a frozen
copy** of that code. The same rule applies in Django, where a data migration must use the migration's
historical models (`apps.get_model`) and never import the application's models (§15). The copy is deleted
with the step when the supported window moves past it.

### 6.2 What is checked, and by which mechanism

Each mechanism prevents a failure that no other mechanism catches.

**In the test suite (before any user data is touched):**

| # | Mechanism | Prevents | Precedent |
|---|---|---|---|
| T1 | **Snapshot check.** (a) The manifest derived from the current classes must equal the newest committed snapshot. If not, the test prints the difference and the suggested operations (a dropped and an added field of the same type are flagged "a rename?"), and the developer writes a step and generates a snapshot. (b) For every step, applying its manifest transforms to snapshot N-1 must give exactly snapshot N | a schema change with no migration step, including renames inside value types, enums and constraints; a step whose declared effect differs from what it does | Django `makemigrations --check` and its state transforms; Room's exported schema per version |
| T2 | **Generated migration tests.** For every supported version N, Hypothesis generates random graphs that are valid for snapshot N, constraints included (every node type, value type, union tag and enum member, built from the manifest). Each must **either migrate to a valid current graph or be refused with a named error**, never anything else; running the chain twice must give equal results; the accounting (P3) must hold | a step that fails or corrupts on data the golden file does not contain; a step that is not deterministic. The contract also covers checks that are outside the manifest (§3.12), so no hand-written filter per version is needed | Room's `MigrationTestHelper`, which also builds old databases from the exported schemas; property-based testing |
| T3 | **One golden file per version.** A small project from the scrambled samples, saved by the release that introduced the version, migrated and compared with an expected graph | a step that is valid but wrong in meaning (it moves a value to the wrong field) | Room's advice that the data still has to be checked by the developer |
| T4 | **Released steps are locked.** A lock file holds a hash of each released step and snapshot. Changing one fails the test until it is re-approved on purpose | an edit to a released step or snapshot, which changes what old files become | Flyway checksums of applied migrations (from knowledge; not checked in this research) |

Merged away from revision 1: "steps are pure" is part of T2; "steps are frozen" is now the import rule of
§6.1 plus T4.

**While a file is migrated (in one transaction, §6.3):**

| # | Mechanism | Prevents |
|---|---|---|
| P1 | **Header check.** `application_id`, the manifest `format`, and the file's version must be known; the stored manifest hash must equal the hash of snapshot N | a file from a newer app, a file that is not a project, a file whose shape does not match its claimed version |
| P2 | **One validator, run at every boundary.** Every record is checked against a snapshot: against N when it is read (strict: an unknown type, field, union tag or enum member, or a value of the wrong type, is an error), and against N+1 after each step | corrupt or unexpected input; a step whose output does not fit the next version. The error names the type, record, field and step |
| P3 | **Accounting.** Records are counted per type before and after each step. A record that disappears without `drop_type` or `delete_where` is an error. Values lost by `drop_field` are counted | silent loss of records, for example a rename written by mistake as a drop and an add |
| P4 | **Commit check.** The migrated records are loaded through a kernel commit: references, identity, uniqueness, acyclicity | a step that leaves a dangling reference, a duplicate identity or a cycle |
| P5 | **Read-back.** Inside the same transaction, the rows just written are read and decoded again and compared with the migrated graph | an encoding error between memory and disk |
| P6 | **Report.** The steps run, the records changed, the values dropped, the ids derived again and the repairs made, stored in `graph_meta` and given to the owners of owner tables (so a UI table can map or drop ids) and shown to the user when anything was lost or repaired | a repair or a loss the user never hears of; saved filters that silently lose an id |

Merged away from revision 1: "strict decoding", "a check after every step" and "the full commit check" were
three checks; P2 and P4 are one validator and one commit. "Never in place" is replaced by §6.3.

### 6.3 Where and how a migration runs

Budgie's `ProjectFile._upgrade` already does this, and the kernel keeps it:

1. **Back up** the file with SQLite's backup API (`.v{N}.bak`), which is safe even while the file is open.
2. `BEGIN IMMEDIATE`. Run every step in memory, with P2 and P3 at each boundary, then P4.
3. Write the result **in place**, in the same transaction, then P5.
4. Write the new version, the manifest hash and the report (P6) to `graph_meta`, then `COMMIT`.
   On any error, `ROLLBACK`: the file is exactly as it was, and the error names the backup.

SQLite's atomic commit makes the whole migration one step on disk. Owner tables are untouched, so they are
never dropped (review finding 6). There is no rename over the original, which can fail on Windows and on
synced folders where the file is locked.

The layout of the container never changes (§4.1), so no migration needs DDL. The old SQLite format is not
migrated at all: it is converted once by a tool outside the app (§10.1).

### 6.4 Supported versions

The format was a draft until phase 8 froze v1 (2026-12-24). From v1 on, a minimum version is declared in code, and
**several older versions are supported**. A file below the
minimum is refused with a message that names the last release that opens it. When the minimum moves up, the
steps, snapshots, golden files and frozen code copies below it are deleted. Nothing has to be rebased,
because each snapshot stands alone.

### 6.5 Developer workflow

1. Change the classes.
2. Run the tests. T1 fails and prints the suggested operations.
3. Write the step (usually one or two lines), confirm each rename, and run the snapshot tool.
4. Save the golden file for the new version from the samples. Approve the lock (T4) when releasing.

## 7. Decisions that change earlier answers

| Earlier answer | Final | Reason |
|---|---|---|
| Categorization: random UUID, "replace", unique edge | `identity=("transaction",)`: re-filing is an edit in place | Follows from "link ids are derived". It also removes the no-op clash, so the unique edge and the "change skips" workaround are not needed |
| Default policy RESTRICT | Derived from the field; RESTRICT as an override | With RESTRICT as default, about 10 edges need a hand-written policy; derived needs 1 |
| `OWNED` policy | Identity fields cascade silently | The same meaning, with one concept fewer |
| CategoryType as seeded node instances | `CategoryKind` enum, referenced directly; **four fixed kinds** (decision B) | Constants, not data. Today's code allows other roots; from phase 3 on it does not, and the existing project is converted once by the tool |
| Abstract `Goal` base with a shared id space | Two types, no base | Nothing references a goal |
| Abstract `Bucket` base | Type alias `Ref[Category] \| CategoryKind` | Union references and kinds in ids do the job, without id spaces |
| Rule specs as nodes, content-hash ids, fan-in counts | Values | An owned, unordered tree that nothing references is a value |
| Cache or recompute, by cost | One `@derived` mechanism, a bounded cache | No judgement case by case; undo history does not retain caches |
| `Id[T]`: kinds unequal at run time | `Id[T]` subclasses UUID; one UUID cannot be in two types | Existing UUID-keyed code works with no conversion |
| "Always ask" in the kernel | GUI policy over `plan_delete` | Asking is presentation |
| Per-type SQLite tables | One generic `nodes` table | Nothing queries the file with SQL |
| Structural diff only | Commit deltas for history and invalidation; structural diff for saves | Deltas are exact and cheap; saves must stay correct across undo and `jump_to` |
| Manifests replayed from a base and operations | Committed snapshot per version, *and* a manifest transform per operation, checked against the snapshots | Snapshots make each version reviewable (Room); the transforms are still needed for knock-on effects inside a step (second review, finding E) |
| One commit per call | One transaction per change, one delta (from phase 6) | A change made of several commits had no single delta, and its checks ran per call (second review, finding B) |
| Single-record checks in `__post_init__` | A closed vocabulary of field constraints in the manifest | Otherwise tightening a check changes validity with no migration, and generated tests break (second review, finding C) |
| A codec registry with named codecs | A closed set of field types with fixed encodings | Any version can be checked from its manifest alone; no codec to version |
| Migrations write a new file and rename it | In place, in one SQLite transaction, after a backup (Budgie's existing pattern) | Atomic by SQLite; keeps owner tables; no rename on locked files |
| Eleven safety layers | Four test mechanisms and six run-time mechanisms, each with a unique failure (§6.2) | Fewer mechanisms, the same coverage |

## 8. Where the kernel sits

- `budgie/graph/` has no Budgie imports. Add `"graph": set()` to `ALLOWED` in `tests/test_layout.py`.
  Every other layer may import it. A second test refuses imports of private kernel modules
  (`budgie.graph._*`) from other packages, and imports of schema or domain code from migration steps.
- It joins the mypy `--strict` override from its first commit.
- Modules: `schema`, `ids`, `refs`, `graph` (commit, checks), `index`, `diff`, `derived`, `encoding`,
  `manifest`, `migrate`, `container`, `normalizers`.
- Budgie's side: `budgie/schema.py` (the registration), `budgie/schema_versions/` (snapshots),
  `budgie/migrations/` (steps and frozen code copies), `tests/migrations/` (golden files, lock).
- Hypothesis joins the dev dependencies (T2).

## 9. UI settings

- The GUI owns its settings: their tables, their format and their own version number. They are stored in the
  same project file through the container's owner-table API, in `ui_saved_filters` and `ui_settings`.
- The kernel's migrations never touch them, and they never change the ledger revision or the undo history.
  A migration report (P6) tells the GUI which ids were derived again or removed, so it can map them in its
  own tables.
- The code moves out of `project/file.py` (`saved_filters`, `save_filter`, `view_setting`, ...) into a module
  in `gui/` that uses the owner-table API.
- `save_as` copies them; `export_project` does not (as today).
- The conversion tool writes the existing saved filters, dashboard layout and `last_filter` into these tables
  in their first version (§10.1); the GUI holds no code for the old keys.
- Saved filters become nodes only if the backend one day owns filtering as part of querying. Not now.

## 10. Plan for moving the Budgie backend

Each phase ends green: the full test suite, mypy `--strict` on the package, and the phase's own gate.
The order keeps the facade's shapes unchanged until callers have left it (review finding 3): the remodels
that change shapes (the tree, the goals) come after phase 6.

**Nothing in the app reads the old format.** The app is not released, so the old SQLite format is converted
once, by a script outside the app (§10.1), and the new format starts at v1. **Real data stays in the current
app until the model is final** (decided 2026-12-21). Development happens on a branch with the samples. Until
phase 8, the new format is a **draft**: no snapshots, no locks, no migration steps, and any draft file may be
thrown away and converted again from the samples.

### 10.1 The conversion tool (`tools/convert_legacy_project.py`)
**Deleted on 2026-12-24, after the real project was converted.** The last commit that has it is `a170eb8`. To convert another old
file (version 7 or 8), use that whole commit, because the tool writes through the ledger code of its time:
`git worktree add ../budgie-converter a170eb8`, then there `uv sync` and
`uv run python tools/convert_legacy_project.py SOURCE TARGET`. The result is a version 1 file. What the tool did:

- It reads a v7 project file (today's format) into plain dicts with its own small decoder. It imports no
  `ledger.records` or `project` module, so it keeps working while those change. A file older than v7 is first
  opened once by the current app, which upgrades it as it does today.
- It **checks**, and lists every problem in one report, then **stops** without writing anything when a
  problem needs a person. The person fixes it in the current app and runs the tool again:
  - a root category whose name is not one of the four kinds (ignoring case and surrounding spaces);
  - two roots of one kind that both carry a goal;
  - two goals for one category, or for one group and unit;
  - other data the new model refuses (a constraint of §3.12, a duplicate name under `unique=`).
- It **repairs** what has one safe answer, and lists each repair:
  - a rule whose category is gone is detached (`category = None`);
  - a missing kind root is created; duplicate roots of one kind: the root with the most categories stays
    (ties broken by the id as text), the others' children move under it with a suffix where a name clashes
    ("Food (2)"), and references to a removed root point at the root that stays; no category is merged.
- It writes a **new** file in the new format through the kernel (so every kernel check applies), straight into
  the model of the moment, and never changes the original. Saved filters, the dashboard layout and
  `last_filter` are written into the UI-owned tables in their first version (§9).
- It is tested on the samples. It is run once on a copy of the real project at phase 8, then deleted.

### Phase 0: baseline (no behaviour change)
- A benchmark script (in `tools/`) that runs on a synthetic project of about 20k transactions and on the
  samples. It measures loading, saving, a bulk import, auto-categorize, and the memory of 200 undo steps.
- Characterization tests that pin today's cascade behaviour for each `LINKS` entry. The later phases change
  those tests on purpose. (Category cycles cannot happen today: the level check in `with_categories`
  prevents them.)
- Gate: the baselines are recorded in this note.

### Phase 0 baselines
Measured on 2026-12-21 with `tools/benchmark_ledger.py` (seed 20260101) on `Linux x86_64`, Python 3.14.0.
The synthetic ledger has 20,000 transactions, 3 persons, 6 accounts, 124 categories (4 roots, 24 categories,
96 subcategories), 90 rules, 15,954 categorizations, 2 groups with 600 memberships and 4 goals. The samples
have 172 transactions in 5 accounts. Times are wall-clock; "median of 5" means five runs.

| Operation | Result | Note |
|---|---|---|
| Save a new project (`ProjectFile.create`) | 0.146 s | median of 5 |
| Load a project (`ProjectFile.open`) | 0.240 s | median of 5 |
| Incremental save after a one-transaction edit | 0.006 s | median of 5 |
| Samples: save, then load | 0.004 s, 0.005 s | one run each |
| Bulk insert of 20,000 transactions (`with_transactions`) | 0.031 s | median of 5, into a ledger with accounts only |
| Bulk insert of 15,954 categorizations (`with_categorizations`) | 0.028 s | median of 5, index not yet built |
| Build the reverse index (`state.index`) on a fresh state | 0.026 s | median of 5 |
| Auto-categorize 20,000 transactions, decide only (`categorize`) | 0.911 s | one run, 90 rules |
| Auto-categorize, decide and apply | 0.952 s | one run |
| Memory kept by 200 undo steps of small edits | 1,097 KiB (5.48 KiB a step) | `tracemalloc`, index built before the edits |

Times vary by a few percent from run to run; compare runs of one machine only. To run it again:
`uv run --no-sync python tools/benchmark_ledger.py`. The script writes only to a temporary directory and points
`BUDGIE_SETTINGS_FILE` at a scratch file before it imports anything of Budgie. The characterization tests are in
`tests/ledger/test_link_cascades.py`.

### Phase 1: the kernel
- §3 in full, with tests, and no Budgie code. Port the rejection cases of the original example: a dangling
  reference, a type missing from the schema, a bad policy, a cycle, a uniqueness violation, a wrong derived
  id, two puts with one identity.
- The query completeness check of §14.3.
- Gate: kernel tests pass, including tests that break each check on purpose. mypy is strict. The layout tests
  pass.

### Phase 2: kernel persistence and migration engine
- The container (§4), the encoding (§3.11), snapshots, and the migration engine (§6), tested on a **toy
  schema** with three versions. Each mechanism of §6.2 gets a test that breaks it on purpose.
- Gate: every mechanism is proven by a failing test.

### Phase 3: port the ledger and its persistence onto the kernel, behind a facade
- The records are registered in a kernel schema that mirrors **today's** model: category levels and kind root
  records stay; goals stay one type with two optional references.
- **Persistence moves to the kernel container in this phase**, in the draft format. `ProjectFile` becomes a
  thin wrapper over the container that keeps `AutoSave`, the revision check and `save_as`.
  `project/tables.py`, `project/migrations.py` and the table code of `project/file.py` are deleted.
  `specs.py` stays only as the codec of the category JSON **interchange** format.
- **No UI work in this phase (decided 2026-12-22).** `ProjectFile` keeps its settings methods (`saved_filters`,
  `view_setting`, `last_filter`, ...) with the same signatures, and stores them in the container's owner tables
  of `ui`. `budgie/gui/` is not edited. Moving that code out of `project/` waits for the UI design
  (`docs/ui-architecture.md`).
- **The file has its own signature** (decided 2026-12-21): a new SQLite application id, so today's build refuses
  a new file outright, and the new build refuses an old file with a message that names the conversion tool.
  Versions start at 1.
- The schema lives in `budgie/ledger/schema.py`, not `budgie/schema.py` (§8): the facade is in `ledger` and
  needs it, and a package imports only from the ones before it.
- **Record constructors do not change.** Budgie's records take their id as the first positional argument; a
  kernel `Node` takes it by keyword. The kernel lets a node class declare `id` itself as its first field, so
  the call sites (the GUI's too) stay as they are.
- Done in three steps, each green and committed: the facade in memory (the old file code kept for the moment),
  then the persistence, then the conversion tool and the gate.
- **Writes:** each `with_*` call is one kernel commit, which is exactly today's semantics. History keeps using
  the structural diff, as today. One transaction per `Change` arrives in phase 6.
- `LedgerState` becomes a facade over a kernel graph:
  - `with_*` and `without_*` become commits;
  - `.persons` and the other stores return the kernel's per-type `Map`s, keyed by UUID with no conversion;
  - the index helpers become referrer queries;
  - `diff` maps to `StateDiff` for `history.describe_diff`.
- `LINKS`, `SPECS`, `StateIndex` and the internals of `diff_maps` are deleted.
- **Facade invariants (acceptance criteria):**
  - a no-op `with_*` returns `self`;
  - a store that was not touched is the same `Map` object;
  - `StateDiff` keeps the shape that `history.describe_diff` reads.
- **Ids:**
  - `Categorization` declares `identity=("transaction",)`. `Categorization` gains a `transaction_id` field,
    placed last with a placeholder default; `with_categorizations` fills it from the key, so
    `Categorization(target_id)` still builds positionally. The kernel refuses the placeholder at commit.
    `state.categorizations` is a read-only mapping view keyed by transaction id, over the index, **cached per
    graph** so that an untouched store is still the same object. A `Categorization` built by a caller
    (placeholder `transaction_id`) is not equal to the stored one; the facade compares on the other fields
    where callers compare.
  - `Membership` declares `identity=("group", "transaction")`; the kernel derives its id.
  - All other ids are plain UUIDs. Single-target references accept them, because the field gives the kind.
- **Deliberate behaviour changes:**
  - rules outlive their category as detached (`category_id = None`, unlinked), since the kernel has no weak
    edge; the tests that say "deleting a category keeps its rules" now assert `None`;
  - fixed kinds (decision B): the importer and `Ledger.categories.add` refuse a root that is not one of the
    four kinds and match kind names without regard to case; a kernel `rule` (a level-One record has one of the
    four canonical names, and no two share one; a ledger may hold fewer than four, since each `with_*` call is
    a commit of its own) covers every other write path until phase 7;
  - a rule that names a category that does not exist is refused, where today it is accepted.
- **Optional fields that cascade today.** Four overrides keep today's behaviour: `owner`, `category.parent_id`
  (`None` marks a root), `goal.category_id` and `goal.group_id`. Phase 7 removes all but `owner`.
- `TestLinkTable` and `TestNewConnectionsNeedOnlyANewLink` are ported to kernel tests (policy derivation and
  overrides), not deleted.
- The conversion tool (§10.1) is written here, so the samples can be converted into draft files for tests.
- Gate: the full suite passes, with only the deliberate changes. The facade invariant tests pass. The
  samples convert with a clean report. The benchmark is within budget: loading and bulk import no more than
  20% slower than phase 0, and undo memory no higher.

### Phase 3 measurements, step 1 (2026-12-22, `tools/benchmark_ledger.py`, same machine)
`LedgerState` runs on the kernel; the file is still the old SQLite format (step 2 replaces it).

| Operation | Phase 0 | Step 1 | Gate |
|---|---|---|---|
| Load a project | 0.240 s | 0.40 s | 0.288 s, missed (judged after step 2) |
| Bulk insert of 20,000 transactions, index included | 0.031 s + index | 0.056 s | 0.038 s, missed |
| Bulk insert of 15,954 categorizations | 0.028 s | 0.17 s | 0.034 s, missed |
| Auto-categorize 20,000, decide and apply | 0.952 s | 1.11 s | 17% slower |
| Memory of 200 undo steps | 1,097 KiB | 1,314 KiB | not higher, missed by 20% |

The old index was built on first use, so the old insert figures leave it out (0.026 s to build). About 40% of the
categorization write is deriving ids. The gate is judged at the end of the phase, on the owner's decision.

### Phase 3 measurements, step 2 (2026-12-22, same machine)
The project file is a kernel container with its own signature (application id `BDG2`, version 1).

| Operation | Phase 0 | Step 2 | Gate |
|---|---|---|---|
| Load a project (with SQLite's `quick_check`, as before) | 0.240 s | 0.31 s | 0.288 s, missed by about 7% |
| Bulk insert of 20,000 transactions, index included | 0.031 s + 0.026 s index | 0.053 s | 0.038 s, missed |
| Bulk insert of 15,954 categorizations | 0.028 s | 0.13 s | 0.034 s, missed |
| Auto-categorize 20,000, decide and apply | 0.952 s | 1.16 s | 22% slower |
| Memory of 200 undo steps | 1,097 KiB | 791 KiB | met |
| Save a new project | 0.146 s | 0.33 s | not gated |
| Incremental save after one edit | 0.006 s | 0.006 s | not gated |

Reading a setting never writes to the file, so a project that can only be read opens with its settings.

### Phase 3, step 3: the conversion tool (2026-12-22)
Done as §10.1 says. Its reading half is `tools/legacy_v7.py` (standard library only). Files written by the real old
code (commit `823b2d6`) convert with no difference beyond the listed repairs, checked by the tool's own proof and by a
separate comparison of the two files. Its speed figures are those of step 2. **For phase 4:** the tool does not check
duplicate account names of one owner or duplicate sibling categories, since the model does not refuse them yet; it
must when `unique=` arrives. **For phase 7:** the goal checks are in place already.

Phase 3 is complete except for its speed gate: loading and bulk inserts are over (step 2's table). **The owner accepts
these speeds for now (2026-12-22).**

### How it scales (2026-12-22, old code `823b2d6` against phase 3, one synthetic ledger, 80% categorized)

| Operation (old, new) | 5,000 | 20,000 | 80,000 | 320,000 |
|---|---|---|---|---|
| Open | 52, 74 ms | 225, 318 ms | 1.1, 1.4 s | 5.9, 6.3 s |
| Save a new file | 30, 70 ms | 129, 313 ms | 0.6, 1.5 s | 3.0, 6.8 s |
| Categorize 80% at once | 10, 33 ms | 42, 153 ms | 0.2, 0.7 s | 1.1, 3.8 s |
| One edit through `Session` | 1.5, 1.2 ms | 7.4, 5.9 ms | 46, 36 ms | 186, 159 ms |
| Its save | 1.7, 1.5 ms | 6.8, 7.2 ms | 30, 39 ms | 118, 164 ms |
| Memory of the ledger | 5.3, 5.8 MiB | 21, 24 MiB | 82, 93 MiB | 326, 365 MiB |

Everything is linear and no ratio to the old code grows. The kernel's own commit does not depend on the size (one edit
0.02 to 0.08 ms; 500 rows with their categories 6 to 10 ms). What grows for an everyday edit is the structural `diff`,
run twice (for `Session` and for the save). Phase 6.2 replaces both by the deltas the commits recorded.

**Phase 6.2 (2026-12-23), the same synthetic ledger, one edit of one transaction, median of 25, milliseconds.** Before
(`52c00c5`) and after:

| Operation (before, after) | 5,000 | 20,000 | 80,000 | 320,000 |
|---|---|---|---|---|
| One edit through `Session` | 1.152, 0.051 | 5.317, 0.051 | 40.469, 0.052 | 158.982, 0.053 |
| Its save (one row written) | 1.303, 0.207 | 5.314, 0.209 | 40.482, 0.207 | 159.617, 0.208 |
| One undo | 0.001, 0.001 | 0.001, 0.001 | 0.002, 0.001 | 0.002, 0.001 |
| The save after the undo | 1.313, 0.207 | 5.295, 0.207 | 39.251, 0.207 | 159.449, 0.209 |

Neither the edit nor its save grows with the ledger any more (`python tools/benchmark_ledger.py --scaling`). The rest of
the path (`Session.preview`, `StateDiff`, the index, `Categorizations`, `is_dirty`, `_graph_for`) was measured as part of
that number and is constant. The interface's redraw after a change is not in it. Undo memory on the 20,000-transaction
benchmark: 792 KiB before, 766 KiB after (the preview's `StateDiff` now points at the commit's own delta instead of
copying it).

### Phase 4: remodels that keep the facade's shapes
No migration step is needed: the format is a draft, and the tool converts into the current model.

1. **Uniqueness:** `unique=` on `Account` and `Category`, with `casefold_strip`. The tool reports duplicates
   (§10.1). `account_name_taken` becomes `g.find`. **Done (2026-12-22).** The importer and the sync match paths the
   same way, so another spelling of a stored name is that category. `sibling_name_taken` is in `gui/logic/` and is
   left for the UI work: it is a little weaker than the ledger (`lower` against `casefold`, and a stored name is not
   stripped), and the warning box shows the ledger's own refusal in those cases.
2. **`Id[T]`:** a codemod replaces the `Annotated` ids with `Id[T]` and `XId(uuid4())` with `Id.new(X)`.
   mypy `--strict` then catches any id of the wrong kind. **Done (2026-12-22).** The aliases (`AccountId` ...) stay, in
   `ledger/ids.py`, which re-exports `Id`. At run time a plain `UUID` is still accepted. mypy found no mix-up.

There is no phase 5: the old persistence cutover is gone (persistence moves in phase 3), and the remodels that
keep the facade's shapes are phase 4. The numbers of phases 6 and 7 are unchanged.

### Phase 6: one way to refuse, one way to write, and an API (revised 2026-12-23)

**What changed.** The plan was that pages, analysis, matching, import and reports would call the kernel directly, and that
`LedgerState` would become an alias of the graph. The owner refused that coupling, and it was right to: it would have
spread the kernel over every package. Instead each layer knows only the ones below it:

| Layer | Package | Knows |
|---|---|---|
| Views | `gui` (or a web client) | viewmodels only (`docs/ui-architecture.md`) |
| Viewmodels | `viewmodels` | the API; no Qt |
| API | `app` | the domain; no Qt |
| Domain | `ledger`, `analysis`, `matching`, `session`, `readers`, `project`, `interchange`, `reports` | each other, in today's order |
| Kernel | `graph` | nothing of Budgie; imported by `ledger` and `project` only (a test checks it) |

**`LedgerState` stays.** It is the ledger's front, not a temporary facade: the stores, the questions, and the edits below.

**6.1 Violations (done 2026-12-23)** as in §3.13: the primitives, the ledger's violations, `Refused`, and the interface's one helper
(`apply_or_warn`) catching it. That helper must also catch what is *not* a refusal, and say it differently ("something went
wrong in Budgie, nothing was changed") with the traceback on stderr: an exception that leaves a PyQt5 slot ends the process.

**6.2 One write path (done 2026-12-23).**
- The seventeen `with_<store>` / `without_<store>` methods become three, because a record and a typed id already say which
  store they belong to:

  ```python
  state.with_(account, person)                  # `with` is a word of the language, so PEP 8's trailing underscore
  state.without(account.id, rule.id)
  state.edit(put=[...], delete=[...])           # both at once
  ```

  Each is one commit. An id that does not know its type (a plain `UUID`) is refused with a `TypeError`: nothing may guess
  what to delete.
- **The trap:** `without_categorizations` and `with_categorizations` are keyed by *transaction* id. `without(transaction.id)`
  deletes the transaction. Those callers go through `state.categorizations.ids_of(transaction_ids)` and
  `categorization.for_transaction(id)`; a test holds the difference.
- A change is one `edit`, not a chain of commits. A name swap or a re-pointing is then checked as a whole.
- The pages still called the old methods (25 calls in 5 files); those stayed, as one-line delegates in one marked block, until
  the pages moved onto the commands. They are gone (done 2026-12-23, §6.4): no `with_<store>` / `without_<store>` exists, and a
  test checks that none is defined or called.
- `Graph.changes_since(base) -> Delta`: the recorded deltas, composed, when `base` is this graph's ancestor and the steps
  between are alive; the inverse when it is the other way round (an undo); the structural `diff` otherwise. The answer is
  always equal to `diff(base, self)` (a property test). `Session` and the container's save both ask it, so neither knows how
  it is found, and an everyday edit no longer costs O(ledger).
- Gate: the scaling table again. One edit through `Session` and its save must not grow with the ledger; undo memory no more than
  10% above phase 4.

**6.3 The API (done 2026-12-23)** (`budgie/app/`), without Qt and without words of a screen beyond the labels of the history:
- `Workspace`: one open project (session, file, autosave): create, open (split in `read`, which may run on a worker, and
  `activate`), save, close, undo, redo, jump, history, subscribe. It does what `ProjectManager` does, without Qt.
- `commands`: one function for each edit a person can make, taking plain values and ids, returning a labelled change. The label
  is written there, once, not in a page. `Workspace.run(command)` applies one and raises `Refused`; `Workspace.preview`
  says what it would do.
- `queries`: only what a page works out by hand today (the names that are taken, what a delete would take with it).
  Figures stay in `analysis`.
- `settings`: the project's own settings (saved filters, layouts) behind an interface.
- The node API (`ledger/graph/`) is gone (done): nothing but its tests used it, and its change builders are the commands.

Until the pages move, `ProjectManager` keeps working as it does. The two exist side by side for that time.

**6.4 The views (revised 2026-12-23).** The Groups page was moved as the pattern (`docs/ui-architecture.md` §7) and measured:
579 lines became about 1,100 beside a base of about 600 that is written once. The owner decided against moving the other pages
now: what a viewmodel adds over the API is mostly a second front end, and none is being built. Instead:
- **Every page edits through `budgie.app.commands`** (done 2026-12-23). It stops building records and changes itself; the last
  per-store delegates of `LedgerState` are gone, and so is the wording of labels in pages (the label of a plan's command, such as
  "Import march.csv", is in the command too). A page gives `apply_or_warn` a function that builds the command, so a refusal at
  build time is caught as well; the rules the pages checked before an edit are the commands' refusals now.
- The pages keep reading the domain. `tests/test_layout.py` keeps the exact list of files that do, so it cannot grow.
- A page moves onto a viewmodel when there is a reason: a second front end, or a page that is being reworked anyway. The filter that
  the two Ledger tabs share is the first candidate (it would replace `FilterHub`).

**Names of persons and groups (done 2026-12-23).** `unique=` on both, by the name alone. It replaced a check in the pages and
one in the API. The conversion tool lists persons or groups that share a name.

### Phase 7: remodels that change shapes (behind the API; the pages that read the old shapes change with it)
No migration step is needed; the tool converts into the final model.

**Revised with the owner, 2026-12-23,** after measuring what the first design would touch.

1. **Category tree: `level` is not stored any more (done 2026-12-23).** It repeats what the tree says and could contradict it, so a rule had to
   guard it. It is derived: `state.level_of(category_id) -> CategoryLevel` (one for a root, else the parent's plus one).
   - **The four kinds stay records**, the roots of the tree. The first design made them enum members that a `parent` may hold.
     That removes one more rule (a root is one of the four), but every reference to a category (a categorization's target, a
     rule's category, a goal, a filter, a picker) would then be "a category or a kind", everywhere. The rule is cheap and
     sure; the union is neither. So `Bucket`, `CategoryKind` and the enum parent of §5 are not built.
   - `category_rules` keeps two facts: a root is one of the four kinds, and **the tree is at most three deep**. The depth of the
     records *below* a touched one counts too: moving a category that has subcategories under another category would put them at
     a fourth level. The kernel refuses a cycle by itself.
   - The conversion tool drops the column. It still reports a level that contradicts the tree of an old file, because it cannot
     know which of the two the person meant.
2. **Goals: two types (done 2026-12-23).** `CategoryGoalRecord` (`identity=("category_id",)`, a unit is required) and `GroupGoalRecord`
   (`identity=("group_id", "per")`, the unit optional: none is a total). One goal for a category, and one for a group and unit, by
   construction. The "edit the one that exists" logic goes, and so do the two delete overrides and the checks of "exactly one
   target" and "a category needs a unit". The amount is `field(check=positive)`.
   The tool refuses duplicate goals (§10.1) and gives each goal the id its identity derives.
   No page makes or shows a goal on a group yet, in the old app either. The type stays all the same: the owner has plans for it
   (2026-12-23), so it is kept complete (record, commands, analysis, export) and tested below the pages.
   Built as written: the stores are `category_goals` and `group_goals` (stable names `category_goal`, `group_goal`); a bad amount is
   refused at the commit by the kernel check and worded by the ledger as before; the kernel needed no change (an optional enum in an
   identity was already supported, and is tested with the ledger's schema). The manifest hash of the format is now
   `e8810aec2d8ba47227e38c491b8529f7a274950aa4a5c185155186b90eac8239`.

The optional `Ownership` link node is not built: the override on `Account.owner_id` says what it means in one word.

### Phase 8: freeze the format and convert the real project
- **Version 1 was frozen on 2026-12-24.** The snapshot and lock are in `budgie/project/schema_versions/`, the golden file in
  `tests/project/golden/`, the checks in `tests/project/test_format_frozen.py`. The tool also reads version 8 of the old format (a label
  column that no page ever filled; a label that is set stops it). The plan for budgets (`docs/budget-design.md`) is not in version 1:
  it comes as a migration step.
- Generate the first snapshot: **v1**. From here on, every schema change is a migration step with its
  snapshot, golden file and lock (§6), and several older versions are supported.
- Run the tool on a **copy** of the real project (the app closed, the original untouched). Fix what it lists
  in the current app, run it again until the report is clean, and compare the counts per type.
- Switch to the new app for real data. Delete the tool. Done on 2026-12-24.
- Gate: a clean conversion report, matching counts, the golden file for v1, T1–T4 active.

## 11. Risks

| Risk | Mitigation |
|---|---|
| The eager index makes loading or import slower | Benchmark gate in phase 3; fall back to a lazy index carried forward |
| The real project breaks new constraints (dangling rule categories, odd roots, duplicate names or goals) | The conversion tool repairs what is safe, lists the rest and writes nothing until the report is clean (§10.1) |
| A step corrupts data silently | §6.2: T1–T4 before release, P1–P6 at run time |
| A file written by the new version cannot be opened by an older app | It is refused cleanly by the header check; the backup made before a migration, and the untouched original of the conversion, are the way back |
| The facade hides a semantic change | Facade invariant tests; characterization tests from phase 0; shape-changing remodels after phase 6 |
| Undo memory grows | Per-type `Map`s share structure; the derived cache is bounded and outside the graph; measured in phases 0 and 3 |
| The encoding set is too small for a future field type | A new field type is a kernel change with a new `format` version, refused early by the schema check |

## 12. Open items

- None for the conversion: its checks and repairs are decided (§10.1). Fixing what the tool lists needs only
  the current app (rename or move a root, remove a goal).
- **The new file must never look like an old one to today's build** (found in phase 2). Today's app opens any
  file with Budgie's application id and a `user_version` up to 7, and would run its SQL migrations on it. The
  new format must therefore use a `user_version` above 7 (`ContainerSpec.version_offset`) or another
  application id. **Decided 2026-12-21: another application id. Done in phase 3** (`BDG2`; checked both ways
  with the old build).
- **Loading speed** (phase 2, optimised after phase 2 part 2): opening 20k transactions and 16k categorizations
  took 0.45 s against today's 0.24 s. The owner decided to reduce it, and it is now about 0.27 s (a single open
  of a file, 0.43 s before), inside the phase 3 gate of 0.288 s. What was done is in "Loading speed, after
  optimisation" below; every check still runs at load, and tests compare each fast path with the plain path it
  replaces. Not done, by decision: a lazy index.
- Static typing of field handles (a mypy plugin) versus handles checked at import.
- `Ownership` link node (phase 7.3) versus keeping the `owner` override.
- The UI work for unlimited depth, after which the cap of 3 can go.
- **The UI layer (decided 2026-12-21: ask the owner before any UI work).** The GUI is to be decoupled from the
  backend by a viewmodel layer. Its design comes before any phase step that touches `budgie/gui/`: the move
  of the settings code to the owner tables (phase 3) and the pages leaving the facade (phase 6). Pages are not
  ported straight onto kernel queries. The proposal is `docs/ui-architecture.md`. Postponed on 2026-12-22, taken up again on
  2026-12-23: the API first (phase 6.3), then one page as the pattern, after its open questions are answered.

## 13. Performance expectations (measured 2026-12-21, synthetic 20k transactions, today's code)

| Operation | Today | What the new design adds |
|---|---|---|
| `with_transactions` (20k) | 32 ms | generic field checks, the all-ids index, eager index maintenance: estimated 1.5–2× |
| `with_categorizations` (20k) | 53 ms | uuid5 for the derived ids: +36 ms |
| Index build (paid at load when eager) | 29 ms | the same work, done at load instead of at the first query |
| Re-categorize 20k with the index carried | 76 ms | the same work, plus unique and all-ids indexes |
| Decode 20k rows | 74 ms (columns) | 89 ms (one JSON field per row) |
| Structural diff of a changed type | O(n): about 100 ms for one change in 200k entries | the same; deltas avoid it for history and invalidation |

No operation changes complexity: a commit stays O(changes · log n), and a load stays O(n). Precompile, when
the schema is built, the accessors and encoders of each type (no reflection per record), and use one
`Map.mutate()` batch for each commit.

### Phase 1 measurements (kernel, part 3; 2026-12-21, same machine)
`tools/benchmark_graph.py`, test schema, 20,000 transactions and 16,000 categorizations:

| Operation | Kernel, part 2 | Kernel, part 3 | Today |
|---|---|---|---|
| Bulk commit, 20k transactions (with index and every check) | 0.14 s | 0.12 s | 0.03 s + 0.03 s index |
| Bulk commit, 16k categorizations (derived ids) | 0.33 s | 0.20 s | 0.03 s |
| One-record commit on the 20k graph | 0.016 ms | 0.015 ms | — |
| `diff` of that one change | 6–9 ms | 6–7 ms | — |
| Delete an account (cascade of 6,002 records) | 0.046 s | 0.041 s | — |
| `find` by unique key; `descendants` of a kind (30 categories) | — | about 20 us; 0.014 ms | — |

Bulk commits are 2 to 3 times the sum of today's load and index build, still above the 1.5–2 times expected. Part
3 compiled the identity derivation once per type (the derived-id work fell from about 0.11 s to about 0.04 s for
16k records, with ids bit for bit the same), copies a record with its derived id without running `__init__`
again, and skips the set comparison when the index only adds or removes. About 15% of what is left is
`UUID.__hash__`, which is Python code and runs about 20 to 30 times for each record that enters the maps and
buckets; the phase 3 gate (loading within 20%) is still to be judged on the real load path.

### Phase 2 measurements (container, part 1; 2026-12-21, same machine)
Same data (20,000 transactions, 16,000 categorizations; 36,129 rows, a 9.3 MB file):

| Operation | Container | Today (`ProjectFile`) |
|---|---|---|
| `create` (encode and write every row) | 0.30 s | — |
| `open` (read, decode, load with every check) | 0.45 s | 0.240 s |
| of which read the rows / decode / `Graph.load` | 0.018 s / 0.21 s / 0.20 s | — |
| An ordinary commit of the same records (for comparison with `Graph.load`) | 0.28 s | — |
| `save` after one edit (diff, one row written) | 8.5 ms | — |
| Migrate the same graph from one older version (rename a field, derive 16,000 ids again), data in memory, every check (P2, P3, P4) | 1.5 s | — |
| of which: P2 on the old data / the two operations / P2 on the result / P4 `Graph.load` | 0.50 s / 0.10 s / 0.46 s / 0.51 s | — |
| Migrate a file of the older version in place (backup, steps, write, read-back, report) and open it | 2.8 s (10 MB) | — |

`open` is about 1.9 times today's load, above the phase 3 gate of 1.2 times (0.288 s). It uses a bulk path,
`Graph.load`, that runs the same shape and derived-id resolution and the same reference, constraint, unique and
cycle checks as a commit, and builds the maps and index by grouping; a test feeds both paths the same invalid data
and compares the violations. What is left is mostly record construction and id parsing in the decoder
(about 0.15 s), derived-id verification (about 0.04 s) and `UUID.__hash__` (about 750,000 calls). Gate judgement
stays with phase 3 on the real path.

### Loading speed, after optimisation (2026-12-21, same machine, same data)
`Container.open` of the 36,129-row file, one open at a time (the file is read once and the graph is not yet in
memory, as in the app), median of 9:

| Stage | Before | After |
|---|---|---|
| `open` in total | 0.434 s | 0.27 s (0.285 s in `tools/benchmark_graph.py`, which also frees the previous result inside the timing) |
| read the rows | 0.018 s | 0.018 s |
| decode the rows | 0.21 s | 0.13 s |
| `Graph.load` (index and every check) | 0.20 s | 0.118 s |
| bulk commit, 20k transactions / 16k categorizations / both in one | 0.12 s / 0.20 s / 0.32 s | 0.108 s / 0.170 s / 0.277 s |
| `validate_data` | about 14 us a record | unchanged |

What gave the gain, from the largest: (1) `Map` built from `zip(...)` pairs and not from a `dict` (one hash of every
id fewer, and no `dict`; the maps, the all-ids index and the large buckets): 20 ms; (2) a decoder generated for
each node type from the schema (ids, `str`/`int`/`bool` checks and references written out, memoised ids, the
slots written directly when the class has no `__post_init__` of its own; any row that is not the plain case is
decoded by the strict path, which words the error): about 45 ms; (3) `Id` computes its hash once (a slot, read by a
short `__hash__`) and is made without `UUID.__init__`: 28 ms together; (4) one id object for a record and for the
references to it (one memo for each kind): fewer comparisons; (5) derived ids are verified as numbers, with no `Id`
made to be compared, and the reference text of an id is formatted in one step: 15 ms; (6) reference checks run one
column at a time, with the full per-value check only for what is not the plain case: 7 ms; (7) no wrapper object for
each put and no collision loop over an empty base: 3 ms. The hash is still about 650,000 calls a load, now cheap.


## 14. Querying

**Rule.** The kernel has a closed set of read primitives, and every query in Budgie is built from them.
Nothing outside the kernel reads its internals. When a query cannot be written with the primitives, a
primitive is added to the kernel; a workaround in the domain is never the answer.

### 14.1 Primitives

| Primitive | Returns | Cost | Needed for |
|---|---|---|---|
| `g.get(T, id)` | the record (`KeyError` if absent) | O(log n) | every lookup by id |
| `g.has(T, id)` | bool | O(log n) | existence checks |
| `g.all(T)` | the type's read-only `Map[UUID, T]` (same object while the type is untouched) | O(1) | scans, counts, the facade |
| `g.resolve(id)` | the record of any type, through the all-ids index | O(log n) | union references |
| `g.referrers(handle, target)` | ids of the records whose edge points at `target` (a node id or an enum member) | O(log n + k) | reverse navigation, counts |
| `g.where(T, field=value)` | ids of the records with that value in an indexed field (`None` included) | O(log n + k) | lookups by value (`external_id`, accounts with no owner) |
| `g.find(T, **unique_key)` | the one record or `None` | O(log n) | name checks, lookups by natural key |
| `g.ancestors(handle, id)` / `g.descendants(handle, id)` | ids along an acyclic edge, nearest first | O(k log n) | category subtrees, roll-ups, the goals above a goal |
| `delta` (from `commit`) | added, removed, changed per type | O(changes) | history, rules, invalidation |
| `diff(a, b)` | added, removed, changed per type | O(n) per touched type | saves, comparing any two graphs |
| `g.plan_delete(ids)` | `DeletePlan(cascaded, unlinked, blocked)` | O(closure) | the delete question |
| `schema` introspection: `types`, `fields(T)`, `edges_of(T)`, `edges_into(T)`, `identity(T)`, `unique(T)` | declarations | O(1) | generic tools: the export `extract`, the wording of the history, interchange |
| `@derived` | a memoized pure function of a graph (bounded cache, safe across threads) | one computation per graph | joined views (`build_entries`), sorted lists, totals |

Handles name an edge and are created once at import (`ACCOUNT_OF = edge(Transaction, "account")`), checked
against the schema. Ranges are not a primitive: sort once with `@derived`, then use `bisect`.

### 14.2 What is built on top (in the domain, not in the kernel)

- `analysis`: `Entry`, `build_entries`, `Scope`, `measures`, `goal_progress`, `compare`, `streams` are
  `@derived` functions or plain functions over the primitives.
- Ordering is the caller's choice. A sorted result that is used again is a `@derived` function.
- Filtering: `Scope` stays in `analysis`. Saved filters stay frontend (§9).
- Pages pull: they redraw from the graph on `stateChanged`, and pages that are not visible wait. Invalidation
  from deltas can come later, page by page.
- The node API (`ledger/graph/`) was retired in phase 6.3.

### 14.3 Completeness check (phase 1 gate)

Each query pattern Budgie uses today is written against the primitives in a test, and none may need a
private module:
- lookup by id;
- a full scan;
- the transactions of an account;
- the categorization of a transaction;
- the categorizations of a category's subtree;
- the rules of a category;
- the goals above a goal;
- the members of a group and the groups of a transaction;
- a lookup by `external_id`;
- an account by owner and name;
- the root categories and the accounts with no owner (`where(..., None)`);
- what a delete takes;
- the export closure (the records a selection needs).

## 15. Prior art checked (persistence and migration)

| Precedent | What it confirms | What changed in this design because of it |
|---|---|---|
| **Budgie's own `ProjectFile._upgrade`** (`project/file.py`) | Backup with SQLite's backup API, then the whole upgrade in one `BEGIN IMMEDIATE` transaction, rolled back on error | Migrations run in place in one transaction (§6.3), replacing "write a new file and rename it". This also removes review finding 6 |
| **Django migrations** | Data migrations must use the historical models the migration framework gives them (`apps.get_model`), never the application's own models; the docs say historical models keep fields and relations but not custom methods | Steps import no schema code and carry frozen copies of any domain logic (§6.1). The conversion tool has its own decoder of the old format for the same reason (§10.1). `makemigrations --check` as a CI gate is the model for T1 (from knowledge; not confirmed by this research) |
| **Android Room** | The schema of every version is exported as JSON and kept in version control; it is used to rebuild old databases for tests and to generate migrations; renames and deletions need an explicit spec because they cannot be inferred; the test helper checks the schema but the data has to be checked by the developer | Committed snapshots per version instead of replaying operations (§4.2); renames are explicit (§6.1); generated tests from the snapshots (T2) plus golden files for meaning (T3) |
| **Apache Avro** | A published, recursive schema notation: named records, enums, unions, field defaults, logical types for decimals and dates. Its alias mechanism and reader/writer resolution were not adopted, because renames are explicit steps and decoding is strict | The manifest notation follows Avro's (§4.2), with kernel attributes added, instead of an invented notation |
| **SQLite "other kinds of table schema changes"** | The documented create-copy-drop-rename procedure for changes `ALTER TABLE` cannot make | No longer needed: the old format is converted by a tool, and the container's layout never changes |
| **Hypothesis (and `hypothesis-jsonschema`)** | Test data can be generated from a schema | T2 generates valid graphs for each version from its snapshot, so the tests cover every type, tag and member without hand-made data |
| **cattrs** | Strict structuring of dataclasses is possible with tagged unions configured outside the classes (`configure_tagged_union`, `forbid_extra_keys`) | Not adopted: the manifest-driven validator (P2) is needed anyway for old versions, and building a dataclass from a validated dict is trivial. It remains an option for the current-version decoder |
| **Flyway** | Checksums detect an edit to an applied migration (from knowledge; not checked in this research) | T4 locks released steps and snapshots |

Sources: Django, "Writing database migrations" (docs.djangoproject.com/en/3.2/howto/writing-migrations);
Android Developers, "Migrate your Room database" (developer.android.com/training/data-storage/room/migrating-db-versions)
and the `MigrationTestHelper` reference; Apache Avro specification (avro.apache.org/docs/1.11.1/specification);
SQLite, "ALTER TABLE" (sqlite.org/lang_altertable.html); `hypothesis-jsonschema` (pypi.org/project/hypothesis-jsonschema);
cattrs, "Handling Unions" and the strategies reference (catt.rs).

## 16. Second review (revision 2) and what changed

| Finding | Severity | Resolution in revision 3 |
|---|---|---|
| A. The v8 repair kept a non-canonical root name; other write paths unguarded | major | The root that stays is renamed to the canonical kind name; ties broken by id text; a kernel rule enforces four roots from phase 3 to phase 6 (§10) |
| B. A `Change` makes several commits, so no single delta reaches `Session` | major | Transactions are the unit of writing (§3.8); one per change from phase 6; phase 3 keeps today's per-call semantics and structural diff for history |
| C. `__post_init__` checks outside the manifest break T2 and escape T1 | major | Closed constraint vocabulary in the manifest (§3.12); finite `Decimal` only; T2's contract is "valid current graph or named refusal" |
| D. The v1–v8 chain was outside every mechanism; "frozen copies" still built record classes | major | A hand-written v8 snapshot; the cutover decodes into dicts; P1, P2 and T2 cover it; frozen DDL (§10, phase 4) |
| E. Knock-on effects need the manifest between operations | major | Each operation has a manifest transform; T1(b) checks that the transforms turn snapshot N-1 into N (§6.1) |
| F. Files already hold duplicate goals | minor-structural | Refused at phase 7.2 with both goals named (same policy as the v8 repair) |
| G. The canonical identity form used renameable names | minor-structural | Namespaces in place of names, a JSON array form, `null` for `None`, namespaces declared in `Schema(...)` (§3.2) |
| H. Older writers not fenced off | minor-structural | Migrations raise the revision; saves check version and revision; `user_version` only increases (§4.1) |
| I. `last_filter` lost; kernel writing UI tables; `save_as` semantics | minor-structural | The GUI migrates its own legacy keys; `save_as` writes from memory and copies owner tables by name (§4.1, phase 4) |
| J. The manifest hash covered non-data; "release" undefined | minor-structural | The hash covers encoding and validity only; snapshots lock when committed; the app refuses to write a shape with no committed snapshot (§4.1, §4.2) |

Also from the review: value-level operations completed (add, drop, convert a value field; add, rename,
drop an enum member; rename an enum; set a constraint), §6.1.

## 17. One-time conversion instead of in-app migration (revision 4)

The app is not released, so nobody relies on opening old files. Everything that existed only to migrate the
old SQLite format inside the app is removed, and the conversion is one tool run once (§10.1). Real data stays
in the current app until the model is final, and the format freezes as v1 at phase 8.

| Removed or changed | Was there because | Now |
|---|---|---|
| Phase 3 kept the old file format behind the facade | the app had to keep opening old files during the port | persistence moves to the kernel container in phase 3 |
| SQL step v7 → v8 (rebuild `rules`, detach rules, root repair) | old files had to load under kernel rules | checks and repairs in the conversion tool |
| Cutover v8 → v9, hand-written v8 snapshot, frozen decoder copies, frozen v1–v8 SQL chain (second review, finding D) | every old version had to stay openable and checked | gone; the tool has one small decoder of v7 |
| Golden files v1–v8; the real-copy check at a cutover gate | testing the in-app migration | the tool is tested on the samples and run once on a copy of the real project (phase 8) |
| Refusal messages that say "fix it in the previous release" | users had to fix refused files | the tool lists problems; the developer fixes them in the current app |
| Membership ids on today's formula until the cutover | rows in the old file had to keep matching | derived by the kernel from phase 3 |
| `user_version` continuing the old numbering (second review, finding H) | fencing old builds off migrated files | today's build already refuses any file above version 7 |
| UI settings moved by a GUI migration (finding I) | old files carried them | the tool writes them into the UI tables; the GUI holds no code for the old keys |
| Repair steps in phases 5.1 and 7.2 (duplicates, duplicate goals) | files in use would meet the new rules | the tool's checks; the remodel phases need no migration steps |
| Snapshots, locks and migration steps from phase 4 on | each remodel had to migrate real files | the format is a draft until phase 8; no migration code is written for the remodels |

Unchanged, because they serve the new format's own future: the migration engine (§6), T1–T4 and P1–P6, the
supported-version window, in-place transactional migration, and the second review's fixes that concern the
kernel (A's canonical root names and four-roots rule, B, C, E, F's policy, G, J).

## 18. First review (revision 1) and what changed

| Finding | Severity | Resolution |
|---|---|---|
| 1. Value types and field enums had no stable names and were not in the manifest | blocker | Registered in `Schema(values=, enums=)`; recursive manifest; closed encoding set (§3.1, §3.11, §4.2); value-level operations (§6.1) |
| 2. `CategoryKind` could not hold the roots the app makes today | major | Decision B: four fixed kinds; the importer and node API refuse other roots; the conversion tool checks and repairs (§10.1) |
| 3. Phase 5 remodels broke the facade while callers still used it | major | Shape-changing remodels moved after callers leave the facade (phase 7 after phase 6) |
| 4. No phase 3 ids for categorizations and memberships | minor-structural | Both declare their identity from phase 3 (§10) |
| 5. Validity rules not versioned | minor-structural | Named, versioned normalizers; identity fields limited to refs, enums and `str`; namespaces per type; transitive `rederive_ids`; duplicate identity in one transaction rejected (§3.2, §3.5, §6.1) |
| 6. A whole-file migration rewrite dropped the UI tables | minor-structural | Migrations run in place in one SQLite transaction (§6.3) |
| 7. `diff` is O(n) per touched type | minor-structural | Commits return deltas for history and invalidation; saves keep the structural diff (§3.8, §3.9) |

## 19. Code size, like for like (estimate, 2026-12-21)

Counted as code lines only (no docstrings, comments or blank lines), comparing the code that does the same job
today with the kernel without the capabilities it adds (migration safety, manifests, uniqueness, acyclicity,
derived ids, union references, `@derived`, `plan_delete`):

| Today | Code lines |
|---|---|
| `ledger/state.py` | 219 |
| `ledger/index.py` | 166 |
| `ledger/diff.py` | 95 |
| `ledger/links.py` | 51 |
| `project/tables.py` | 136 |
| `project/specs.py` (storage use) | 95 |
| load, save and table part of `project/file.py` | ~120 |
| **Total** | **~880** |

| Kernel at the same scope | Code lines |
|---|---|
| schema, edges, commit with reference checks and cascade/unlink, field index | ~190 (as the original sketch) |
| per-type maps, no-op identity, structured errors | ~60 |
| generic structural diff | ~50 |
| mypy `--strict` typing | ~40 |
| encoding | ~140 |
| container load and save | ~80 |
| Budgie's registrations and declarations | ~40 |
| **Total** | **~600** |

About a third less for the same job, and per store about 40 lines across five files today against 3 to 5
lines of declaration. Uniqueness and derived ids are about even (around 60 kernel lines against around 60
hand-written lines they remove). The facade adds about 150 lines during phases 3 to 6. Overall, including the
new capabilities, the total is about even or slightly more; the saving is in maintenance per change.

## 20. Before starting (a record of 2026-12-21; the work is done)

- The working tree holds unrelated uncommitted changes: `.python-version` deleted (staged), `pyproject.toml`
  and `uv.lock` modified. `requires-python = ">=3.11,<=3.14"` excludes Python 3.14.1 and later; `<3.15` was
  probably meant. Commit or discard before branching.
- Work on a `graph-kernel` branch, one commit per phase step.
- Done: this note moved to `docs/graph-design.md`, tracked in the repository.
- Baseline of the test suite on Linux (2026-12-21), with `QT_QPA_PLATFORM=offscreen`: 2489 passed, 9 skipped,
  1 failed (`tests/interchange/test_exporter.py::TestWritingAProject::test_the_open_project_is_found_under_another_spelling`,
  which assumes a file system that ignores case). Without the offscreen platform, a drag test of
  `test_card_arranger.py` also fails.
- The diary (`budgie/DIARY.md`) has no Horizon entry for this work; adding one needs the owner's permission
  (its rule R7) and follows its writing rules.
