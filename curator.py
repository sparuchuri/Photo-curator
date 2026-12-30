"""Photo Curator. Single album, local job directory, originals read only."""
import argparse, asyncio, hashlib, json, os, shutil, subprocess, tempfile
from pathlib import Path
from PIL import Image, ImageOps, ImageDraw
from rawtherapee_mcp.pp3_generator import create_neutral_profile, apply_parameters
from rawtherapee_mcp.rt_cli import run_rt_cli

ROOT = Path(__file__).resolve().parent
RAW = set("nef nrw cr2 cr3 crw dng arw raf orf rw2 pef srw".split())
JPEG = {"jpg","jpeg"}
PAGE = 12

def save(p, obj):
    tmp = p.with_suffix('.writing')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf8")
    tmp.replace(p)

def read(p):
    return json.loads(p.read_text(encoding="utf8"))

def rt():
    cli = Path(os.environ.get("RT_CLI_PATH") or shutil.which("rawtherapee-cli")
               or "/Applications/RawTherapee.app/Contents/MacOS/rawtherapee-cli")
    if not cli.is_file():
        raise ValueError("Set RT_CLI_PATH to the RawTherapee CLI executable.")
    return cli

def profile(path, ev=0, contrast=0, saturation=0):
    pp = create_neutral_profile()
    apply_parameters(pp, {"exposure":dict(compensation=ev, contrast=contrast, saturation=saturation)})
    pp.save(path)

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
            path = src/item[t]
            if path.is_symlink() or not path.resolve().is_relative_to(src):
                raise ValueError("Image outside source")
            st = path.stat()
            out[t] = [st.st_size, st.st_mtime_ns]
    return out

def preview(src, item, target):
    with tempfile.TemporaryDirectory() as tmp:
        if "jpg" in item:
            p = src/item["jpg"]
        else:
            p = Path(tmp)/"preview.jpg"
            raw = src/item["raw"]
            if shutil.which("exiftool"):
                for tag in ["-JpgFromRaw","-PreviewImage"]:
                    v = subprocess.run(["exiftool","-b",tag,str(raw)],capture_output=True,timeout=90)
                    if v.stdout.startswith(b"\xff\xd8"):
                        p.write_bytes(v.stdout)
                        break
            if not p.exists():
                recipe = Path(tmp)/"neutral.pp3"
                profile(recipe)
                develop(raw,p,recipe)
        with Image.open(p) as im:
            ex = im.getexif()
            date = ex.get_ifd(34665).get(36867) or ex.get(306) or ""
            im.draft("RGB",(1200,1200))
            pic = ImageOps.exif_transpose(im).convert("RGB")
            pic.thumbnail((1200,1200))
            pic.info.clear()
            pic.save(target,quality=90)
            return str(date)

def sheets(job, rows, folder="previews"):
    for offset in range(0,len(rows),PAGE):
        canvas = Image.new('RGB',(1440,4*354),'#15191c')
        draw = ImageDraw.Draw(canvas)
        for k,item in enumerate(rows[offset:offset+PAGE]):
            x,y = (k%3)*480,(k//3)*354
            with Image.open(job/folder/(item['id']+'.jpg')) as im:
                im.draft('RGB',(468,312))
                im=ImageOps.exif_transpose(im)
                im.thumbnail((468,312))
                canvas.paste(im,(x+(480-im.width)//2,y+(318-im.height)//2))
            draw.text((x+10,y+319),item['id'],fill='#f4cb83',font_size=22)
        canvas.save(job/f"sheet-{offset//PAGE+1:03}.jpg",quality=93)

def prepare(src, job, target=75):
    src,job = src.resolve(),job.resolve()
    if not src.is_dir() or src.is_relative_to(job) or job.is_relative_to(src):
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
    if any(job.iterdir()) and (not state.is_file() or read(state)!=info):
        raise ValueError("Use a fresh work directory for a changed inventory or target")
    save(state,info)
    (job/'previews').mkdir(exist_ok=True)
    rows, errors = [], []
    for n,g in enumerate(groups,1):
        ident = f'P{n:05}'
        base = job/'previews'/ident
        thumb, meta = base.with_suffix('.jpg'),base.with_suffix('.json')
        try:
            stamp = stamps(src,g)
            if meta.exists():
                if read(meta)['stamp']!=stamp:
                    raise ValueError("Source changed. Start a fresh job.")
                if thumb.is_file() and read(meta).get('preview_sha')==hashlib.sha256(thumb.read_bytes()).hexdigest():
                    rows.append(read(meta))
                    continue
            date = preview(src,g,thumb)
            if stamp!=stamps(src,g):
                raise ValueError('Image changed during preview generation. Retry.')
            row = dict(g,id=ident,date=date,stamp=stamp,preview_sha=hashlib.sha256(thumb.read_bytes()).hexdigest())
            save(meta,row)
            rows.append(row)
        except Exception as exc:
            errors.append([ident,str(exc)])
    save(job/'issues.json',dict(errors=errors,unsupported=skipped))
    if errors:
        raise ValueError(f"{len(errors)} unreadable inputs. Check issues.json, fix and rerun.")
    rows.sort(key=lambda r:(r['date'] or '9999',r['id']))
    sheets(job,rows)
    album_id=hashlib.sha256(json.dumps([str(src),rows],sort_keys=True).encode()).hexdigest()
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in job.glob('sheet-*.jpg')}
    save(job/'album.json',dict(source=str(src),photos=rows,target=target,album=album_id,sheets=hashes))
    board(job)
    print(f"{len(rows)} frames, {len(skipped)} unsupported files. Open {job/'review.html'}")

def board(job):
    data=read(job/'album.json')
    cards=[dict(id=p['id'],kind='RAW+JPG' if len(p['stamp'])==2 else next(iter(p['stamp'])).upper())
           for p in data['photos']]
    picks=[]
    for f in sorted(job.glob('votes-*.json')):
        picks.extend(read(f)['picks'])
    payload=json.dumps(dict(cards=cards,picks=picks,target=data['target'],album=data['album'])).replace('<','\\u003c')
    (job/'review.html').write_text((ROOT/'board.html').read_text(encoding='utf8').replace('/*DATA*/',payload),encoding='utf8')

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

def export(job, plan, dest):
    a=read(job/'album.json')
    src=Path(a['source']).resolve()
    dest=dest.resolve()
    if dest.exists() or dest.is_relative_to(src) or dest.is_relative_to(job):
        raise ValueError("Use a new destination outside the source and work directories")
    selection=read(plan)
    if selection.get('album')!=a['album']:
        raise ValueError('Selection belongs to a different album')
    picks=selection['picks']
    by_id={p['id']:p for p in a['photos']}
    validate(picks,by_id)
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
            recipe=stage/'recipes'/(key+'.pp3')
            original=src/(row.get('raw') or row['jpg'])
            if 'raw' in row or any(q.get(x,0) for x in ('ev','contrast','saturation')):
                profile(recipe,q.get('ev',0),q.get('contrast',0),q.get('saturation',0))
                develop(original,output,recipe)
            else:
                shutil.copyfile(original,output)
                with Image.open(output) as im:
                    im.load()
            if stamps(src,row)!=row['stamp']:
                raise ValueError('Input changed while rendering')
            log.append(dict(id=key,settings=q,source=str(original.relative_to(src)),
                            sha256=hashlib.sha256(output.read_bytes()).hexdigest()))
        save(stage/'manifest.json',log)
        # Review the final renders in order before sharing.
        sheets(stage,log,'story')
        if dest.exists():
            raise ValueError("Destination already exists")
        stage.rename(dest)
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
