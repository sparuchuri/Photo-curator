"""Photo Curator. Single album, local job directory, originals read only."""
import argparse, asyncio, hashlib, json, os, shutil, subprocess, sys, tempfile
from contextlib import contextmanager
from io import BytesIO
import native_raw
from pathlib import Path
from PIL import Image, ImageOps, ImageDraw, ImageEnhance
from rawtherapee_mcp.pp3_generator import create_neutral_profile, apply_parameters
from rawtherapee_mcp.rt_cli import run_rt_cli

ROOT = Path(__file__).resolve().parent
RAW = set("nef nrw cr2 cr3 crw dng arw raf orf rw2 pef srw".split())
JPEG = {"jpg","jpeg"}
PAGE = 12

@contextmanager
def _writing(path):
    """Stage each job file independently. Never truncate a linked original."""
    if path.is_symlink():
        raise ValueError(f"Refusing to write through a link: {path}")
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as fp:
        tmp = Path(fp.name)
    try:
        yield tmp
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

def save(p, obj):
    with _writing(p) as tmp:
        tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf8")

def read(p):
    return json.loads(p.read_text(encoding="utf8"))

def _tool(name):
    # Apps opened in Finder do not inherit the interactive shell's PATH.
    cli = shutil.which(name)
    if cli is None and sys.platform == 'darwin':
        cli = shutil.which(name, path='/opt/homebrew/bin:/usr/local/bin')
    return cli

def rt():
    cli = Path(os.environ.get("RT_CLI_PATH") or _tool("rawtherapee-cli")
               or "/Applications/RawTherapee.app/Contents/MacOS/rawtherapee-cli")
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise ValueError("RAW development and exposure edits require RawTherapee. "
                         "Install its command-line tool or set RT_CLI_PATH to rawtherapee-cli.")
    return cli

def require_renderer():
    if native_raw.helper() is None:
        rt()

def profile(path, ev=0, contrast=0, saturation=0):
    pp = create_neutral_profile()
    apply_parameters(pp, {"exposure":dict(compensation=ev, contrast=contrast, saturation=saturation)})
    with path.open("x", encoding="utf8") as file:
        file.write(pp.dumps())

def develop(src, dst, recipe):
    result = asyncio.run(run_rt_cli(rt(), src, dst, [recipe], overwrite=False))
    if not result.get("success") or not dst.is_file() or not dst.stat().st_size:
        raise ValueError(str(result.get("error", "Missing render")) + " " + result.get("stderr","")[:300])
    with Image.open(dst) as im:
        im.load()
        if im.format != "JPEG":
            raise ValueError("Expected JPEG")

def inventory(src):
    groups, skipped = {}, []
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if p.is_symlink():
            skipped.append(str(rel))
            continue
        if any(part.startswith('.') for part in rel.parts) or not p.is_file():
            continue
        ext = p.suffix[1:].lower()
        if ext not in RAW | JPEG:
            skipped.append(str(rel))
            continue
        key = (str(rel.parent), p.stem.casefold())
        item = groups.setdefault(key, {})
        typ = 'raw' if ext in RAW else 'jpg'
        if typ in item:
            raise ValueError(f"Ambiguous {typ} pair: {rel} and {item[typ]}")
        item[typ] = str(rel)
    return list(groups.values()), skipped

def stamps(src, item):
    out = {}
    for t in ("jpg","raw"):
        if t in item:
            rel = Path(item[t])
            if rel.is_absolute() or '..' in rel.parts:
                raise ValueError("Invalid source path")
            path = src/rel
            if path.is_symlink() or not path.resolve().is_relative_to(src):
                raise ValueError("Image outside source")
            st = path.stat()
            out[t] = [st.st_size, st.st_mtime_ns]
    return out

def _thumbnail(source, target):
    with Image.open(source) as im:
        if im.format != "JPEG":
            raise ValueError("Expected JPEG data. Check the image file extension.")
        ex = im.getexif()
        date = ex.get_ifd(34665).get(36867) or ex.get(306) or ""
        im.draft("RGB",(1200,1200))
        pic = ImageOps.exif_transpose(im).convert("RGB")
        pic.thumbnail((1200,1200))
        pic.info.clear()
        with _writing(target) as tmp:
            pic.save(tmp,quality=90)
        return str(date)

def preview(src, item, target):
    if "jpg" in item:
        return _thumbnail(src/item["jpg"],target)
    raw = src/item["raw"]
    if native_raw.helper():
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'preview.jpg'
            info = native_raw.render(raw, p, {}, preview=True)
            date = _thumbnail(p, target)
            return info.get("taken") or date
    exiftool = _tool("exiftool")
    if exiftool:
        for tag in ["-JpgFromRaw","-PreviewImage"]:
            try:
                v = subprocess.run([exiftool,"-b",tag,str(raw)],capture_output=True,timeout=90)
                if v.stdout.startswith(b"\xff\xd8"):
                    return _thumbnail(BytesIO(v.stdout),target)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                # A corrupt or absent embedded preview need not spoil a valid RAW.
                continue
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/"preview.jpg"
        recipe = Path(tmp)/"neutral.pp3"
        profile(recipe)
        develop(raw,p,recipe)
        return _thumbnail(p,target)

def sheets(job, rows, folder="previews", *, progress=None):
    for offset in range(0,len(rows),PAGE):
        height = (min(PAGE, len(rows)-offset)+2)//3 * 354
        canvas = Image.new('RGB',(1440,height),'#15191c')
        draw = ImageDraw.Draw(canvas)
        for k,item in enumerate(rows[offset:offset+PAGE]):
            x,y = (k%3)*480,(k//3)*354
            with Image.open(job/folder/(item['id']+'.jpg')) as im:
                im.draft('RGB',(468,312))
                im=ImageOps.exif_transpose(im)
                im.thumbnail((468,312))
                canvas.paste(im,(x+(480-im.width)//2,y+(318-im.height)//2))
            draw.text((x+10,y+319),item['id'],fill='#f4cb83',font_size=22)
        with _writing(job/f"sheet-{offset//PAGE+1:03}.jpg") as tmp:
            canvas.save(tmp,quality=93)
        if progress:
            progress(len(rows), len(rows), f"Building contact sheet {offset//PAGE+1}")

def _inside(path, parent):
    # Resolve() can preserve alternative case and Unicode spellings on APFS.
    if path.is_relative_to(parent):
        return True
    if not parent.exists():
        return False
    return any(p.exists() and p.samefile(parent) for p in (path, *path.parents))

def _album_id(src, rows):
    return hashlib.sha256(json.dumps([str(src),rows],sort_keys=True).encode()).hexdigest()

def prepare(src, job, target=75, *, progress=None):
    if job.is_symlink():
        raise ValueError("Use a local work directory, not a symbolic link")
    src,job = src.resolve(),job.resolve()
    if not src.is_dir() or _inside(src,job) or _inside(job,src):
        raise ValueError("Use a source directory and a separate local work directory")
    if not 1 <= target <= 100:
        raise ValueError("Target must be 1–100")
    if job.exists() and any(f.is_symlink() for f in job.rglob('*')):
        raise ValueError('Work directories must not contain symbolic links')
    groups, skipped = inventory(src)
    if not groups:
        raise ValueError("No RAW or JPEG files found")
    job.mkdir(parents=True,exist_ok=True)
    state = job/'inventory.json'
    info = dict(source=str(src),groups=groups,target=target)
    if any(p.name != '.DS_Store' for p in job.iterdir()) and (not state.is_file() or read(state)!=info):
        raise ValueError("Use a fresh work directory for a changed inventory or target")
    save(state,info)
    (job/'previews').mkdir(exist_ok=True)
    rows, errors = [], []
    if progress:
        progress(0, len(groups), "Preparing previews")
    for n,g in enumerate(groups,1):
        ident = f'P{n:05}'
        base = job/'previews'/ident
        thumb, meta = base.with_suffix('.jpg'),base.with_suffix('.json')
        try:
            stamp = stamps(src,g)
            existing = read(meta) if meta.exists() else None
            if existing is not None:
                if existing['stamp']!=stamp:
                    raise ValueError("Source changed. Start a fresh job.")
                if (existing.get('id') != ident or
                        any(existing.get(t) != g.get(t) for t in ('raw','jpg'))):
                    raise ValueError("Mismatched preview metadata. Start a fresh job.")
            if (existing and thumb.is_file() and
                    existing.get('preview_sha')==hashlib.sha256(thumb.read_bytes()).hexdigest()):
                rows.append(existing)
            else:
                date = preview(src,g,thumb)
                if stamp!=stamps(src,g):
                    raise ValueError('Image changed during preview generation. Retry.')
                row = dict(g,id=ident,date=date,stamp=stamp,preview_sha=hashlib.sha256(thumb.read_bytes()).hexdigest())
                save(meta,row)
                rows.append(row)
        except Exception as exc:
            errors.append([ident,str(exc)])
        if progress:
            # Let the desktop's cancellation exception escape the per-image handler.
            progress(n, len(groups), f"Preparing previews · {ident}")
    save(job/'issues.json',dict(errors=errors,unsupported=skipped))
    if errors:
        ident,reason=errors[0]
        raise ValueError(f"{len(errors)} unreadable input(s). {ident}: {reason} "
                         "Check issues.json, fix and rerun.")
    rows.sort(key=lambda r:(r['date'] or '9999',r['id']))
    sheets(job,rows,progress=progress)
    album_id=_album_id(src,rows)
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in job.glob('sheet-*.jpg')}
    save(job/'album.json',dict(source=str(src),photos=rows,target=target,album=album_id,sheets=hashes))
    board(job)
    if sys.stdout is not None:
        print(f"{len(rows)} frames, {len(skipped)} unsupported files. Open {job/'review.html'}")

def board(job):
    data=read(job/'album.json')
    cards=[dict(id=p['id'],kind='RAW+JPG' if len(p['stamp'])==2 else next(iter(p['stamp'])).upper())
           for p in data['photos']]
    picks=[]
    for f in sorted(job.glob('votes-*.json')):
        picks.extend(read(f)['picks'])
    payload=json.dumps(dict(cards=cards,picks=picks,target=data['target'],album=data['album'])).replace('<','\\u003c')
    with _writing(job/'review.html') as tmp:
        tmp.write_text((ROOT/'board.html').read_text(encoding='utf8').replace('/*DATA*/',payload),encoding='utf8')

def validate(picks, allowed):
    if not isinstance(picks,list) or not picks or len(picks)>100:
        raise ValueError("Select 1–100 frames")
    seen=set()
    for q in picks:
        if q['id'] not in allowed or q['id'] in seen:
            raise ValueError("Unknown or duplicate ID")
        seen.add(q['id'])
        for key,limit in [('ev',3),('contrast',30),('saturation',30)]:
            v=q.get(key,0)
            if type(v) not in (int,float) or not -limit<=v<=limit or (key!='ev' and int(v)!=v):
                raise ValueError("Invalid "+key)

def render_frame(original, output, settings, *, proof=False):
    """Use the same engine and adjustments for the proof and the final JPEG."""
    raw = original.suffix[1:].lower() in RAW
    changed = any(settings.get(k, 0) for k in ("ev", "contrast", "saturation"))
    if not raw and not changed:
        if proof:
            _thumbnail(original, output)
        else:
            shutil.copyfile(original, output)
            with Image.open(output) as im:
                im.load()
        return
    recipe = output.parent.parent/"recipes"/(output.stem+".json")
    if native_raw.helper():
        details = native_raw.render(original, output, settings, preview=proof)
        if not proof:
            save(recipe, dict(engine="Core Image", settings=settings, metadata=details))
        return
    if not raw:
        # Source builds can curate JPEG-only albums with Pillow alone.
        with Image.open(original) as im:
            if proof:
                im.draft("RGB", (1200,1200))
            image = ImageOps.exif_transpose(im).convert("RGB")
            if proof:
                image.thumbnail((1200,1200))
            image = ImageEnhance.Brightness(image).enhance(2**(settings.get("ev",0)/2.2))
            image = ImageEnhance.Contrast(image).enhance(1+settings.get("contrast",0)/100)
            image = ImageEnhance.Color(image).enhance(1+settings.get("saturation",0)/100)
            with output.open("xb") as file:
                image.save(file,"JPEG",quality=95)
        if not proof:
            save(recipe, dict(engine="Pillow", settings=settings))
        return
    pp = output.with_suffix(".pp3") if proof else recipe.with_suffix(".pp3")
    profile(pp, settings.get("ev",0), settings.get("contrast",0), settings.get("saturation",0))
    develop(original, output, pp)


def export(job, plan, dest, *, progress=None, report=None, before_publish=None):
    if dest.is_symlink() or job.is_symlink():
        raise ValueError("Use local folders without symbolic links")
    job=job.resolve()
    a=read(job/'album.json')
    src=Path(a['source']).resolve()
    if a['album']!=_album_id(src,a['photos']):
        raise ValueError('Album metadata changed. Prepare the album again.')
    dest=dest.resolve()
    if dest.exists() or _inside(dest,src) or _inside(dest,job):
        raise ValueError("Use a new destination outside the source and work directories")
    selection=read(plan)
    if selection.get('album')!=a['album']:
        raise ValueError('Selection belongs to a different album')
    picks=selection['picks']
    by_id={p['id']:p for p in a['photos']}
    validate(picks,by_id)
    if progress:
        progress(0, len(picks), "Starting export")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix='.curator-') as tmp:
        stage=Path(tmp)
        (stage/'story').mkdir()
        (stage/'recipes').mkdir()
        log=[]
        for n,q in enumerate(picks,1):
            row=by_id[q['id']]
            if stamps(src,row)!=row['stamp']:
                raise ValueError("Input changed: "+q['id'])
            key=f"{n:03}-{q['id']}"
            output=stage/'story'/(key+'.jpg')
            original=src/(row.get('raw') or row['jpg'])
            render_frame(original, output, q)
            if stamps(src,row)!=row['stamp']:
                raise ValueError('Input changed while rendering')
            log.append(dict(id=key,settings=q,source=str(original.relative_to(src)),
                            sha256=hashlib.sha256(output.read_bytes()).hexdigest()))
            if progress:
                progress(n, len(picks), f"Exporting · {q['id']}")
        save(stage/'manifest.json',log)
        if report is not None:
            save(stage/"curation.json", report)
        # Review the final renders in order before sharing.
        sheets(stage,log,'story',progress=progress)
        if before_publish:
            before_publish()
        if dest.exists() or dest.is_symlink():
            raise ValueError("Destination already exists")
        stage.rename(dest)
    if sys.stdout is not None:
        print("Exported",len(log),"to",dest)

if __name__=='__main__':
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest='cmd',required=True)
    for name,fields in [('prepare','source job'),('export','job plan dest'),('board','job'),('review','job')]:
        p=sub.add_parser(name)
        for field in fields.split():
            p.add_argument(field,type=Path)
        if name=='prepare':
            p.add_argument('--target',type=int,default=75)
        if name=='review':
            p.add_argument('--page',type=int,required=True)
            p.add_argument('--send-previews',action='store_true',required=True)
    args=cli.parse_args()
    try:
        if args.cmd=='prepare': prepare(args.source,args.job,args.target)
        elif args.cmd=='export': export(args.job,args.plan,args.dest)
        elif args.cmd=='board': board(args.job)
        else:
            from reviewer import review
            review(args.job.resolve(),args.page)
            board(args.job)
    except (TypeError,ValueError,KeyError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        cli.exit(1,f"Stopped: {exc}\n")
