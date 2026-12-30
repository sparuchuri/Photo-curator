# Photo Curator

Choose a folder, build a sequence and develop the selected photos. The Mac app runs locally. It keeps the original files in place and writes a new folder for each export.

[Download the Mac release](https://github.com/sparuchuri/Photo-curator/releases/latest) · [Builds and tests](https://github.com/sparuchuri/Photo-curator/actions/workflows/macos.yml) · [Technical review](REVIEW.md)

## Mac installation

Requires **macOS 15 Sequoia or later**. Open **About This Mac** to identify the processor.

| Mac | Download suffix |
| --- | --- |
| Apple Silicon, including M4 | `arm64.dmg` |
| Intel | `x86_64.dmg` |

Download the matching disk image from Releases. For an integrity check, compare its SHA-256 hash with the corresponding line in `SHA256SUMS` on the same release. Open the image, drag **Photo Curator** to Applications and launch it there. The builds have ad hoc signatures and are not Apple-notarized. Gatekeeper may block them. See [Apple's safety guidance](https://support.apple.com/en-us/102445). Older Macs running unofficial OS patches may behave differently from standard Mac hardware.

No Python, external RAW editor, cloud account or API key is needed for the local Mac workflow.

## First album

1. Choose **50**, **75** or **100** as a target. Open a folder for one trip or event. With OneDrive, make that album available offline first. Allow enough space for originals, previews and exports.
2. Use **+ Add** to choose photos. Click a frame for an enlarged preview. In **Story**, use the position arrows to change the order. Left and right arrow keys go to the adjacent frame or page. Escape returns to the overview.
3. Adjust exposure, contrast or saturation. **Preview edits** shows a proof next to the original preview. A RAW and JPEG with matching names in the same directory share a card. The camera JPEG supplies the original preview and the RAW supplies the edited export.
4. Use **Export story** to choose a parent folder outside the source album. Open the new folder and check the numbered JPEGs in `story`. Share only the photos you choose. Unedited JPEGs are copied as-is and can retain GPS and other metadata.

The app remembers the selection locally. Use the same source and target to resume. Choose a fresh workspace if the set of photos changed. On Mac, previews, metadata, preferences and suggestions remain in `~/Library/Application Support/Photo Curator`. Keep this folder private. Sync status, upload verification and file eviction are managed by your sync client.

### Camera support

The packaged app uses Core Image for camera RAW files and adjusted JPEGs. It saves the adjustment values as JSON beside the story. The release check covers the original Sony α7, α6300, α6000, NEX-5 (ARW) and Nikon D70 (NEF) with one public sample per model. See [Apple's camera list](https://support.apple.com/en-us/120534) for OS-level support. Other formats accepted by the folder scanner depend on the installed camera decoder. HEIC, video and Photos libraries are outside this version.

### Review and privacy

Selecting, editing and exporting locally never calls a model. The optional **Review page with Codex** button requires a separate Codex CLI installation and personal ChatGPT sign-in. It asks before sending a contact sheet of up to twelve previews. A request consumes plan allowance and may include recognizable people. Send only images you have permission to share. Recommendations are suggestions. You choose whether to add them.

Review settings default to a 40% weekly floor. The effective floor is the greater of the chosen percentage and the time-based reserve in `policy.json`, with a five-point buffer on top. Set 100% for local-only use. Review pauses on unknown quota, detected credit availability or API credentials. An in-flight request can still cross the reserve. To avoid any possibility of model spending, leave review unused. There is no background review, account purchase, token top-up or automatic publication of photos.

## Developers

Run `python desktop.py` after installing the Python dependencies below. A Tk-capable interpreter is required for the desktop. Running directly from source uses RawTherapee for RAW files and edited exports. The Core Image helper is compiled only into the Mac bundle.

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

### RAW support when running from Python

Install [RawTherapee](https://www.rawtherapee.com/downloads/5.12/) separately. Check that rawtherapee-cli is on PATH or set RT_CLI_PATH to its absolute executable path. The Mac fallback is /Applications/RawTherapee.app/Contents/MacOS/rawtherapee-cli. Verify that the installed bundle actually includes that executable. Optional ExifTool speeds up RAW previews. Without an embedded JPEG, the application asks RawTherapee to render the file. Check orientation and color against the RAW. Embedded previews can be small or rotated.

JPEG and RAW are paired by case-insensitive stem in the same directory. Separate camera folders stay separate. Ambiguous pairs stop preparation. Unsupported formats appear in issues.json. Overlapping camera filenames inside a folder can still mispair. Inspect the inventory. No HEIC, video or Apple Photos database support.

### Optional CLI review

**Skip this step for zero model usage.** Use a recent Codex CLI signed in with ChatGPT, with no API keys, purchased credits or automatic top-ups. Inspect the numbered sheet first. The command sends that sheet of up to 12 images to Codex and can use your plan allowance. Read-only sandboxing limits edits but does not guarantee file confidentiality. Only use photos you authorize for remote review.

```sh
python curator.py review "$HOME/CuratorJobs/trip" --page 1 --send-previews
```

Run for one page at a time before manual review. Open the regenerated review.html for suggestions. Each page gets one saved vote file. Rebuild the page from votes with the board command. Unreviewed images remain available. Final choices are capped at 100. There is no automatic album-wide ranking yet.

The command checks account type and rate limits through the Codex app server. It pauses on unconfirmed included usage, missing credit information, potential credit fallback or insufficient headroom. policy.json holds a weekly minimum, a time-dependent reserve, a short-window reserve and a buffer in percentage points. Set weekly_floor to 40 for a persistent 40% minimum. The default falls from 80% to 10% as reset approaches. A request in flight can cross the reserve. There is no guaranteed spend cap. No unattended review is enabled. An interrupted run may leave ~/.photo-curator-review.lock. Check for an active Codex job before removing that empty directory.


## Release workflow

A push to `main` or a manual workflow run on that branch starts the public-repository workflow. It uses standard runners, no paid signing or third-party build service, no Actions cache and no Actions artifact storage. Tests use temporary images and simulated Codex responses.

- Linux runs the test suite, the Tk smoke test and a real RawTherapee development with a generated DNG.
- Each native Mac runner builds a separate disk image, verifies signatures and architecture and launches the app from a read-only mount.
- For a new version, the two images go to a draft GitHub release. Two fresh Mac runners download them, verify digests and run the UI and camera tests. The sample fetcher checks camera metadata and prefers CC0 files from [raw.pixls.us](https://raw.pixls.us/). If the archive is unavailable, it tries publicly downloadable test files from RawSamples, Mirrorless Comparison, Photography Blog and Imaging Resource. Photos stay on disposable runners and retain their original owners’ rights.
- Publication requires both verifiers, unchanged hashes and an unchanged branch head. The workflow downloads both public files and compares them with the same hashes. It does not replace existing release tags.

To publish a new version, update `VERSION` and `packaging_macos/RELEASE.md` together on main. A failed staging job may leave a draft for inspection. Never publish an incomplete draft manually.

MIT licensed. Upstream copyright notices are in `editorial/LICENSE` and `rawtherapee_mcp/LICENSE`.
