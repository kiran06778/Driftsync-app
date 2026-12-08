# Session Lock ("Can't quit mid-session") — Short Design

## Intent
Let users who want commitment opt in to a lock: once a focus session starts, DriftSync can't be quit
until the timer ends. It's opt-in, like Desk check and Smart YouTube.

## Goals
- New setup toggle **"Lock app during session"** (`sessionLock`, default **off**), placed next to the
  Smart YouTube and Desk check toggles in `setup.html`.
- While a focus session is running (or paused because you left the desk), with the toggle on:
  - **Cmd+Q, Dock → Quit, and the red close button are refused.** The user sees a dialog with the minutes left.
  - **Force quit (Activity Monitor, Cmd+Opt+Esc, `kill`) is undone.** A watchdog relaunches DriftSync
    within about 2 s, the timer resumes from where it was, and the quit is logged as a drift.
- Works on any strictness level. Level 3 keeps its current behaviour; the new lock reuses the same machinery.

## Non-goals / anti-goals
- No kiosk or full-screen takeover. Other apps stay usable.
- Breaks aren't locked.
- Shutting down, restarting, or logging out the Mac must never be blocked, and no relaunch happens then.
- No relaunch after the session ends. The watchdog removes itself.

## Approaches considered
1. **Refuse quit + relaunch watchdog (chosen).** Reuses the Level 3 lock (`strict_block`, `strict_block.json`,
   restore at launch). It adds a per-session launchd agent (`~/Library/LaunchAgents/…sessionlock.plist`,
   with `KeepAlive` set) that reopens the app if it dies. The agent is unloaded when the session ends.
2. Refuse quit only: cheap, but force quit still works, so the lock is easy to get around.
3. Kiosk presentation options (these disable Force Quit): rejected because the user couldn't use other apps.

## Design
- `sessionLock` is added to the defaults, `STRICT_CONFIG_KEYS`, bool coercion in config save, and setup save/load.
- `start_strict_block` runs when `strictness == 3` **or** `sessionLock` is on (for focus sessions). It also
  means pause and stop-early are disabled while the lock is on (same as Level 3). *Confirm this with the user.*
- Watchdog: install and load the LaunchAgent when the lock starts, and unload and remove it in `end_strict_block`.
  On a quit or shutdown from the system (`NSWorkspaceWillPowerOffNotification`), unload it and allow termination.
- Windows: refuse close the same way. The watchdog is a scheduled task or a helper process (builder's call).
- Tests in `tests/` cover the toggle wiring, the quit refusal, and the agent being installed and removed.

## Left to the builder
Exact plist label and path, the dialog wording, and the Windows watchdog mechanism.
