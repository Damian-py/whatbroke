# whatbroke

It worked yesterday. What changed?

whatbroke takes small snapshots of your computer: apps, drivers, system updates, services,
settings files and new errors. When something breaks, it compares now with the last time it
worked and ranks what most likely did it.

It covers `wifi`, `sound`, `boot` (slow start) and `any`.

## Start

You need Python 3.8 or newer. Nothing else to install.

| System | Command |
|---|---|
| Windows | `whatbroke.cmd snap` in a terminal in this folder |
| macOS, Linux | `./whatbroke snap` in a terminal in this folder |

1. `whatbroke schedule on` takes a snapshot every 6 hours. It can only find causes that came after its first snapshot.
2. When something breaks: `whatbroke wifi`
3. If it guesses the wrong day: `whatbroke wifi --since 3d`

Other commands: `good` (mark "all works now"), `diff`, `list`, `demo`, `schedule off`.

## Privacy and safety

- It never changes your system settings. It shows advice, and you decide.
- `schedule on` adds one timer for your user. `schedule off` removes it.
- It never uses the internet. Snapshots stay on your computer (`whatbroke list` shows where).
- Settings files are stored as fingerprints, not text. App names, startup commands and error messages are stored as text, so look before you share a snapshot.

## Changes that only bite after a restart

A lot of breakage works like this: you change something on Monday, nothing happens, you restart on
Thursday and wifi is dead. The change was asleep until the restart.

Comparing with "the last time it worked" cannot see that change, because it was already there while
things still worked. So when whatbroke sees that the computer restarted since the snapshot it picked,
it goes back to the start of that run and says so in the report. Changes that only take effect at a
restart (driver blacklists, boot options, fstab, a service switched on or off) then count for more,
and "it changed right when the trouble began" counts for less, because at a restart everything that
was waiting takes effect at once.

This needs `boot_id`, which it reads on all three systems. Without it, it works as before.

## Limits

- The ranking is a set of rules, not proof. Test the first suspect before you trust it.
- It cannot see router, provider or hardware faults.
- Startup time is not measured on macOS. On Windows it may need "Run as administrator".
- On Windows the timer may skip runs while a laptop is on battery.

## Test status

`python tests.py` checks 18 made-up breakages on all three systems, hidden among 60+ harmless changes,
plus the restart case below and damaged snapshot files.
Every push runs on real Windows and Linux machines at GitHub. The macOS jobs are set up, but have not
run yet (no free Mac at GitHub so far), so treat macOS as untested. On those machines, `break_it.py` breaks something
on purpose and checks that whatbroke names the cause. Those machines have no wifi, so broken wifi on a real
Windows or Mac laptop is still untested. If you try it, please open an issue and say what it told you.
