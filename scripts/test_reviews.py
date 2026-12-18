import unittest
from reviews import extract,key,match

class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.a=dict(title='Artist – Record Review',url='https://www.example.com/artist-record',
                    source='Example',sourceId='example.com',kind='review',sourceType='editorial',published='2025-01-02')
    def get(self,**kw):
        return match(dict(self.a,**kw),{'example.com'},'2025-01-03','album')
    def test_exact(self):
        self.assertEqual(self.get(),key('Artist','Record'))
        self.assertNotEqual(self.get(title='Artist – Record Deluxe'),key('Artist','Record'))
        self.assertEqual(self.get(title='Album Review – Artist’s “Record”'),key('Artist','Record'))
    def test_slug(self):
        self.assertEqual(extract(dict(self.a,sourceId='pitchfork.com',url='https://pitchfork.com/reviews/albums/my-artist-the-record/',title='The Record')),('my artist','The Record'))
    def test_wrong_source(self):
        self.assertIsNone(self.get(url='https://example.com.invalid/review'))
        self.assertIsNone(self.get(sourceType='community'))
    def test_old(self):
        self.assertIsNone(self.get(published='2020-01-01'))
    def test_wrong_type(self):
        for kind in ('premiere','interview','recommendation','news'):
            self.assertIsNone(self.get(kind=kind))
        self.assertIsNone(self.get(title='Track Review: Artist – Record'))
        self.assertIsNone(self.get(title='Live Review: Artist – Record'))
    def test_editorial_headlines(self):
        for site,title,artist,album in [
            ('nme.com','Artist – ‘An Album: Part II’ review: a great record','Artist','An Album: Part II'),
            ('nodepression.com','ALBUM REVIEW: Jane Doe’s ‘Blue’ Hits Home','Jane Doe','Blue'),
            ('rapreviews.com','Rapper :: Record','Rapper','Record'),
            ('diymag.com','Band — LP&nbsp;','Band','LP'),
            ('londonjazznews.com','Trio -‘Sessions – Part One’','Trio','Sessions – Part One')]:
            self.assertEqual(extract(dict(self.a,title=title,sourceId=site)),(artist,album))
    def test_feed_domains(self):
        for sid,host in [('londonjazznews.com','ukjazznews.com'),('nodepression.com','nodepression.org')]:
            a=dict(self.a,sourceId=sid,url='https://'+host+'/review')
            self.assertEqual(match(a,{sid},'2025-01-02','album'),key('Artist','Record'))
            for bad in [host+'.invalid','fake'+host,'user@'+host]:
                self.assertIsNone(match(dict(a,url='https://'+bad+'/review'),{sid},'2025-01-02','album'))
    def test_album_sections(self):
        from reviews import album_feed
        for sid,url,title,tags in [
            ('rapreviews.com','https://rapreviews.com/test','Artist :: LP',['Review','LP']),
            ('londonjazznews.com','https://ukjazznews.com/test','Artist – LP',['Reviews','Albums']),
            ('clashmusic.com','https://www.clashmusic.com/reviews/test','Artist – LP',['Reviews']),
            ('reflectionsofdarkness.com','https://reflectionsofdarkness.com/test','CD Review: Artist – LP',[])]:
            self.assertTrue(album_feed(sid,title,url,tags))
            self.assertFalse(album_feed(sid,title,url,tags+['Live']))
            a=dict(self.a,sourceId=sid,title=title,url=url,tags=tags)
            self.assertEqual(match(a,{sid},'2025-01-02','album'),key('Artist','LP'))
            self.assertIsNone(match(a,{sid},'2025-01-02','single'))
        self.assertFalse(album_feed('rapreviews.com','Top 10','',['Review','Lists']))
if __name__=='__main__':unittest.main()
