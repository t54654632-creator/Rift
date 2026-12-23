import os, sys, tempfile, pathlib, unittest
from unittest.mock import patch
tmp = tempfile.TemporaryDirectory()
os.environ.update(RIFT_DATA_DIR=tmp.name, RIFT_PLATFORM='android')
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'app/src/main/python'))
import rift, db, requests
import atexit, logging, gc
atexit.register(gc.collect)
atexit.register(logging.shutdown)

class Stream:
    def __init__(self,body,start=0,size=6,broken=False):
        self.body=body
        self.broken=broken
        self.headers={'Content-Length':str(size-start),'Content-Type':'audio/webm',
                      'Content-Range':f'bytes {start}-{size-1}/{size}'}
        self.status_code=206
    def iter_content(self,chunk_size):
        while self.body:
            chunk,self.body=self.body[:chunk_size],self.body[chunk_size:]
            yield chunk
        if self.broken:
            raise requests.ConnectionError('VPN lost')
    def close(self): pass

class Network(unittest.TestCase):
    def play(self,tid,upstream):
        def resolve(*args,force_refresh=False,**kwargs):
            return {'url':'new' if force_refresh else 'stale','content_type':'audio/webm','format_id':'251'}
        with patch.object(rift,'_extract_stream_info_hq',resolve),patch.object(rift.HTTP_SESSION,'get',upstream),patch.object(rift.time,'sleep'):
            with rift.app.test_client() as c:
                return c.get('/api/stream/'+tid, headers={'Range':'bytes=0-'},buffered=True)
    def test_remote_device_cannot_access_player_or_token_settings(self):
        with rift.app.test_client() as c:
            for path in ("/api/settings/tokens","/api/library","/api/player/state"):
                r=c.get(path,environ_base={"REMOTE_ADDR":"192.168.10.2"})
                self.assertEqual(r.status_code,403)
    def test_database_released_after_request(self):
        import sqlite3
        with db.get_db() as conn:
            conn.execute("SELECT 1")
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
    def test_dead_vpn_url_is_replaced(self):
        def get(url,**kw):
            if url=='stale': raise requests.ConnectTimeout()
            return Stream(b'abcdef')
        self.assertEqual(self.play('aaaaaaaaaaa',get).data,b'abcdef')
    def test_resume_retries_timeout_and_preserves_exact_bytes(self):
        responses=iter([Stream(b'abc',broken=True),requests.Timeout(),Stream(b'def',3)])
        def get(url,headers,**kw):
            r=next(responses)
            if isinstance(r,Exception): raise r
            if url=='new' and headers['Range']!='bytes=3-5': raise ValueError()
            return r
        self.assertEqual(self.play('bbbbbbbbbbb',get).data,b'abcdef')
    def test_wrong_range_is_never_spliced(self):
        responses=iter([Stream(b'abc',broken=True),Stream(b'xyz',1)])
        r=self.play('ccccccccccc',lambda *a,**kw:next(responses))
        self.assertEqual(r.data,b'abc')
        self.assertIsNone(db.hls_cache_get('ccccccccccc'))
if __name__=='__main__': unittest.main()
