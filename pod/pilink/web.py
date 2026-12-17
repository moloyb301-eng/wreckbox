"""Two small sites. The page for connecting accounts listens on the private (Tailscale) address, for the user's own
devices. The other listens on this machine only: Spotify's player page, its token, and where its sign-in comes back."""
import json, os, queue, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from library import log
HERE = os.path.dirname(os.path.abspath(__file__)); LOCAL = '127.0.0.1:8888'
class Base(BaseHTTPRequestHandler):
    where = ''
    def log_message(self, *a): pass
    def allowed(self):      # not through another site's name or page
        if self.headers.get('Host') == self.where and self.headers.get('Origin') in (None, 'http://' + self.where) and (self.command == 'GET' or self.headers.get('Content-Type') == 'application/json'): return True
        self.send_error(403)
    def give(self, b, kind='text/html; charset=utf-8', code=200):
        self.send_response(code); self.send_header('Content-Type', kind); self.send_header('Content-Length', str(len(b))); self.send_header('X-Frame-Options', 'DENY'); self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(b)
def serve(where, handler):
    h, p = where.rsplit(':', 1); handler.where = where; s = ThreadingHTTPServer((h, int(p)), handler); s.daemon_threads = True; threading.Thread(target=s.serve_forever, daemon=True).start()
class Pages:
    def __init__(self, where, work): self.work, self.where, self.clients, self.lock, self.web = work, where, set(), threading.Lock(), None; self.local()
    def connect(self, web, spotify, youtube):
        self.web, self.spotify, self.youtube = web, spotify, youtube; me = self
        actions = {'/spotify/connect': lambda b: spotify.sign_in(str(b.get('client', ''))), '/spotify/out': lambda b: spotify.sign_out(), '/youtube/connect': lambda b: youtube.sign_in(), '/youtube/out': lambda b: youtube.sign_out(), '/done': lambda b: web.finish()}
        class H(Base):
            def do_POST(self):
                if not self.allowed(): return
                try: b = json.loads(self.rfile.read(min(int(self.headers.get('Content-Length') or 0), 2000)) or b'{}'); f = actions[self.path]; assert isinstance(b, dict)
                except (ValueError, KeyError, AssertionError): self.send_error(400); return
                log('page:', self.path); me.work.run(lambda: f(b), lambda _: me.changed()); self.send_response(204); self.end_headers()
            def do_GET(self):
                if not self.allowed(): return
                if self.path == '/': self.give(open(HERE + '/connect.html', 'rb').read())
                elif self.path in ('/urbanist.ttf', '/doto.ttf'): self.give(open(f'{HERE}/fonts{self.path}', 'rb').read(), 'font/ttf')
                elif self.path == '/events': me.events(self)
                else: self.send_error(404)
        serve(self.where, H); log(f'page: http://{self.where}')
    def local(self):
        me = self
        class L(Base):
            def do_POST(self):      # the page must be our own: a browser always says where a POST comes from
                if not self.allowed(): return
                if self.path != '/token' or self.headers.get('Origin') != 'http://' + LOCAL: self.send_error(403); return
                try: self.give(json.dumps({'token': me.spotify.token()}).encode(), 'application/json')
                except Exception as e: log('no Spotify token:', type(e).__name__); self.send_error(502)
            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                if not self.allowed(): return
                if u.path == '/spotify': self.give(open(HERE + '/spotify.html', 'rb').read())
                elif u.path == '/callback':
                    ok = me.spotify.came_back(dict(urllib.parse.parse_qsl(u.query))); self.give(('<!doctype html><body style="background:#08080a;color:#f0f0f0;font:22px sans-serif;padding:60px">' + ('Spotify is connected. This window closes by itself.' if ok else 'That did not work. Go back to the WreckBox page to see why.')).encode())
                    threading.Timer(2, me.web.finish).start()
                else: self.send_error(404)
        serve(LOCAL, L)
    def events(self, h):
        q = queue.Queue(); q.put(1)
        with self.lock: self.clients.add(q)
        try:
            h.send_response(200); h.send_header('Content-Type', 'text/event-stream'); h.send_header('Cache-Control', 'no-store'); h.end_headers()
            while True:
                try: q.get(timeout=25); m = b'data: ' + json.dumps(self.state()).encode()
                except queue.Empty: m = b': still here'
                h.wfile.write(m + b'\n\n'); h.wfile.flush()
        except OSError: pass
        finally:
            with self.lock: self.clients.discard(q)
    def state(self):
        g = self.web.signing
        return {x.name.split()[0].lower(): {'ready': x.ready, 'busy': g == n, 'other': bool(g) and g != n, 'problem': x.problem, 'client': getattr(x, 'keys', {}).get('client', '')} for x, n in ((self.spotify, 'spotify'), (self.youtube, 'youtube'))}
    def changed(self):
        with self.lock:
            for q in self.clients: q.put(1)
