"""Exercise the offline and assisted paths without using a real account."""
from io import BytesIO
from pathlib import Path
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import autocurate
import curator
import reviewer
import story
from test_reviewer import snapshot


class ReviewSafety(unittest.TestCase):
    def test_account_wide_credit_state_with_supplementary_windows(self):
        data = snapshot()
        extra = dict(limitId="reviews", credits=None, primary=dict(usedPercent=12,
                     windowDurationMins=300, resetsAt=500))
        data["rateLimitsByLimitId"] = {"codex":data["rateLimits"], "reviews":extra}
        policy = curator.read(curator.ROOT/"policy.json")
        reviewer.gate(data,policy,100)
        extra["primary"]["usedPercent"] = 50
        with self.assertRaisesRegex(ValueError,"reserve"):
            reviewer.gate(data,policy,100)
        extra["primary"]["usedPercent"] = 1
        extra["credits"] = {"hasCredits":True,"unlimited":False}
        with self.assertRaisesRegex(ValueError,"Credit"):
            reviewer.gate(data,policy,100)
        extra["credits"] = None
        data["rateLimits"]["credits"] = None
        with self.assertRaisesRegex(ValueError,"credit"):
            reviewer.gate(data,policy,100)

    def test_quota_denial_precedes_image_and_no_process_started(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ,{"HOME":home},clear=True):
            def deny(tmp, floor):
                self.assertEqual(floor,51)
                self.assertEqual(list(Path(tmp).iterdir()),[])
                raise ValueError("Quota reserve reached")
            with patch("reviewer._check_quota",side_effect=deny), patch("reviewer.subprocess.run") as proc:
                with self.assertRaisesRegex(ValueError,"reserve"):
                    reviewer.submit(b"test","test",{},51)
                proc.assert_not_called()
            self.assertEqual(list(Path(home).iterdir()),[])


class AlbumAutomation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.src = self.root/"Private trip"
        self.dest = self.root/"Curated"
        self.src.mkdir()
        for i in range(13):
            Image.new("RGB",(80,60),(i*14,104,155)).save(self.src/f"Secret-{i:02}.jpg")
        (self.src/"zzz.jpg").write_bytes((self.src/"Secret-00.jpg").read_bytes())
        self.originals = {p:p.read_bytes() for p in self.src.iterdir()}
        self.job = self.root/"job"
        curator.prepare(self.src,self.job,7)
        self.album = story.Story(self.job)
        self.calls = []

    def tearDown(self):
        self.assertEqual({p:p.read_bytes() for p in self.src.iterdir()},self.originals)

    def fixture(self,image,prompt,schema,floor):
        self.assertEqual(41,floor)
        self.assertTrue(schema["required"])
        self.assertNotIn("Private trip",prompt)
        self.assertNotIn("Secret-",prompt)
        with Image.open(BytesIO(image)) as im:
            im.load()
            self.assertFalse(im.getexif())
        step, args, *_ = prompt.splitlines()
        ids = json.loads(args)["ids"]
        self.calls.append(step)
        if step == "SEQUENCE":
            self.assertEqual(len(ids),13)
            return {"order":ids[::-1][:7]}
        frames = [dict(id=i,ev=.1,contrast=1,saturation=0) for i in ids]
        if step == "ASSESS":
            for f in frames:
                f.update(caption="The sky over an open field",score=66)
        else:
            self.assertEqual(step,"CRITIQUE")
            for f in frames:
                f.update(ev=.3,saturation=2)
        return {"frames":frames}

    def run_remote(self,fn=None):
        return autocurate.run(self.album,self.dest,use_codex=True,weekly_floor=41,
                              _submit=fn or self.fixture)

    def test_cross_page_order_final_edits_and_no_duplicate_reviewer_calls(self):
        with patch("reviewer.submit",side_effect=self.fixture):
            report = autocurate.run(self.album,self.dest,use_codex=True,weekly_floor=41)
        self.assertEqual(self.calls,["ASSESS","ASSESS","SEQUENCE","CRITIQUE","CRITIQUE"])
        self.assertEqual(report["groups"],13)
        self.assertEqual(self.album.order,self.album.ids[12:5:-1])
        self.assertEqual(report,curator.read(self.dest/"curation.json"))
        manifest = curator.read(self.dest/"manifest.json")
        self.assertEqual(len(manifest),7)
        for entry,ident in zip(manifest,self.album.order):
            self.assertEqual(entry["settings"],dict(id=ident,ev=.3,contrast=1,saturation=2))
            jpg = self.dest/"story"/(entry["id"]+".jpg")
            self.assertEqual(hashlib.sha256(jpg.read_bytes()).hexdigest(),entry["sha256"])
        self.dest = self.root/"second"
        self.run_remote(lambda *args:self.fail("Resent completed work"))

    def test_pause_preserves_previous_manual_edits_and_resumes(self):
        self.album.toggle(self.album.ids[0])
        self.album.adjust(self.album.ids[0],"ev",.4)
        before = self.album.plan.read_bytes()
        def stop(*args):
            if len(self.calls)==4:
                raise ValueError("Quota reserve reached")
            return self.fixture(*args)
        with self.assertRaisesRegex(autocurate.Paused,"reserve"):
            self.run_remote(stop)
        self.assertEqual(self.album.plan.read_bytes(),before)
        self.assertFalse(self.dest.exists())
        self.calls.clear()
        self.run_remote()
        self.assertEqual(self.calls,["CRITIQUE"])
        self.assertEqual(story.Story(self.job).order,self.album.order)

    def test_bad_model_output_never_published(self):
        for bad in (float('nan'),True,5,"0"):
            def invalid(*args):
                reply = self.fixture(*args)
                reply["frames"][0]["ev"] = bad
                return reply
            with self.assertRaisesRegex(autocurate.Paused,"adjustments"):
                self.run_remote(invalid)
        def duplicate(*args):
            if args[1].startswith("SEQUENCE"):
                return {"order":[self.album.ids[0]]*7}
            return self.fixture(*args)
        with self.assertRaisesRegex(autocurate.Paused,"distinct"):
            self.run_remote(duplicate)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.album.plan.exists())

    def test_no_implicit_ai_even_with_existing_checkpoints(self):
        self.run_remote()
        with patch("reviewer.submit",side_effect=AssertionError):
            report = autocurate.run(self.album,self.root/"local",weekly_floor=100)
            self.assertEqual(report["mode"],"local")
            self.assertEqual(report["proofs"],7)
            self.assertEqual(self.album.order,sorted(self.album.order))
            with self.assertRaises(autocurate.Paused):
                autocurate.run(self.album,self.root/"disabled",use_codex=True,weekly_floor=100)

    def test_reject_before_sending(self):
        with patch("reviewer.submit",side_effect=AssertionError):
            for bad in (self.src/"out",self.job/"out",self.root):
                with self.assertRaises(ValueError):
                    autocurate.run(self.album,bad,use_codex=True)
            self.album.preview(self.album.ids[0]).write_bytes(b"edited cache")
            with self.assertRaisesRegex(ValueError,"Preview changed"):
                autocurate.run(self.album,self.dest,use_codex=True)

    def test_cancel_during_proof_or_late_export_preserves_previous_state(self):
        self.album.toggle(self.album.ids[0])
        before = self.album.plan.read_bytes()
        for stop in ("Developing proof","Exporting","Building contact"):
            def cancel(n,total,message):
                if message.startswith(stop):
                    raise InterruptedError("cancelled")
            with self.assertRaises(InterruptedError):
                autocurate.run(self.album,self.dest,progress=cancel)
            self.assertFalse(self.dest.exists())
            self.assertEqual(self.album.plan.read_bytes(),before)

    def test_competing_story_edit_does_not_overwrite(self):
        def edit(n,total,message):
            if message.startswith("Exporting") and n==2:
                story.Story(self.job).toggle(self.album.ids[0])
        with self.assertRaisesRegex(ValueError,"another window"):
            autocurate.run(self.album,self.dest,progress=edit)
        self.assertFalse(self.dest.exists())
        self.assertEqual(story.Story(self.job).order,[self.album.ids[0]])


if __name__=="__main__":
    unittest.main()
