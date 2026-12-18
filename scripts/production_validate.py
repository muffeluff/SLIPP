import datetime,json,os
from pathlib import Path
from zoneinfo import ZoneInfo

GENRES={'Indie','Rock','Pop','Hip-hop','Country','Jazz','Metal','Elektronisk','R&B'}
def read(p): return json.loads(Path(p).read_text())
def norm(s): return ''.join(c for c in s.casefold() if c.isalnum())
def key(a,t): return norm(a),norm(t)
def rowkey(r): return key(r[0],r[1])
def optional(p):
    try:
        entries=read(p).get('releases',[])
        return entries if isinstance(entries,list) else []
    except Exception as exc:
        print('Optional editorial data unavailable:',p,exc)
        return []

FILES=('edition.json','genres.json','singles-audit.json')

def require(ok,message):
    if not ok:raise ValueError(message)

def check(e,g,audit,target):
    require(datetime.date.fromisoformat(target).weekday()==4,'Expected Friday')
    require(e['date']==e['mustListen']['date']==audit['targetDate']==target,'Wrong edition date')
    require(audit['date'] in (target,datetime.datetime.now(ZoneInfo('Europe/Oslo')).date().isoformat()),'Wrong audit date')
    require(set(g)==GENRES,'Expected nine public genres')
    albums=e['mustListen']['albums']
    singles=e['mustListen']['singles']
    require(1<=len(albums)<=5 and 1<=len(singles)<=5,'Incomplete homepage')
    require(audit['selected']==len(singles) and audit['selectedReleases']==[
        dict(artist=r[0],title=r[1],releaseDate=r[5]['releaseDate'],artwork=r[4]) for r in singles
    ],'Singles audit mismatch')
    first=str(datetime.date.fromisoformat(target)-datetime.timedelta(days=6))
    def signature(r):
        require(all(rowkey(r)) and r[4].startswith('https://') and first<=r[5]['releaseDate']<=target,'Invalid release')
        return rowkey(r),r[4]
    sections=e['sections']
    require(len(sections)==len(GENRES),'Missing or duplicate sections')
    by_title={s['title']:s for s in sections}
    rows=[]
    for genre,parts in g.items():
        require(len(parts)==1,'Expected one album section per genre')
        part=parts[0]
        section=by_title[genre+' · Ukens album']
        require(part['date']==section['date']==target and len(part['items'])<=5,'Wrong genre date or count')
        require(list(map(signature,part['items']))==list(map(signature,section['items'])),'Genre mismatch')
        rows.extend(part['items'])
    for group in (rows,albums,singles):
        require(len(set(map(rowkey,group)))==len(group),'Duplicate release')
    require(set(map(signature,albums))<=set(map(signature,rows)),'Homepage album missing from genres')
    require(all(r[5]['releaseDate']==target for r in singles),'Singles must be released on Friday')
    list(map(signature,singles))
    return rows,albums,singles

def load_bundle(root,target):
    data=tuple(read(Path(root)/p) for p in FILES)
    check(*data,target)
    return data

def main():
    target=os.environ['SLIPP_RELEASE_DATE']
    e,g,audit=map(read,FILES)
    g.pop('Norsk musikk',None)
    e['sections']=[s for s in e['sections'] if not s['title'].startswith('Norsk musikk')]
    rows,albums,singles=check(e,g,audit,target)
    from album_quality import Quality
    quality=Quality.load(target)
    require(e['mustListen'].get('albumFilter')==1 and all(quality.accept(r) for r in rows+albums),'Unqualified album')
    # The catalog collectors already verify image responses. Only preserve explicitly
    # verified, exact artist/title editorial entries; malformed reviews cannot block publication.
    prior={}
    dates={rowkey(r):r[5]['releaseDate'] for r in rows+albums+singles}
    single_keys=set(map(rowkey,singles))
    for p in ('editorial/album-reviews.json','editorial/verified-releases.json'):
        for x in optional(p):
            try:
                k=key(x['artist'],x['title'])
                for a in x.get('articles',[]):
                    if isinstance(a,dict) and a.get('verified') is True and a.get('kind','review')=='review' and str(a.get('url','')).startswith('https://') and a.get('published') and a.get('title'):
                        prior.setdefault(k,{})[a['url']]=a
            except Exception:
                continue
    unique={rowkey(r):r for r in rows+albums+singles}
    reviews=[dict(artist=r[0],title=r[1],articles=list(prior.get(k,{}).values())) for k,r in unique.items()]
    # Strip unverified inline reviews to avoid displaying optional, unvalidated data.
    for r in rows+albums+singles:
        r[5]['articles']=list(prior.get(rowkey(r),{}).values())
    for s in e.get('sections',[]):
        for r in s.get('items',[]):
            r[5]['articles']=list(prior.get(rowkey(r),{}).values())
    for path,data in [('edition.json',e),('genres.json',g),('editorial/album-reviews.json',dict(updated=datetime.datetime.now(datetime.timezone.utc).isoformat(),releases=reviews))]:
        Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    print('Validated',len(rows),'genre albums,',len(albums),'homepage albums,',len(singles),'singles')

if __name__=='__main__':main()
