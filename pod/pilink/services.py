"""Spotify and YouTube Music: signing in, what is in the library, and playing."""
import base64, hashlib, json, os, queue, secrets, shutil, threading, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from browser import Browser
from library import Entry, Node, Track, clock, log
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

DAC = "plug:'dmix:CARD=IQaudIODAC,DEV=0,RATE=44100'"        # shared, so one player need not wait for another to let go
class Web:
    """The browser both services play in: Spotify's Web Playback SDK and the YouTube Music site, signed in as the user."""
    def __init__(self, work, changed, extra=()):
        self.work, self.changed = work, changed; self.b = Browser(HOME + '/browser', device=DAC, extra=extra); self.lock, self.signing, self.on_start = threading.RLock(), None, []
    def control(self):
        """The browser, running and listening to us (for other threads: it takes a while)."""
        with self.lock:
            if self.signing: raise PermissionError('signing in')
            if not self.b.running():
                h = self.b.profile + '/WidevineCdm'; os.makedirs(h, exist_ok=True)      # where Debian's browser looks for the playback component
                with open(h + '/latest-component-updated-widevine-cdm', 'w') as f: f.write('{"Path":"/opt/WidevineCdm"}')
                self.b.start(['about:blank']); self.b.ready()
            return self.b
    def sign_in(self, name, url):
        with self.lock: self.signing = name; self.b.start([url], control=False); p = self.b.p
        self.work.post(self.changed); threading.Thread(target=lambda: (p.wait(), self.signed(p)), daemon=True).start()     # closing the window finishes it
    def finish(self): self.b.stop()
    in_use = staticmethod(lambda: False)
    def rest(self):
        """Closes the browser when nothing plays in it: that frees the DAC, the processor and the memory."""
        with self.lock:
            if not self.signing and not self.in_use(): self.b.stop()
    def signed(self, p):
        with self.lock:
            if p is not self.b.p or not self.signing: return
            self.signing = None
        for f in self.on_start: f()
        self.work.post(self.changed)
    def open(self, url, script, on_event):
        b = self.control(); t = b.get('/json/new?about:blank', 'PUT')
        from browser import Page
        def event(d):
            if d['method'] == 'Runtime.bindingCalled' and d['params']['name'] == 'wbpost': self.work.post(on_event, json.loads(d['params']['payload']))
            elif d['method'] in ('closed', 'Inspector.targetCrashed'): self.work.post(on_event, {'k': 'closed'})
        p = Page(t['webSocketDebuggerUrl'], b.port, event)
        for d in ('Runtime', 'Page', 'Inspector'): p.call(d + '.enable')
        p.call('Runtime.addBinding', name='wbpost')
        if script: p.call('Page.addScriptToEvaluateOnNewDocument', source=script)
        p.call('Page.navigate', url=url); return p

def loud(v): return round((v / 100) ** 3, 5)        # the same curve as mpv, so the wheel feels alike everywhere

class Player(Cached):
    """What Spotify and YouTube have in common. player.py hears of: metadata, playing, paused, seek, not_playing, playback_error."""
    def __init__(self, work, web, art, changed, event, volume): super().__init__(); self.work, self.web, self.art, self.changed, self.event, self.volume = work, web, art, changed, event, volume; self.page, self.ready, self.problem, self.want = None, False, '', None; web.on_start.append(self.check)
    def tell(self, type, **data): self.event(self.icon, {'type': type, 'data': data})
    def js(self, code):
        if self.page and self.page.alive: self.page.js(code)
    def later(self, code): self.work.run(lambda: self.js(code), line=True)
    def volume_changed(self): self.work.run(self.send_volume, line=True)      # the newest value; the rest fall away
    def send_volume(self):
        v = self.volume()
        if v != getattr(self, 'vol_sent', None): self.vol_sent = v; self.js(f'wb.volume({loud(v)})')
    def play(self, id, position=0): self.want = id; self.work.run(lambda: self.start(id) if id == self.want else None, None, lambda e: self.tell('playback_error', uri=id, message=str(e)) if id == self.want else None, line=True)
    def stop(self): self.want = None; self.later('wb.pause()')
    def pause(self, on): self.later('wb.pause()' if on else 'wb.resume()')
    def seek(self, s): self.later(f'wb.seek({float(s)})')

class Spotify(Player):
    """Spotify Web API and Web Playback SDK, with the user's own client ID (Premium)."""
    name, icon = 'Spotify', 's'; callback = 'http://127.0.0.1:8888/callback'; scopes = 'streaming user-read-email user-read-private user-library-read playlist-read-private playlist-read-collaborative user-follow-read user-read-playback-state user-modify-playback-state'
    def __init__(self, *a):
        super().__init__(*a); self.file = HOME + '/spotify.json'; self.access, self.until, self.device, self.came, self.tlock, self.last, self.fresh, self.alias = '', 0, None, threading.Event(), threading.Lock(), {}, False, {}
        try: self.keys = json.load(open(self.file))
        except (OSError, ValueError): self.keys = {}
        self.check()
    def save(self):
        fd = os.open(self.file + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f: json.dump(self.keys, f)
        os.replace(self.file + '.new', self.file)
    # signing in
    def sign_in(self, client=''):
        client = client.strip() or self.keys.get('client', '')
        if not (len(client) == 32 and client.isalnum()): self.problem = 'That is not a client ID: it has 32 letters and digits.'; return
        self.keys['client'] = client; self.save(); self.problem = ''; self.verifier, self.state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
        q = {'client_id': client, 'response_type': 'code', 'redirect_uri': self.callback, 'scope': self.scopes, 'code_challenge_method': 'S256', 'code_challenge': base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip('='), 'state': self.state}
        self.web.sign_in('spotify', 'https://accounts.spotify.com/authorize?' + urllib.parse.urlencode(q))
    def came_back(self, q):
        """Spotify sent the browser back to us; True if that was all right."""
        if not q.get('code') or not secrets.compare_digest(q.get('state', ''), getattr(self, 'state', '') or 'x'): self.problem = 'Spotify did not allow it: ' + str(q.get('error', 'try again'))[:80]; return False
        try: self.token({'grant_type': 'authorization_code', 'code': q['code'], 'redirect_uri': self.callback, 'code_verifier': self.verifier})
        except Exception as e: log('spotify sign-in:', e); self.problem = 'Spotify refused the sign-in. Check the client ID and the redirect address.'; return False
        self.state = ''; return True
    def token(self, body=None):
        with self.tlock:
            if not body:
                if time.monotonic() < self.until: return self.access
                if not self.keys.get('refresh'): raise PermissionError('not signed in')
                body = {'grant_type': 'refresh_token', 'refresh_token': self.keys['refresh']}
            r = urllib.request.Request('https://accounts.spotify.com/api/token', urllib.parse.urlencode({**body, 'client_id': self.keys['client']}).encode(), {'Content-Type': 'application/x-www-form-urlencoded'})
            try:
                with urllib.request.urlopen(r, timeout=20) as x: d = json.load(x)
            except urllib.error.HTTPError as e:
                if e.code == 400 and 'refresh_token' in body: self.keys.pop('refresh', None); self.save(); raise PermissionError('signed out') from None
                raise
            self.access, self.until = d['access_token'], time.monotonic() + d['expires_in'] - 120
            if d.get('refresh_token'): self.keys['refresh'] = d['refresh_token']; self.save()
            return self.access
    def check(self):
        def good(me): self.ready = me.get('product', 'premium') == 'premium'; self.problem = '' if self.ready else 'This account is not Premium.'; self.changed()
        def bad(e): self.ready = False; self.problem = self.problem or ('Spotify signed the Pi out. Connect again.' if str(e) == 'signed out' else f'Spotify did not answer ({type(e).__name__}).'); self.changed()
        if self.keys.get('refresh') and not self.web.signing: self.work.run(lambda: self.api('/me'), good, bad)
    def sign_out(self): self.stop(); self.keys.pop('refresh', None); self.save(); self.ready, self.until, self.page, self.device, self.problem = False, 0, None, None, ''; self.c.clear()
    def api(self, path, method='GET', body=None):
        for n in range(4):
            r = urllib.request.Request(path if path.startswith('https://api.spotify.com/') else 'https://api.spotify.com/v1' + path, None if body is None else json.dumps(body).encode(), {'Authorization': 'Bearer ' + self.token(), 'Content-Type': 'application/json'}, method=method)
            try:
                with urllib.request.urlopen(r, timeout=20) as x: d = x.read(); return json.loads(d) if d[:1] in b'{[' and d else None
            except urllib.error.HTTPError as e:
                if e.code == 401 and n == 0: self.until = 0; continue
                if e.code == 429 and n < 3 and int(e.headers.get('Retry-After') or 1) <= 20: time.sleep(int(e.headers.get('Retry-After') or 1) + .2); continue
                if e.code in (502, 503) and n < 3: time.sleep(1); continue
                raise RuntimeError(f'Spotify {e.code}: {e.read(300).decode("utf8", "replace")}') from None
    # playing
    def open(self):
        if self.page and self.page.alive and self.device: return
        self.came.clear(); self.vol_sent = None; self.page = self.web.open('http://127.0.0.1:8888/spotify', None, self.heard)
        for n in range(40):
            if self.came.wait(1): return
            if not self.want: raise InterruptedError('something else plays now')
            if n in (11, 25): log('spotify player is slow, loading it again'); self.page.call('Page.reload')
        raise TimeoutError('the Spotify player did not start')
    def start(self, uri):
        self.open(); self.send_volume(); body = {'uris': [uri]}
        for n in range(3):
            try: self.api(f'/me/player/play?device_id={self.device}', 'PUT', body); return
            except RuntimeError as e:
                if n == 2 or ' 404' not in str(e): raise      # 404: Spotify has not seen the new player yet
                time.sleep(1)
    def play(self, uri, position=0): self.fresh = True; super().play(uri)
    def skip(self, d): self.later('wb.next()' if d > 0 else 'wb.prev()')
    def heard(self, m):
        k = m['k']
        if k == 'ready': self.device = m['id']; self.came.set(); log('spotify player ready'); self.volume_changed()
        elif k in ('not_ready', 'closed'): self.device = None
        elif k == 'error':
            log('spotify player:', m['type'], m['message'])
            if m['type'] == 'playback_error': self.tell('playback_error', uri=self.want, message=m['message'])
            elif m['type'] != 'autoplay_failed': self.problem = 'The Spotify player says: ' + m['message'][:120]; self.changed()
        elif k == 'state':
            s, l = m, self.last; self.last = s
            if not s.get('uri'): self.tell('paused'); return
            # a song we asked for is there when the song changes, or, if it is the same one again, when it runs from the start;
            # late news of the song before is neither
            if s['uri'] != l.get('uri') or self.fresh and s['uri'] == self.alias.get(self.want, self.want) and not s['paused'] and s['position'] < 3000:
                if self.fresh: self.alias[self.want] = s['uri']
                self.fresh = False; self.tell('metadata', **{x: s[x] for x in ('uri', 'name', 'artist_names', 'album_name', 'album_cover_url', 'position', 'duration')}, codec='AAC', bitrate=256)
            if s['paused'] and s['position'] == 0 and s['uri'] in s['before'] and not l.get('over'): s['over'] = True; self.tell('not_playing', uri=s['uri']); return       # this is how the SDK says: finished
            if s['paused'] and s['position'] == 0 and l.get('over'): s['over'] = True; return
            if not s['loading']: self.tell('seek', position=s['position']); self.tell('paused' if s['paused'] else 'playing', uri=s['uri'])
    # library
    def track(self, uri, t):
        al = t.get('album') or {}; im = al.get('images') or t.get('images') or []
        return Track(uri, t.get('name') or 'Unknown', ', '.join(t.get('artist_names') or [a['name'] for a in t.get('artists') or []]), t.get('album_name') or al.get('name') or '', '', t.get('track_number') or 0, (t.get('duration_ms') or t.get('duration') or 0) / 1000, '', t.get('album_cover_url') or self.pic(im), 's')
    @staticmethod
    def pic(l): return min(l, key=lambda i: abs((i.get('width') or 300) - 300))['url'] if l else ''
    def every(self, path, most=5000):
        out = []
        while path and len(out) < most: d = self.api(path); d = d.get('artists') or d; out += d.get('items') or []; path = d.get('next')
        return [x for x in out if x]
    def songs(self, path, album=None):
        out = []
        for x in self.every(path):
            t = x.get('item') or x.get('track') or x
            if isinstance(t, dict) and t.get('type') == 'track' and str(t.get('uri')).startswith('spotify:track:'): out.append(song(self.track(t['uri'], {**t, 'album': album} if album else t)))
        return out
    def album(self, a): return Entry(a['name'], 'D', node=lambda: self.node(a['name'], a['id'], lambda: self.songs(f"/albums/{a['id']}/tracks?limit=50", a)), sub=', '.join(x['name'] for x in a.get('artists') or []), right=str(a.get('release_date') or '')[:4], art=self.pic(a.get('images') or []))
    def root(self):
        n = lambda title, key, get, style=0: lambda: self.node(title, key, get, style)
        def playlists(): return [Entry(p.get('name') or 'Unnamed', 'p', node=n(p.get('name') or '', p['id'], lambda p=p: self.songs(f"/playlists/{p['id']}/items?limit=50")), sub=(p.get('owner') or {}).get('display_name') or '', right=str((p.get('items') or p.get('tracks') or {}).get('total') or ''), art=self.pic(p.get('images') or [])) for p in self.every('/me/playlists?limit=50')]
        def artists(): return [Entry(a['name'], 'A', node=n(a['name'], a['id'], lambda a=a: [self.album(x) for x in self.every(f"/artists/{a['id']}/albums?include_groups=album,single&limit=10", 100)]), art=self.pic(a.get('images') or [])) for a in self.every('/me/following?type=artist&limit=50')]
        return Node('Spotify', [Entry('Liked Songs', 'n', node=n('Liked Songs', 'liked', lambda: self.songs('/me/tracks?limit=50'))), Entry('Playlists', 'p', node=n('Playlists', 'playlists', playlists)),
            Entry('Albums', 'D', node=n('Albums', 'albums', lambda: [self.album(x['album']) for x in self.every('/me/albums?limit=50')], 4)), Entry('Artists', 'A', node=n('Artists', 'artists', artists))])

def song(t): return Entry(t.title, 'n', track=t, sub=' - '.join(x for x in (t.artist, t.album if t.album != t.title else '') if x) or 'Unknown artist', right=clock(t.length) if t.length else '', art=t.art)

class YouTube(Player):
    """YouTube Music: its own site plays, in the signed-in browser; the same sign-in reads the library."""
    name, icon = 'YouTube Music', 'y'; site = 'https://music.youtube.com/'
    link = 'https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2Fsignin%3Faction_handle_signin%3Dtrue%26app%3Ddesktop%26next%3Dhttps%253A%252F%252Fmusic.youtube.com%252F'
    script = r"""(()=>{if(window.wb||location.host!=='music.youtube.com'||window.top!==window)return;
      let vol=0,want='',on=false,over=false;const end=()=>{if(on&&!over){over=true;post('ended',{id:want})}};const post=(k,v)=>wbpost(JSON.stringify(Object.assign({k:k},v))),mp=()=>document.querySelector('#movie_player'),med=()=>document.querySelector('video'),
      id=()=>{try{return mp().getVideoData().video_id}catch(e){return ''}},ad=()=>{const m=mp();return !!m&&m.classList.contains('ad-showing')},
      fix=m=>{if(Math.abs(m.volume-vol)>.0005)m.volume=vol;if(m.muted&&vol>0)m.muted=false};
      const say=k=>{const m=med();if(m)post(k,{id:id(),t:m.currentTime,d:m.duration||0,ad:ad()})};
      window.wb={volume:v=>{vol=v;const m=med();if(m)fix(m)},pause:()=>{const m=med();if(m)m.pause()},resume:()=>{const m=med();if(m)m.play()},seek:s=>{const m=med();if(m)m.currentTime=s},
        want:w=>{want=w;on=over=false},load:w=>{want=w;on=over=false;const m=mp();if(!m||!m.loadVideoById)return false;m.loadVideoById(w);return true}};
      const play=HTMLMediaElement.prototype.play;HTMLMediaElement.prototype.play=function(){this.volume=vol;return play.apply(this,arguments)};
      for(const e of ['loadstart','loadedmetadata','play','volumechange'])document.addEventListener(e,x=>fix(x.target),true);
      document.addEventListener('playing',x=>{const i=id();if(want&&i&&i!==want&&!ad()){x.target.pause();end();return}if(ad())return;on=true;if(over){x.target.pause();return}say('playing')},true);
      for(const e of ['timeupdate','durationchange'])document.addEventListener(e,x=>{const i=id();if(on&&i&&i!==want&&!ad()){x.target.pause();end()}},true);      // it went on by itself, without a gap
      document.addEventListener('pause',x=>{if(!x.target.ended)say('pause')},true);document.addEventListener('seeked',()=>say('seeked'),true);
      document.addEventListener('waiting',()=>say('waiting'),true);
      document.addEventListener('ended',x=>{if(ad())return;x.target.pause();end()},true);post('hello',{});})()"""
    def __init__(self, *a): super().__init__(*a); self.api, self.hello = None, threading.Event(); self.check() if os.path.isdir(self.web.b.profile) else None
    def sign_in(self, _=''): self.problem = ''; self.web.sign_in('youtube', self.link)
    def check(self):
        def job():
            from ytmusicapi import YTMusic
            from browser import Page
            b = self.web.control(); p = Page(b.get('/json/version')['webSocketDebuggerUrl'], b.port)
            def cookies(*hosts): return {x['name']: x['value'] for x in p.call('Storage.getCookies')['cookies'] if x['domain'] in hosts}
            c = cookies('.youtube.com', 'music.youtube.com')
            if '__Secure-3PAPISID' not in c and 'SID' in cookies('.google.com'):       # signed in to Google only: YouTube's own link finishes it
                t = self.web.open(self.link, None, lambda m: None); end = time.monotonic() + 25
                while '__Secure-3PAPISID' not in c and time.monotonic() < end: time.sleep(1); c = cookies('.youtube.com', 'music.youtube.com')
                t.call('Page.close')
            p.ws.close()
            if '__Secure-3PAPISID' not in c: raise PermissionError('not signed in')
            y = YTMusic({'cookie': '; '.join(f'{k}={v}' for k, v in c.items()), 'authorization': 'SAPISIDHASH x', 'x-goog-authuser': '0', 'origin': 'https://music.youtube.com', 'content-type': 'application/json', 'accept': '*/*'}); y.get_library_playlists(limit=1); return y
        def good(y): self.api, self.ready, self.problem = y, True, ''; self.changed(); self.work.run(self.web.rest)
        def bad(e): self.api, self.ready = None, False; self.problem = '' if isinstance(e, PermissionError) else 'YouTube Music did not answer. Try connecting again.'; self.changed(); self.work.run(self.web.rest)
        if not self.web.signing: self.work.run(job, good, bad)
    def sign_out(self):
        from browser import Page
        self.stop(); b = self.web.control()
        p = Page(b.get('/json/version')['webSocketDebuggerUrl'], b.port)
        keep = [{k: x[k] for k in ('name', 'value', 'domain', 'path', 'secure', 'httpOnly', 'expires') if k in x} for x in p.call('Storage.getCookies')['cookies'] if not ('google' in x['domain'] or 'youtube' in x['domain'])]
        p.call('Storage.clearCookies'); p.call('Storage.setCookies', cookies=keep) if keep else None; p.ws.close()
        if self.page: self.page.call('Page.close')
        self.api, self.ready, self.page = None, False, None; self.c.clear()
    label = 'YT MUSIC'
    def start(self, vid):
        url = f'{self.site}watch?v={vid}'; self.ended = False
        if self.page and self.page.alive:
            self.send_volume()
            if self.page.js(f'!!window.wb&&wb.load({json.dumps(vid)})'): return
            self.hello.clear(); self.page.call('Page.navigate', url=url)
        else: self.hello.clear(); self.page = self.web.open(url, self.script, self.heard)
        if not self.hello.wait(25): raise TimeoutError('YouTube Music did not open')
        self.vol_sent = None; self.js(f'wb.want({json.dumps(vid)})'); self.send_volume()
    def heard(self, m):
        k, vid = m['k'], m.get('id')
        if k == 'hello': self.hello.set(); self.vol_sent = None; self.volume_changed(); return
        if k == 'closed': self.page = None; return
        if not self.want or vid != self.want or m.get('ad'): return
        if k == 'playing':
            if m.get('d'): self.tell('metadata', uri=vid, position=m['t'] * 1000, duration=m['d'] * 1000, codec=self.label)
            self.tell('playing', uri=vid)
        elif k == 'seeked': self.tell('seek', position=m['t'] * 1000)
        elif k == 'pause': self.tell('paused', uri=vid)
        elif k == 'ended': self.tell('not_playing', uri=vid)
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
            Entry('Albums', 'D', node=lambda: self.node('Albums', 'albums', lambda: self.things(self.api.get_library_albums(limit=500)), 4)),
            Entry('For you', 'x', node=lambda: self.node('For you', 'home', home), sub='Picked by YouTube Music')])
