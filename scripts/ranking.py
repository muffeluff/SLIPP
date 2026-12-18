"""Independent popularity signals. Spotify search is for discovery only."""
from collections import defaultdict
import datetime as dt
import json,os,re
from pathlib import Path
from reviews import key,match,optional,source_ok

WEIGHTS={'Apple Music':25,'iTunes':20,'Billboard':15,'Topplista':15,'Official Charts':10,'Editorial':15}
ALIASES={'Apple Music v2':'Apple Music','iTunes Store purchases':'iTunes','iTunes purchases':'iTunes'}

def start(target):
    return str(dt.date.fromisoformat(target)-dt.timedelta(days=6))

def points(signals,media):
    # Best position plus breadth across up to four other markets. Each market counts once.
    markets=defaultdict(dict)
    for x in signals:
        src=ALIASES.get(x['source'],x['source'])
        if src not in WEIGHTS or src=='Editorial':continue
        rank=x['rank']
        size=x.get('size',100)
        if not 1<=rank<=size:continue
        value=(size+1-rank)/size
        country=x.get('country','').lower()
        markets[src][country]=max(value,markets[src].get(country,0))
    result={}
    for src,places in markets.items():
        values=sorted(places.values(),reverse=True)
        value=values[0]
        if src in ('Apple Music','iTunes'):
            value=.65*value+.35*sum(values[:5])/5
        result[src]=round(WEIGHTS[src]*value,5)
    if media:result['Editorial']=min(len(set(media)),2)*7.5
    return result

class Board:
    def __init__(self,target,fmt):
        self.fmt=fmt
        self.target=target
        self.charts=defaultdict(list)
        self.media=defaultdict(set)
        if Path('weekly-charts.json').exists():
            charts=json.loads(Path('weekly-charts.json').read_text())
            if charts['target']==target:
                for item in charts[fmt]:
                    self.charts[key(item['artist'],item['title'])].append(item['signal'])
        allowed={s['id'] for s in json.loads(Path('sources.json').read_text())['sources'] if s.get('type')=='editorial'}
        for a in optional('articles','articles'):
            if not isinstance(a,dict) or a.get('kind')!='review':continue
            k=match(a,allowed,target,fmt)
            if k:self.media[k].add(a['sourceId'])
        for name in ('review-links','album-reviews'):
            for x in optional(name,'releases'):
                if x.get('format')!=fmt or not start(target)<=x.get('releaseDate','')<=target:continue
                for a in x.get('articles',[]):
                    if a.get('verified') is True and source_ok(a,allowed):
                        self.media[key(x['artist'],x['title'])].add(a['sourceId'])

    def rank(self,row):
        k=key(*row[:2])
        meta=row[5]
        signals=[s for s in meta.get('signals',[]) if ALIASES.get(s['source'],s['source']) in ('Apple Music','iTunes')]
        signals+=self.charts[k]
        parts=points(signals,self.media[k])
        total=round(sum(parts.values()),5)
        meta.update(signals=signals,ranking=parts,score=total,editorialSources=sorted(self.media[k]))
        return total

def order(row):
    return (-row[5]['score'],-len(row[5]['ranking']),-dt.date.fromisoformat(row[5]['releaseDate']).toordinal(),key(*row[:2]))

def excluded_album(artist,title):
    # SKZ-REPLAY is a digital best-of series per the label, including Pt.2.
    if key(artist,'x')[0]=='straykids' and re.match(r'^SKZ[- ]REPLAY\b',title,re.I):return True
    if re.fullmatch(r'various artists|verschiedene interpret:innen|verschiedene interpreten|varios artistas|artistes divers|diverse artister|ヴァリアス・アーティスト',artist,re.I):return True
    return bool(re.search(r'\b(single|EP|deluxe|edition|collection|compilation|remaster\w*|anniversary|greatest hits|best of|archives?|demos?|live|concert|essentials|reissue|re-recorded|revisited|revisitado|ao vivo|en vivo)\b',title,re.I))
