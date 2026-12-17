"""WreckBox on the iPod: feeds its lists and now playing screen over USB serial, and plays the music on this Pi.
Usage: player.py [--tty PATH] [--silent] [FOLDER...]      (a folder of music, or an iPod's root)"""
import argparse, glob, os, random, select, signal, socket, sys, termios, time, tty
from audio import Audio
from library import AMB, BIG, THUMB, Art, Entry, Library, Node, log
from services import Spotify, Web, Work, YouTube
from phone import Phone
from web import Pages
def clean(s, n=95): return ''.join(c if c.isprintable() else ' ' for c in str(s)).encode()[:n].decode('utf8', 'ignore')

class Player:
    """One queue for all sources. The position is worked out from the clock and put right when a player reports it.
    Files go through mpv; Spotify and YouTube Music through their own players in the browser (services.py)."""
    def __init__(self, audio, work):
        self.a, self.work, self.services = audio, work, {}
        self.queue, self.i, self.playing, self.pos, self.at, self.vol, self.fails = [], 0, False, 0, 0, 40, 0; audio.volume(self.vol)
        self.loading, self.on, self.uri, self.expect, self.remote, self.cold, self.notice = False, '', '', False, False, False, lambda m: None; self.phone, self.rest = None, lambda: None
    @property
    def track(self): return self.queue[self.i] if self.queue else None
    def position(self):
        p = self.pos + (time.monotonic() - self.at if self.playing and not self.loading else 0)
        return min(p, self.track.length or p) if self.track else 0
    def mark(self, s): self.pos, self.at = max(0, s), time.monotonic()
    def load(self):
        t = self.track; was, self.on = self.on, t.source; self.remote, self.cold = False, False; self.mark(0)
        if was in self.services and was != t.source: self.services[was].stop()
        if t.source == 'l':
            self.loading = True; self.a.stop()
            def job(): self.rest() if was in self.services else None; return self.phone.copy(t) if t.path.startswith('phone:') else t.path
            def go(path):
                if self.track is t and self.on == 'l': self.a.load(path, not self.playing); self.notice(None)
            def bad(e):
                if self.track is t and self.on == 'l': self.failed('Phone is not connected' if not self.phone.ready else 'Cannot play this')
            if t.path.startswith('phone:'): self.phone.keep = {x.path for x in self.queue[self.i:self.i + 2]}
            if was in self.services or t.path.startswith('phone:'): self.work.run(job, go, bad, line=True)
            else: go(t.path)
            return
        self.a.stop()
        if not self.playing:    # the end of the queue: ready to start again, but nothing to load yet
            self.cold, self.loading = True, False; self.services[t.source].stop(); return
        if not self.services[t.source].ready: self.failed(self.services[t.source].name + ' is not connected'); return
        self.loading, self.expect, self.uri = True, True, t.path; self.services[t.source].play(t.path)
    def failed(self, why):
        """Goes on with the next song, but not for ever."""
        log('cannot play', self.track.title, '-', why); self.fails += 1
        if self.fails > 3 or len(self.queue) == 1 or self.on in self.services and not self.services[self.on].ready: self.playing, self.loading, self.cold = False, False, self.on != 'l'; self.a.stop()
        else: self.skip(1)
        self.notice(why)
    def start(self, queue, i): self.queue, self.i, self.playing, self.fails = queue, i, True, 0; self.load()
    def toggle(self):
        if not self.track: return
        self.mark(self.position()); self.playing = not self.playing
        if self.cold: self.load()
        elif self.on in self.services: self.services[self.on].pause(not self.playing)
        else: self.a.pause(not self.playing)
    def seek(self, s):
        self.mark(min(s, max(0, self.track.length - 1)))
        if not self.cold: (self.services.get(self.on) or self.a).seek(self.pos)
    def volume(self, v):
        self.vol = max(0, min(v, 100)); self.a.volume(self.vol)
        if self.on in self.services: self.services[self.on].volume_changed()
    def skip(self, d):
        if not self.track: return
        if self.remote: self.services['s'].skip(d); return
        if d < 0 and self.position() > 3: self.seek(0); return
        if 0 <= self.i + d < len(self.queue): self.i += d
        elif d > 0: self.i, self.playing = 0, False     # end of the queue
        self.load()
    def play_next(self, t): self.queue = self.queue[:self.i + 1] + [t] + self.queue[self.i + 1:]
    def event(self, e):
        """From mpv. True if the iPod has to hear about it."""
        k = e.get('event')
        if self.on != 'l' or not self.track: return
        if k == 'playback-restart':
            if self.loading: self.mark(self.pos)
            self.fails, self.loading = 0, False; self.a.ask_position(); n = self.queue[self.i + 1:self.i + 2]
            if n and n[0].path.startswith('phone:') and self.phone.ready: self.work.run(lambda: self.phone.copy(n[0]) if n[0].path in self.phone.keep else None, line=True)     # so that it follows at once
            return True
        elif k == 'end-file' and e.get('reason') == 'eof': self.skip(1); return True
        elif k == 'end-file' and e.get('reason') == 'error': self.failed('Cannot play this'); return True
        elif e.get('request_id') == 7 and isinstance(e.get('data'), (int, float)):
            moved = abs(self.position() - e['data']) > .3; self.mark(e['data']); return moved
    def web_event(self, who, e):
        """From Spotify or YouTube Music."""
        k, d = e['type'], e['data']; uri = d.get('uri')
        if k == 'metadata':
            if self.on != who or not self.expect and uri != self.uri:
                if who != 's' or d.get('name') is None: return
                self.a.stop()       # chosen in the Spotify app on another device
                if self.on in self.services and self.on != 's': self.services[self.on].stop()
                self.queue, self.i, self.on, self.remote, self.playing, self.cold = [self.services['s'].track(uri, d)], 0, 's', True, True, False
            self.expect, self.uri = False, uri; t = self.track; self.mark((d.get('position') or 0) / 1000)
            t.length = (d.get('duration') or 0) / 1000 or t.length; t.art = t.art or d.get('album_cover_url') or ''
            t.format = d['codec'] + (f" {d['bitrate']} KBPS" if d.get('bitrate') else '')
        elif self.on != who or self.cold: return
        elif k == 'playback_error': self.expect = False; self.failed(self.services[who].name + ' would not play this')
        elif self.expect: return        # still about the song before
        elif k == 'playing':
            if self.playing and not self.loading: return
            self.mark(self.position()); self.loading, self.playing, self.fails = False, True, 0
        elif k == 'paused':
            if not self.playing or self.loading: return
            self.mark(self.position()); self.playing = False
        elif k == 'seek':
            moved = abs(self.position() - d['position'] / 1000) > .7; self.mark(d['position'] / 1000)
            if not moved: return
        elif k == 'not_playing':
            if uri != self.uri: return
            if self.remote: self.playing = False
            else: self.skip(1)
        else: return
        self.notice(None)

class Session:
    """The iPod's screens: a stack of lists, with now playing on top."""
    def __init__(self, player, library, art, work, services, where):
        self.p, self.lib, self.art, self.work, self.services, self.where, self.out, self.asked = player, library, art, work, services, where, bytearray(), {}
        self.art_wait = self.art_sent = self.amb = None; self.flow, self.hinted, self.want_big, self.want_amb = True, False, set(), None     # albums as covers side by side
        self.ids, self.open, self.np, self.stack, self.nums, self.keys = 0, False, False, [], {'': 0}, ['']
        self.push(Node('WreckBox', self.home(), 1))
    def num(self, key):     # covers have small numbers on the iPod
        if key not in self.nums: self.nums[key] = len(self.keys); self.keys.append(key)
        return self.nums[key]
    def home(self):
        e = [Entry('My Library', 'n', node=self.lib.root, sub=f'{len(self.lib.tracks)} songs'), *([Entry('Phone', 'n', node=self.p.phone.root, sub=f'{len(self.p.phone.tracks)} songs')] if self.p.phone.ready else []),
*(Entry(x.name, x.icon, node=x.root, sub='Connected') if x.ready else Entry(x.name, x.icon, action='Sign in at ' + self.where, sub='Not connected yet') for x in self.services)]
        if self.p.track: e.insert(0, Entry('Now Playing', 'r', action='np', sub=self.p.track.title, art=self.p.track.art))
        return e
    def push(self, node):
        self.ids += 1; self.stack.append([self.ids, node, 0])
        if not node.load: return
        def show(items):
            top = next((x for x in self.stack if x[1] is node), None)
            if not top: return
            self.ids += 1; top[0], top[2], node.items, node.load = self.ids, 0, items, None
            if self.open and not self.np and self.stack[-1] is top: self.show_list()
        node.items = [Entry('Loading...', '?')]; self.work.run(node.load, show, lambda e: show([Entry('Could not load this', '?', sub='Go back and try again')]))
    def cover(self, key, ext):
        """A cover that is here, or None: it is then fetched, and the iPod told."""
        if not key.startswith('http'): return self.art.get(key, ext)
        d = self.art.get(self.art.key(key), ext)
        if d is None and time.monotonic() - self.asked.get(key, -60) > 30:
            self.asked[key] = time.monotonic(); self.work.run(lambda: self.art.fetch(key), lambda _: self.cover_came(key))
        return d
    def cover_came(self, key):
        if not self.open: return
        if d := self.art.get(self.art.key(key), 'thumb'): self.raw(('T', self.num(key), THUMB, THUMB), d)
        if key in self.want_big: self.want_big.discard(key); self.send_big(key)
        if key == self.want_amb: self.ambient(key)
        if self.p.track and self.p.track.art == key: self.amb = None if self.amb == key else self.amb; self.state()
    def notice(self, m):
        if self.open: self.state(); self.send('M', m) if m else None
    def send(self, *f): self.out += '\t'.join(clean(x) for x in f).encode() + b'\n'
    def refresh_home(self):
        top, e = self.stack[0], self.home(); d = len(e) - len(top[1].items)
        if d: self.ids += 1; top[0] = self.ids; top[2] = max(0, min(top[2] + d, len(e) - 1))
        top[1] = Node('WreckBox', e, 1); return d
    def flowing(self): n = self.stack[-1][1]; return bool(n.style & 4 and self.flow and not n.load and len(n.items) > 1)
    def send_big(self, key):
        if d := self.cover(key, 'big'): self.raw(('C', self.num(key), BIG, BIG), d)
        else: self.want_big.add(key)
    def ambient(self, key):
        """The background goes with a cover: the album looked at, or the song playing."""
        if self.amb == key: return
        d = self.cover(key, 'amb') if key else None; self.raw(('D', *AMB) if d else ('D', 0, 0), d or b''); self.amb = key; self.want_amb = None if d or not key else key
        if self.want_amb: self.amb = None
    def show_list(self):
        self.np = False; self.want_big.clear(); self.want_amb = None
        if len(self.stack) == 1: self.refresh_home()
        i, n, sel = self.stack[-1]; flow = self.flowing(); self.send('L', i, len(n.items), sel, n.style & ~4 | 4 * flow, n.title); self.current(); self.items(i, sel // 32 * 32, 32)
        if sel % 32 > 24: self.items(i, sel // 32 * 32 + 32, 32)
        if flow and not self.hinted: self.hinted = True; self.send('M', 'Hold Select: list view')
        if not flow: self.ambient(self.p.track.art if self.p.track else '')
    def current(self):
        i, n, _ = self.stack[-1]; t = self.p.track; self.send('X', i, next((k for k, e in enumerate(n.items) if t and e.track is t), -1))
    def items(self, i, start, count):
        for lid, n, _ in self.stack:
            if lid == i:
                for k in range(max(0, start), min(len(n.items), start + min(count, 64))):
                    e = n.items[k]; self.send('I', i, k, e.icon, self.num(e.art), e.text, e.sub, e.right)
                self.send('R', i)
    def raw(self, head, data): self.send(*head); self.out += data
    def state(self):
        t, p = self.p.track, self.p
        if not t: self.send('N', 0, 0, 0, p.vol, 0, 0, 0, 'l', '', '', '', ''); return
        self.send('N', 1 if p.playing and not p.loading else 2 if not p.playing else 3, int(p.position() * 1000), int(t.length * 1000), p.vol, self.num(t.art), p.i, len(p.queue), t.source, t.title, t.artist or 'Unknown artist', t.album, 'LOADING' if p.loading and t.source != 'l' else t.format)
        if self.np or not self.flowing(): self.ambient(t.art)
        self.send_art()
        if not self.np:
            if len(self.stack) == 1: self.refresh_home(); self.items(self.stack[0][0], 0, 8)
            self.current()
    def send_art(self):
        t = self.p.track
        if t and t.art and self.art_wait is None and self.art_sent != t.art and (d := self.cover(t.art, 'big')): self.raw(('A', self.num(t.art), BIG, BIG), d); self.art_wait = t.art
    def show_np(self):
        if not self.p.track: self.send('M', 'Nothing is playing'); return
        self.np = True; self.want_big.clear(); self.state(); self.send('P')
    def handle(self, line):
        f = line.split('\t'); c = f[0]
        if c not in ('VOL', 'TH', 'G', 'ART', 'CV', 'AM'): log('iPod:', *f)
        try: n = [int(x) for x in f[1:]]
        except ValueError: n = []
        if c in ('NP', 'BYE') and len(n) == 2 and n[0] == self.stack[-1][0] and n[1] >= 0: self.stack[-1][2] = n[1]
        if c == 'HELLO':
            if f[1:2] != ['4']: self.open = False; log('the iPod has an older version'); return
            self.open, self.art_wait, self.art_sent, self.amb, self.want_amb = True, None, None, None, None
            self.out[:] = b'\n'     # drop what the iPod missed; end any half sent line
            np = self.np; self.np = True; self.state(); self.show_np() if np and self.p.track else self.show_list()
        elif c == 'BYE': self.open = False
        elif c == 'G' and len(n) == 3: self.items(*n)
        elif c == 'TH' and n and 0 < n[0] < len(self.keys):
            if d := self.cover(self.keys[n[0]], 'thumb'): self.raw(('T', n[0], THUMB, THUMB), d)
        elif c == 'CV' and n and 0 < n[0] < len(self.keys): self.send_big(self.keys[n[0]])
        elif c == 'AM' and n and 0 <= n[0] < len(self.keys):
            if self.flowing() and not self.np: self.ambient(self.keys[n[0]])
        elif c in ('O', 'H') and len(n) == 2 and n[0] == self.stack[-1][0] and 0 <= n[1] < len(self.stack[-1][1].items):
            top = self.stack[-1]; top[2] = n[1]; e = top[1].items[n[1]]
            if c == 'H':
                if top[1].style & 4 and not top[1].load: self.flow = not self.flow; self.show_list()
                elif e.track and self.p.track: self.p.play_next(e.track); self.state(); self.send('M', 'Plays next')
            elif e.action == 'np': self.show_np()
            elif e.action == 'shuffle':
                if l := e.node(): self.p.start(random.sample(l, len(l)), 0); self.show_np()
            elif e.action: self.send('M', e.action)
            elif e.node: self.push(e.node()); self.show_list()
            elif e.track:
                q = [x.track for x in top[1].items if x.track]
                if e.track is not self.p.track: self.p.start(q, q.index(e.track))
                elif not self.p.playing: self.p.toggle()
                self.show_np()
        elif c == 'BACK':
            if self.np: self.show_list()
            elif len(self.stack) > 1: self.stack.pop(); self.show_list()
            else: self.send('M', 'Hold Menu to leave')
        elif c == 'NP': self.show_np()
        elif c == 'B' and len(f) > 1:
            if f[1] == 'next': self.p.skip(1)
            elif f[1] == 'prev': self.p.skip(-1)
            else: self.p.toggle()
            self.state()
        elif c == 'VOL' and n: self.p.volume(n[0])
        elif c == 'SEEK' and n and self.p.track: self.p.seek(n[0] / 1000); self.state()
        elif c == 'ART' and n and 0 <= n[0] < len(self.keys): self.art_wait, self.art_sent = None, self.keys[n[0]]; self.send_art()

def find(path):
    if path: return path if os.path.exists(path) else None
    for t in glob.glob('/sys/class/tty/ttyACM*'):
        try:
            if open(t + '/device/../manufacturer').read().strip() == 'Rockbox.org': return '/dev/' + os.path.basename(t)
        except OSError: pass

def main(a):
    art, work = Art(), Work(); lib = Library(a.folders, art); audio = Audio(['--ao=null'] if a.silent else ['--ao=alsa', '--audio-device=alsa/hw:CARD=IQaudIODAC,DEV=0', '--audio-format=s32']); p = Player(audio, work)
    s = pages = None
    def changed():
        if pages: pages.changed()
        if s and s.open and len(s.stack) == 1 and not s.np: s.show_list()
    web = Web(work, changed, ['--mute-audio'] if a.silent else []); x = (work, web, art, changed, p.web_event, lambda: p.vol)
    web.in_use = lambda: p.on in p.services; p.rest = web.rest; p.phone = phone = Phone(work, art, changed)
    pages = Pages(a.web, work) if a.web else None; spotify, youtube = Spotify(*x), YouTube(*x); p.services = {'s': spotify, 'y': youtube}
    if pages: pages.connect(web, spotify, youtube)
    s = Session(p, lib, art, work, [spotify, youtube], a.web or 'the Pi'); p.notice = s.notice; fd, buf = None, b''
    # the kernel tells us when the iPod comes and goes; music goes on without it
    nl = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 15); nl.bind((0, 1)); check = time.monotonic(); hello = None
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while True:
            now = time.monotonic()
            if fd is None and check is not None and now >= check:
                check = None
                if path := find(a.tty):
                    try: fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK); tty.setraw(fd); termios.tcflush(fd, termios.TCIOFLUSH)
                    except (OSError, termios.error) as e:
                        log('cannot open', path, e); check = now + 2
                        if fd is not None: os.close(fd); fd = None
                    else: log('iPod connected', path); s.out.clear(); s.open = False; buf = b''; hello = now + 1.2    # after 1 s of silence the iPod starts afresh
            if hello is not None and now >= hello: hello = None; s.out += b'Q\n' if not s.open else b''
            waits = [x - now for x in (check if fd is None else None, hello) if x is not None]
            r, w, _ = select.select([nl, audio.s, work.r] + ([fd] if fd is not None else []), [fd] if fd is not None and s.out else [], [], max(0, min(waits)) if waits else None)
            if nl in r and b'ttyACM' in nl.recv(16384) and fd is None: check = time.monotonic() + .5     # let udev set the permissions
            if work.r in r: work.handle()
            if audio.s in r:
                for e in audio.events():
                    if p.event(e) and s.open: s.state()
            try:
                if w: del s.out[:os.write(fd, s.out[:4096])]
                if fd is not None and fd in r:
                    d = os.read(fd, 4096)
                    if not d: raise OSError('closed')
                    *lines, buf = (buf + d).split(b'\n'); buf = buf[-512:]
                    for l in lines: s.handle(l.decode('utf8', 'replace').strip('\r'))
            except BlockingIOError: pass
            except OSError as e: log('iPod disconnected:', e); os.close(fd); fd, hello, s.open, check = None, None, False, time.monotonic() + 1
            if not s.open and fd is not None and len(s.out) > 2: s.out.clear()
    finally: audio.close(); phone.close(); web.b.stop()

if __name__ == '__main__':
    a = argparse.ArgumentParser(); a.add_argument('--tty'); a.add_argument('--silent', action='store_true'); a.add_argument('--web', metavar='IP:PORT', help='where the page for signing in is'); a.add_argument('folders', nargs='*', default=['~/ipod-backup/files', '~/Music'])
    main(a.parse_args())
