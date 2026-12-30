import unittest, tempfile, subprocess, json, shutil, os
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import curator as c
import reviewer as r

class Workflow(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.src=self.root/'Input folder'
        self.src.mkdir()
        self.job=self.root/'work'
        self.dest=self.root/'output'
        self.plan=self.root/'plan.json'
        self.jpg=self.src/'A.JPG'
        Image.new('RGB',(90,60),'orange').save(self.jpg,exif=Image.Exif())
    def start(self):
        c.prepare(self.src,self.job)
        self.album=c.read(self.job/'album.json')
        self.pick=dict(album=self.album['album'],picks=[{'id':'P00001'}])
        c.save(self.plan,self.pick)
    def test_copy_and_resume(self):
        before=self.jpg.read_bytes()
        self.start()
        with patch.object(c,'preview',side_effect=AssertionError):
            c.prepare(self.src,self.job)
        c.export(self.job,self.plan,self.dest)
        self.assertEqual((self.dest/'story/001-P00001.jpg').read_bytes(),before)
        self.assertEqual(self.jpg.read_bytes(),before)
        with self.assertRaises(ValueError): c.export(self.job,self.plan,self.dest)
    def test_pair(self):
        (self.src/'a.nef').touch()
        (self.src/'B').mkdir()
        shutil.copy(self.jpg,self.src/'B/A.JPG')
        self.start()
        self.assertEqual(len(self.album['photos']),2)
        self.assertIn('raw',self.album['photos'][0])
        (self.src/'A.dng').touch()
        with self.assertRaises(ValueError): c.inventory(self.src)
    def test_pages(self):
        for i in range(12): shutil.copy(self.jpg,self.src/f'x{i}.jpg')
        self.start()
        self.assertTrue((self.job/'sheet-002.jpg').exists())
    def test_changed(self):
        self.start()
        self.jpg.write_bytes(b'changed')
        with self.assertRaises(ValueError): c.export(self.job,self.plan,self.dest)
        self.assertFalse(self.dest.exists())
    def test_safety(self):
        with self.assertRaises(ValueError): c.prepare(self.src,self.src/'work')
        self.start()
        with self.assertRaises(ValueError): c.export(self.job,self.plan,self.src/'output')
        self.pick['album']='another'
        c.save(self.plan,self.pick)
        with self.assertRaises(ValueError): c.export(self.job,self.plan,self.dest)
    def test_invalid(self):
        for picks in [[],[{'id':'bad'}],[{'id':'A','ev':4}],[{'id':'A'}]*2]:
            with self.assertRaises(ValueError): c.validate(picks,{'A'})
    def test_pp3_and_cli_contract(self):
        (self.src/'A.NEF').write_bytes(b'placeholder')
        self.start()
        self.pick['picks'][0].update(ev=0.4,contrast=5,saturation=-2)
        c.save(self.plan,self.pick)
        def fake(cmd,**kw):
            self.assertNotIn('-Y',cmd)
            self.assertEqual(Path(cmd[-1]).resolve(),(self.src/'A.NEF').resolve())
            shutil.copy(self.jpg,cmd[cmd.index('-o')+1])
            return subprocess.CompletedProcess(cmd,0,'','')
        with patch.object(c,'rt',return_value=self.root/'rt'),patch('rawtherapee_mcp.rt_cli._run_subprocess',fake):
            c.export(self.job,self.plan,self.dest)
        txt=(self.dest/'recipes/001-P00001.pp3').read_text()
        for v in ['Compensation=0.4','Contrast=5','Saturation=-2']: self.assertIn(v,txt)
    def test_no_output(self):
        (self.src/'A.NEF').touch()
        self.start()
        with patch.object(c,'rt',return_value=self.root/'rt'),patch('rawtherapee_mcp.rt_cli._run_subprocess',return_value=subprocess.CompletedProcess([],0,'','')):
            with self.assertRaises(ValueError): c.export(self.job,self.plan,self.dest)
        self.assertFalse(self.dest.exists())
    def test_vote(self):
        self.start()
        def fake(cmd,**kw):
            if 'exec' in cmd:
                c.save(Path(cmd[cmd.index('-o')+1]),dict(picks=[{'id':'P00001','reason':'</script>'}]))
                return
            return subprocess.CompletedProcess(cmd,0,json.dumps(quota()),'')
        with patch.dict(os.environ,{'HOME':str(self.root)},clear=True),patch('reviewer.subprocess.run',fake),patch('reviewer.time.time',return_value=100):
            r.review(self.job,1)
            c.board(self.job)
            with self.assertRaises(ValueError): r.review(self.job,1)
        self.assertEqual((self.job/'review.html').read_text().count('</script>'),1)

    def test_changed_sheet_no_call(self):
        self.start()
        (self.job/'sheet-001.jpg').write_bytes(b'wrong album')
        with patch.dict(os.environ,{'HOME':str(self.root)},clear=True),patch('reviewer.subprocess.run') as call:
            with self.assertRaises(ValueError): r.review(self.job,1)
            call.assert_not_called()
    def test_low_quota_stops_before_exec(self):
        self.start()
        with patch.dict(os.environ,{'HOME':str(self.root)},clear=True),patch('reviewer.subprocess.run',return_value=subprocess.CompletedProcess([],0,json.dumps(quota(99)),'')) as call,patch('reviewer.time.time',return_value=100):
            with self.assertRaisesRegex(ValueError,'reserve'): r.review(self.job,1)
            self.assertEqual(call.call_count,1)
    def test_lock(self):
        with patch.dict(os.environ,{'HOME':str(self.root)}):
            (self.root/'.photo-curator-review.lock').mkdir()
            with self.assertRaisesRegex(ValueError,'active'): r.review(self.job,1)
    def test_orientation(self):
        ex=Image.Exif()
        ex[274]=6
        Image.new('RGB',(80,40)).save(self.jpg,exif=ex)
        self.start()
        with Image.open(self.job/'previews/P00001.jpg') as im:
            self.assertEqual(im.size,(40,80))
            self.assertFalse(im.getexif())
    def test_corrupt_preview_rebuilt(self):
        self.start()
        path=self.job/'previews/P00001.jpg'
        expected=path.read_bytes()
        path.write_bytes(b'corrupt')
        self.start()
        self.assertEqual(path.read_bytes(),expected)
    def test_failed_second_image(self):
        shutil.copy(self.jpg,self.src/'B.jpg')
        self.start()
        self.pick['picks'].append(dict(id='P00002'))
        c.save(self.plan,self.pick)
        (self.src/'B.jpg').write_bytes(b'x')
        with self.assertRaises(ValueError): c.export(self.job,self.plan,self.dest)
        self.assertFalse(self.dest.exists())
    def test_links(self):
        self.start()
        try: (self.job/'link').symlink_to(self.src/'A.JPG')
        except OSError: self.skipTest('Symlinks unavailable')
        with self.assertRaises(ValueError): c.prepare(self.src,self.job)

def quota(used=5,hours=150):
    return dict(ordinaryUsageAllowed=True,rateLimits=dict(credits=dict(hasCredits=False,unlimited=False),
                primary=dict(windowDurationMins=10080,usedPercent=used,resetsAt=100+3600*hours)))
class Quota(unittest.TestCase):
    def test_limits(self):
        p=c.read(c.ROOT/'policy.json')
        r.gate(quota(),p,100)
        r.gate(quota(80,1),p,100)
        for q in [quota(15),quota(85,1),quota(0,-1),{},dict(ordinaryUsageAllowed=False)]:
            with self.assertRaises(ValueError): r.gate(q,p,100)
        for change in [dict(credits={'hasCredits':True}),dict(primary=None),dict(secondary=dict(windowDurationMins=300,usedPercent=60,resetsAt=500))]:
            q=quota()
            q['rateLimits'].update(change)
            with self.assertRaises(ValueError): r.gate(q,p,100)
