# Cursor recovery tools

Scripts used to repair Cursor IDE chat history after an OS/disk migration
(SSD → NVMe) where Linux folder **inodes** changed. Cursor keys the IDE
workspace id as `md5(path + inode)`, so history can stay attached to an old
id while Agents Window still shows the chats.

## When to use

Symptoms:

- Agents Window shows chats; IDE Agents sidebar is empty
- Or tabs/pins return but sidebar History/Pinned does not
- Happens after copying home/project trees to a new disk/filesystem

**Always fully quit Cursor before running any script.**

## Scripts (run in order if recovering from scratch)

1. `fix-cursor-workspace-ids.py`  
   Copies the richest old `workspaceStorage` DB onto the current
   inode-based id and merges pins. Restores **chat tabs** / pin icons.

2. `fix-cursor-composer-headers-v2.py`  
   Remaps `composerHeaders.workspaceId` **and** JSON
   `workspaceIdentifier.id` to the new id, syncs the workspace DB, clears
   empty environment filters. Restores the **Agents sidebar list**.  
   Prefer this over `fix-cursor-composer-headers.py` (v1 is superseded).

3. `fix-cursor-agents-sidebar.py`  
   Clears `agentSidebar.filter.environment=[]` and forces Agents sidebar
   visibility for `bin` / `patchtools`.

## Usage

```bash
# Quit Cursor completely first
python3 ~/cursor/fix-cursor-workspace-ids.py
python3 ~/cursor/fix-cursor-composer-headers-v2.py
# optional if sidebar filters look wrong again:
python3 ~/cursor/fix-cursor-agents-sidebar.py
```

Each mutating script backs up under `~/.config/Cursor/User/` before writing.

## Notes

- SELinux relabel after a disk copy was **not** the root cause here.
- SQLite DBs were intact; the bug was **duplicate/stale workspace ids**.
- `cursor-chat-index.md` is a one-off dump of titles/transcript paths from
  the recovery session (optional reference).
