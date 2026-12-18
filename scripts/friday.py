"""Build in isolation. Only a complete, validated bundle may replace the live edition."""
import datetime as dt
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
from production_validate import FILES, check, load_bundle, read, require

OSLO=ZoneInfo('Europe/Oslo')
STAGE=Path('staging')
REVIEWS=Path('editorial/album-reviews.json')

def now():
    return dt.datetime.now(OSLO)

def image(url):
    host=urlsplit(url).hostname or ''
    require(host.endswith(('.mzstatic.com','.scdn.co','.spotifycdn.com','.archive.org')) or
            host in ('coverartarchive.org','archive.org'),'Unexpected artwork provider')
    for attempt in range(2):
        try:
            with urlopen(Request(url,headers={'User-Agent':'SLIPP/1.0'}),timeout=10) as r:
                require(r.geturl().startswith('https://') and r.headers.get_content_type().startswith('image/')
                        and r.read(1),'Invalid artwork response')
            return
        except Exception:
            if attempt:raise
            time.sleep(3)

def artwork(data,target):
    urls={r[4] for group in check(*data,target) for r in group}
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(image,urls))

def score(data):
    home=data[0]['mustListen']
    return (len(home['albums'])+len(home['singles']),sum(len(x[0]['items']) for x in data[1].values()))

def build(tmp,target,outage=False):
    for p in [*FILES,'sources.json','source-audit.json','archive/index.json']:
        (tmp/p).parent.mkdir(exist_ok=True)
        shutil.copyfile(p,tmp/p)
    shutil.copytree('editorial',tmp/'editorial')
    history=[]
    for entry in read('archive/index.json'):
        if not 0<(dt.date.fromisoformat(target)-dt.date.fromisoformat(entry['date'])).days<=30:continue
        try:
            for parts in read(entry['genres']).values():
                for part in parts:
                    history.extend(dict(artist=r[0],title=r[1],date=r[5]['releaseDate']) for r in part['items'])
        except (OSError,ValueError,KeyError,TypeError,IndexError):continue
    (tmp/'history.json').write_text(json.dumps(history))
    def run(name):
        return subprocess.run([sys.executable,str(Path('scripts/production_'+name+'.py').resolve())],
                              cwd=tmp,env=dict(os.environ,SLIPP_RELEASE_DATE=target)).returncode
    if outage:
        for p in ('articles','candidates','verified-releases','album-reviews'):
            (tmp/'editorial'/(p+'.json')).unlink(missing_ok=True)
    elif run('editorial'):print('::warning::Optional editorial collection failed')
    if Path('billboard.json').exists():shutil.copyfile('billboard.json',tmp/'billboard.json')
    prior=read('edition.json')
    if prior['date']==target:
        (tmp/'prior-singles.json').write_text(json.dumps(prior['mustListen']['singles']))
    if run('charts'):print('::warning::Optional national charts unavailable')
    feeds=run('album_feeds')
    albums=feeds or run('albums')
    singles=run('singles')
    require(not (albums or singles),'Collection failed: albums=%s singles=%s'%(albums,singles))
    require(run('validate')==0,'Invalid candidate')
    try:
        subprocess.run([sys.executable,str(Path('scripts/reviews.py').resolve())],cwd=tmp,check=True,timeout=45)
    except subprocess.SubprocessError:print('::warning::Optional review linking failed')
    data=load_bundle(tmp,target)
    artwork(data,target)
    return data

def stage(tmp):
    STAGE.mkdir(exist_ok=True)
    for p in FILES:shutil.copyfile(tmp/p,STAGE/p)
    shutil.copyfile(tmp/REVIEWS,STAGE/REVIEWS.name)
    if (tmp/'album-checks.json').exists():shutil.copyfile(tmp/'album-checks.json',STAGE/'album-checks.json')

def promote(target):
    data=load_bundle(STAGE,target)
    require(data[0]['mustListen'].get('albumFilter')==1,'Unfiltered staging')
    stamp=read('edition.json')['date']
    require(dt.date.fromisoformat(stamp)<dt.date.fromisoformat(target),'Refusing to overwrite same or newer edition')
    index=read('archive/index.json')
    ep='archive/'+stamp+'.json'
    gp='archive/'+stamp+'-genres.json'
    require(not any(x['date']==stamp for x in index),'Already archived')
    for src,dst in [('edition.json',ep),('genres.json',gp)]:
        with open(dst,'xb') as out:out.write(Path(src).read_bytes())
    index.append(dict(date=stamp,edition=ep,genres=gp))
    Path('archive/index.json').write_text(json.dumps(index,ensure_ascii=False,indent=2)+'\n')
    for p in FILES:shutil.copyfile(STAGE/p,p)
    try:
        reviews=read(STAGE/REVIEWS.name)
        require(isinstance(reviews['releases'],list),'Invalid reviews')
    except Exception:reviews={'releases':[]}
    REVIEWS.write_text(json.dumps(reviews,ensure_ascii=False,indent=2)+'\n')
    require(load_bundle('.',target)==data,'Publication mismatch')
    return [ep,gp,'archive/index.json',*FILES,str(REVIEWS)]

def commit(paths,target,live,refresh=False):
    def git(*args,**kw):return subprocess.run(['git',*args],check=True,**kw)
    if (STAGE/'album-checks.json').exists():paths.append('staging/album-checks.json')
    git('add','--',*paths)
    git('commit','-m',('Publish' if live else 'Stage')+' verified Friday edition '+target)
    # Only replay across unrelated changes. Never force a push or resolve editorial conflicts automatically.
    for attempt in range(3):
        require((now().date()-dt.date.fromisoformat(target)).days in (range(4) if refresh else [0]),'Publication window closed')
        if not subprocess.run(['git','push','origin','HEAD:main']).returncode:return
        git('fetch','origin','main')
        if not subprocess.run(['git','merge-base','--is-ancestor','HEAD','FETCH_HEAD']).returncode:return
        changed=git('diff','--name-only','HEAD^','FETCH_HEAD','--',*paths,stdout=subprocess.PIPE)
        require(not changed.stdout,'Upstream publication inputs changed; retry with fresh checkout')
        git('rebase','FETCH_HEAD')
    raise RuntimeError('Push failed')

def verify_site(target):
    expected=load_bundle('.',target)
    for attempt in range(7):
        try:
            data=[]
            for p in FILES:
                with urlopen(Request('https://slipp.info/'+p+'?check='+str(time.time_ns()),
                                     headers={'Cache-Control':'no-cache','Accept':'application/json',
                                              'User-Agent':'SLIPP/1.0 (+https://slipp.info; GitHub Actions publication check)'}),timeout=10) as res:
                    data.append(json.load(res))
            check(*data,target)
            require(tuple(data)==expected,'Live files differ from main')
            print('Verified slipp.info',target)
            return
        except Exception as exc:
            print('Waiting for deployment:',p,exc,flush=True)
            if isinstance(exc,HTTPError) and exc.code in (401,403):raise
            if attempt==6:raise
            time.sleep(30)

def slot(current):
    day=(current.weekday()-4)%7
    if day>3 or current.hour<(18 if day==0 else 8):return None
    return current.date().isoformat()

def refresh(target,stamp):
    old=load_bundle('.',target)
    if old[0].get('rankedOn','')>=stamp:return
    with tempfile.TemporaryDirectory() as folder:
        tmp=Path(folder)
        data=build(tmp,target)
        require(data[0]['mustListen'].get('albumFilter')==1,'Missing album filter')
        require(len(data[0]['mustListen']['singles'])>=len(old[0]['mustListen']['singles']),'Lost singles')
        if os.getenv('INITIAL_RANKING')!='true':data[0]['rankedOn']=stamp
        (tmp/'edition.json').write_text(json.dumps(data[0],ensure_ascii=False,indent=2)+'\n')
        stage(tmp)
        for p in (*FILES,REVIEWS):shutil.copyfile(tmp/p,p)
    require(load_bundle('.',target)==data,'Refresh mismatch')
    paths=[*FILES,str(REVIEWS),*[str(STAGE/p) for p in (*FILES,REVIEWS.name)]]
    commit(paths,target,True,refresh=True)
    verify_site(target)

def main():
    current=now()
    if os.getenv('INITIAL_RANKING')=='true':
        live=read('edition.json')
        if live['date']!=str(current.date()) or 'weights' in live['mustListen']:return
    rehearsal=os.getenv('REHEARSAL')=='true'
    if current.weekday()!=4 and not rehearsal and not slot(current):
        print('Outside Oslo Friday')
        return
    target=str(current.date()-dt.timedelta(days=(current.weekday()-4)%7))
    if not rehearsal and read('edition.json')['date']==target:
        if os.getenv('INITIAL_RANKING')=='true' and 'weights' not in read('edition.json')['mustListen']:
            refresh(target,target)
            return
        if slot(current) and read('edition.json').get('rankedOn','')<slot(current):
            refresh(target,slot(current))
            return
        load_bundle('.',target)
        print('Already published. Checking deployed files only.')
        verify_site(target)
        return
    if current.weekday()!=4 and not rehearsal:raise RuntimeError('No published Friday edition to refresh')
    due=(current.hour,current.minute)>=(5,30)
    staged=None
    if not rehearsal:
        try:
            staged=load_bundle(STAGE,target)
            if staged[0]['mustListen'].get('albumFilter')!=1:staged=None
        except (OSError,ValueError,KeyError,TypeError,IndexError):pass
    paths=[]
    if staged and due:
        try:artwork(staged,target)
        except Exception:
            print('::warning::Staged artwork unavailable. Rebuilding.')
            staged=None
    if not staged or (not due and score(staged)[0]<10 and current.hour in (1,2,4)):
        with tempfile.TemporaryDirectory() as folder:
            tmp=Path(folder)
            candidate=build(tmp,target,os.getenv('OUTAGE')=='true')
            if rehearsal:
                print('Verified rehearsal. No writes to repository.')
                return
            if not staged or score(candidate)>score(staged):
                stage(tmp)
                paths=[str(STAGE/p) for p in (*FILES,REVIEWS.name)]
    if due:paths.extend(promote(target))
    if paths:commit(paths,target,due)
    if due:verify_site(target)

if __name__=='__main__':main()
