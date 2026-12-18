"""Match editorial reviews against the edition, independent of chart/API availability."""
import datetime as dt
import html,json,re,unicodedata
from pathlib import Path
from urllib.parse import urlsplit,unquote
from zoneinfo import ZoneInfo

def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',s.casefold()) if c.isalnum())

def key(a,b):return norm(a),norm(b)

def album_feed(source,title,url,tags):
    """Only recognise music-specific sections, never a general Reviews tag alone."""
    labels={v.strip().casefold() for v in tags if isinstance(v,str)}
    if labels & {'live','interview','previews','premiere','ep','singles','live reviews','lists'}:return False
    if source=='rapreviews.com':
        return {'review','lp'}<=labels and ' :: ' in title
    if source=='londonjazznews.com':
        return {'albums','reviews'}<=labels and urlsplit(url).hostname=='ukjazznews.com'
    if source=='clashmusic.com':
        return 'reviews' in labels and urlsplit(url).path.startswith('/reviews/') and ' – ' in title
    if source=='reflectionsofdarkness.com':
        return title.casefold().startswith('cd review:')
    return source=='idieyoudie.com' and 'reviews' in labels and ', ' in title

def extract(a):
    t=html.unescape(a['title']).strip()
    if a['sourceId']=='rapreviews.com' and t.count(' :: ')==1:
        return tuple(t.split(' :: '))
    if a['sourceId']=='nme.com':
        m=re.fullmatch(r'(.+?)\s+[–—-]\s+[‘“](.+)[’”]\s+review: .+',t,re.I)
        if m:return m.groups()
    t=re.sub(r'^(?:(?:album|track|single|record|cd|song) )?(?:premiere|review)\s*[:–—-]\s*','',t,flags=re.I)
    t=re.sub(r'\s+(?:album |track |single )?review$','',t,flags=re.I)
    if a['sourceId']=='nodepression.com':
        # Accept possessive headlines with a single quoted record, never free substring matches.
        m=re.fullmatch(r"([^:–—]+?)[’']s\s+[‘'“]([^’”‘“]+?)[’'”](?:\s+[^‘“]+)?",t)
        if m and not re.search(r"\s(?:on|with|from|by|at)\s",m[1],re.I):return m.groups()
        if m:return None
    if a['sourceId']=='pitchfork.com':
        slug=unquote(urlsplit(a['url']).path.strip('/').split('/')[-1])
        for m in re.finditer('-',slug):
            if norm(slug[m.end():])==norm(t):return slug[:m.start()].replace('-',' '),t
    m=re.fullmatch(r'(.+?)(?:[’\x27]s|,)\s+[“"‘\x27](.+)[”"’\x27]',t)
    if m:return m.groups()
    if a['sourceId']=='londonjazznews.com':
        quoted=re.fullmatch(r"(.+?)\s*[-–—]\s*[‘“](.+)[’”]",t)
        if quoted:return quoted.groups()
    pair=re.split(r'\s+[~–—-]\s+|:\s+',t,maxsplit=1)
    if len(pair)==2:return tuple(x.strip(' “”,‘’"\x27') for x in pair)

def source_ok(a,allowed):
    try:
        u=urlsplit(a['url'])
        return (a.get('kind')=='review' and a.get('sourceType')=='editorial'
                and a['sourceId'] in allowed and u.scheme=='https' and not u.username
                and (u.hostname.removeprefix('www.')==a['sourceId'] or
                     (a['sourceId']=='londonjazznews.com' and u.hostname=='ukjazznews.com') or
                     (a['sourceId']=='nodepression.com' and u.hostname=='nodepression.org')) and len(u.path)>1
                and bool(a['title']) and bool(a['source']) and bool(a['published'])
                and not re.search(r'\b(?:premiere|interview|live review|concert review|top ten|best of|festival)\b',a['title'],re.I))
    except (ValueError,TypeError,KeyError,AttributeError):return False

def match(a,allowed,date,fmt):
    if not source_ok(a,allowed):return
    try:
        pub=dt.date.fromisoformat(a['published'][:10])
        if not -30<=(pub-dt.date.fromisoformat(date)).days<=30 or pub>dt.datetime.now(ZoneInfo('Europe/Oslo')).date():return
        signal=(a['title']+' '+urlsplit(a['url']).path+' '+' '.join(a.get('tags',[]))).lower()
        if re.search(r'\bep[ -]reviews?\b',signal):return
        if fmt=='album' and re.search(r'track[ -]review|single[ -]review|/reviews/tracks/',signal):return
        if fmt!='album' and album_feed(a['sourceId'],a['title'],a['url'],a.get('tags',[])):return
        if fmt!='album' and re.search(r'album[ -]review|cd[ -]review|/reviews/albums/|album-of-the-day',signal):return
        pair=extract(a)
        if pair and all(map(norm,pair)):return key(*pair)
    except (TypeError,ValueError,KeyError):return

def read(p):return json.loads(Path(p).read_text())
def optional(p,field):
    try:return read('editorial/'+p+'.json')[field]
    except (OSError,ValueError,KeyError):return []

def save(p,d):
    path=Path('editorial/'+p+'.json')
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
    tmp.replace(path)

def main():
    e=read('edition.json')
    genres=read('genres.json')
    allowed={s['id'] for s in read('sources.json')['sources'] if s.get('type')=='editorial'}
    feed=optional('articles','articles')
    releases={}
    for genre,sections in genres.items():
        for section in sections:
            for r in section['items']:releases[key(*r[:2])]=(r,'album',genre)
    for r in e['mustListen']['singles']:
        k=key(*r[:2])
        if k in releases:raise ValueError('Ambiguous album and single')
        releases[k]=(r,'single','Singler')
    linked={k:{} for k in releases}
    for source in ('album-reviews','review-links'):
        for x in optional(source,'releases'):
            k=key(x['artist'],x['title'])
            if k not in releases:continue
            r,fmt,_=releases[k]
            if x.get('releaseDate',e['date'])!=r[5]['releaseDate'] or x.get('format',fmt)!=fmt:continue
            for a in x['articles']:
                if a.get('verified') is not True or not source_ok(a,allowed):continue
                if source=='review-links' and (a.get('verification')!='editorial-page-checked' or
                    a['sourceId']=='inverted-audio.com' or not x.get('releaseDate') or not x.get('format')):continue
                dt.date.fromisoformat(a['published'][:10])
                linked[k][a['url']]=a
    for a in feed:
        if not isinstance(a,dict):continue
        if a.get('kind')=='other' and album_feed(a.get('sourceId'),a.get('title',''),a.get('url',''),a.get('tags') or []):
            a=dict(a,kind='review')
        if a.get('kind')!='review':continue
        for fmt in ('album','single'):
            k=match(a,allowed,e['date'],fmt)
            if k in releases and releases[k][1]==fmt and match(a,allowed,releases[k][0][5]['releaseDate'],fmt)==k:
                item={p:a[p] for p in ('title','source','sourceId','sourceType','url','published','kind')}
                linked[k].setdefault(a['url'],dict(item,verified=True,verification='editorial-feed-match'))
    out=[]
    counts={g:{'total':0,'matched':0} for g in [*genres,'Singler']}
    for k,(r,fmt,genre) in releases.items():
        counts[genre]['total']+=1
        counts[genre]['matched']+=bool(linked[k])
        out.append(dict(artist=r[0],title=r[1],format=fmt,releaseDate=r[5]['releaseDate'],
                        articles=list(linked[k].values())))
    db=dict(date=e['date'],coverage=counts,releases=out)
    print(json.dumps(counts,ensure_ascii=False))
    if Path('editorial/album-reviews.json').exists():
        prev=read('editorial/album-reviews.json')
        prev.pop('updated',None)
        if prev==db:return
    save('album-reviews',dict(updated=dt.datetime.now(dt.timezone.utc).isoformat(),**db))

if __name__=='__main__':main()
