"""Spotify and YouTube Music: signing in, what is in the library, and playing."""
import json, os, queue, shutil, signal, subprocess, threading, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from library import Art, Entry, Node, Track, clock, log
HOME = os.environ.get('WRECKBOX_CONFIG') or os.path.expanduser('~/.config/wreckbox-pod'); HERE = os.path.dirname(os.path.abspath(__file__))

class Work:
    """Slow things happen in other threads; what comes of them is handled in the main one, woken through a pipe."""
    def __init__(self): self.q = queue.Queue(); self.r, self.w = os.pipe(); os.set_blocking(self.w, False); self.pool = ThreadPoolExecutor(6); self.line = ThreadPoolExecutor(1)
    def post(self, f, *a):
        self.q.put((f, a))
        try: os.write(self.w, b'x')
        except BlockingIOError: pass
    def run(self, job, done=None, failed=None, line=False):
        """line: one after the other, in order."""
        def go():
            try: x = job()
            except Exception as e:
                log('failed:', type(e).__name__, str(e)[:200]); self.post(failed, e) if failed else None
            else: self.post(done, x) if done else None
        (self.line if line else self.pool).submit(go)
    def handle(self):
        os.read(self.r, 4096)
        while not self.q.empty(): f, a = self.q.get(); f(*a)

class Cached:
    """Lists stay for ten minutes, so going back and forth is instant."""
    def __init__(self): self.c = {}
    def node(self, title, key, get, style=0):
        x = self.c.get(key)
        if x and time.monotonic() - x[0] < 600: return Node(title, x[1], style)
        def load(): items = get(); self.c[key] = (time.monotonic(), items); return items
        return Node(title, [], style, load)

class Spotify(Cached):
    """Plays through go-librespot (Premium), which also reads the library. It keeps its own sign-in."""
    name, icon, port = 'Spotify', 's', 3678
    def __init__(self, work, art, changed, event, volume, device='plughw:CARD=IQaudIODAC,DEV=0', binary=HERE + '/../spotify/bin/go-librespot'):
        super().__init__(); self.work, self.art, self.changed, self.event, self.volume, self.device, self.binary = work, art, changed, event, volume, device, binary
        self.dir = HOME + '/spotify'; self.proc = None; self.ready, self.code, self.problem, self.vol_sent = False, None, '', None
        if self.saved(): self.start()
    def saved(self):
        return os.path.exists(self.dir + '/signed-in') and os.path.exists(self.dir + '/state.json')
    def installed(self): return os.access(self.binary, os.X_OK)
    def start(self):
        if self.proc and self.proc.poll() is None: return
        if not self.installed(): self.problem = 'The Spotify player program is not installed on the Pi yet.'; self.changed(); return
        os.makedirs(self.dir, mode=0o700, exist_ok=True); self.problem = ''
        with open(self.dir + '/config.yml', 'w') as f: json.dump({      # JSON is YAML too
            'device_name': 'WreckBox', 'device_type': 'speaker', 'audio_backend': 'alsa', 'audio_device': self.device, 'bitrate': 320, 'volume_steps': 100, 'initial_volume': self.volume(), 'ignore_last_volume': True,
            'disable_autoplay': True, 'zeroconf_enabled': False, 'credentials': {'type': 'device_auth'}, 'server': {'enabled': True, 'address': '127.0.0.1', 'port': self.port, 'image_size': 'large'},
            'cache': {'enabled': True, 'size_limit': '2GB'}, 'metadata': {'enabled': True, 'max_tracks': 3000}}, f)
        self.proc = subprocess.Popen([self.binary, '-config_dir', self.dir], stdin=subprocess.DEVNULL); p = self.proc
        threading.Thread(target=self.follow, args=(p,), daemon=True).start()
    def call(self, path, body=None, timeout=20):
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', None if body is None else json.dumps(body).encode(), {'Content-Type': 'application/json'})
        with urllib.request.urlopen(r, timeout=timeout) as x: d = x.read(); return json.loads(d) if d.strip() else None
    def follow(self, p):
        """Waits for the sign-in, then listens for what the player does."""
        import websocket
        while p.poll() is None:
            try:
                if not self.ready:      # only while somebody is signing in, or at the start
                    if (self.call('/') or {}).get('playback_ready'): open(self.dir + '/signed-in', 'w').close(); self.set(True, None)
                    else:
                        c = self.call('/auth/code')
                        if c != self.code: self.set(False, c)
                        time.sleep(2); continue
                ws = websocket.create_connection(f'ws://127.0.0.1:{self.port}/events', timeout=None)
                while True:
                    m = ws.recv()
                    if not m: break
                    self.work.post(self.event, json.loads(m))
            except Exception as e:
                if p.poll() is None: time.sleep(1)
        if p is self.proc: self.problem = '' if p.returncode in (0, -15, -9) else 'The Spotify player stopped. Press Connect to start it again.'; self.set(False, None)
    def set(self, ready, code): self.ready, self.code = ready, code; self.work.post(self.changed)
    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try: self.proc.wait(5)
            except subprocess.TimeoutExpired: self.proc.kill()
    def sign_out(self): self.stop(); shutil.rmtree(self.dir, ignore_errors=True); self.c.clear(); self.set(False, None)
    # playing: in order, one after the other
    def play(self, uri, paused): self.work.run(lambda: (time.sleep(.2), self.set_volume(self.volume()), self.call('/player/play', {'uri': uri, 'paused': paused})), None, lambda e: self.event({'type': 'playback_error', 'data': {'uri': uri, 'unplayable': True, 'message': str(e)}}), line=True)
    def pause(self, on, then=None): self.work.run(lambda: (self.call('/player/pause' if on else '/player/resume', {}), time.sleep(.2) if then else None), (lambda _: then()) if then else None, (lambda _: then()) if then else None, line=True)
    def seek(self, s): self.work.run(lambda: self.call('/player/seek', {'position': int(s * 1000)}), line=True)
    def skip(self, d): self.work.run(lambda: self.call('/player/next' if d > 0 else '/player/prev', {}), line=True)
    def set_volume(self, v):
        if self.ready and v != self.vol_sent: self.call('/player/volume', {'volume': v}); self.vol_sent = v
    def volume_changed(self): self.work.run(lambda: self.set_volume(self.volume()), line=True)     # the newest value; the rest fall away
    # library
    def track(self, uri, t): return Track(uri, t.get('name') or 'Unknown', ', '.join(t.get('artist_names') or []), t.get('album_name') or '', '', t.get('track_number') or 0, (t.get('duration') or 0) / 1000, '', t.get('album_cover_url') or '', 's')
    def tracks(self, uri):
        end = time.monotonic() + 40
        while True:
            d = self.call('/context/tracks?uri=' + urllib.parse.quote(uri, safe=''))
            if d.get('ready') and d.get('cached', 0) >= d.get('length', 0) or time.monotonic() > end: break
            time.sleep(.4)
        ts = [self.track(x['uri'], x['track']) for x in d.get('tracks') or [] if x.get('track')]
        return [song(t) for t in ts]
    def every(self, path):
        out = []
        while True:
            d = self.call(f'{path}?offset={len(out)}&limit=500') or {}; l = d.get('items') or []; out += l
            if not l or len(out) >= d.get('total', 0): return out
    def list(self, title, uri): return self.node(title, uri, lambda: self.tracks(uri))
    def root(self):
        e = lambda x, icon, sub, right='': Entry(x.get('name') or 'Unnamed', icon, node=lambda: self.list(x.get('name') or '', x['uri']), sub=sub, right=str(right or ''), art=x.get('image_url') or '')
        return Node('Spotify', [Entry('Liked Songs', 'n', node=lambda: self.list('Liked Songs', 'spotify:collection:tracks')),
            Entry('Playlists', 'p', node=lambda: self.node('Playlists', 'playlists', lambda: [e(x, 'p', x.get('owner_username') or '', x.get('length')) for x in self.every('/library/playlists')])),
            Entry('Albums', 'D', node=lambda: self.node('Albums', 'albums', lambda: [e(x, 'D', ', '.join(x.get('artist_names') or []), x.get('year')) for x in self.every('/library/albums')])),
            Entry('Artists', 'A', node=lambda: self.node('Artists', 'artists', lambda: [e(x, 'A', '') for x in self.every('/library/artists')]))])

def song(t): return Entry(t.title, 'n', track=t, sub=' - '.join(x for x in (t.artist, t.album if t.album != t.title else '') if x) or 'Unknown artist', right=clock(t.length) if t.length else '', art=t.art)

class YouTube(Cached):
    """YouTube Music. The sign-in is Google's own page, in a browser on the Pi that is used for nothing else. Its
    session is used to read the library; songs are fetched without it."""
    name, icon = 'YouTube Music', 'y'
    def __init__(self, work, art, changed): super().__init__(); self.work, self.art, self.changed = work, art, changed; self.dir = HOME + '/youtube-browser'; self.api, self.ready, self.problem, self.browser, self.urls = None, False, '', None, {}; self.check(quiet=True) if os.path.isdir(self.dir) else None
    def open_browser(self):
        if self.browser and self.browser.poll() is None: return
        os.makedirs(self.dir, mode=0o700, exist_ok=True); self.problem = ''
        self.browser = subprocess.Popen(['chromium', f'--user-data-dir={self.dir}', '--password-store=basic', '--no-first-run', '--no-default-browser-check', '--start-maximized',
            'https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fmusic.youtube.com%2F'], env=dict(os.environ, DISPLAY=':1'), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        threading.Thread(target=lambda p=self.browser: (p.wait(), self.check()), daemon=True).start()       # closing the window finishes it too
    def close_browser(self):
        if self.browser and self.browser.poll() is None:
            os.killpg(self.browser.pid, signal.SIGTERM)
            try: self.browser.wait(8)
            except subprocess.TimeoutExpired: os.killpg(self.browser.pid, signal.SIGKILL)
    def check(self, quiet=False):
        def job():
            from yt_dlp.cookies import extract_cookies_from_browser
            from ytmusicapi import YTMusic
            jar = extract_cookies_from_browser('chromium', self.dir + '/Default'); c = {x.name: x.value for x in jar if x.domain in ('.youtube.com', 'music.youtube.com')}
            if '__Secure-3PAPISID' not in c: raise PermissionError('not signed in')
            y = YTMusic({'cookie': '; '.join(f'{k}={v}' for k, v in c.items()), 'authorization': 'SAPISIDHASH x', 'x-goog-authuser': '0', 'origin': 'https://music.youtube.com', 'content-type': 'application/json', 'accept': '*/*'})
            y.get_library_playlists(limit=1); return y
        def good(y): self.api, self.ready, self.problem = y, True, ''; self.changed()
        def bad(e): self.api, self.ready = None, False; self.problem = '' if quiet and isinstance(e, PermissionError) else 'Not signed in yet. Finish signing in in the Pi\'s window, then press Done.' if isinstance(e, (PermissionError, FileNotFoundError)) else 'YouTube Music did not accept the sign-in. Try signing in again.'; self.changed()
        self.work.run(job, good, bad)
    def finish(self): self.work.run(self.close_browser, lambda _: self.check())
    def sign_out(self): self.close_browser(); shutil.rmtree(self.dir, ignore_errors=True); self.c.clear(); self.api, self.ready, self.problem = None, False, ''; self.work.post(self.changed)
    def resolve(self, vid):
        """Where the sound of a song is; good for some hours."""
        x = self.urls.get(vid)
        if x and time.monotonic() < x[0]: return x[1:]
        import yt_dlp
        with yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'noprogress': True, 'format': 'bestaudio/best', 'js_runtimes': {'node': {}}}) as d: i = d.extract_info('https://music.youtube.com/watch?v=' + vid, download=False)
        fmt = ' '.join(x for x in ((i.get('acodec') or '').split('.')[0].replace('mp4a', 'AAC').upper(), f"{i['abr']:.0f} KBPS" if i.get('abr') else '', f"{i['asr'] / 1000:g} KHZ" if i.get('asr') else '') if x)
        self.urls[vid] = (time.monotonic() + 3 * 3600, i['url'], fmt, float(i.get('duration') or 0)); return self.urls[vid][1:]
    @staticmethod
    def pic(x):
        t = x.get('thumbnails') or x.get('thumbnail') or []; t = t.get('thumbnails', []) if isinstance(t, dict) else t; u = t[-1]['url'] if t else ''
        return u.split('=w')[0] + '=w226-h226-l90-rj' if '=w' in u else u
    def track(self, x, album='', art=''):
        a = x.get('album'); al = a.get('name') if isinstance(a, dict) else a
        s = x.get('duration_seconds') or sum(int(p) * 60 ** i for i, p in enumerate(reversed(str(x.get('duration') or '0').split(':'))) if p.isdigit())
        return Track(x['videoId'], x.get('title') or 'Unknown', ', '.join(i['name'] for i in x.get('artists') or [] if i.get('name')), al or album, '', 0, float(s), '', self.pic(x) or art, 'y')
    def songs(self, l, album='', art=''): return [song(self.track(x, album, art)) for x in l if x.get('videoId') and x.get('isAvailable', True)]
    def playlist(self, title, pid): return self.node(title, 'p' + pid, lambda: self.songs(self.api.get_playlist(pid, limit=3000)['tracks']))
    def album(self, title, bid):
        def get(): a = self.api.get_album(bid); return self.songs(a['tracks'], a.get('title') or '', self.pic(a))
        return self.node(title, 'a' + bid, get)
    def thing(self, x):
        t = x.get('title') or 'Untitled'; who = ', '.join(i['name'] for i in x.get('artists') or [] if i.get('name'))
        if x.get('videoId'): return song(self.track(x))
        if x.get('playlistId') and not str(x.get('browseId') or '').startswith('MPRE'): return Entry(t, 'p', node=lambda: self.playlist(t, x['playlistId']), sub=str(x.get('description') or who or ''), right=str(x.get('count') or ''), art=self.pic(x))
        if str(x.get('browseId') or '').startswith('MPRE'): return Entry(t, 'D', node=lambda: self.album(t, x['browseId']), sub=who or str(x.get('year') or ''), right=str(x.get('year') or ''), art=self.pic(x))
    def things(self, l): return [e for e in (self.thing(x) for x in l if x) if e]
    def root(self):
        def home(): return [Entry(s['title'], 'p', node=lambda i=i, s=s: Node(s['title'], i), right=str(len(i))) for s in self.api.get_home(limit=8) if (i := self.things(s.get('contents') or []))]
        return Node('YouTube Music', [Entry('Liked songs', 'n', node=lambda: self.node('Liked songs', 'liked', lambda: self.songs(self.api.get_liked_songs(limit=3000)['tracks']))),
            Entry('Playlists', 'p', node=lambda: self.node('Playlists', 'playlists', lambda: self.things(self.api.get_library_playlists(limit=500)))),
            Entry('Albums', 'D', node=lambda: self.node('Albums', 'albums', lambda: self.things(self.api.get_library_albums(limit=500)))),
            Entry('For you', 'x', node=lambda: self.node('For you', 'home', home), sub='Picked by YouTube Music')])
