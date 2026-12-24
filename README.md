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

## Limits

- The ranking is a set of rules, not proof. Test the first suspect before you trust it.
- It cannot see router, provider or hardware faults.
- Startup time is not measured on macOS. On Windows it may need "Run as administrator".
- On Windows the timer may skip runs while a laptop is on battery.

## Test status

`python tests.py` checks 18 made-up breakages on all three systems, hidden among 60+ harmless changes.
Only Linux has been run on a real computer so far. The Windows script ran against fake Windows commands,
and the macOS parts were only checked with sample text. `.github/workflows/test.yml` runs everything on
real Windows and Mac machines if you put this folder on GitHub.
