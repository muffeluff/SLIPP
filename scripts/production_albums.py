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
from ranking import Board,start as window_start,order,WEIGHTS
board=Board(target,'album')
start=window_start(target)
pop=read('album-popularity.json')
old=read('edition.json')
oldg=read('genres.json')
archive=read('archive/index.json')
headers={'User-Agent':'SLIPP music catalog verification/1.0'}
def get(url,**kw):return requests.get(url,headers=headers,timeout=15,**kw)
def norm(s):return ''.join(c for c in s.casefold() if c.isalnum())
def excluded(title):
    return bool(re.search(r'\b(single|EP|deluxe|edition|collection|compilation|remaster\w*|anniversary|greatest hits|archives?|demos?|live|concert|essentials|reissue|re-recorded)\b',title,re.I))
# Batch lookup by storefront. Preserve separate editions and local availability.
import time
lookup={}
def preload():
    countries={}
    for genre,rows in pop['genres'].items():
        if genre=='Norsk musikk':continue
        for a in rows[:60]:
            if not a.get('catalogId') or not start<=a.get('releaseDate','')<=target or excluded(a['title']):continue
            countries.setdefault(a['signals'][0]['country'],set()).add(str(a['catalogId']))
    for country,ids in countries.items():
        ids=sorted(ids)
        for i in range(0,len(ids),25):
            batch=ids[i:i+25]
            try:
                time.sleep(3.2)
                res=get('https://itunes.apple.com/lookup',params={'id':','.join(batch),'country':country})
                if res.status_code in (403,429):
                    print('Apple batch HTTP',res.status_code)
                    return
                res.raise_for_status()
                for x in res.json()['results']:
                    if x.get('collectionType')=='Album':lookup[str(x['collectionId'])]=x
            except Exception as exc:print('Batch unavailable',country,type(exc).__name__)
    print('Apple verified metadata:',len(lookup))
preload()
def check(a):
    if excluded(a['title']):return
    if re.search(r'\b(deluxe|edition|collection|compilation|remaster\w*|anniversary|single|EP|greatest hits|christmas|self covers)\b',a['title'],re.I) or a['artist']=='Various Artists':return
    x=lookup.get(str(a['catalogId']))
    if not x or norm(x.get('artistName',''))!=norm(a['artist']) or norm(x.get('collectionName',''))!=norm(a['title']):return
    rd=x.get('releaseDate','')[:10]
    art=x.get('artworkUrl100','')
    if x.get('trackCount',0)<7 or not start<=rd<=target or not art.startswith('https://'):return
    try:
        with get(art,stream=True) as im:
            if im.ok and im.headers.get('Content-Type','').startswith('image/'):return a,x,rd,art
    except requests.RequestException:pass
# Merge independent catalog and editorial signals before selecting each genre.
try: articles=read('editorial/articles.json')['articles']
except Exception: articles=[]
def coverage(artist,title):
    if norm(artist)==norm(title) or len(norm(title))<4:return []
    return [dict(source=x.get('source',x.get('sourceId','')),title=x['title'],url=x['url'],published=x['published'],kind=x.get('kind'),verified=True,verification='editorial-feed-match') for x in articles if x.get('kind') in ('review','news','feature','interview') and x.get('published') and x.get('url','').startswith('https://') and norm(artist) in norm(x.get('title','')) and norm(title) in norm(x.get('title',''))]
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
        return norm(a)==norm(artist) and norm(t)==norm(title) and rd[:10]==e['album']['release_date']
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
    print(genre,'Weekly chart candidates:',sum(start<=a.get('releaseDate','')<=target for a in pop['genres'].get(genre,[])))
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
        items.append((board.rank(row),row))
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
        items.append((board.rank(row),row))
    selected=[]
    for score,row in sorted(items,key=lambda x:order(x[1])):
        if duplicate(row):continue
        seen_titles.add((norm(row[0]),norm(row[1])))
        if row[5].get('catalogId'):seen_ids.add(row[5]['catalogId'])
        seen.add(norm(row[0])+'|'+norm(row[1]));ranked.append((score,row));selected.append(row)
        if len(selected)==5:break
    items=selected
    genres[genre]=[dict(source='SLIPP',title='Ukens album',date=date,items=items)]
genres={g:genres[g] for g in ['Indie','R&B','Rock','Country','Pop','Hip-hop','Jazz','Elektronisk','Metal']}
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
                found.append((board.rank(row),row))
                break
        except Exception:continue
    print('Targeted discovery',genre,'checked',len(checked),'verified',len(found))
    return sorted(found,key=lambda x:-x[0])
for genre in ['Country']:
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
                found.append((board.rank(row),row));break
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
# Merge verified releases from this same edition so a partial outage cannot empty a genre.
if old['date']==target:
    for genre in genres:
        for section in oldg.get(genre,[]):
            for row in section['items']:
                if not start<=row[5]['releaseDate']<=target or excluded(row[1]) or duplicate(row):continue
                row[5]['signals']=[] if pop.get('genres',{}).get(genre) else row[5].get('signals',[])
                board.rank(row)
                seen_titles.add((norm(row[0]),norm(row[1])))
                genres[genre][0]['items'].append(row)
ranked=[]
for genre,sections in genres.items():
    items=sorted(sections[0]['items'],key=order)[:5]
    sections[0]['items']=items
    ranked.extend(items)
if not lookup and not sp and old['date']==target:raise RuntimeError('No current album sources; preserving edition')
if not ranked:raise RuntimeError('No verified catalog results; existing edition preserved')
new=dict(date=date,sections=[dict(s[0],title=g+' · Ukens album') for g,s in genres.items()],
         mustListen=dict(date=date,windowStart=start,weights=WEIGHTS,method='SLIPP · listeplasseringer og redaksjonelle anmeldelser',
                         albums=sorted(ranked,key=order)[:5],singles=[]))
write('genres.json',genres);write('edition.json',new)
print({g:len(s[0]['items']) for g,s in genres.items()})
