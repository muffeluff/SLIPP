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
if __name__=='__main__':unittest.main()
