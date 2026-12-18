"""Read the current lists. Missing sources never receive fabricated positions."""
import os,json,subprocess,datetime as dt,re
from pathlib import Path
import requests
from bs4 import BeautifulSoup
from ranking import key

target=os.environ['SLIPP_RELEASE_DATE']
result=dict(target=target,album=[],single=[],coverage={})

def rows(source,fmt,url,size,items):
    unique={}
    for rank,artist,title in items:
        if artist and title and str(rank).isdigit() and 1<=int(rank)<=size:
            unique.setdefault(int(rank),dict(artist=artist,title=title,signal=dict(source=source,rank=int(rank),size=size,url=url)))
    if not unique:raise ValueError('No chart rows')
    result[fmt].extend(unique.values())
    result['coverage'][source+' '+fmt]=len(unique)

def read(node,q):
    item=node.select_one(q)
    return item.get_text(' ',strip=True) if item else ''

def html(url):
    r=requests.get(url,timeout=20,headers={'User-Agent':'SLIPP/1.0 (+https://slipp.info)'})
    r.raise_for_status()
    return BeautifulSoup(r.content,'html.parser')

def uk(fmt):
    url='https://www.officialcharts.com/charts/'+fmt+'s-chart/'
    entries=[]
    for x in html(url).select('.chart-item'):
        a=x.select_one('audio[data-artist][data-title]')
        entries.append((read(x,'.position strong'),a['data-artist'] if a else read(x,'.artist'),
                        a['data-title'] if a else read(x,'.title')))
    rows('Official Charts',fmt,url,100,entries)

def usa(fmt):
    size=200 if fmt=='album' else 100
    name='billboard-200' if fmt=='album' else 'hot-100'
    url='https://www.billboard.com/charts/'+name+'/'
    try:
        import billboard
        chart=billboard.ChartData(name,timeout=20)
        if len(chart)==size:
            return rows('Billboard',fmt,url,size,[(x.rank,x.artist,x.title) for x in chart])
    except Exception as exc:print('Billboard fallback:',type(exc).__name__)
    if fmt=='single' and Path('billboard.json').exists():
        data=json.loads(Path('billboard.json').read_text())
        if -7<=(dt.date.today()-dt.date.fromisoformat(data['date'])).days<=10:
            return rows('Billboard',fmt,url,size,[(x['rank'],x['artist'],x['title']) for x in data['entries']])
    url='https://ca.billboard.com/charts/'+name
    rows('Billboard',fmt,url,size,[(read(x,'.chart-item-position'),read(x,'.chart-item-subheadline'),
        read(x,'.chart-item-headline')) for x in html(url).select('.chart-item')])

def norway(fmt):
    url='https://topplista.no/topplista?liste='+fmt+'s'
    doc=subprocess.run(['google-chrome','--headless','--disable-gpu','--virtual-time-budget=15000',
                        '--dump-dom',url],capture_output=True,timeout=60,check=True)
    soup=BeautifulSoup(doc.stdout,'html.parser')
    entries=[]
    for button in soup.select('button'):
        artist=', '.join(a.get_text(strip=True) for a in button.select('a[href*="/topplista/artist/"]'))
        if not artist:continue
        rank=button.find(string=lambda t:t and t.strip().isdigit() and len(t.strip())<=3)
        title=read(button,'.line-clamp-2') or read(button,'.uppercase') or read(button,'.font-bold')
        if rank:entries.append((rank.strip(),artist,title))
    rows('Topplista',fmt,url,100,entries)

for fmt in ('album','single'):
    for source in (uk,usa,norway):
        try:source(fmt)
        except Exception as e:print('::warning::',source.__name__,fmt,type(e).__name__,str(e)[:90])
print('Chart coverage:',result['coverage'])
Path('weekly-charts.json').write_text(json.dumps(result,ensure_ascii=False))
