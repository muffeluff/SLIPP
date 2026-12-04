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

e=read('edition.json')
g=read('genres.json')
audit=read('singles-audit.json')
today=datetime.datetime.now(ZoneInfo('Europe/Oslo')).date().isoformat()
target=os.environ['SLIPP_RELEASE_DATE']
assert datetime.date.fromisoformat(target).weekday()==4
assert e['date']==target and audit['targetDate']==target and audit['date'] in (today,target)
assert set(g)==GENRES, 'Expected nine public genres'
albums=e['mustListen']['albums']
singles=e['mustListen']['singles']
assert 1<=len(albums)<=5 and 1<=len(singles)<=5
assert audit['selected']==len(singles)
assert audit['selectedReleases']==[dict(artist=r[0],title=r[1],releaseDate=r[5]['releaseDate'],artwork=r[4]) for r in singles], 'Singles audit mismatch'
assert all(len(s['items'])<=5 and s['date']==target for sections in g.values() for s in sections)
assert all(sum(len(s['items']) for s in sections)<=5 for sections in g.values())
rows=[r for sections in g.values() for s in sections for r in s['items']]
assert len({rowkey(r) for r in rows})==len(rows), 'Duplicate genre albums'
for group in (albums,singles):
    assert len({rowkey(r) for r in group})==len(group)
for r in rows+albums+singles:
    assert r[4].startswith('https://') and r[5]['releaseDate']==target, 'Invalid artwork or release date'
# The catalog collectors already verify image responses. Only preserve explicitly
# verified, exact artist/title editorial entries; malformed reviews cannot block publication.
prior={}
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
