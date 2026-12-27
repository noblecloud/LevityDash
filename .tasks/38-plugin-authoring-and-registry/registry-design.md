# Add-on registry: design for Neal to review

Nothing here is built. The first version is a text file and a few hundred lines of code, and nothing has to run on a server.

## What it is
A list of add-ons people can look through and install from the Plugins menu, or with one command. An add-on's code stays in its author's own repository. We keep the list, not the code.

## The list
A public git repository with one file per add-on:

```toml
# addons/power-meter.toml
repo = "https://github.com/someone/levitydash-power-meter"
path = ""                      # the folder in it, when there is more than one add-on

[[versions]]
version = "0.2.0"
tag = "v0.2.0"
commit = "3f9c..."             # a tag can be moved, a commit cannot
sha256 = "9b1e..."             # of the add-on's files, each path and its content, not of the download
```

(The checksum is over the files because a host may pack the same commit into a different archive next year.)

A check on that repository downloads each version, compares the checksum, runs `check_addon.py --no-start` on it in a throwaway machine, and writes `index.json` from the manifests: id, kind, name, description, author, licence, `keys`, `needs`, `packages`, `api`, versions. Nobody types a description twice.

LevityDash reads `index.json` when the person opens the list, not at start, and keeps the last copy. Nothing about the person or their boards is sent.

## Installing
1. Show what the manifest says: what it does, what it needs, which packages are missing, and that it is code that runs with your rights (or a pack, which has none).
2. Download that commit, compare the checksum, unpack to a temporary folder. Refuse links and paths that leave the folder.
3. Check the manifest. Move it to `plugins/<id>/`. Write `<id>/.installed.toml` with where it came from, the version and the checksum.
4. It is **off**. Turning it on is a second step, as it is for a folder copied by hand. A pack has no code and is on at once.

A folder without `.installed.toml` was copied by hand and is never touched. If the id is taken, installing stops and says so.

## Updating
- Only when asked. The list shows "0.3.0 is out" and what changed in `needs`, `packages`, `api` and `keys`.
- The new version replaces the folder, except `config.toml`. If any other file differs from what was installed, someone edited it: say so and stop.
- The old folder is kept, for one step back.
- If the update asks for something new in `needs` or `packages`, it is off until turned on again.

## Removing
Asks, then moves the folder to the system's trash, settings included. Boards that use its keys show empty values. History stays.

## Python packages
The first version installs none. It shows the command and waits. LevityDash's environment pins PySide6 to a version that works, and an install for one add-on could replace it. Later: a folder of packages for each add-on, or a check that nothing LevityDash uses would change.

## Who looks at entries
- **A new add-on** is a pull request with one file. The check has to pass, and a person reads the code once: does it do what it says, does it send anything elsewhere, does it hide or download code.
- **A new version** gets the same check and a look at what changed.
- **A bad one** is marked `withdrawn = "why"`. LevityDash shows that beside an installed one and does not delete it.
- The list says "looked at", never "safe". There is no sandbox, and one person reading once is not a guarantee.

## A second way: pip
A package can name an entry point in the group `levitydash.addons`, and the loader could find it beside the folders. It fits add-ons with heavy dependencies. It would need the manifest as package data, and be off until turned on in the same way. Worth doing after the list, if someone asks.

## In which order
1. A command that installs, updates and removes from a git address or a folder, with `.installed.toml`. Useful without any list.
2. The list and its check, with our own packs as the first entries.
3. The browser in the Plugins menu.

## For Neal to decide
1. **Who reviews?** Recommended: you or someone you name, with the automatic check doing the dull part. If nobody wants the job, publish the list with "nobody has looked at this" on each entry.
2. **Licence of plugins.** My reading, not settled, not legal advice: a plugin loads into LevityDash and imports from it, so one that is shared has to be GPLv3 or go with it. What follows from that:
   - Someone with a commercial licence cannot ship other people's GPL plugins in a closed product. Each author would have to agree.
   - A company cannot share a closed plugin for its own device. An exception for code that only uses `lib/plugins/api.py` would allow it. That is a choice about the project and wants a lawyer. Recommended: leave it out until someone asks.
   - Whether the GPL reaches a pack (YAML and icons, no code) is unclear. The list can ask every pack to name a licence and leave it at that.
3. **Which repository**, and under whose name.
