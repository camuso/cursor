#!/usr/bin/env python3
"""Clear Agents sidebar filters that hide all chats. Quit Cursor before running."""
import sqlite3, json, os, glob

ws = os.path.expanduser("~/.config/Cursor/User/workspaceStorage")
fixed = 0
for d in os.listdir(ws):
    wj = os.path.join(ws, d, "workspace.json")
    db = os.path.join(ws, d, "state.vscdb")
    if not os.path.exists(wj) or not os.path.exists(db):
        continue
    label = open(wj).read()
    if "/home/tcamuso/bin" not in label and "patchtools" not in label:
        continue
    con = sqlite3.connect(db)
    cur = con.cursor()
    # remove empty environment filter ( [] means show none )
    row = cur.execute("SELECT value FROM ItemTable WHERE key=?", ("agentSidebar.filter.environment",)).fetchone()
    if row is not None:
        cur.execute("DELETE FROM ItemTable WHERE key=?", ("agentSidebar.filter.environment",))
        print(f"{d}: deleted agentSidebar.filter.environment ({row[0]!r})")
        fixed += 1
    # make agents UI visible
    for key, val in [
        ("cursor/agentLayout.sidebarVisible", "true"),
        ("cursor/agentLayout.auxiliaryBarVisible", "true"),
    ]:
        exists = cur.execute("SELECT value FROM ItemTable WHERE key=?", (key,)).fetchone()
        if exists:
            cur.execute("UPDATE ItemTable SET value=? WHERE key=?", (val, key))
            print(f"{d}: set {key}={val} (was {exists[0]!r})")
            fixed += 1
        else:
            cur.execute("INSERT INTO ItemTable(key,value) VALUES(?,?)", (key, val))
            print(f"{d}: inserted {key}={val}")
            fixed += 1
    con.commit()
    con.close()
print(f"Done. Changes={fixed}. Restart Cursor and open /home/tcamuso/bin.")
