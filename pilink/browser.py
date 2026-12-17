"""A Chromium on the Pi that runs the services' own players, and a small way to talk to it (DevTools protocol)."""
import json, os, signal, subprocess, threading, time, urllib.request
class Browser:
    """One browser with its own profile. While signing in it is an ordinary window; while playing, this program is
    connected to it through a port that only this machine can reach."""
    def __init__(self, profile, display=':1', port=9333, device='plughw:CARD=IQaudIODAC,DEV=0', extra=()): self.profile, self.display, self.port, self.device, self.extra, self.p = profile, display, port, device, list(extra), None
    def running(self): return bool(self.p and self.p.poll() is None)
    def start(self, urls, control=True):
        self.stop(); os.makedirs(self.profile, mode=0o700, exist_ok=True)
        a = ['chromium', f'--user-data-dir={self.profile}', '--password-store=basic', '--no-first-run', '--no-default-browser-check', '--hide-crash-restore-bubble', '--window-size=1100,800', f'--alsa-output-device={self.device}', '--disable-features=MediaRouter,HardwareMediaKeyHandling', '--autoplay-policy=no-user-gesture-required']
        if control: a += [f'--remote-debugging-port={self.port}', f'--remote-allow-origins=http://127.0.0.1:{self.port}', '--disable-background-timer-throttling', '--disable-backgrounding-occluded-windows', '--disable-renderer-backgrounding', '--window-position=0,0']
        self.p = subprocess.Popen(a + self.extra + list(urls), env=dict(os.environ, DISPLAY=self.display), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True); return self.p
    def stop(self):
        if not self.running(): return
        os.kill(self.p.pid, signal.SIGTERM)     # lets it save its sign-ins
        try: self.p.wait(10)
        except subprocess.TimeoutExpired: os.killpg(self.p.pid, signal.SIGKILL); self.p.wait()
    def get(self, path, method='GET'):
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method), timeout=5) as r: return json.load(r)
    def ready(self, seconds=40):
        end = time.monotonic() + seconds
        while True:
            try: return self.get('/json/version')
            except OSError:
                if time.monotonic() > end or not self.running(): raise
                time.sleep(.3)
    def page(self, match, on_event=None, seconds=20):
        end = time.monotonic() + seconds
        while True:
            for t in self.get('/json'):
                if t['type'] == 'page' and match in t['url']: return Page(t['webSocketDebuggerUrl'], self.port, on_event)
            if time.monotonic() > end: raise LookupError(match)
            time.sleep(.3)
class Page:
    def __init__(self, url, port, on_event=None):
        import websocket
        self.ws = websocket.create_connection(url, origin=f'http://127.0.0.1:{port}', timeout=None); self.n, self.wait, self.lock, self.on_event, self.alive = 0, {}, threading.Lock(), on_event, True
        threading.Thread(target=self.listen, daemon=True).start()
    def listen(self):
        try:
            while m := self.ws.recv():
                d = json.loads(m)
                if 'id' in d:
                    w = self.wait.pop(d['id'], None)
                    if w: w[1] = d; w[0].set()
                elif self.on_event: self.on_event(d)
        except Exception: pass
        self.alive = False
        for w in list(self.wait.values()): w[0].set()
        if self.on_event: self.on_event({'method': 'closed'})
    def call(self, method, timeout=20, **params):
        w = [threading.Event(), None]
        with self.lock: self.n += 1; n = self.n; self.wait[n] = w; self.ws.send(json.dumps({'id': n, 'method': method, 'params': params}))
        if not w[0].wait(timeout) or w[1] is None: raise TimeoutError(method)
        if 'error' in w[1]: raise RuntimeError(w[1]['error'].get('message'))
        return w[1]['result']
    def js(self, code, timeout=20):
        r = self.call('Runtime.evaluate', timeout, expression=code, awaitPromise=True, returnByValue=True, userGesture=True)
        if 'exceptionDetails' in r: raise RuntimeError(r['exceptionDetails'].get('exception', {}).get('description', 'script error')[:200])
        return r['result'].get('value')
