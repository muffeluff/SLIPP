import datetime as dt
import json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import friday as f

class FridayTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir,os.getcwd())
        os.chdir(tmp.name)
        for d in ('archive','editorial','staging'):Path(d).mkdir()
        Path('archive/index.json').write_text('[]')
        Path('edition.json').write_text('{"date":"2026-12-11"}')
        Path('genres.json').write_text('{}')
        self.date='2026-12-18'
        self.row=['Artist','Title','Pop','','https://i.scdn.co/example',{'releaseDate':self.date}]
        self.g={g:[dict(date=self.date,items=[self.row] if g=='Pop' else [])] for g in
                ['Indie','R&B','Rock','Country','Pop','Hip-hop','Jazz','Elektronisk','Metal']}
        self.e=dict(date=self.date,sections=[dict(v[0],title=g+' · Ukens album') for g,v in self.g.items()],
                    mustListen=dict(albumFilter=1,date=self.date,albums=[self.row],singles=[self.row]))
        self.a=dict(date=self.date,targetDate=self.date,selected=1,selectedReleases=[
            dict(artist='Artist',title='Title',artwork=self.row[4],releaseDate=self.date)])
        self.data=self.e,self.g,self.a
        self.before=Path('edition.json').read_bytes()
        env=patch.dict(os.environ,REHEARSAL='false',INITIAL_RANKING='false')
        env.start()
        self.addCleanup(env.stop)

    def stage(self):
        for p,d in zip(f.FILES,self.data):(f.STAGE/p).write_text(json.dumps(d))

    def test_promote_once(self):
        self.stage()
        f.promote(self.date)
        self.assertEqual(Path('archive/2026-12-11.json').read_bytes(),self.before)
        with self.assertRaises(ValueError):f.promote(self.date)
        self.assertEqual(len(f.read('archive/index.json')),1)

    def test_mismatch(self):
        self.e['sections']=[]
        with self.assertRaises(ValueError):f.check(*self.data,self.date)

    def test_missing_album(self):
        self.g['Pop'][0]['items']=[]
        self.e['sections'][4]['items']=[]
        with self.assertRaises(ValueError):f.check(*self.data,self.date)

    def test_window(self):
        import copy
        self.e['mustListen']['singles']=[copy.deepcopy(self.row)]
        self.row[5]['releaseDate']='2026-12-12'
        f.check(*self.data,self.date)
        self.row[5]['releaseDate']='2026-12-19'
        with self.assertRaises(ValueError):f.check(*self.data,self.date)
        self.row[5]['releaseDate']=self.date
        self.e['mustListen']['singles'][0][5]['releaseDate']='2026-12-17'
        self.a['selectedReleases'][0]['releaseDate']='2026-12-17'
        with self.assertRaises(ValueError):f.check(*self.data,self.date)

    def test_slots(self):
        for day,hour,expected in [(18,17,False),(18,18,True),(19,7,False),(19,8,True),(20,8,True),(21,8,True),(22,8,False)]:
            self.assertEqual(bool(f.slot(dt.datetime(2026,12,day,hour))),expected)

    def test_album_quality(self):
        from album_quality import Quality
        def passes(signals,kind=None,count=0,review=False):
            r=self.row
            r[5].update(signals=[dict(source=s,rank=1) for s in signals],
                        ranking={'Editorial':7.5} if review else {},editorialSources=['press'] if review else [])
            x=dict(artist='Artist',title='Title',date=self.date,type=kind,url='https://example.org/show')
            history=[dict(x,title='Album '+str(i)) for i in range(count)]
            return Quality(self.date,[x] if kind else [],history).accept(r)
        self.assertFalse(passes(['Apple Music','iTunes','iTunes']))
        self.assertTrue(passes(['Apple Music','Topplista']))
        self.assertTrue(passes(['iTunes'],'concert'))
        self.assertTrue(passes(['iTunes'],review=True))
        self.assertFalse(passes([],'concert'))
        self.assertFalse(passes(['iTunes','Billboard'],'generated'))
        self.assertFalse(passes(['iTunes','Billboard'],'ep'))
        self.assertFalse(passes(['iTunes','Billboard'],count=2))
        self.assertTrue(passes(['iTunes'],'investigated',count=3))

    def test_reissues(self):
        from ranking import excluded_album
        self.assertTrue(excluded_album('Stray Kids','SKZ-REPLAY 2026 Pt.2'))
        self.assertTrue(excluded_album('Verschiedene Interpret:innen','Album'))
        self.assertTrue(excluded_album('Zoé','Record (Revisitado)'))
        self.assertFalse(excluded_album('Artist','Record'))

    def test_scoring(self):
        from ranking import points,WEIGHTS,start
        self.assertEqual(start('2027-01-01'),'2026-12-26')
        self.assertEqual(sum(WEIGHTS.values()),100)
        x=dict(source='Topplista',rank=1,size=40)
        self.assertEqual(points([x,x],[]),{'Topplista':15})
        self.assertEqual(points([dict(x,size=100)],[]),points([x],[]))
        self.assertEqual(points([dict(x,source='Spotify')],[]),{})
        self.assertEqual(points([],['Pitchfork','Pitchfork']),{'Editorial':7.5})
        y=dict(source='Apple Music',country='no',rank=1)
        self.assertGreater(points([y,dict(y,country='us')],[])['Apple Music'],points([y,y],[])['Apple Music'])

    def test_wrong_day(self):
        self.row[5]['releaseDate']='2026-12-11'
        with self.assertRaises(ValueError):f.check(*self.data,self.date)

    def test_wrong_audit(self):
        self.a['selected']=2
        with self.assertRaises(ValueError):f.check(*self.data,self.date)

    def test_bad_art(self):
        with self.assertRaises(ValueError):f.image('https://example.invalid/broken')

    def test_failure_preserves_live(self):
        with patch.object(f,'now',return_value=dt.datetime(2026,12,18,6)),patch.object(f,'build',side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):f.main()
        self.assertEqual(Path('edition.json').read_bytes(),self.before)
        self.assertEqual(f.read('archive/index.json'),[])

    def test_schedule_and_replay(self):
        self.stage()
        with patch.object(f,'now') as clock,patch.object(f,'commit') as commit,patch.object(f,'verify_site') as site,patch.object(f,'artwork'):
            clock.return_value=dt.datetime(2026,12,18,5,17)
            f.main()
            commit.assert_not_called()
            clock.return_value=dt.datetime(2026,12,18,5,30)
            f.main()
            f.main()
            commit.assert_called_once()
            self.assertEqual(site.call_count,2)

if __name__=='__main__':unittest.main()
