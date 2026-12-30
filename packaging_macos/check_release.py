"""Exercise all release gates in a disposable sandbox with mock gh and curl. Linux only."""
import os, shutil, sys, tempfile, subprocess, json, hashlib
from pathlib import Path
sandbox = tempfile.TemporaryDirectory()
w = Path(sandbox.name)
bin=w/'bin'; bin.mkdir()
for n in ['jq','shasum','sha256sum','cmp','grep','dirname','cat','cut','head','wc','printf']:
    (bin/n).symlink_to(shutil.which(n))
p=w/'packaging_macos'; p.mkdir()
shutil.copy('packaging_macos/release.sh',p)
shutil.copy('VERSION',w)
(p/'RELEASE.md').write_text("Release notes.")
runner=w/'runner tmp'; runner.mkdir()
(w/'dist').mkdir()
(w/'stored').mkdir()
V=(w/'VERSION').read_text().strip()
TAG='v'+V
stem='Photo-Curator-'+V
names={'arm64':stem+'-arm64.dmg','x86_64':stem+'-x86_64.dmg'}
sha='b'*40
env=dict(GITHUB_ACTIONS='true',GITHUB_REF='refs/heads/main',GITHUB_SHA=sha,GITHUB_REPOSITORY='example/mocked',PATH=str(bin),RUNNER_TEMP=str(runner),GH_TOKEN='dummy',GITHUB_OUTPUT=str(w/'out'),HOME=str(w),DRAFT_ID='123')
for arch,name in names.items():
    (w/'dist'/name).write_bytes(b'\x00\xff'+arch.encode()*123)
def digest(n):
    return hashlib.sha256((w/'dist'/names[n]).read_bytes()).hexdigest()
env.update(ARM_DIGEST=digest('arm64'),INTEL_DIGEST=digest('x86_64'))
shim='#!'+sys.executable+'\n'+r"""
import sys, os, json, hashlib
from pathlib import Path
from urllib.parse import urlparse,parse_qs
exe=Path(sys.argv[0]).name
a=sys.argv[1:]
w=Path(__file__).resolve().parent.parent
p=w/'state'
s=json.loads(p.read_text()) if p.exists() else {}
with (w/'calls').open('a') as out:
    print(exe,*a,file=out)
def emit(v):
    p.write_text(json.dumps(s))
    print(json.dumps(v,separators=(',',':')) if not isinstance(v,str) else v)
    sys.exit(0)
def val(opt):
    return a[a.index(opt)+1]
def field(name):
    return next(v[len(name)+1:] for v in a if v.startswith(name+'='))
def what(k):
    return os.environ.get('FAIL')==k
if exe=='gh':
    assert a[0]=='api' and a[1].startswith('repos/example/mocked')
    uri=a[1][len('repos/example/mocked'):]
    if not uri:
        assert val('--jq')=='.visibility'
        emit('private' if what('private') else 'public')
    if uri=='/commits/main':
        assert val('--jq')=='.sha'
        emit('e'*40 if what('stale') else os.environ['GITHUB_SHA'])
    if uri.startswith('/git/matching-refs/tags/'):
        name=uri[len('/git/matching-refs/'):]
        emit([{'ref':'refs/'+name+('' if what('tag') else '0')}])
    if uri=='/releases':
        assert val('--method')=='POST' and val('--jq')=='.id'
        assert field('draft')=='true' and field('body')=='Release notes.'
        s.update(draft=True,id=123,tag_name=field('tag_name'),target_commitish=field('target_commitish'),assets=[])
        emit('123')
    if uri=='/releases/123':
        if '--method' in a:
            assert val('--method')=='PATCH' and field('draft')=='false'
            assert field('target_commitish')==s['target_commitish']
            s.update(draft=False,html_url='https://github.test/mock')
        if what('draft_sha'): emit(dict(s,target_commitish='a'*40))
        if what('draft_tag'): emit(dict(s,tag_name='v2.0.4'))
        if what('extra'): emit(dict(s,assets=s['assets']+[dict(name='other',state='uploaded')]))
        emit(s)
    if uri.startswith('/releases/assets/'):
        key=int(uri.split('/')[-1])
        f=next(i for i in s['assets'] if i['id']==key)
        content=(w/'stored'/f['name']).read_bytes()
        sys.stdout.buffer.write(b'bad' if what('bad_download') else content)
        sys.exit(0)
elif exe=='curl':
    if '--data-binary' in a:
        assert s['draft']==True
        u=urlparse(a[-1])
        assert u.netloc=='uploads.github.com' and u.path=='/repos/example/mocked/releases/123/assets'
        name=parse_qs(u.query)['name'][0]
        assert val('--data-binary').startswith('@')
        content=Path(val('--data-binary')[1:]).read_bytes()
        f=dict(name=name,state='uploaded',digest='sha256:'+hashlib.sha256(content).hexdigest(),size=len(content),id=len(s['assets'])+1)
        assert all(f['name']!=o['name'] for o in s['assets'])
        if what('bad_upload'): emit(dict(f,digest='wrong'))
        (w/'stored'/name).write_bytes(content)
        s['assets'].append(f)
        emit(f)
    assert s['draft']==False and val('-o')==a[-1].split('/')[-1]
    file=val('-o')
    data=(w/'stored'/file).read_bytes()
    if what('public_swapped') and file.endswith('arm64.dmg'):
        data=(w/'stored'/file.replace('arm64','x86_64')).read_bytes()
    if what('public_changed') and file=='SHA256SUMS': data=data+b'\n'
    Path(file).write_bytes(data)
    sys.exit(0)
raise AssertionError((exe,a))
"""
for cmd in ('curl','gh'):
    script=bin/cmd
    script.write_text(shim)
    script.chmod(0o700)
tests=[]
def run(description,cmd,ok=True,**kw):
    (w/'out').write_text('')
    (w/'calls').write_text('')
    pr=subprocess.run(['/bin/bash',str(p/'release.sh'),*cmd.split()],cwd=w,env=dict(env,**kw),capture_output=True,timeout=20)
    calls=(w/'calls').read_text()
    if bool(pr.returncode)==ok:
        print('FAILED',description,'rc',pr.returncode,'stdout',pr.stdout,'stderr',pr.stderr,calls)
        sys.exit(2)
    if not ok: assert '--method PATCH' not in calls
    tests.append(description)
    print('PASS',description)
    return (w/'out').read_text(),calls
for fail in ('private','stale'):
    out,calls=run('reject '+fail+' prepare','prepare',False,FAIL=fail)
    assert not out and '--method POST' not in calls
for name,value in [('GITHUB_ACTIONS','false'),('GITHUB_REF','refs/heads/example'),('GITHUB_SHA','dead')]:
    out,calls=run('reject bad '+name,'prepare',False,**{name:value})
    assert not calls
out,calls=run('skip exact tag','prepare',FAIL='tag')
assert not out and '--method POST' not in calls
out,calls=run('do not skip longer tag prefix','prepare')
assert out=='id=123\n' and '--method POST' in calls
run('reject unknown architecture','upload x86',False)
for fail in ('draft_sha','draft_tag','bad_upload'):
    run('reject '+fail+' on upload','upload arm64',False,FAIL=fail)
run('upload arm64','upload arm64')
run('reject incomplete release','publish',False)
run('upload x86_64','upload x86_64')
for arch in names:
    out,_=run('download '+arch,'download '+arch)
    assert out=='digest='+digest(arch)+'\n'
    run('reject corrupt '+arch,'download '+arch,False,FAIL='bad_download')
for fail in ('draft_sha','draft_tag','extra','stale','private'):
    run('reject '+fail+' publish','publish',False,FAIL=fail)
run('reject swapped hashes','publish',False,ARM_DIGEST=env['INTEL_DIGEST'],INTEL_DIGEST=env['ARM_DIGEST'])
run('reject wrong SHA','publish',False,ARM_DIGEST='0'*64)
run('reject broken checksum upload','publish',False,FAIL='bad_upload')
_,calls=run('publish verified pair','publish')
assert '--method PATCH' in calls
assert (w/'stored'/'SHA256SUMS').read_text()==''.join(f"{digest(arch)}  {name}\n" for arch,name in names.items())
run('refuse to change published release','publish',False)
run('post-release verification','check-public')
run('detect swapped public assets','check-public',False,FAIL='public_swapped')
run('detect changed public checksums','check-public',False,FAIL='public_changed')
print(len(tests),'tests passed, all offline')
sandbox.cleanup()
