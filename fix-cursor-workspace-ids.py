#!/usr/bin/env python3
"""Relink IDE chat history after disk migration (path+inode workspace IDs).

Cursor (Linux) hashes folder path + inode for the IDE workspace id.
Copying the OS to a new disk changes inodes, so the IDE opens an empty
workspace while Agents Window still sees the old chats.

This script:
  1. Backs up workspaceStorage
  2. Copies the richest old workspace DB into the current inode-based id
  3. Merges pinned chat IDs from all duplicate storages for that folder

QUIT CURSOR COMPLETELY before running.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path

WS = Path.home() / ".config/Cursor/User/workspaceStorage"
BACKUP_ROOT = Path.home() / ".config/Cursor/User/workspaceStorage-BACKUP"


def folder_uri_inode(path: str) -> tuple[str, int]:
    p = Path(path).resolve()
    return f"file://{p}", p.stat().st_ino


def current_id(path: str) -> str:
    """Match Cursor Linux: md5(fsPath + inode)."""
    import hashlib

    fs = str(Path(path).resolve())
    ino = Path(path).stat().st_ino
    return hashlib.md5(f"{fs}{ino}".encode()).hexdigest()


def list_duplicates(folder_substr: str) -> list[tuple[str, Path]]:
    out = []
    for d in WS.iterdir():
        wj = d / "workspace.json"
        if not wj.exists():
            continue
        text = wj.read_text()
        if folder_substr in text:
            out.append((d.name, d))
    return out


def score(db: Path) -> tuple[int, int, int]:
    """Higher is better: pin count, composer count, key count."""
    if not db.exists():
        return (0, 0, 0)
    con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    pins = con.execute(
        "SELECT value FROM ItemTable WHERE key='cursor/pinnedComposers'"
    ).fetchone()
    comp = con.execute(
        "SELECT value FROM ItemTable WHERE key='composer.composerData'"
    ).fetchone()
    nkeys = con.execute("SELECT COUNT(*) FROM ItemTable").fetchone()[0]
    pin_n = len(json.loads(pins[0])) if pins else 0
    comp_n = (
        len(json.loads(comp[0]).get("selectedComposerIds", [])) if comp else 0
    )
    con.close()
    return (pin_n, comp_n, nkeys)


def cursor_running() -> bool:
    # Best-effort; user should have quit.
    try:
        import subprocess

        out = subprocess.check_output(["pgrep", "-x", "cursor"], text=True)
        return bool(out.strip())
    except Exception:
        return False


def copy_db_keys(src_db: Path, dst_db: Path, keys: list[str]) -> None:
    s = sqlite3.connect(f"file:{src_db}?mode=ro&immutable=1", uri=True)
    d = sqlite3.connect(dst_db)
    for key in keys:
        row = s.execute(
            "SELECT value FROM ItemTable WHERE key=?", (key,)
        ).fetchone()
        if not row:
            continue
        exists = d.execute(
            "SELECT 1 FROM ItemTable WHERE key=?", (key,)
        ).fetchone()
        if exists:
            d.execute(
                "UPDATE ItemTable SET value=? WHERE key=?", (row[0], key)
            )
        else:
            d.execute(
                "INSERT INTO ItemTable(key, value) VALUES(?, ?)", (key, row[0])
            )
    d.commit()
    s.close()
    d.close()


def merge_pins(src_dbs: list[Path], dst_db: Path) -> list[str]:
    pins: list[str] = []
    seen = set()
    for db in src_dbs + [dst_db]:
        if not db.exists():
            continue
        con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
        row = con.execute(
            "SELECT value FROM ItemTable WHERE key='cursor/pinnedComposers'"
        ).fetchone()
        con.close()
        if not row:
            continue
        for pid in json.loads(row[0]):
            if pid not in seen:
                seen.add(pid)
                pins.append(pid)
    con = sqlite3.connect(dst_db)
    val = json.dumps(pins)
    exists = con.execute(
        "SELECT 1 FROM ItemTable WHERE key='cursor/pinnedComposers'"
    ).fetchone()
    if exists:
        con.execute(
            "UPDATE ItemTable SET value=? WHERE key=?",
            (val, "cursor/pinnedComposers"),
        )
    else:
        con.execute(
            "INSERT INTO ItemTable(key, value) VALUES(?, ?)",
            ("cursor/pinnedComposers", val),
        )
    # Ensure Agents sidebar visible / no empty env filter
    for key, v in [
        ("cursor/agentLayout.sidebarVisible", "true"),
        ("cursor/agentLayout.auxiliaryBarVisible", "true"),
    ]:
        ex = con.execute(
            "SELECT 1 FROM ItemTable WHERE key=?", (key,)
        ).fetchone()
        if ex:
            con.execute("UPDATE ItemTable SET value=? WHERE key=?", (v, key))
        else:
            con.execute(
                "INSERT INTO ItemTable(key, value) VALUES(?, ?)", (key, v)
            )
    con.execute(
        "DELETE FROM ItemTable WHERE key=?",
        ("agentSidebar.filter.environment",),
    )
    con.commit()
    con.close()
    return pins


def relink(folder_path: str, folder_substr: str) -> None:
    dest_id = current_id(folder_path)
    dupes = list_duplicates(folder_substr)
    print(f"\n=== {folder_path} ===")
    print(f"current inode-based id: {dest_id}")
    scored = []
    for wid, path in dupes:
        db = path / "state.vscdb"
        sc = score(db)
        scored.append((sc, wid, path))
        print(f"  {wid} score={sc}")
    if not scored:
        print("  no workspaceStorage entries found; skip")
        return

    scored.sort(reverse=True)
    best_score, best_id, best_path = scored[0]
    dest_path = WS / dest_id
    dest_db = dest_path / "state.vscdb"

    if not dest_path.exists():
        print(f"  creating dest {dest_id}")
        dest_path.mkdir(parents=True)
        (dest_path / "workspace.json").write_text(
            json.dumps({"folder": f"file://{Path(folder_path).resolve()}"}, indent=2)
            + "\n"
        )

    if best_id == dest_id:
        print("  richest DB is already the current id; merging pins only")
    else:
        print(f"  copying rich state {best_id} -> {dest_id}")
        # Full file replace of state.vscdb (+ wal/shm if any)
        for name in ("state.vscdb", "state.vscdb-wal", "state.vscdb-shm"):
            src = best_path / name
            dst = dest_path / name
            if src.exists():
                shutil.copy2(src, dst)
            elif dst.exists() and name != "state.vscdb":
                dst.unlink()
        # keep/update workspace.json for current path
        (dest_path / "workspace.json").write_text(
            json.dumps({"folder": f"file://{Path(folder_path).resolve()}"}, indent=2)
            + "\n"
        )

    src_dbs = [p / "state.vscdb" for _, _, p in scored]
    pins = merge_pins(src_dbs, dest_db)
    print(f"  merged pins ({len(pins)}): {pins}")
    # sanity
    con = sqlite3.connect(f"file:{dest_db}?mode=ro&immutable=1", uri=True)
    print("  integrity:", con.execute("PRAGMA integrity_check").fetchone()[0])
    print("  keys:", con.execute("SELECT COUNT(*) FROM ItemTable").fetchone()[0])
    con.close()


def main() -> None:
    if not WS.is_dir():
        raise SystemExit(f"missing {WS}")
    if cursor_running():
        raise SystemExit(
            "Cursor appears to be running (pgrep cursor). Fully quit Cursor first."
        )

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = BACKUP_ROOT.parent / f"workspaceStorage-BACKUP-{stamp}"
    print(f"Backing up {WS} -> {backup}")
    shutil.copytree(WS, backup)

    relink("/home/tcamuso/bin", "/home/tcamuso/bin")
    relink("/home/tcamuso/patchtools", "/home/tcamuso/patchtools")
    if Path("/home/tcamuso/csb").exists():
        relink("/home/tcamuso/csb", "/home/tcamuso/csb")

    print("\nDone. Start Cursor and open /home/tcamuso/bin.")
    print("IDE Agents sidebar should show history/pins for that folder.")
    print(f"Backup kept at: {backup}")


if __name__ == "__main__":
    main()
