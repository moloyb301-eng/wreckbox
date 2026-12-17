#!/usr/bin/env python3
"""Stands in for go-librespot in tests: the same answers, made-up songs, no sound."""
import base64, hashlib, json, struct, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
cfg = json.load(open(sys.argv[2] + '/config.yml')); T0 = time.time(); ws = []; st = {'uri': None, 'vol': cfg['initial_volume'], 'gen': 0}
open(sys.argv[2] + '/state.json', 'w').write('{}')
def trk(n): return {'uri': f'spotify:track:{n}', 'name': f'Fake Song {n}', 'artist_names': ['The Testers'], 'album_name': 'Pretend', 'album_cover_url': None, 'position': 0, 'duration': 6000 + n * 1000, 'codec': 'vorbis', 'bitrate': 320, 'sample_rate': 44100}
def ev(t, **d):
    b = json.dumps({'type': t, 'data': d}).encode(); h = b'\x81' + (bytes([len(b)]) if len(b) < 126 else b'\x7e' + struct.pack('>H', len(b)))
    for w in ws: w.write(h + b); w.flush()
def play(uri, paused):
    st['gen'] += 1; g = st['gen']; n = int(uri.split(':')[-1]); st['uri'] = uri
    def go():
        time.sleep(.3); ev('will_play', uri=uri)
        if n == 3: ev('playback_error', uri=uri, unplayable=True, stage='load', message='no'); return
        ev('metadata', **trk(n)); ev('playing', uri=uri); time.sleep(6 + n)
        if g == st['gen']: ev('not_playing', uri=uri); ev('stopped')
    threading.Thread(target=go, daemon=True).start()
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, d, c=200): b = json.dumps(d).encode() if d is not None else b''; self.send_response(c); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query)); on = time.time() - T0 > 6; L = lambda l: self.out({'total': len(l), 'offset': int(q['offset']), 'limit': 500, 'items': l[int(q['offset']):]})
        if u.path == '/': self.out({'playback_ready': on})
        elif u.path == '/auth/code': self.out({'url': 'https://spotify.com/pair?code=ABCD12', 'code': 'ABCD12', 'expires_at': ''} if not on else None)
        elif u.path == '/events':
            k = base64.b64encode(hashlib.sha1((self.headers['Sec-WebSocket-Key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
            self.wfile.write(f'HTTP/1.1 101 x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {k}\r\n\r\n'.encode()); self.wfile.flush(); ws.append(self.wfile); self.rfile.read()
        elif u.path == '/library/playlists': L([{'uri': f'spotify:playlist:{i}', 'name': f'Fake list {i}', 'owner_username': 'tester', 'length': 20, 'image_url': None} for i in range(30)])
        elif u.path in ('/library/albums', '/library/artists'): L([])
        elif u.path == '/context/tracks': time.sleep(.6); self.out({'uri': q['uri'], 'ready': True, 'length': 20, 'cached': 20, 'tracks': [{'uri': f'spotify:track:{i}', 'track': trk(i)} for i in range(20)]})
        else: self.out(None, 404)
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}'); print('CALL', self.path, b, flush=True); self.out(None)
        if self.path == '/player/play': play(b['uri'], b.get('paused'))
        elif self.path == '/player/pause': ev('paused', uri=st['uri'])
        elif self.path == '/player/resume': ev('playing', uri=st['uri'], resume=True)
        elif self.path == '/player/volume': st['vol'] = b['volume']; ev('volume', value=b['volume'], max=100)
        elif self.path == '/test/phone-volume': ev('volume', value=90, max=100)
ThreadingHTTPServer(('127.0.0.1', cfg['server']['port']), H).serve_forever()
