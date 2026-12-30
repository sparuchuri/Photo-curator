"""Curate a single offline album. No background watcher or automatic account use."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import curator
import ranking
import reviewer
import story
from editorial_review import Paused, request


def _edits(frame):
    return {k:frame[k] for k in ("id","ev","contrast","saturation")}


def _verify(album, ident):
    row = album.rows[ident]
    if curator.stamps(album.source, row) != row["stamp"]:
        raise ValueError(f"Original changed for {ident}. Start a fresh workspace.")
    return album.source / (row.get("raw") or row["jpg"])


def _cache(album):
    directory = album.job / "curation-v3"
    if directory.is_symlink():
        raise ValueError("Refusing a linked curation folder")
    directory.mkdir(exist_ok=True)
    key = directory / f"{album.key}-{album.target}"
    if key.is_symlink():
        raise ValueError("Refusing a linked cache")
    key.mkdir(exist_ok=True)
    return key


def run(album, dest, *, use_codex=False, weekly_floor=40, progress=None, _submit=None):
    """Score, sequence, develop, critique and export. Save the story only on success."""
    def step(n, total, text):
        if progress:
            progress(n, total, text)

    if type(use_codex) is not bool or type(weekly_floor) is not int or not 0 <= weekly_floor <= 100:
        raise ValueError("Invalid review settings")
    if use_codex and weekly_floor == 100:
        raise Paused("The weekly reserve disables Codex. Choose local curation.")
    if type(album.target) is not int or not 1 <= album.target <= 100:
        raise ValueError("Expected a target from 1 to 100")
    if dest.is_symlink() or dest.exists() or album.job.is_symlink():
        raise ValueError("Choose a new output folder")
    dest = dest.resolve()
    if any(curator._inside(dest, p.resolve()) for p in (album.job,album.source)):
        raise ValueError("Export outside the workspace and the original folder")
    album.ensure_current()
    if any("raw" in row for row in album.rows.values()):
        curator.require_renderer()
    for ident in album.ids:
        _verify(album, ident)
    frames = ranking.analyze(album, progress=progress)
    group_count = len({f["group"] for f in frames})
    target = min(album.target,group_count)
    if use_codex:
        submit = reviewer.submit if _submit is None else _submit
        folder = _cache(album)
        for off in range(0,len(frames),curator.PAGE):
            batch = frames[off:off+curator.PAGE]
            step(off,len(frames),f"Reviewing photos {off+1}–{off+len(batch)} with Codex")
            paths = {f["id"]:album.preview(f["id"]) for f in batch}
            ratings = request("ASSESS",batch,paths,len(batch),folder,submit,weekly_floor)
            for f in batch:
                f.update(ratings[f["id"]])
        step(len(frames), len(frames), "Choosing a sequence across the whole album")
        shortlist = ranking.choose(frames,2*target)
        by_id = {f["id"]:f for f in shortlist}
        paths = {ident:album.preview(ident) for ident in by_id}
        order = request("SEQUENCE",shortlist,paths,target,folder,submit,weekly_floor)
        selected = [by_id[ident] for ident in order]
    else:
        selected = ranking.choose(frames,target)

    # Keep only one batch of proofs on disk. Every proof uses the selected
    # original, including RAW+JPEG pairs where the camera preview can differ.
    picks = []
    for offset in range(0,target,6):
        batch = selected[offset:offset+6]
        with tempfile.TemporaryDirectory(dir=album.job) as tmp:
            paths = {}
            for n, frame in enumerate(batch,offset):
                ident = frame["id"]
                step(n,target,f"Developing proof {n+1} of {target}")
                original = _verify(album,ident)
                paths[ident] = Path(tmp)/(ident+".jpg")
                curator.render_frame(original,paths[ident],_edits(frame),proof=True)
                _verify(album,ident)
            step(offset+len(batch),target,"Reviewing the developed proofs")
            if use_codex:
                corrections = request("CRITIQUE",batch,paths,len(batch),folder,submit,weekly_floor)
            else:
                corrections = {f["id"]:ranking.refine(f,paths[f["id"]]) for f in batch}
            for frame in batch:
                ident = frame["id"]
                picks.append(dict(_edits(frame), **corrections[ident]))

    curator.validate(picks,album.rows)
    report = dict(mode="codex" if use_codex else "local", photos=len(frames),
                  groups=group_count, scenes=len({f["scene"] for f in frames}),
                  target=album.target, count=len(picks), proofs=len(picks),
                  selection=[dict(initial=f, final=q) for f,q in zip(selected,picks)])
    step(0,target,"Saving the finished story")
    album.ensure_current()
    with tempfile.TemporaryDirectory(dir=album.job) as tmp:
        plan = Path(tmp)/"candidate.json"
        curator.save(plan,dict(album=album.key,picks=picks))
        curator.export(album.job,plan,dest,progress=progress,report=report,
                       before_publish=album.ensure_current)
    try:
        album.commit(picks)
    except (OSError,ValueError) as exc:
        raise ValueError(f"Export completed at {dest}. Saved selection unchanged. {exc}") from exc
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source",type=Path)
    cli.add_argument("workspace",type=Path)
    cli.add_argument("destination",type=Path)
    cli.add_argument("--target",type=int,default=75)
    cli.add_argument("--weekly-floor",type=int,default=40)
    cli.add_argument("--send-previews",action="store_true",
                     help="Send contact sheets and proof previews for this album to Codex")
    cli.add_argument("--replace-selection",action="store_true",
                     help="Allow replacing a saved selection after a successful export")
    args = cli.parse_args()
    try:
        if args.destination.exists() or args.destination.is_symlink():
            raise ValueError("Destination already exists")
        curator.prepare(args.source,args.workspace,args.target)
        album = story.Story(args.workspace.resolve())
        if album.picks and not args.replace_selection:
            raise ValueError("Existing story. Use a new workspace or --replace-selection.")
        report = run(album,args.destination,use_codex=args.send_previews,weekly_floor=args.weekly_floor,
                     progress=lambda n,total,msg: print(f"{n}/{total}  {msg}",flush=True))
        print(json.dumps({k:v for k,v in report.items() if k!="selection"}))
    except Paused as exc:
        cli.exit(2,f"{exc}\nRun the same command to resume.\n")
    except (TypeError,ValueError,KeyError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        cli.exit(1,f"Stopped: {exc}\n")


if __name__ == "__main__":
    main()
