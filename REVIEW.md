# Technical review and release gates

## Desktop release

The original review below covers the Python workflow. The packaged Mac app adds a native Swift executable for Core Image development. This avoids distributing an external RAW converter. The local CLI remains available. Neither path includes a live model call in its tests.

- The Mac build runs a signed-in-bundle helper from Contents/MacOS for each RAW or adjusted JPEG. The renderer applies the requested exposure, contrast and saturation, then saves sRGB JPEG. The desktop persists the edit list and validates selections before export.
- The UI smoke test prepares 13 generated JPEGs, selects across pages, reorders, edits, reopens state and tests the export from the mounted application. The camera check reads one public test file per specified camera and checks model, full-resolution dimensions, non-flat pixels, +1 EV response and unchanged input bytes.
- Test samples do not cover every compression or firmware variant. No subjective claim about aesthetics follows from a successful decode. Apple notarization, a patched 2015 laptop, live account quota and interrupted OneDrive synchronization are separate from these automated tests.

## Original integration decision

Reuse the curation rubric and three small Python modules. Retain control of file selection, execution and quota checks locally. Do not install a general-purpose editing server for this first experiment. A shared folder is sufficient to start. OneDrive-only integration would exclude other sources for little immediate gain.

## Travel Photo Sort Edit

[WonderTool source reviewed](https://github.com/WonderTool/travel-photo-sort-edit/tree/52314658da449d54f27a77974ac3a803662347bc) · MIT · see editorial/LICENSE

The README layout, SKILL.md and license identify a prompt-based workflow. Its useful pieces are story coverage, keeping personal memories alongside scenic highlights, pairing, preserving originals and visual checks. The instructions describe desired contact sheets and manifests. They do not implement image decoding, ranking, resumability or file operations. The upstream two-set selection and interactive approvals also differ from a single ordered story.

The upstream text is preserved as editorial/upstream.md for attribution and comparison. Only the short local prompt is passed at review time. It asks for visual reasons and conservative initial edits. IDs come from the job. Image text is treated as untrusted. Suggestions are validated against the current page. Scores alone never exclude a frame.

## RawTherapee MCP server

[Source reviewed](https://github.com/lucamarien/rawtherapee-mcp-server/tree/677598fbe32696e08cbe80919417c4d35ac151fd) · MIT · see rawtherapee_mcp/LICENSE

Inspected pyproject.toml, server.py, config.py, pp3_parser.py, pp3_generator.py, rt_cli.py and the license. The package declares Python 3.11+, FastMCP, ExifRead, Pillow and piexif. Its server supports preview, comparison, local adjustments and editing of metadata. Some tools write user-supplied paths or delete presets. Those capabilities are outside our required permissions.

We copied pp3_parser.py, pp3_generator.py and rt_cli.py with their upstream notice. This subset needs only the Python standard library, plus the external renderer for pixel development. Our own contact sheets require Pillow. We call create_neutral_profile, apply_parameters, PP3Profile.save and run_rt_cli. Template files and the rest of the package are intentionally absent. Treat imports as a private implementation detail.

| Finding | Design consequence |
| --- | --- |
| CLI defaults to overwrite, uses argv and times out after 300 seconds | Explicitly disable overwrite. Stage in a fresh directory. |
| Zero exit can still yield success with a missing output | Require a nonempty decodable JPEG. |
| Unknown friendly parameters may be ignored | Expose only bounded exposure, contrast and saturation. Verify saved PP3 values. |
| Neutral profile writes a 5.11 header, USM sharpening and no denoising | Compare to camera JPEG and reference render. This is a baseline, not an optimized camera profile. |
| Server preview can return inline images or tool text | Avoid client-specific image handling. Use numbered JPEGs. |
| RawTherapee edits are external | PP3 syntax tests cannot establish pixel quality, camera support or correct CLI packaging. |

## Safety and validation

Run python -m unittest -v. Fixtures are generated locally. Tests cover pairing, collisions, pagination, EXIF orientation, thumbnail repair, resume, changed originals, output isolation, duplicate and invalid IDs, album binding, PP3 values, argv, empty output, interrupted publication, locks, quota thresholds, tampered sheets and simulated review. No account needed. The renderer and model are mocked. The UI logic was exercised with a stub DOM. A real browser download still needs a smoke test.

Originals are checked by size and modification time. This is not a content guarantee. Review files and jobs are trusted local state. Do not import another person's job directory. Remote sync can observe temporary files during export. Prefer a local output and copy approved results to cloud storage. The app does not certify backups.

## Next acceptance tests

1. On Intel macOS, check the installed OS and CLI versions. Run the offline JPEG path in Safari. Verify selection download, restart and disk footprint. Repeat on Apple Silicon.
2. Use representative files from each camera, including RAW-only, paired, portrait, high ISO and backlit samples. Verify full resolution, embedded profile, highlight recovery, orientation and exposure changes against reference renders. Confirm source hashes before and after.
3. Verify real account snapshots, denial behavior and one explicitly authorized contact sheet. Check quota immediately before and after. Confirm no billed usage. Never infer a safe unattended ceiling from one measurement.
4. Compare a 75-frame story selected by a person against multi-pass suggestions. Measure missed personal moments, repeated scenes and edits needing revision. Inspect the ordering pass, developed proofs, cached responses and final adjustments in curation.json.
5. Exercise OneDrive offline, eviction, conflicts and reconnect behavior. Keep unattended folder watching disabled until interruption tests pass.


## 0.3 verification

Run `python -m unittest -v` to exercise the local and assisted controllers with temporary images. Run `python integration_codex.py` with the Codex executable installed to check a real CLI request against a loopback-only test provider with a temporary home and mocked allowance. No personal login is used. This optional test checks transport and structured output, not subscription availability or model taste.

For releases, each native Mac downloads its staged disk image and performs the camera checks. The same bundled app must then select three photos from six public RAW frames including one renamed duplicate and one paired JPEG. It must export three distinct originals in order, complete a second pass with fixed editorial replies, apply changed proof settings in the final recipes and preserve source hashes. The release script also tests the app after copying and ejecting the image.
