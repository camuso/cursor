#!/usr/bin/env python3
"""Remap composerHeaders.workspaceId after inode/workspace-id change.

The IDE Agents sidebar lists chats from globalStorage composerHeaders
filtered by the current workspace id (md5(path+inode) on Linux).

After disk migration, headers still point at the OLD workspace id while
the IDE opens under the NEW id — so tabs/pins can restore from
workspace ItemTable, but the sidebar History/Pinned list stays empty.

QUIT CURSOR COMPLETELY before running.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

GLOBAL_DB = Path.home() / ".config/Cursor/User/globalStorage/state.vscdb"


def current_id(path: str) -> str:
    fs = str(Path(path).resolve())
    ino = Path(path).stat().st_ino
    return hashlib.md5(f"{fs}{ino}".encode()).hexdigest()


def cursor_running() -> bool:
    try:
        out = subprocess.check_output(["pgrep", "-x", "cursor"], text=True)
        return bool(out.strip())
    except Exception:
        return False


def remap(con: sqlite3.Connection, old: str, new: str, label: str) -> int:
    if old == new:
        print(f"{label}: old==new ({new}); nothing to remap")
        return 0
    n = con.execute(
        "SELECT COUNT(*) FROM composerHeaders WHERE workspaceId=?", (old,)
    ).fetchone()[0]
    already = con.execute(
        "SELECT COUNT(*) FROM composerHeaders WHERE workspaceId=?", (new,)
    ).fetchone()[0]
    print(f"{label}: {n} headers on old {old}")
    print(f"{label}: {already} headers already on new {new}")
    if n == 0:
        return 0
    con.execute(
        "UPDATE composerHeaders SET workspaceId=? WHERE workspaceId=?",
        (new, old),
    )
    print(f"{label}: remapped {n} -> {new}")
    return n


def sync_workspace_table(old: str, new: str) -> None:
    """Also copy headers into workspace DB composerHeaders (sidebar sometimes reads there)."""
    ws = Path.home() / ".config/Cursor/User/workspaceStorage" / new / "state.vscdb"
    if not ws.exists():
        print(f"workspace DB missing for {new}; skip local table sync")
        return
    g = sqlite3.connect(f"file:{GLOBAL_DB}?mode=ro&immutable=1", uri=True)
    rows = g.execute(
        "SELECT composerId, workspaceId, createdAt, lastUpdatedAt, isArchived, "
        "isSubagent, recency, checkpointAt, subagentTypeName, value "
        "FROM composerHeaders WHERE workspaceId=?",
        (new,),
    ).fetchall()
    g.close()
    w = sqlite3.connect(ws)
    # ensure table exists with same schema
    w.execute(
        """
        CREATE TABLE IF NOT EXISTS composerHeaders (
          composerId TEXT PRIMARY KEY,
          workspaceId TEXT,
          createdAt TEXT,
          lastUpdatedAt TEXT,
          isArchived TEXT,
          isSubagent TEXT,
          recency TEXT,
          checkpointAt TEXT,
          subagentTypeName TEXT,
          value TEXT
        )
        """
    )
    for row in rows:
        w.execute(
            """
            INSERT INTO composerHeaders (
              composerId, workspaceId, createdAt, lastUpdatedAt, isArchived,
              isSubagent, recency, checkpointAt, subagentTypeName, value
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(composerId) DO UPDATE SET
              workspaceId=excluded.workspaceId,
              createdAt=excluded.createdAt,
              lastUpdatedAt=excluded.lastUpdatedAt,
              isArchived=excluded.isArchived,
              isSubagent=excluded.isSubagent,
              recency=excluded.recency,
              checkpointAt=excluded.checkpointAt,
              subagentTypeName=excluded.subagentTypeName,
              value=excluded.value
            """,
            row,
        )
    w.commit()
    print(f"synced {len(rows)} headers into workspace DB {new}")
    print("workspace integrity:", w.execute("PRAGMA integrity_check").fetchone()[0])
    w.close()


def main() -> None:
    if cursor_running():
        raise SystemExit(
            "Cursor appears to be running. Fully quit Cursor first."
        )
    if not GLOBAL_DB.exists():
        raise SystemExit(f"missing {GLOBAL_DB}")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = GLOBAL_DB.with_name(f"state.vscdb.BACKUP-headers-{stamp}")
    print(f"Backing up {GLOBAL_DB} -> {backup}")
    shutil.copy2(GLOBAL_DB, backup)
    for suf in ("-wal", "-shm"):
        src = Path(str(GLOBAL_DB) + suf)
        if src.exists():
            shutil.copy2(src, Path(str(backup) + suf))

    # Known old -> new (inode-based) mappings from this machine
    mappings = [
        (
            "bin",
            "242c4211f7999a66d330a954afcfc6bd",
            current_id("/home/tcamuso/bin"),
        ),
        (
            "patchtools",
            "959c89242de618bfbbdab003802416fb",
            current_id("/home/tcamuso/patchtools"),
        ),
    ]
    if Path("/home/tcamuso/csb").exists():
        mappings.append(
            (
                "csb",
                "6c483c1fd0a33e89cdbe0467506a9f19",
                current_id("/home/tcamuso/csb"),
            )
        )

    con = sqlite3.connect(GLOBAL_DB)
    total = 0
    for label, old, new in mappings:
        total += remap(con, old, new, label)
    con.commit()
    print("global integrity:", con.execute("PRAGMA integrity_check").fetchone()[0])
    con.close()

    for label, old, new in mappings:
        sync_workspace_table(old, new)

    print(f"\nDone. Remapped {total} header row(s).")
    print("Start Cursor, open /home/tcamuso/bin, check Agents sidebar History/Pinned.")
    print(f"Backup: {backup}")


if __name__ == "__main__":
    main()
