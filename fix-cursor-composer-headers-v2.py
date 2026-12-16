#!/usr/bin/env python3
"""Remap composerHeaders for IDE sidebar — v2 (survives Cursor startup reconcile).

v1 only changed the workspaceId column. On startup Cursor rewrote it from
value.workspaceIdentifier.id (still the old id), so the sidebar flashed then
emptied.

This version updates:
  - composerHeaders.workspaceId column
  - value JSON workspaceIdentifier.id
  - clears agentSidebar.filter.environment=[] (hides all chats)

QUIT CURSOR COMPLETELY before running.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

GLOBAL_DB = Path.home() / ".config/Cursor/User/globalStorage/state.vscdb"
WS_ROOT = Path.home() / ".config/Cursor/User/workspaceStorage"


def current_id(path: str) -> str:
    fs = str(Path(path).resolve())
    ino = Path(path).stat().st_ino
    return hashlib.md5(f"{fs}{ino}".encode()).hexdigest()


def cursor_running() -> bool:
    try:
        return bool(
            subprocess.check_output(["pgrep", "-x", "cursor"], text=True).strip()
        )
    except Exception:
        return False


def rewrite_value(value: str, new_id: str, folder: str) -> str:
    obj = json.loads(value)
    wi = obj.get("workspaceIdentifier")
    if isinstance(wi, dict):
        wi["id"] = new_id
        uri = wi.get("uri")
        if isinstance(uri, dict):
            uri["fsPath"] = folder
            uri["path"] = folder
            uri["external"] = f"file://{folder}"
            uri["scheme"] = "file"
        else:
            wi["uri"] = {
                "$mid": 1,
                "fsPath": folder,
                "external": f"file://{folder}",
                "path": folder,
                "scheme": "file",
            }
    else:
        obj["workspaceIdentifier"] = {
            "id": new_id,
            "uri": {
                "$mid": 1,
                "fsPath": folder,
                "external": f"file://{folder}",
                "path": folder,
                "scheme": "file",
            },
        }
    return json.dumps(obj, separators=(",", ":"))


def remap_global(old: str, new: str, folder: str, label: str) -> int:
    con = sqlite3.connect(GLOBAL_DB)
    rows = con.execute(
        "SELECT composerId, workspaceId, value FROM composerHeaders"
    ).fetchall()
    n = 0
    for composer_id, ws_id, value in rows:
        try:
            obj = json.loads(value)
        except Exception:
            continue
        wi = obj.get("workspaceIdentifier") if isinstance(obj, dict) else None
        json_id = wi.get("id") if isinstance(wi, dict) else None
        uri = wi.get("uri") if isinstance(wi, dict) else None
        fs = uri.get("fsPath") if isinstance(uri, dict) else None
        # Remap if column or JSON still on old id, or same folder path with wrong id
        belongs = (
            ws_id == old
            or json_id == old
            or (fs == folder and (ws_id == old or json_id == old or ws_id != new))
        )
        if fs == folder and ws_id != new:
            belongs = True
        if not belongs:
            continue
        if ws_id == new and json_id == new:
            continue
        new_val = rewrite_value(value, new, folder)
        con.execute(
            "UPDATE composerHeaders SET workspaceId=?, value=? WHERE composerId=?",
            (new, new_val, composer_id),
        )
        n += 1
    con.commit()
    left_old = con.execute(
        "SELECT COUNT(*) FROM composerHeaders WHERE workspaceId=?", (old,)
    ).fetchone()[0]
    on_new = con.execute(
        "SELECT COUNT(*) FROM composerHeaders WHERE workspaceId=?", (new,)
    ).fetchone()[0]
    print(f"{label}: updated {n}; old-id remaining={left_old}; new-id now={on_new}")
    print("global integrity:", con.execute("PRAGMA integrity_check").fetchone()[0])
    con.close()
    return n


def sync_workspace_db(new: str, folder: str) -> None:
    wdb = WS_ROOT / new / "state.vscdb"
    if not wdb.exists():
        print(f"missing workspace db {wdb}")
        return
    g = sqlite3.connect(f"file:{GLOBAL_DB}?mode=ro&immutable=1", uri=True)
    rows = g.execute(
        "SELECT composerId, workspaceId, createdAt, lastUpdatedAt, isArchived, "
        "isSubagent, recency, checkpointAt, subagentTypeName, value "
        "FROM composerHeaders WHERE workspaceId=?",
        (new,),
    ).fetchall()
    g.close()

    w = sqlite3.connect(wdb)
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
    # Clear filters that hide the list
    w.execute(
        "DELETE FROM ItemTable WHERE key=?",
        ("agentSidebar.filter.environment",),
    )
    for key, val in [
        ("cursor/agentLayout.sidebarVisible", "true"),
        ("cursor/agentLayout.auxiliaryBarVisible", "true"),
    ]:
        if w.execute("SELECT 1 FROM ItemTable WHERE key=?", (key,)).fetchone():
            w.execute("UPDATE ItemTable SET value=? WHERE key=?", (val, key))
        else:
            w.execute(
                "INSERT INTO ItemTable(key, value) VALUES(?, ?)", (key, val)
            )
    w.commit()
    print(f"synced {len(rows)} rows into {new}; cleared env filter")
    print("workspace integrity:", w.execute("PRAGMA integrity_check").fetchone()[0])
    w.close()


def main() -> None:
    if cursor_running():
        raise SystemExit("Cursor is running. Fully quit first.")
    if not GLOBAL_DB.exists():
        raise SystemExit(f"missing {GLOBAL_DB}")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = GLOBAL_DB.with_name(f"state.vscdb.BACKUP-headers-v2-{stamp}")
    print(f"Backup -> {backup}")
    shutil.copy2(GLOBAL_DB, backup)

    jobs = [
        (
            "bin",
            "242c4211f7999a66d330a954afcfc6bd",
            current_id("/home/tcamuso/bin"),
            "/home/tcamuso/bin",
        ),
        (
            "patchtools",
            "959c89242de618bfbbdab003802416fb",
            current_id("/home/tcamuso/patchtools"),
            "/home/tcamuso/patchtools",
        ),
    ]
    if Path("/home/tcamuso/csb").exists():
        jobs.append(
            (
                "csb",
                "6c483c1fd0a33e89cdbe0467506a9f19",
                current_id("/home/tcamuso/csb"),
                "/home/tcamuso/csb",
            )
        )

    for label, old, new, folder in jobs:
        print(f"\n=== {label}: {old} -> {new} ===")
        remap_global(old, new, folder, label)
        sync_workspace_db(new, folder)

    print("\nDone. Start Cursor and open /home/tcamuso/bin.")
    print("If the sidebar flashes then empties again, tell me immediately.")


if __name__ == "__main__":
    main()
