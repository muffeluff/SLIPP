import json,requests,re,datetime,concurrent.futures,os
from zoneinfo import ZoneInfo
from pathlib import Path
def read(p):return json.loads(Path(p).read_text())
def write(p,d):
    Path(p).parent.mkdir(parents=True,exist_ok=True)
    Path(p).write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
today=datetime.datetime.now(ZoneInfo('Europe/Oslo')).date()
target=os.environ.get('SLIPP_RELEASE_DATE',str(today))
date=target
start=target
pop=read('album-popularity.json')
old=read('edition.json')
oldg=read('genres.json')
archive=read('archive/index.json')
headers={'User-Agent':'SLIPP music catalog verification/1.0'}
def get(url,**kw):return requests.get(url,headers=headers,timeout=15,**kw)
def norm(s):return ''.join(c for c in s.casefold() if c.isalnum())
def excluded(title):
    return bool(re.search(r'\b(deluxe|edition|collection|compilation|remaster\w*|anniversary|greatest hits|archives?|demos?|live|concert|essentials|reissue|re-recorded)\b',title,re.I))
def check(a):
    if excluded(a['title']):return
    if re.search(r'\b(deluxe|edition|collection|compilation|remaster\w*|anniversary|single|EP|greatest hits|christmas|self covers)\b',a['title'],re.I) or a['artist']=='Various Artists':return
    for country in dict.fromkeys([s['country'] for s in a['signals']]+['us']):
        try:
            res=get('https://itunes.apple.com/lookup',params={'id':a['catalogId'],'country':country,'entity':'album'}).json()
            for x in res.get('results',[]):
                if x.get('collectionType')!='Album' or norm(x.get('artistName',''))!=norm(a['artist']) or norm(x.get('collectionName',''))!=norm(a['title']):continue
                if x.get('trackCount',0)<7:continue
                rd=x.get('releaseDate','')[:10]
                if not start<=rd<=target:continue
                art=x.get('artworkUrl100','')
                if not art:continue
                im=get(art,stream=True)
                ok=im.ok and im.headers.get('Content-Type','').startswith('image/')
                im.close()
                if not ok:continue
                return (a,x,rd,art)
        except Exception as exc:print('Apple lookup',a['catalogId'],country,type(exc).__name__)
    print('No verified Apple match:',a['artist'],a['title'])
def diagnose(a):
    try:
        r=get(a['url'])
        return dict(url=a['url'],status=r.status_code,finalUrl=r.url,contentType=r.headers.get('Content-Type'),bytes=len(r.content),titlePresent=norm(a['title']) in norm(r.text),preview=re.sub(r'\s+',' ',r.text[:500]))
    except Exception as e:return dict(url=a['url'],error=str(e))
try:
    candidates=read('editorial/candidates.json')['articles']
except Exception as exc:
    print('Optional editorial candidates unavailable:',exc)
    candidates=[]
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    diagnostics=list(pool.map(diagnose,candidates[:30]))
write('editorial/article-access-audit.json',dict(date=date,results=diagnostics))
# Merge independent catalog and editorial signals before selecting each genre.
try: articles=read('editorial/articles.json')['articles']
except Exception: articles=[]
def coverage(artist,title):
    if norm(artist)==norm(title) or len(norm(title))<4:return []
    return [dict(source=x.get('source',x.get('sourceId','')),title=x['title'],url=x['url'],published=x['published'],kind=x.get('kind'),verified=True,verification='editorial-feed-match') for x in articles if x.get('kind') in ('review','news','feature','interview') and x.get('published') and x.get('url','').startswith('https://') and norm(artist) in norm(x.get('title','')) and norm(title) in norm(x.get('title',''))]
def ranking(row,score,visibility):
    a=row[5]['articles']
    reviews=len({x['source'] for x in a if x['kind']=='review'})
    mentions=len({x['source'] for x in a if x['kind']!='review'})
    age=(datetime.date.fromisoformat(target)-datetime.date.fromisoformat(row[5]['releaseDate'])).days
    parts=dict(charts=40*min(score/1200,1),spotify=25*min(visibility/8,1),editorial=25*min((reviews+0.5*mentions)/3,1),freshness=10*(7-age)/7)
    row[5]['ranking']=parts
    return sum(parts.values())
def genre_of(s):
    for g,p in [('Metal','metal'),('Hip-hop','hip.hop|rap'),('Elektronisk','electronic|dance|house|techno|ambient'),('Country','country|americana|bluegrass'),('Jazz','jazz'),('Indie','alternative|indie'),('Rock','rock'),('R&B',r'r&b|rnb|rhythm and blues|soul'),('Pop','pop')]:
        if re.search(p,s,re.I):return g
    return None
import time
blocked=set()
def catalog(url,params):
    host=url.split('/')[2]
    if host in blocked:return {}
    for delay in (2,5,12):
        time.sleep(delay)
        try:
            r=get(url,params=params)
            if r.ok:return r.json()
            print(host,'HTTP',r.status_code)
            if r.status_code in (403,429):
                blocked.add(host)
                break
            if r.status_code<500:break
        except (requests.RequestException,ValueError) as exc:
            print(host,type(exc).__name__)
    return {}

def resolve_genre(e):
    artist,title=e['artist'],e['title']
    def matches(a,t,rd):
        return norm(a)==norm(artist) and norm(t)==norm(title) and rd[:10]==target
    term=artist+' '+title
    for market in dict.fromkeys(['US']+sorted(e['markets'])[:2]+['GB']):
        data=catalog('https://itunes.apple.com/search',dict(term=term,entity='album',country=market,limit=25))
        for x in data.get('results',[]):
            if matches(x.get('artistName') or '',x.get('collectionName') or '',x.get('releaseDate') or '') and genre_of(x.get('primaryGenreName') or ''):
                return x['primaryGenreName'],'iTunes '+market
    data=catalog('https://api.deezer.com/search/album',dict(q=term,limit=15))
    for x in data.get('data',[]):
        if norm(x.get('title') or '')!=norm(title) or norm((x.get('artist') or {}).get('name') or '')!=norm(artist):continue
        if not str(x.get('id')).isdigit():continue
        album=catalog('https://api.deezer.com/album/'+str(x['id']),{})
        if album.get('record_type')!='album' or (album.get('nb_tracks') or 0)<7:continue
        if not matches((album.get('artist') or {}).get('name') or '',album.get('title') or '',album.get('release_date') or ''):continue
        for g in (album.get('genres') or {}).get('data',[]):
            if genre_of(g.get('name') or ''):return g['name'],'Deezer '+str(x['id'])
    return '','no exact genre match'

def spotify():
    cid=os.getenv('SPOTIFY_CLIENT_ID');secret=os.getenv('SPOTIFY_CLIENT_SECRET')
    if not cid or not secret:return {}
    t=requests.post('https://accounts.spotify.com/api/token',auth=(cid,secret),data={'grant_type':'client_credentials'},timeout=20)
    t.raise_for_status()
    session=requests.Session();session.headers['Authorization']='Bearer '+t.json()['access_token']
    import time
    found={}
    limited=False
    for market in ['US','GB','NO','DE','SE','FR','CA','AU']:
        for offset in [0,10,20]:
            time.sleep(2)
            try:res=session.get('https://api.spotify.com/v1/search',params=dict(q='tag:new year:'+target[:4],type='album',market=market,limit=10,offset=offset),timeout=20)
            except requests.RequestException as exc:
                print('Spotify search',market,type(exc).__name__)
                continue
            if res.status_code==429:
                print('Spotify rate limit; verifying collected albums')
                limited=True
                break
            if not res.ok:continue
            for a in (res.json().get('albums') or {}).get('items',[]):
                if not a or a.get('album_type')!='album' or a.get('total_tracks',0)<7 or a.get('release_date_precision')!='day' or not start<=a.get('release_date','')<=target:continue
                artist=', '.join(x['name'] for x in a['artists']);title=a['name']
                if re.search(r'\b(single|EP|christmas|self covers)\b',title,re.I) or excluded(title) or artist=='Various Artists' or re.search(r'\b(deluxe|edition|collection|compilation|remaster\w*|anniversary|greatest hits)\b',title,re.I):continue
                k=norm(artist)+'|'+norm(title)
                e=found.setdefault(k,dict(album=a,markets=set(),artist=artist,title=title))
                e['markets'].add(market)
        if limited:break
    return found
try: sp=spotify()
except Exception as exc:
    print('Spotify discovery unavailable:',type(exc).__name__);sp={}
print('Spotify album candidates:',len(sp),'window:',start,target)
for entry in sp.values():
    try:
        entry['genre'],entry['genreSource']=resolve_genre(entry)
        print('Genre lookup:',entry['artist'],entry['title'],entry['genre'],entry['genreSource'])
    except Exception as exc:
        print('Genre lookup failed:',entry['artist'],entry['title'],type(exc).__name__)
genres={}
seen=set()
seen_ids=set()
seen_titles=set()
def duplicate(row):
    title=norm(row[1]);artist=norm(row[0])
    # Cross-script localized artist names with identical titles are conservatively merged.
    return any(t==title and (a==artist or (a.isascii()!=artist.isascii())) for a,t in seen_titles) or bool(row[5].get('catalogId') and row[5]['catalogId'] in seen_ids)
ranked=[]
for genre in ['Indie','Rock','Pop','Hip-hop','Country','Jazz','Metal','Elektronisk','R&B']:
    items=[]
    print(genre,'Friday chart candidates:',sum(a.get('releaseDate')==target for a in pop['genres'].get(genre,[])))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(check,[a for a in pop['genres'].get(genre,[]) if not a.get('releaseDate') or start<=a['releaseDate']<=target][:60]))
    for result in results:
        if not result:continue
        a,x,rd,art=result
        key=norm(a['artist'])+'|'+norm(a['title'])
        if key in seen:continue
        primary=x.get('primaryGenreName','')
        if genre=='Rock' and re.search('metal',primary,re.I):continue
        if genre=='Elektronisk' and not re.search('electronic|dance|house|techno|ambient',primary,re.I):continue
        row=[a['artist'],a['title'],primary or genre,'',art,dict(releaseDate=rd,label='Populært nå',articles=[],signals=a['signals'],catalogUrl=x.get('collectionViewUrl',''),catalogId=str(a['catalogId']))]
        row[5]['articles']=coverage(*row[:2])
        entry=sp.get(key)
        if entry:
            row[5]['spotifyUrl']=entry['album'].get('external_urls',{}).get('spotify','')
        items.append((ranking(row,a['score'],len(entry['markets']) if entry else 0),row))
    # Require independent catalog or editorial genre evidence.
    for k,entry in sp.items():
        if k in seen or any(norm(r[0])+'|'+norm(r[1])==k for _,r in items):continue
        a=entry['album'];artist=entry['artist'];title=entry['title']
        matched=coverage(artist,title)
        source_urls={x['url'] for x in matched}
        if genre_of(entry.get('genre',''))!=genre and not any(x.get('url') in source_urls and genre.casefold() in [str(g).casefold() for g in x.get('genres',[])] for x in articles):continue
        art=(a.get('images') or [{}])[0].get('url','')
        if not art.startswith('https://'):
            print('Missing artwork:',artist,title)
            continue
        try:
            im=get(art,stream=True);ok=im.ok and im.headers.get('Content-Type','').startswith('image/');im.close()
            if not ok:
                print('Invalid artwork:',artist,title,im.status_code)
                continue
        except Exception as exc:
            print('Artwork unavailable:',artist,title,type(exc).__name__)
            continue
        row=[artist,title,genre,'',art,dict(releaseDate=a['release_date'],articles=matched,signals=[],spotifyUrl=a.get('external_urls',{}).get('spotify',''),verification='Spotify',genreSource=entry.get('genreSource') if genre_of(entry.get('genre',''))==genre else 'editorial')]
        items.append((ranking(row,0,len(entry['markets'])),row))
    selected=[]
    for score,row in sorted(items,key=lambda x:x[0],reverse=True):
        if duplicate(row):continue
        seen_titles.add((norm(row[0]),norm(row[1])))
        if row[5].get('catalogId'):seen_ids.add(row[5]['catalogId'])
        seen.add(norm(row[0])+'|'+norm(row[1]));ranked.append((score,row));selected.append(row)
        if len(selected)==5:break
    items=selected
    genres[genre]=[dict(source='SLIPP',title='Ukens album',date=date,items=items)]
# Norway is a cross-genre category: market presence alone is not nationality.
import time
from functools import lru_cache
@lru_cache(maxsize=100)
def norwegian(artist):
    time.sleep(2)
    try:
        query='artist:"'+artist.replace('"','')+'" AND country:NO'
        res=requests.get('https://musicbrainz.org/ws/2/artist',params={'query':query,'fmt':'json','limit':10},headers={'User-Agent':'SLIPP/1.0 (https://slipp.info)'},timeout=15)
        if not res.ok:return False
        return any(norm(a.get('name',''))==norm(artist) and a.get('country')=='NO' and int(a.get('score',0))>=90 for a in res.json().get('artists',[]))
    except Exception:return False
norway_items=[]
for a in pop['genres'].get('Norsk musikk',[])[:40]:
    result=check(a)
    if not result:continue
    a,x,rd,art=result
    if not norwegian(a['artist']):continue
    row=[a['artist'],a['title'],x.get('primaryGenreName',''),'',
         art,dict(releaseDate=rd,articles=coverage(a['artist'],a['title']),signals=a['signals'],catalogUrl=x.get('collectionViewUrl',''),catalogId=str(a['catalogId']),artistCountry='NO')]
    entry=sp.get(norm(row[0])+'|'+norm(row[1]))
    if entry:row[5]['spotifyUrl']=entry['album'].get('external_urls',{}).get('spotify','')
    norway_items.append((ranking(row,a['score'],len(entry['markets']) if entry else 0),row))
for score,row in ranked:
    if norwegian(row[0]):norway_items.append((score,row))
unique={}
for score,row in sorted(norway_items,key=lambda x:-x[0]):
    unique.setdefault((norm(row[0]),norm(row[1])),row)
genres['Norsk musikk']=[dict(source='SLIPP',title='Ukens album',date=date,items=list(unique.values())[:5])]
genres={g:genres[g] for g in ['Indie','Norsk musikk','R&B','Rock','Country','Pop','Hip-hop','Jazz','Elektronisk','Metal']}
# Targeted discovery for underfilled categories, independent of chart placement.
def mb_search(entity,query,limit=40):
    for delay in (2,5,12):
        time.sleep(delay)
        try:
            res=requests.get('https://musicbrainz.org/ws/2/'+entity,params={'query':query,'fmt':'json','limit':limit},headers={'User-Agent':'SLIPP/1.0 (https://slipp.info)'},timeout=20)
            if res.ok:return res.json()
            print('MusicBrainz discovery HTTP',res.status_code)
            if res.status_code<500:break
        except Exception as exc:print('MusicBrainz discovery',type(exc).__name__)
    return {}
def targeted(genre,existing):
    date_query=' AND firstreleasedate:['+start+' TO '+target+']'
    if genre=='Country':
        groups=mb_search('release-group','primarytype:album AND (tag:country OR tag:americana OR tag:bluegrass)'+date_query).get('release-groups',[])
    else:
        releases=mb_search('release','country:NO AND primarytype:album AND status:official AND date:['+start+' TO '+target+']',100).get('releases',[])
        groups=[]
        for rel in releases:
            group=rel.get('release-group',{})
            if group.get('primary-type')!='Album':continue
            groups.append(dict(group,**{'artist-credit':rel.get('artist-credit',[]),'title':group.get('title') or rel.get('title'),'first-release-date':group.get('first-release-date','')}))
    found=[];keys={(norm(r[0]),norm(r[1])) for r in existing}
    checked=set()
    for group in groups[:40]:
        if group.get('secondary-types') or group.get('primary-type')!='Album':continue
        title=group.get('title','')
        artist=''.join(x.get('name',x.get('artist',{}).get('name',''))+x.get('joinphrase','') for x in group.get('artist-credit',[]))
        k=(norm(artist),norm(title))
        if not all(k) or k in keys or k in checked or excluded(title):continue
        checked.add(k)
        if genre=='Norsk musikk' and not norwegian(artist):continue
        try:
            time.sleep(2)
            res=get('https://itunes.apple.com/search',params=dict(term=artist+' '+title,entity='album',country='NO' if genre=='Norsk musikk' else 'US',limit=15))
            if res.status_code in (403,429):break
            for x in res.json().get('results',[]):
                if (norm(x.get('artistName','')),norm(x.get('collectionName','')))!=k or x.get('trackCount',0)<7:continue
                rd=x.get('releaseDate','')[:10]
                if not start<=rd<=target:continue
                first=group.get('first-release-date','')
                if first and not start<=first<=target:continue
                primary=x.get('primaryGenreName','')
                if genre=='Country' and genre_of(primary)!='Country':continue
                art=x.get('artworkUrl100','')
                if not art:continue
                im=get(art,stream=True);ok=im.ok and im.headers.get('Content-Type','').startswith('image/');im.close()
                if not ok:continue
                row=[artist,title,primary,'',art,dict(releaseDate=rd,articles=coverage(artist,title),signals=[],catalogId=str(x.get('collectionId','')),catalogUrl=x.get('collectionViewUrl',''),verification='MusicBrainz and iTunes')]
                entry=sp.get(norm(artist)+'|'+norm(title))
                if entry:row[5]['spotifyUrl']=entry['album'].get('external_urls',{}).get('spotify','')
                if genre=='Country' and duplicate(row):continue
                found.append((ranking(row,0,len(entry['markets']) if entry else 0),row))
                break
        except Exception:continue
    print('Targeted discovery',genre,'checked',len(checked),'verified',len(found))
    return sorted(found,key=lambda x:-x[0])
for genre in ['Country','Norsk musikk']:
    items=genres[genre][0]['items']
    if len(items)>=5:continue
    for score,row in targeted(genre,items):
        if len(items)>=5:break
        if genre=='Country':
            if duplicate(row):continue
            seen_titles.add((norm(row[0]),norm(row[1])))
            if row[5].get('catalogId'):seen_ids.add(row[5]['catalogId'])
            ranked.append((score,row))
        items.append(row)
# Editorial discovery: use permitted feed metadata and manually verified release-list seeds.
def editorial_discovery(genre,existing):
    seeds=[]
    try:
        data=read('editorial/album-discovery.json')
        if data.get('targetDate')==target:
            seeds.extend(x for x in data.get('items',[]) if x.get('genre')==genre and x.get('url','').startswith('https://'))
    except Exception:pass
    for x in articles:
        if x.get('sourceId')=='inverted-audio.com':continue
        if not x.get('published') or not start<=x['published'][:10]<=target:continue
        if genre not in x.get('genres',[]) and not (genre=='Norsk musikk' and re.search(r'norwegian|norsk',x.get('title',''),re.I)):continue
        if x.get('kind') not in ('review','recommendation','premiere'):continue
        title=re.sub(r'^(album review|review|album of the day)\s*:\s*','',x.get('title',''),flags=re.I)
        parts=re.split(r'\s+[–—~]\s+|\s+-\s+|:\s+',title,maxsplit=1)
        if len(parts)==2:seeds.append(dict(artist=parts[0],title=parts[1].strip('“”"'),url=x['url']))
    found=[];checked=set();existing_keys={(norm(r[0]),norm(r[1])) for r in existing}
    for seed in seeds[:40]:
        artist=seed.get('artist','');title=seed.get('title','');k=(norm(artist),norm(title))
        if not all(k) or k in checked or k in existing_keys or excluded(title):continue
        checked.add(k)
        if genre=='Norsk musikk' and not norwegian(artist):continue
        try:
            time.sleep(2)
            res=get('https://itunes.apple.com/search',params=dict(term=artist+' '+title,entity='album',country='NO' if genre=='Norsk musikk' else 'US',limit=15))
            if res.status_code in (403,429):break
            for x in res.json().get('results',[]):
                if (norm(x.get('artistName','')),norm(x.get('collectionName','')))!=k or x.get('trackCount',0)<7:continue
                rd=x.get('releaseDate','')[:10];primary=x.get('primaryGenreName','')
                if not start<=rd<=target or (genre!='Norsk musikk' and genre_of(primary)!=genre):continue
                art=x.get('artworkUrl100','')
                if not art:continue
                im=get(art,stream=True);ok=im.ok and im.headers.get('Content-Type','').startswith('image/');im.close()
                if not ok:continue
                row=[artist,title,primary,'',art,dict(releaseDate=rd,articles=coverage(artist,title),signals=[],catalogId=str(x.get('collectionId','')),catalogUrl=x.get('collectionViewUrl',''),discoveryUrl=seed['url'])]
                entry=sp.get(norm(artist)+'|'+norm(title))
                if entry:row[5]['spotifyUrl']=entry['album'].get('external_urls',{}).get('spotify','')
                found.append((ranking(row,0,len(entry['markets']) if entry else 0),row));break
        except Exception:continue
    print('Editorial discovery',genre,'seeds',len(seeds),'checked',len(checked),'verified',len(found))
    return sorted(found,key=lambda x:-x[0])
for genre in genres:
    items=genres[genre][0]['items']
    if len(items)>=5:continue
    for score,row in editorial_discovery(genre,items):
        if len(items)>=5:break
        if genre!='Norsk musikk':
            if duplicate(row):continue
            seen_titles.add((norm(row[0]),norm(row[1])))
            if row[5].get('catalogId'):seen_ids.add(row[5]['catalogId'])
            ranked.append((score,row))
        items.append(row)
if not ranked:raise RuntimeError('No verified catalog results; existing edition preserved')
stamp=old['date']
ep='archive/'+stamp+'-pretest.json'
gp='archive/'+stamp+'-pretest-genres.json'
if not Path(ep).exists():
    write(ep,old);write(gp,oldg)
    if not any(a['date']==stamp for a in archive):archive.append(dict(date=stamp,edition=ep,genres=gp))
    write('archive/index.json',archive)
new=dict(date=date,sections=[dict(s[0],title=g+' · Ukens album') for g,s in genres.items()],mustListen=dict(date=date,method='Ukens nye album: redaksjonell omtale, iTunes og Spotify',albums=[r for _,r in sorted(ranked,key=lambda x:x[0],reverse=True)[:5]],singles=old.get('mustListen',{}).get('singles',[])))
write('genres.json',genres);write('edition.json',new)
print({g:len(s[0]['items']) for g,s in genres.items()})