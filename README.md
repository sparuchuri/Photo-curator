# Photo Curator

Turn a folder of travel photos into a short, ordered story. An early command-line prototype with a local browser review page. Works on one album at a time. A person chooses the final sequence. Optional Codex review suggests candidates per sheet.

**Start with a small copy of an album.** Keep the workspace on a local disk outside the source, the code checkout and any synced folders. Use only trusted workspaces. No background service, telemetry, automatic paid API calls, deletion or in-place edits.

## First run

Use Python 3.11 or 3.12. In the project folder on a Mac run

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -q
python curator.py prepare "$HOME/Pictures/Trip" "$HOME/CuratorJobs/trip" --target 75
open "$HOME/CuratorJobs/trip/review.html"
```

Choose your own source and job paths. For OneDrive use a locally available folder. Make the sample available offline first. The prototype relies on the sync client. It does not verify cloud upload or control eviction. Allow space for originals, previews and exports. If preparation fails, inspect issues.json and rerun the same command. Use a fresh job if the inventory changes.

1. Open review.html. Click an image to enlarge it. Add or remove photos. Use View story and the arrows to order them. EV affects the export only.
2. Click Save selection before closing or refreshing. The browser downloads selection.json. The page does not restore manual choices. Save the plan for repeat exports.
3. Export to a **new** folder. Review the rendered contact sheets, then inspect full-resolution files in story before sharing.

```sh
python curator.py export "$HOME/CuratorJobs/trip" "$HOME/Downloads/selection.json" "$HOME/Pictures/Trip-Curated"
```

JPEG-only selections without corrections copy byte for byte and may retain GPS and other private metadata. A paired RAW always wins at export. The output also includes PP3 recipes for developed images and a private manifest with relative filenames. Never share the entire workspace.

## RAW support

Install [RawTherapee](https://www.rawtherapee.com/downloads/5.12/) separately. Check that rawtherapee-cli is on PATH or set RT_CLI_PATH to its absolute executable path. The Mac fallback is /Applications/RawTherapee.app/Contents/MacOS/rawtherapee-cli. Verify that the installed bundle actually includes that executable. Optional ExifTool speeds up RAW previews. Without an embedded JPEG, the application asks RawTherapee to render the file. Check orientation and color against the RAW. Embedded previews can be small or rotated.

JPEG and RAW are paired by case-insensitive stem in the same directory. Separate camera folders stay separate. Ambiguous pairs stop preparation. Unsupported formats appear in issues.json. Overlapping camera filenames inside a folder can still mispair. Inspect the inventory. No HEIC, video or Apple Photos database support.

## Optional experimental review

**Skip this step for zero model usage.** Use a recent Codex CLI signed in with ChatGPT, with no API keys, purchased credits or automatic top-ups. Inspect the numbered sheet first. The command sends that sheet of up to 12 images to Codex and can use your plan allowance. Read-only sandboxing limits edits but does not guarantee file confidentiality. Only use photos you authorize for remote review.

```sh
python curator.py review "$HOME/CuratorJobs/trip" --page 1 --send-previews
```

Run for one page at a time before manual review. Open the regenerated review.html for suggestions. Each page gets one saved vote file. Rebuild the page from votes with the board command. Unreviewed images remain available. Final choices are capped at 100. There is no automatic album-wide ranking yet.

The command checks account type and rate limits through the Codex app server. It pauses on unconfirmed included usage, missing credit information, potential credit fallback or insufficient headroom. policy.json holds a weekly minimum, a time-dependent reserve, a short-window reserve and a buffer in percentage points. Set weekly_floor to 40 for a persistent 40% minimum. The default falls from 80% to 10% as reset approaches. A request in flight can cross the reserve. There is no guaranteed spend cap. No unattended review is enabled. An interrupted run may leave ~/.photo-curator-review.lock. Check for an active Codex job before removing that empty directory.

## Status

See [technical review](REVIEW.md) for provenance, tests and remaining work. This is a prototype, with no Mac installer or production support guarantee. MIT licensed. The two upstream license notices are included. RawTherapee, ExifTool and Codex are separate installations.
