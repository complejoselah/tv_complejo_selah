import copy,json,pathlib,tempfile,unittest
from unittest.mock import patch
from monitor_streams import run,probe,trusted_match,archive_repair,atomic,stamp

class MonitorTests(unittest.TestCase):
    def catalogue(self):return {'categories':[{'id':'pelis-legales','items':[{'id':'film','sourceKey':'movie:film','name':'Film','icon':'poster.jpg','year':'2022','url':'https://media.example/old.mp4','type':'mp4','fallbacks':[{'url':'https://media.example/new.mp4','type':'mp4','verifiedAt':stamp()}]}]}]}
    def test_two_failed_runs_then_exact_backup(self):
        cfg=self.catalogue();state={'entries':{}}
        def check(s):return {'status':'not_found' if 'old' in s['url'] else 'media_ok','checkedAt':stamp()}
        r=run(cfg,{'entries':{}},state,'all',checker=check,discover=False)
        self.assertEqual(r['changes'],[])
        r=run(cfg,{'entries':{}},state,'all',checker=check,discover=False)
        self.assertEqual(len(r['changes']),1);item=cfg['categories'][0]['items'][0]
        self.assertTrue(item['url'].endswith('new.mp4'));self.assertEqual(item['icon'],'poster.jpg');self.assertEqual(item['year'],'2022')
    def test_geo_or_auth_does_not_destroy_local_playback(self):
        cfg=self.catalogue();state={'entries':{}}
        for _ in range(3):run(cfg,{'entries':{}},state,'all',checker=lambda _: {'status':'unverifiable','http':403},discover=False)
        self.assertTrue(cfg['categories'][0]['items'][0]['url'].endswith('old.mp4'))
    def test_invalid_backup_is_not_promoted(self):
        cfg=self.catalogue();state={'entries':{}}
        for _ in range(2):run(cfg,{'entries':{}},state,'all',checker=lambda _: {'status':'invalid_media'},discover=False)
        self.assertTrue(cfg['categories'][0]['items'][0]['url'].endswith('old.mp4'))
    def test_community_label_is_not_enough(self):
        record={'identity':{'kind':'channel','feedIds':['TyCSports.ar']},'approvedEndpoints':[{'host':'official.example','pathPattern':r'/tyc/playlist\.m3u8'}]}
        self.assertFalse(trusted_match({'id':'TyCSports.ar','url':'https://amagi.example/tycfan/playlist.m3u8','type':'hls'},record))
        self.assertTrue(trusted_match({'id':'TyCSports.ar','url':'https://official.example/tyc/playlist.m3u8','type':'hls'},record))
    def test_movie_year_and_reviewed_title_required(self):
        r={'identity':{'kind':'movie','reviewedNames':['Film (2022)'],'year':'2022'},'approvedEndpoints':[{'host':'media.example','pathPattern':r'/film2022.mp4'}]}
        self.assertFalse(trusted_match({'name':'Film (1999)','url':'https://media.example/film2022.mp4','type':'mp4'},r))
    @patch('monitor_streams.fetch',return_value=('https://media.example/','',b'<html>not video</html>'))
    def test_http_200_html_is_not_healthy(self,_):self.assertEqual(probe({'url':'https://media.example/x','type':'mp4'})['status'],'invalid_media')
    @patch('monitor_streams.fetch')
    def test_hls_segments_are_checked(self,fetch):
        ts=bytes([71])+bytes(187)+bytes([71])+bytes(389)
        fetch.side_effect=[('https://media.example/master.m3u8',{},b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=640x360\nv.m3u8'),('https://media.example/v.m3u8',{},b'#EXTM3U\n#EXTINF:6,\na.ts\n#EXTINF:6,\nb.ts'),('a',{},ts),('b',{},ts)]
        self.assertEqual(probe({'url':'https://media.example/master.m3u8','type':'hls'})['status'],'hls_ok');self.assertEqual(fetch.call_count,4)
    @patch('monitor_streams.fetch')
    def test_restricted_archive_item_is_not_repaired(self,fetch):
        fetch.return_value=('x',{},json.dumps({'is_dark':True,'files':[{'name':'1.mp4'}]}).encode())
        self.assertEqual(archive_repair('https://archive.org/download/item/1.mp4'),[])
    def test_atomic_json(self):
        with tempfile.TemporaryDirectory() as temp:
            p=pathlib.Path(temp)/'catalog.json';atomic(p,{'name':'Señal'});self.assertEqual(json.loads(p.read_text(encoding='utf8')),{'name':'Señal'})
    def test_episode_repair_keeps_series_structure(self):
        cfg=self.catalogue();ep=cfg['categories'][0]['items'][0];cfg={'categories':[{'id':'series','items':[{'id':'series','name':'Series','episodes':[ep]}]}]};state={'entries':{}}
        check=lambda s:{'status':'not_found' if 'old' in s['url'] else 'media_ok'}
        for _ in range(2):run(cfg,{'entries':{}},state,'all',checker=check,discover=False)
        self.assertEqual(len(cfg['categories'][0]['items'][0]['episodes']),1)

if __name__=='__main__':unittest.main()
