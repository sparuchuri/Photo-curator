"""Opt-in one-page experiment. No scheduler, API key or automatic retries."""
import hashlib, json, os, subprocess, tempfile, sys, time
from pathlib import Path
from curator import ROOT, PAGE, read, save, validate

def gate(response, policy, now):
    if response.get('ordinaryUsageAllowed') is not True:
        raise ValueError("Included usage unconfirmed")
    limits = response.get('rateLimitsByLimitId') or {'codex':response['rateLimits']}
    if 'codex' not in limits or limits['codex'].get('limitId') not in (None,'codex'):
        raise ValueError("Unknown quota bucket")
    weekly=False
    for name,bucket in limits.items():
        if bucket.get('rateLimitReachedType') or not isinstance(bucket.get('credits'),dict):
            raise ValueError("Unverified credit state")
        credits=bucket.get('credits',{})
        if credits.get('hasCredits') is not False or credits.get('unlimited') is not False:
            raise ValueError("Credit fallback possible")
        windows=[bucket.get(k) for k in ('primary','secondary') if bucket.get(k)]
        if not windows:
            raise ValueError("Missing windows")
        for w in windows:
            mins=w['windowDurationMins']
            hours=(w['resetsAt']-now)/3600
            used=w['usedPercent']
            if type(used) is not int or type(mins) is not int or not 0<hours<=mins/60+0.1 or not 0<=used<=100:
                raise ValueError("Invalid quota snapshot")
            if mins==10080:
                if name=='codex': weekly=True
                floor=max(policy['weekly_floor'],max(v for h,v in policy['weekly_hours_above'] if hours>h))
            elif 0<mins<10080:
                floor=policy['short_window']
            else:
                raise ValueError("Unknown window")
            if not 0<=floor<=100 or not 0<=policy['buffer']<=100 or 100-used<=floor+policy['buffer']:
                raise ValueError("Quota reserve reached")
    if not weekly:
        raise ValueError("Weekly quota missing")

def query():
    proc=subprocess.Popen(['codex','app-server'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          text=True,encoding='utf8')
    def rpc(n,method,params):
        msg=dict(method=method,params=params)
        if n: msg['id']=n
        print(json.dumps(msg),file=proc.stdin,flush=True)
        if n:
            for line in proc.stdout:
                reply=json.loads(line)
                if reply.get('id')==n:
                    return reply['result']
            raise ValueError('No server response')
    try:
        rpc(1,'initialize',{'clientInfo':{'name':'photo_curator','version':'0.1'}})
        rpc(None,'initialized',{})
        if rpc(2,'account/read',{'refreshToken':False})['account']['type']!='chatgpt':
            raise ValueError('Use ChatGPT sign-in')
        print(json.dumps(rpc(3,'account/rateLimits/read',{})))
    finally:
        proc.terminate()

def review(job,page):
    lock=Path.home()/'.photo-curator-review.lock'
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError('Review already active or interrupted. Check the review lock.')
    try:
        run_review(job,page)
    finally:
        lock.rmdir()

def run_review(job,page):
    if any(os.getenv(k) for k in ['OPENAI_API_KEY','CODEX_API_KEY','OPENAI_BASE_URL']):
        raise ValueError("Remove API credentials and custom endpoints first")
    album=read(job/'album.json')
    if not 1<=page<=(len(album['photos'])+PAGE-1)//PAGE:
        raise ValueError('Invalid page')
    out=job/f'votes-{page:03}.json'
    if out.exists():
        raise ValueError('Already reviewed')
    sheet=job/f'sheet-{page:03}.jpg'
    rows=album['photos'][(page-1)*PAGE:page*PAGE]
    ids=[row['id'] for row in rows]
    count=min(len(rows),max(2,round(2*album['target']*PAGE/len(album['photos']))))
    prompt=(ROOT/'editorial/prompt.md').read_text().replace('COUNT',str(count)).replace('IDS',','.join(ids))
    with tempfile.TemporaryDirectory() as tmp:
        image=sheet.read_bytes()
        if hashlib.sha256(image).hexdigest()!=album['sheets'][sheet.name]:
            raise ValueError('Contact sheet changed')
        sheet=Path(tmp)/'contact.jpg'
        sheet.write_bytes(image)
        check=subprocess.run([sys.executable,str(ROOT/'reviewer.py')],capture_output=True,
                             text=True,timeout=25,check=False,cwd=tmp)
        if check.returncode:
            raise ValueError('Cannot verify ChatGPT account or quota. Review paused.')
        gate(json.loads(check.stdout),read(ROOT/'policy.json'),time.time())
        result=Path(tmp)/'result.json'
        subprocess.run(['codex','exec','--ignore-user-config','--ignore-rules','--ephemeral',
                        '--skip-git-repo-check','--sandbox','read-only','-o',str(result),
                        '-i',str(sheet),'--',prompt],cwd=tmp,check=True,timeout=240)
        votes=read(result)
        validate(votes['picks'],ids)
        for item in votes['picks']:
            if not isinstance(item.get('reason'),str) or len(item['reason'])>500:
                raise ValueError('Missing or invalid explanation')
        save(out,votes)

if __name__=='__main__':
    query()
