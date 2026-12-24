"""Write the snapshot and the lock of the project file's current schema version (design 4.2, 6.5).

Run it once for each new version, after the records changed, ``SCHEMA_VERSION`` was raised and the migration step to the new
version was written::

    uv run python tools/write_schema_version.py

It refuses to touch a version that is already locked: files of that version exist, and the snapshot says how to read them.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from budgie.graph.snapshots import check_lock, load_snapshots, write_lock, write_snapshot  # noqa: E402
from budgie.ledger.schema import BUDGIE  # noqa: E402
from budgie.project.format import SCHEMA_VERSION, SNAPSHOT_FOLDER, SNAPSHOT_LOCK, STEPS  # noqa: E402


def main() -> int:
    """Write ``v{N}.json`` and add it to the lock.

    Returns
    -------
    int
        0 when written; 1 when the version is locked already, or a locked version was edited.
    """
    snapshots = load_snapshots(SNAPSHOT_FOLDER)
    if SCHEMA_VERSION in snapshots:
        print(f"Version {SCHEMA_VERSION} is frozen already. A change of the records needs a new version and a step to it.")
        return 1
    if SNAPSHOT_LOCK.exists():
        broken = check_lock(SNAPSHOT_LOCK, snapshots, STEPS)
        if broken:
            print("\n".join(broken))
            return 1
    written = write_snapshot(SNAPSHOT_FOLDER, BUDGIE, SCHEMA_VERSION)
    write_lock(SNAPSHOT_LOCK, load_snapshots(SNAPSHOT_FOLDER), STEPS)
    print(f"Wrote {written} and {SNAPSHOT_LOCK}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
