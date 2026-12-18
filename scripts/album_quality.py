"""Admission to SLIPP album lists, separate from the popularity score."""
from collections import defaultdict
from datetime import date,timedelta
from pathlib import Path
from urllib.parse import urlsplit
import json
from ranking import order,excluded_album,ALIASES
from reviews import key,norm

SOURCES={'Apple Music':'Apple','iTunes':'Apple','Billboard':'Billboard',
         'Topplista':'Topplista','Official Charts':'Official Charts'}
BLOCK={'generated','ep','compilation','reissue','live'}
ACTIVITY={'concert','credits','artist','press','label','interview','investigated'}

def tag(row):
    return (*key(*row[:2]),row[5]['releaseDate'])

def quality_order(row):
    base=order(row)
    return (base[0],-row[5].get('evidencePriority',0),*base[1:])

class Quality:
    def __init__(self,target,proof,history=()):
        self.target=target
        self.evidence=defaultdict(set)
        self.history=defaultdict(set)
        self.pending={}
        for x in proof:
            u=urlsplit(x['url'])
            if u.scheme=='https' and u.hostname:
                self.evidence[(*key(x['artist'],x['title']),x['date'])].add(x['type'])
        first=str(date.fromisoformat(target)-timedelta(days=29))
        for x in history:
            if first<=x['date']<=target and not excluded_album(x['artist'],x['title']):
                self.history[norm(x['artist'])].add(norm(x['title']))

    @classmethod
    def load(cls,target,history=()):
        return cls(target,json.loads(Path('editorial/album-evidence.json').read_text()),history)

    def accept(self,row):
        artist,title=row[:2]
        data=row[5]
        k=tag(row)
        types=self.evidence[k]
        if types & BLOCK or excluded_album(artist,title):return False
        families=set()
        for s in data.get('signals',[]):
            name=ALIASES.get(s['source'],s['source'])
            if name in SOURCES and 1<=s.get('rank',0)<=s.get('size',100):
                families.add(SOURCES[name])
        reviews=bool(data.get('editorialSources') and data.get('ranking',{}).get('Editorial'))
        count=len(self.history[k[0]]|{k[1]})
        frequent=count>=3 and 'investigated' not in types
        qualified=len(families)>=2 or bool(families and (reviews or types & ACTIVITY))
        if frequent or not qualified:
            self.pending[k]=dict(artist=artist,title=title,date=k[2],observed30d=count,charts=len(families))
            return False
        self.pending.pop(k,None)
        data['evidencePriority']=int(reviews)+int(bool(types & {'label','concert','credits','investigated'}))
        return True

    def apply(self,e,g):
        all_rows=[]
        for sections in g.values():
            part=sections[0]
            part['items']=sorted((r for r in part['items'] if self.accept(r)),key=quality_order)[:5]
            all_rows.extend(part['items'])
        if not all_rows:raise ValueError('No eligible albums; keep last edition')
        e['sections']=[dict(v[0],title=k+' · Ukens album') for k,v in g.items()]
        e['mustListen']['albums']=sorted(all_rows,key=quality_order)[:5]
        e['mustListen']['albumFilter']=1
        Path('album-checks.json').write_text(json.dumps(dict(date=self.target,items=[x for _,x in sorted(self.pending.items())]),ensure_ascii=False,indent=2)+'\n')
        print('Qualified albums:',len(all_rows),'pending:',len(self.pending))
