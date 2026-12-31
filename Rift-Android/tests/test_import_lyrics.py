import os, sys, tempfile, pathlib, unittest
from unittest.mock import patch
tmp = tempfile.TemporaryDirectory()
os.environ.update(RIFT_DATA_DIR=tmp.name, RIFT_PLATFORM='android')
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'app/src/main/python'))
import rift, db, requests
import atexit, logging, gc
atexit.register(gc.collect)
atexit.register(logging.shutdown)


import json
from contextlib import ExitStack
from providers import parse_lrc_lines


class ImportLyrics(unittest.TestCase):
    def setUp(self):
        self.client = rift.app.test_client()
        self.base = 'http://127.0.0.1:8000'
        self.origin = {'Origin': self.base}

    def post(self, action, **data):
        return self.client.post('/api/spotify/'+action, base_url=self.base, headers=self.origin, json=data)

    def test_preview(self):
        pid = 'A'*22
        track = dict(uri='spotify:track:'+'B'*22, title='Demo', subtitle='Artist',
                     duration=32000, entityType='track', audioPreview='excluded')
        pl = dict(name='Example', id=pid, trackList=[track])
        state = dict(props=dict(pageProps=dict(state=dict(data=dict(entity=pl)))))
        html = '<script id="__NEXT_DATA__" type="application/json">'+json.dumps(state)+'</script>'
        with patch('spotify_login.requests.get') as get:
            resp = get.return_value.__enter__.return_value
            resp.status_code = 200
            resp.iter_content.return_value = [html.encode()]
            self.assertEqual(self.post('preview', id='../invalid').status_code, 400)
            self.assertEqual(self.client.post('/api/spotify/preview', base_url=self.base, json={'id':pid}).status_code,403)
            get.assert_not_called()
            self.assertEqual(self.post('preview',id=pid).json, dict(name='Example',items=[
                dict(uri=track['uri'], name='Demo', artist='Artist', duration_ms=32000)]))
            self.assertEqual(get.call_args[0][0], 'https://open.spotify.com/embed/playlist/'+pid)
            self.assertEqual(self.post('preview', id='C'*22).status_code,422)

    def test_callback_once(self):
        state = 's'*43
        auth = self.post('authorize',state=state,client_id='a'*32,code_challenge='z'*43,playlist_only=True)
        self.assertIn('playlist-read-private', auth.json['url'])
        self.assertEqual(self.client.get('/spotify/callback?code=ok&state='+state, base_url=self.base).status_code,200)
        self.assertEqual(self.post('poll',state=state).json,dict(code='ok'))
        self.assertEqual(self.post('poll',state=state).status_code,400)

    def test_align(self):
        lines = parse_lrc_lines('[offset:+250]\n[00:02,50][00:05:250]<00:02.30>Тест')
        self.assertEqual([x['time'] for x in lines],[2.25,5.0])
        self.assertEqual(lines[0]['text'],'Тест')
        for d in (0, 9, 225):
            data = self.client.post('/api/lyrics/align?duration='+str(d),json=dict(text='Один\nДва\n\nТри')).json
            self.assertTrue(data['estimated'])
            self.assertEqual(data['timing_duration'],d or 180)
            t = [row['time'] for row in data['lines']]
            self.assertTrue(0 <= t[0] < t[1] < t[2] < (d or 180))
        data = self.client.post('/api/lyrics/align?duration=30',json=dict(text='[00:03.5]Test')).json
        self.assertFalse(data['estimated'])
        self.assertEqual(data['lines'][0]['time'],3.5)

    def test_candidates(self):
        with patch.object(rift.HTTP_SESSION,'get') as get:
            get.return_value.status_code=200
            get.return_value.json.return_value=[dict(id=1,artistName='Test',trackName='Demo',duration=90,syncedLyrics='[00:04]A')]
            data=self.client.get('/api/lyrics/options?title=Demo&artist=Test').json
            self.assertEqual(data['items'][0]['lines'][0]['time'],4)

    def test_search_retries_and_sync(self):
        with ExitStack() as stack:
            mocks = {name:stack.enter_context(patch.object(rift,name,return_value=None)) for name in
                     ['fetch_ym_synced_lyrics','_yt_lyrics','fetch_lrclib_lyrics','_fetch_netease_synced_lyrics',
                      '_fetch_genius_web_lyrics','_fetch_lyrist_web_lyrics','_ovh_lyrics']}
            url='/api/lyrics/abc123?title=Demo&artist=Test&duration=100'
            self.assertFalse(self.client.get(url).json['found'])
            mocks['_yt_lyrics'].side_effect=TimeoutError()
            mocks['fetch_lrclib_lyrics'].return_value=dict(found=True,lyrics='One\nTwo')
            self.assertTrue(self.client.get(url).json['estimated'])
            mocks['fetch_ym_synced_lyrics'].return_value=dict(found=True,lines=[dict(time=3,text='Test')])
            data=self.client.get(url+'&refresh=1').json
            self.assertFalse(data['estimated'])
            self.assertEqual(data['lines'][0]['time'],3)


if __name__ == '__main__':
    unittest.main()
