"""Photo Curator desktop. Tk is confined to the main thread."""
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

import autocurate
import curator
import reviewer
import story

BG, PANEL, RAISED, LINE = "#12191a", "#1c2627", "#293637", "#384849"
WHITE, MUTED, MINT, PEACH = "#f0f3eb", "#acbdb9", "#8bdfc4", "#ffb38b"
INK = "#0e2825"
SANS = "Helvetica Neue" if sys.platform == "darwin" else "DejaVu Sans"
SERIF = "Georgia" if sys.platform == "darwin" else "DejaVu Serif"


def frame(parent, bg=BG, **options):
    return tk.Frame(parent, bg=bg, **options)


def label(parent, text, size=12, color=WHITE, weight="normal", family=SANS, **options):
    return tk.Label(parent, text=text, font=(family, size, weight), fg=color,
                    bg=parent["bg"], anchor="w", justify="left", **options)


def button(parent, text, action, *, accent=False, small=False, active=True):
    bg = (MINT if accent else RAISED) if active else PANEL
    fg = (INK if accent else WHITE) if active else MUTED
    btn = tk.Label(parent, text=text, bg=bg, fg=fg, padx=12 if small else 16,
                   pady=7 if small else 10, font=(SANS, 11 if small else 12, "bold"),
                   takefocus=int(active), highlightthickness=1,
                   highlightbackground=bg, highlightcolor=PEACH)
    if active:
        btn.configure(cursor="hand2")
        btn.bind("<Enter>", lambda e: btn.configure(bg="#b3ecd7" if accent else LINE))
        btn.bind("<Leave>", lambda e: btn.configure(bg=bg))
        for event in ("<ButtonRelease-1>", "<Return>", "<space>"):
            btn.bind(event, lambda e: action())
    return btn


def mark(parent):
    icon = tk.Canvas(parent, width=38, height=38, bg=parent["bg"], highlightthickness=0)
    colors = ["#ff886a", "#ffc391", "#f4e9c8", "#a3dfc7", "#57c9ad", "#289b92"]
    for blade, color in enumerate(colors):
        a = math.radians(60*blade - 66)
        def point(r, d):
            t = a + math.radians(d)
            return 19+r*math.cos(t), 19+r*math.sin(t)
        icon.create_polygon(point(7, 0), *[point(18,d) for d in range(-38,23,5)],
                            point(7, 60), fill=color, outline=parent["bg"])
    return icon


def reveal(path):
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class Cancelled(Exception):
    pass


class App:
    def __init__(self, root, home=None):
        self.root = root
        self.home = home or story.data_dir()
        self.settings = self.home / "settings.json"
        self.floor = 40
        if self.settings.is_file():
            try:
                self.floor = max(10, min(100, int(curator.read(self.settings)["floor"])))
            except (ValueError, TypeError, KeyError, OSError):
                pass
        self.target = 75
        self.busy = False
        self.album = None
        self.detail_id = None
        self.images = []
        self.page = 0
        self.selected_only = False
        self.warning = ""
        self.last_export = None
        root.title("Photo Curator")
        root.configure(bg=BG)
        root.geometry(f"{min(1220, root.winfo_screenwidth()-56)}x{min(846,root.winfo_screenheight()-90)}")
        root.minsize(940, 650)
        root.protocol("WM_DELETE_WINDOW", self.close)
        if sys.platform == "darwin":
            root.createcommand("tk::mac::Quit", self.close)
        root.bind("<Escape>", lambda e: self.back())
        root.bind("<Left>", lambda e: self.navigate(-1))
        root.bind("<Right>", lambda e: self.navigate(1))
        root.bind("<Configure>", self.resize)
        self.dimensions = None
        self.pending = None
        self.surface = frame(root)
        self.surface.pack(fill="both", expand=True, padx=26, pady=18)
        self.start()

    def resize(self, event):
        if event.widget is not self.root:
            return
        dims = (event.width, event.height)
        if dims == self.dimensions:
            return
        self.dimensions = dims
        if self.pending is not None:
            self.root.after_cancel(self.pending)
        self.pending = self.root.after(160, self.resized)

    def resized(self):
        self.pending = None
        if self.album and not self.busy:
            self.refresh()

    def close(self):
        if self.busy:
            messagebox.showinfo("Task in progress", "Let the current operation finish or cancel it first.", parent=self.root)
            return
        self.root.destroy()

    def back(self):
        if not self.busy and self.detail_id:
            self.detail_id = None
            self.refresh()

    def clear(self):
        for child in self.surface.winfo_children():
            child.destroy()
        self.images.clear()

    def header(self, text=""):
        bar = frame(self.surface)
        bar.pack(fill="x", pady=(0, 13))
        mark(bar).pack(side="left", padx=(0, 10))
        label(bar, "Photo Curator", 19, WHITE, "bold").pack(side="left")
        if text:
            label(bar, text, 12, MUTED).pack(side="left", padx=16)
        return bar

    def choose(self):
        source = filedialog.askdirectory(title="Choose a folder of JPEG or RAW photos",
                                         parent=self.root, mustexist=True)
        if source:
            self.begin(Path(source), self.target)

    def start(self):
        self.album = None
        self.detail_id = None
        self.clear()
        bar = self.header()
        label(bar, "LOCAL WORKSPACE", 10, MINT, "bold").pack(side="right")
        foot = frame(self.surface)
        foot.pack(side="bottom", fill="x", pady=(12, 0))
        label(foot, "Originals stay in place. Reviews use Codex only when you ask.", 11, MUTED).pack(side="left")
        button(foot, "Review settings", self.preferences, small=True).pack(side="right")
        hero = frame(self.surface, PANEL)
        hero.pack(expand=True, fill="both", pady=(12, 0))
        inner = frame(hero, PANEL)
        inner.place(relx=.5, rely=.48, anchor="center")
        label(inner, "NEW ALBUM", 11, PEACH, "bold").pack(anchor="w")
        label(inner, "Turn a trip into a photo story.", 28, WHITE, family=SERIF).pack(anchor="w", pady=12)
        label(inner, "Open a folder, then choose Curate album or pick photos yourself. "
              "For OneDrive, make the folder available offline first.", 13, MUTED,
              wraplength=655).pack(anchor="w")
        row = frame(inner, PANEL)
        row.pack(fill="x", pady=(30, 18))
        label(row, "Aim for", 12).pack(side="left", padx=(0,12))
        for n in (50,75,100):
            button(row, str(n), lambda v=n: self.set_target(v), accent=self.target==n, small=True).pack(side="left", padx=3)
        label(row, "photos", 12).pack(side="left", padx=10)
        button(row, "Choose photo folder…", self.choose, accent=True).pack(side="right")
        support = "Apple RAW   /   JPEG   /   RAW + JPEG" if curator.native_raw.helper() else "JPEG   /   RAW with RawTherapee"
        label(inner, support, 11, MUTED).pack(anchor="w")
        projects = story.recent(self.home)
        if projects:
            label(self.surface, "RECENT ALBUMS", 10, MUTED, "bold").pack(anchor="w", pady=(16,6))
            recent = frame(self.surface)
            recent.pack(fill="x")
            for _, path, size in projects:
                button(recent, f"{path.name[:19]}   ·   {size}", lambda p=path,n=size: self.begin(p,n),
                       small=True).pack(side="left", padx=(0,10))

    def set_target(self, n):
        self.target = n
        self.start()

    def preferences(self):
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Review settings")
        win.transient(self.root)
        box = frame(win, PANEL)
        box.pack(padx=28, pady=22)
        label(box, "Weekly reserve", 20, family=SERIF).pack(anchor="w")
        label(box, "Your minimum remaining ChatGPT allowance. The app uses the higher of this value "
              "and a reserve that falls from 80% to 10% as the week ends, plus a 5-point buffer.",
              12, MUTED, wraplength=410).pack(pady=12)
        value = tk.IntVar(win, self.floor)
        meter = label(box, f"{self.floor}%", 16, MINT, "bold")
        meter.pack()
        scale = ttk.Scale(box, from_=10, to=100, length=385, value=self.floor)
        def update(raw):
            value.set(int(round(float(raw))))
            meter.configure(text=f"{value.get()}%")
        scale.configure(command=update)
        scale.pack(pady=10)
        label(box, "100% blocks remote review. An active request can cross a lower reserve. "
              "Local selection and export never use model quota.", 11, MUTED, wraplength=410).pack(pady=10)
        def save():
            self.home.mkdir(parents=True, exist_ok=True)
            curator.save(self.settings, {"floor":value.get()})
            self.floor = value.get()
            win.destroy()
        button(box, "Save settings", save, accent=True).pack(anchor="e")
        win.grab_set()

    def run(self, title, task, done, cancellable=True, paused=None):
        if self.busy:
            return
        self.busy = True
        self.clear()
        self.header()
        panel = frame(self.surface, PANEL)
        panel.pack(expand=True, fill="both")
        box = frame(panel, PANEL)
        box.place(relx=.5,rely=.48,anchor="center")
        label(box, title, 24, family=SERIF).pack(anchor="w", pady=12)
        bar = ttk.Progressbar(box, length=480, mode="indeterminate")
        bar.pack(pady=10)
        bar.start()
        status = label(box, "Starting…", 12, MUTED, wraplength=560)
        status.pack(anchor="w", pady=8)
        stop = threading.Event()
        events = queue.Queue()
        def cancel():
            stop.set()
            status.configure(text="Stopping after the current step…")
        if cancellable:
            button(box, "Cancel", cancel, small=True).pack(anchor="w", pady=12)
        if paused:
            label(box, "You can return to Curate album to continue.", 11, MUTED).pack(anchor="w")
        def progress(n, total, message):
            if stop.is_set():
                raise Cancelled()
            events.put(("progress",(n,total,message)))
        def execute():
            try:
                events.put(("done",task(progress)))
            except Cancelled:
                events.put(("cancel",None))
            except autocurate.Paused as exc:
                events.put(("pause",str(exc)))
            except Exception as exc:
                events.put(("error",str(exc)))
        def poll():
            while True:
                try:
                    kind, value = events.get_nowait()
                except queue.Empty:
                    self.root.after(70,poll)
                    return
                if kind == "progress":
                    n,total,message = value
                    bar.stop()
                    bar.configure(mode="determinate",maximum=total,value=n)
                    if not stop.is_set():
                        status.configure(text=f"{message}    {n} / {total}")
                    continue
                self.busy = False
                bar.stop()
                if kind == "done":
                    done(value)
                else:
                    self.refresh()
                    if paused and kind in ("pause", "cancel"):
                        paused(value)
                    elif kind in ("error", "pause"):
                        messagebox.showerror("Operation stopped", value[:700],parent=self.root)
                return
        threading.Thread(target=execute, daemon=False).start()
        self.root.after(50,poll)

    def begin(self, source, target):
        job = story.job_for(self.home,source,target)
        if job.exists():
            resume = messagebox.askyesnocancel(
                "Existing album", "Resume your saved album?\n\nChoose No to create a fresh workspace "
                "if your photos have changed. The previous workspace will be preserved.",
                parent=self.root)
            if resume is None:
                return
            if not resume:
                job = story.fresh_job(self.home, source, target)
        def prepare(progress):
            curator.prepare(source,job,target,progress=progress)
            return story.Story(job)
        self.run("Preparing your album",prepare,self.loaded)

    def loaded(self, album):
        self.album = album
        self.last_export = None
        self.target = album.target
        self.page = 0
        self.detail_id = None
        self.selected_only = False
        count = len(curator.read(album.job/"issues.json")["unsupported"])
        self.warning = f"   ·   {count} skipped" if count else ""
        self.refresh()

    def order(self):
        return self.album.order if self.selected_only else self.album.ids

    def refresh(self):
        if self.busy:
            return
        if not self.album:
            self.start()
            return
        if self.selected_only and not self.album.picks:
            self.selected_only = False
        order = self.order()
        if self.detail_id not in order:
            self.detail_id = None
        if self.detail_id:
            self.page = order.index(self.detail_id)//curator.PAGE
        self.page = min(self.page, (len(order)-1)//curator.PAGE)
        self.clear()
        bar = self.header()
        button(bar, "Curate album", self.curate, accent=True).pack(side="right")
        button(bar, "Export story…", self.export, active=bool(self.album.picks)).pack(side="right", padx=8)
        label(bar, f"{len(self.album.picks)} / {self.target} selected", 12, MINT, "bold").pack(side="right", padx=9)
        # Allocate the folder name last. Long names should never hide an action.
        label(bar, self.album.source.name[:26],12,MUTED).pack(side="left",padx=14)
        if self.detail_id:
            self.detail()
        else:
            self.grid()

    def photo(self, parent, ident, size):
        with Image.open(self.album.preview(ident)) as im:
            im.thumbnail(size, Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(im, master=self.root)
        self.images.append(photo)
        widget=tk.Label(parent,image=photo,bg=parent["bg"],bd=0)
        widget.photo=photo
        return widget

    def grid(self):
        toolbar = frame(self.surface)
        toolbar.pack(fill="x", pady=(0,9))
        button(toolbar,"Albums",self.start,small=True).pack(side="left",padx=(0,14))
        for state,title in [(False, "All photos"), (True,"Story")]:
            button(toolbar,title,lambda s=state:self.filter(s),accent=self.selected_only==state,
                   active=not state or bool(self.album.picks),small=True).pack(side="left",padx=(0,5))
        label(toolbar,f"{len(self.album.ids)} frames{self.warning}", 11, MUTED).pack(side="left", padx=8)
        button(toolbar, "Settings", self.preferences,small=True).pack(side="right")
        if not self.selected_only:
            approved = (self.album.job/f"votes-{self.page+1:03}.json").is_file()
            button(toolbar,"Add suggestions" if approved else "Review page with Codex…",
                   self.accept if approved else self.review,small=True).pack(side="right",padx=8)
        footer = frame(self.surface)
        footer.pack(fill="x", side="bottom", pady=(10,0))
        if self.last_export:
            button(footer,"Show exported story",lambda:reveal(self.last_export),small=True).pack(side="left")
        else:
            label(footer,"Click a photo for details. Use + to add it to your story.",11,MUTED).pack(side="left")
        order = self.order()
        pages = math.ceil(len(order)/curator.PAGE)
        button(footer,"Next  →",lambda:self.navigate(1),small=True,active=self.page+1<pages).pack(side="right")
        label(footer,f"{self.page+1} / {pages}",12).pack(side="right",padx=13)
        button(footer,"←  Back",lambda:self.navigate(-1),small=True,active=self.page>0).pack(side="right")
        wall=frame(self.surface)
        wall.pack(fill="both",expand=True)
        for i in range(4):
            wall.columnconfigure(i,weight=1,uniform="a")
        for i in range(3):
            wall.rowconfigure(i,weight=1,uniform="b")
        width=max(175,(self.root.winfo_width()-65)//4-18)
        height=max(70,(self.root.winfo_height()-196)//3-54)
        start = self.page*curator.PAGE
        for k,ident in enumerate(order[start:start+curator.PAGE]):
            selected = ident in self.album.order
            card=frame(wall,PANEL,highlightthickness=2,highlightbackground=MINT if selected else PANEL)
            card.grid(row=k//4,column=k%4,padx=4,pady=4,sticky="nsew")
            card.pack_propagate(False)
            info=frame(card,PANEL)
            info.pack(side="bottom",fill="x",padx=6,pady=(0,5))
            add_text=f"✓ {self.album.order.index(ident)+1}" if selected else "+ Add"
            button(info,add_text,lambda i=ident:self.toggle(i),small=True,accent=selected).pack(side="right")
            row=self.album.rows[ident]
            key="RAW + JPG" if "raw" in row and "jpg" in row else "RAW" if "raw" in row else "JPG"
            name=label(info,f"{ident}   {key}",10,PEACH if ident in self.album.suggestions else MUTED)
            name.pack(side="left",padx=4)
            pic=self.photo(card,ident,(width,height))
            pic.pack(expand=True,fill="both",padx=3,pady=2)
            for view in (pic,name):
                view.configure(cursor="hand2")
                view.bind("<Button-1>", lambda event,i=ident: self.focus(i))

    def filter(self, state):
        self.selected_only=state
        self.detail_id=None
        self.page=0
        self.refresh()

    def navigate(self, step):
        if self.busy or not self.album:
            return
        order = self.order()
        if self.detail_id:
            index=order.index(self.detail_id)+step
            if 0<=index<len(order):
                self.focus(order[index])
        elif 0<=self.page+step<math.ceil(len(order)/curator.PAGE):
            self.page+=step
            self.refresh()

    def toggle(self, ident):
        self.album.toggle(ident)
        self.refresh()

    def focus(self, ident):
        self.detail_id=ident
        self.refresh()

    def move(self, step):
        self.album.move(self.detail_id,step)
        self.refresh()

    def detail(self):
        ident=self.detail_id
        row=self.album.rows[ident]
        selected=ident in self.album.order
        toolbar=frame(self.surface)
        toolbar.pack(fill="x",pady=(0,12))
        button(toolbar,"←  Overview",self.back,small=True).pack(side="left")
        label(toolbar,f"{ident}    {Path(row.get('raw') or row['jpg']).name[:40]}",12,MUTED).pack(side="left",padx=16)
        for step,txt in [(1,"Next  →"),(-1,"←  Previous")]:
            button(toolbar,txt,lambda n=step:self.navigate(n),small=True,
                   active=0<=self.order().index(ident)+step<len(self.order())).pack(side="right",padx=4)
        side=frame(self.surface,PANEL,width=285)
        side.pack(side="right",fill="y",padx=(15,0))
        side.pack_propagate(False)
        left=frame(self.surface,"#090e10")
        left.pack(expand=True, fill="both")
        self.photo(left,ident,(self.root.winfo_width()-366,self.root.winfo_height()-160)).pack(expand=True)
        box=frame(side,PANEL)
        box.pack(fill="x",padx=17,pady=16)
        button(box,"Remove from story" if selected else "+ Add to story",
               lambda:self.toggle(ident),accent=not selected).pack(fill="x")
        if selected:
            index=self.album.order.index(ident)
            rail=frame(box,PANEL)
            rail.pack(fill="x",pady=11)
            button(rail,"←",lambda:self.move(-1),small=True,active=index>0).pack(side="left")
            button(rail,"→",lambda:self.move(1),small=True,active=index<len(self.album.picks)-1).pack(side="right")
            label(rail,f"Position {index+1}",11,MINT).pack(pady=6)
            pick=self.album.picks[index]
            for key,title,step,limit in (("ev","Exposure",.1,3),("contrast","Contrast",1,30),("saturation","Saturation",1,30)):
                r=frame(box,PANEL)
                r.pack(fill="x",pady=3)
                val=pick.get(key,0)
                label(r,title,11).pack(side="left")
                for change,txt in ((step,"+"),(-step,"−")):
                    button(r,txt,lambda field=key,n=round(val+change,1):self.adjust(field,n),
                           active=abs(round(val+change,1))<=limit,small=True).pack(side="right",padx=1)
                label(r,f"{val:+g}",12,MINT).pack(side="right",padx=6)
            button(box,"Preview edits",self.preview_edit,small=True).pack(fill="x",pady=(11,6))
            label(box,"Edits apply at export. The image at left is the original preview.",10,MUTED,wraplength=240).pack(anchor="w")
        vote=self.album.suggestions.get(ident)
        if vote:
            label(box,"CODEX SUGGESTION",10,PEACH,"bold").pack(anchor="w",pady=(14,3))
            label(box,str(vote.get("reason",""))[:190],11,wraplength=240).pack(anchor="w")
        if row["date"]:
            label(box,row["date"][:19],10,MUTED).pack(anchor="w",pady=10)

    def adjust(self, field, n):
        self.album.adjust(self.detail_id,field,n)
        self.refresh()

    def preview_edit(self):
        ident = self.detail_id
        album = self.album
        row = album.rows[ident]
        pick = album.picks[album.order.index(ident)].copy()
        def render(progress):
            progress(0,1,"Rendering proof")
            album.ensure_current()
            if curator.stamps(album.source,row) != row["stamp"]:
                raise ValueError("The source image changed. Reopen the album.")
            original = album.source/(row.get("raw") or row["jpg"])
            with tempfile.TemporaryDirectory() as tmp:
                proof = Path(tmp)/"proof.jpg"
                curator.render_frame(original,proof,pick,proof=True)
                with Image.open(proof) as im:
                    im.draft("RGB",(1200,1200))
                    result = ImageOps.exif_transpose(im)
                    result.thumbnail((1200,1200))
            if curator.stamps(album.source,row) != row["stamp"]:
                raise ValueError("The source image changed during rendering.")
            progress(1,1,"Proof ready")
            return result
        self.run("Developing a proof",render,self.compare)

    def compare(self, rendered):
        self.refresh()
        win=tk.Toplevel(self.root,bg=BG)
        win.title("Compare edits")
        win.transient(self.root)
        width=(self.root.winfo_width()-90)//2
        height=self.root.winfo_height()-150
        for title,img in (("Original preview",None),("Edited export",rendered)):
            block=frame(win,PANEL)
            block.pack(side="left",expand=True,fill="both",padx=8,pady=8)
            label(block,title,13,MINT,"bold").pack(pady=12)
            if img is None:
                pic=self.photo(block,self.detail_id,(width,height))
            else:
                img.thumbnail((width,height))
                photo=ImageTk.PhotoImage(img,master=win)
                self.images.append(photo)
                pic=tk.Label(block,image=photo,bg=PANEL)
                pic.photo=photo
            pic.pack(padx=8,pady=8,expand=True)
        win.grab_set()

    def review(self):
        if self.floor==100:
            messagebox.showinfo("Local only","Your reserve is set to 100%. No photos sent.",parent=self.root)
            return
        if not messagebox.askyesno("Review this page?",
                f"Send a contact sheet of up to 12 previews to Codex? This uses your ChatGPT "
                f"allowance. Your weekly reserve is at least {self.floor}%. An active request "
                "can go below it. No automatic reviews will follow.",default="no",parent=self.root):
            return
        sheet=self.page+1
        def check(_):
            reviewer.review(self.album.job,sheet,weekly_floor=self.floor)
            self.album.load_votes(sheet)
        self.run("Reviewing this page",check,lambda _:self.refresh(),False)

    def accept(self):
        offset=self.page*curator.PAGE
        self.album.add_suggestions(self.album.ids[offset:offset+curator.PAGE])
        self.refresh()

    def curate(self):
        """Start locally by default. Never persist consent for a later album."""
        if self.busy or not self.album:
            return
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Curate album")
        win.transient(self.root)
        win.resizable(False,False)
        win.bind("<Escape>", lambda _:win.destroy())
        body = frame(win,PANEL)
        body.pack(padx=26,pady=22)
        label(body, f"{len(self.album.ids)} FRAMES     /     TARGET {self.target}",
              10, PEACH, "bold").pack(anchor="w")
        label(body,"Select, edit and export",22,WHITE,family=SERIF).pack(anchor="w",pady=(6,12))
        label(body,"Photo Curator will create a new story folder. Originals stay in place. "
              "Some JPEGs may include location data.",12,MUTED,wraplength=460).pack(anchor="w")
        modes = frame(body,PANEL)
        modes.pack(fill="x",pady=14)
        explanation = label(body,"",12,WHITE,wraplength=460)
        explanation.pack(anchor="w")
        if self.floor == 100:
            label(body,"Codex is off. Change your 100% reserve in Settings to enable it.",
                  11,MUTED,wraplength=460).pack(anchor="w",pady=(8,0))
        actions = frame(body,PANEL)
        actions.pack(fill="x",pady=(22,0))
        button(actions,"Cancel",win.destroy).pack(side="left")
        use_codex = False

        def mode(online):
            nonlocal use_codex
            use_codex = online
            for child in modes.winfo_children():
                child.destroy()
            button(modes,"On this Mac" if sys.platform=="darwin" else "On this device",
                   lambda:mode(False),small=True,accent=not online).pack(side="left",padx=(0,8))
            button(modes,"With Codex",lambda:mode(True),small=True,accent=online,
                   active=self.floor < 100).pack(side="left")
            explanation.configure(text=(
                f"Send contact sheets, shortlisted previews and edited proofs to Codex. "
                f"Each request checks your ChatGPT allowance against a weekly reserve of "
                f"at least {self.floor}%. A request in progress can cross the reserve. "
                "You can resume a paused run later."
                if online else
                "Use local photo analysis and editing. No previews are sent to Codex "
                "and no ChatGPT allowance is used."
            ))

        def choose_output(online):
            if online and self.floor == 100:
                return
            folder = filedialog.askdirectory(title="Choose a parent folder outside your originals",
                                             parent=win,mustexist=True)
            if not folder:
                return
            album = self.album
            dest = story.new_destination(Path(folder).resolve(),album.source.name)
            if any(curator._inside(dest,p.resolve()) for p in (album.source,album.job)):
                messagebox.showerror("Choose another destination",
                                     "Pick a folder outside your originals and work folder.",parent=win)
                return
            confirm = []
            if online:
                confirm.append("Send contact sheets, shortlisted previews and edited proofs "
                               "to Codex for this album? This uses your ChatGPT allowance.")
            if album.picks:
                confirm.append(f"Replace the current selection and edits for {len(album.picks)} "
                               "photos when the new story is ready? Existing exports stay in place.")
            if confirm and not messagebox.askokcancel("Curate with Codex?" if online else "Replace selection?",
                    "\n\n".join([*confirm,str(dest)]),parent=win,default="cancel"):
                return
            win.destroy()
            self.curate_to(dest,online)

        mode(False)
        button(actions,"Choose output folder…",lambda:choose_output(use_codex),accent=True).pack(side="right")
        win.grab_set()

    def curate_to(self, dest, online):
        album, floor = self.album, self.floor
        def work(progress):
            autocurate.run(album,dest,use_codex=online,weekly_floor=floor,progress=progress)

        def paused(reason):
            mode = "With Codex" if online else "local processing"
            explanation = reason or "You stopped the current run."
            messagebox.showinfo("Curation paused",
                f"{explanation[:500]}\n\nTo resume, choose Curate album again, select {mode} "
                f"and use the same parent folder.\n\n{dest.parent}",parent=self.root)

        def success(_):
            self.last_export = dest/"story"
            self.filter(True)
            if messagebox.askyesno("Story ready",
                    f"Exported {len(album.picks)} photos. Your new story is selected. "
                    f"Show the exported files?\n\n{self.last_export}",parent=self.root):
                reveal(self.last_export)

        self.run("Curating with Codex" if online else "Curating locally",work,success,paused=paused)

    def export(self):
        parent=filedialog.askdirectory(title="Choose a parent folder for your new story",
                                        parent=self.root,mustexist=True)
        if not parent:
            return
        dest=story.new_destination(Path(parent),self.album.source.name)
        if not messagebox.askokcancel("Export story",
                f"Save {len(self.album.picks)} photos in a new folder?\n\n{dest}\n\nJPEG copies may retain location data.",
                parent=self.root):
            return
        def success(_):
            self.last_export=dest/"story"
            self.refresh()
            if messagebox.askyesno("Story exported",f"Show the {len(self.album.picks)} photos in their folder?",parent=self.root):
                reveal(dest/"story")
        self.run("Exporting your story",lambda progress:self.album.render(dest,progress),success)


def smoke(root):
    """Exercise the actual Tk widgets, engine, autosave and export with synthetic files."""
    import time

    def check(ok, message):
        if not ok:
            raise AssertionError(message)

    for item in ("policy.json","editorial/prompt.md","board.html","VERSION","LICENSE",
                 "rawtherapee_mcp/LICENSE","editorial/LICENSE"):
        check((curator.ROOT/item).stat().st_size>0, f"Missing {item}")
    frozen=getattr(sys,"frozen",False)
    if frozen:
        check(curator.native_raw.helper(), "Native camera executable unavailable")

    errors=[]
    root.report_callback_exception=lambda typ,msg,tb: errors.append(str(msg))
    messagebox.showerror=lambda title, message, **kw: errors.append(str(message))
    messagebox.showinfo=lambda title, message, **kw: errors.append(str(message))
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp).resolve()
        src=work/"Demo album"
        src.mkdir()
        for k in range(13):
            # One exact duplicate, twelve distinct photos. Neutral tones keep
            # this exercise independent of external JPEG renderers on Linux.
            red=95+5*(5 if k==6 else k)
            Image.new("RGB",(640,426),(red,132,211)).save(src/f"{k:03}.jpg")
        originals={f.name:f.read_bytes() for f in src.iterdir()}
        app=App(root,work/"Local")
        root.update()
        def settle():
            until=time.monotonic()+180
            while app.busy and time.monotonic()<until:
                root.update()
                time.sleep(.02)
            root.update()
            check(not errors,str(errors))
            check(not app.busy,"Worker stalled")
        def click(caption):
            # Tk may map a transient dialog on a later window-server turn.
            until=time.monotonic()+5
            while time.monotonic()<until:
                root.update()
                stack=[root]
                while stack:
                    widget=stack.pop()
                    stack.extend(reversed(widget.winfo_children()))
                    if isinstance(widget,tk.Label) and widget["text"]==caption and widget.winfo_viewable():
                        widget.event_generate("<ButtonRelease-1>",x=4,y=4)
                        settle()
                        return
                time.sleep(.02)
            raise AssertionError("Missing button "+caption)
        click("50")
        check(app.target==50,"Target selector")
        app.begin(src,app.target)
        settle()
        check(len(app.images)==12,"First contact page")
        click("+ Add")
        app.navigate(1)
        root.update()
        check(len(app.images)==1,"Second contact page")
        click("+ Add")
        click("Story")
        check(app.selected_only,"Story order")
        app.focus(app.album.order[1])
        root.update()
        click("←")
        check(app.album.order==["P00013","P00001"],"Reorder failed")
        click("+")
        check(app.album.picks[0]["ev"]==0.1,"Adjustment failed")
        click("−")
        check(app.album.picks[0]["ev"]==0,"Reset exposure failed")
        click("+")
        restored=story.Story(app.album.job)
        check(restored.picks==app.album.picks,"Edit list did not persist")
        app.preview_edit()
        settle()
        windows=[w for w in root.winfo_children() if isinstance(w,tk.Toplevel)]
        check(any(w.title()=="Compare edits" for w in windows),"Comparison failed")
        for window in windows:
            window.destroy()
        app.back()
        filedialog.askdirectory=lambda **kw: str(work)
        messagebox.askokcancel=lambda *args,**kw: True
        messagebox.askyesno=lambda *args,**kw: False
        click("Export story…")
        out=work/"Demo album — Curated"
        check(len(curator.read(out/"manifest.json"))==2,"Manifest")
        check((out/"story/002-P00001.jpg").read_bytes()==(src/"000.jpg").read_bytes(),"JPEG preservation")
        check((out/"story/001-P00013.jpg").read_bytes()!=(src/"012.jpg").read_bytes(),"No JPEG adjustment")
        # Existing edits must survive a declined replacement. No account or
        # live request is needed for either the consent check or local run.
        before = app.album.picks.copy()
        prompts = []
        def decline(title, message, **kw):
            prompts.append(title)
            return False
        messagebox.askokcancel=decline
        click("Curate album")
        click("Choose output folder…")
        check(prompts==["Replace selection?"] and app.album.picks==before,
              "Local default or replacement confirmation failed")
        click("With Codex")
        click("Choose output folder…")
        check(prompts[-1]=="Curate with Codex?" and app.album.picks==before,
              "Remote consent failed")
        # Test the pause path without invoking the CLI or querying an account.
        pauses=[]
        old_run, old_info = autocurate.run, messagebox.showinfo
        def pause_stub(album, dest, *, use_codex, weekly_floor, progress):
            check(use_codex and weekly_floor==40, "Wrong remote mode or reserve")
            progress(0, 1, "Checking reserve")
            raise autocurate.Paused("Test reserve reached")
        try:
            autocurate.run=pause_stub
            messagebox.askokcancel=lambda *args,**kw: True
            messagebox.showinfo=lambda title, message, **kw: pauses.append((title,message))
            click("Choose output folder…")
            check(len(pauses)==1 and pauses[0][0]=="Curation paused"
                  and "Test reserve reached" in pauses[0][1],"Missing pause notice")
            check(app.album.picks==before,"Pause changed selection")
        finally:
            autocurate.run=old_run
            messagebox.showinfo=old_info
        click("Curate album")
        click("Cancel")
        def replace(title, message, **kw):
            check(title=="Replace selection?", "Consent carried over to a new session")
            return True
        messagebox.askokcancel=replace
        click("Curate album")
        click("Choose output folder…")
        final=work/"Demo album — Curated 2"
        check(app.last_export==final/"story" and app.selected_only, "Missing curated story")
        check(len(app.album.order)==12 and len(list(app.last_export.glob("*.jpg")))==12,
              "Automatic story did not remove exactly one duplicate")
        report=curator.read(final/"curation.json")
        check(report["mode"]=="local" and report["photos"]==13 and report["proofs"]==12,
              "Local curation did not review every chosen proof")
        check(story.Story(app.album.job).order==app.album.order,"Curated story not saved")
        check(len(curator.read(out/"manifest.json"))==2,"Previous export changed")
        check(not errors,str(errors))
        check(originals=={f.name:f.read_bytes() for f in src.iterdir()},"Originals changed")
    return "Desktop selection, edit preview, local curation, consent, autosave and export passed"


def launch():
    if sys.argv[1:]==["--quota-child"]:
        return reviewer.quota_child()
    if sys.argv[1:2]==["--self-test"]:
        # No model requests, account access or operation on user albums here.
        marker=Path(sys.argv[2]) if len(sys.argv)>2 else None
        try:
            root=tk.Tk()
            report=[smoke(root)]
            root.destroy()
            if len(sys.argv)==4:
                import camera_check
                report.extend(camera_check.exercise(Path(sys.argv[3])))
            report.append("SELF-TEST PASSED")
            result="\n".join(report)+"\n"
            rc=0
        except Exception:
            result=traceback.format_exc()
            rc=1
        if marker:
            with marker.open("x",encoding="utf8") as f:
                f.write(result)
        if sys.stdout:
            print(result)
        return rc
    root=tk.Tk()
    def on_error(typ,reason,tb):
        messagebox.showerror("Photo Curator",str(reason) or typ.__name__,parent=root)
    root.report_callback_exception=on_error
    App(root)
    root.mainloop()
    return 0


if __name__=="__main__":
    raise SystemExit(launch())
