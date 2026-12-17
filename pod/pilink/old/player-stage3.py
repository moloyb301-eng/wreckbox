"""WreckBox on the iPod: feeds its lists and now playing screen over USB serial, and plays the music on this Pi.
Usage: player.py [--tty PATH] [--silent] [FOLDER...]      (a folder of music, or an iPod's root)"""
import argparse, glob, os, random, select, socket, termios, time, tty
from audio import Audio
from library import AMB, BIG, THUMB, Art, Entry, Library, Node, log
def clean(s, n=95): return ''.join(c if c.isprintable() else ' ' for c in str(s)).encode()[:n].decode('utf8', 'ignore')

class Player:
    """The queue. The position is worked out from the clock and put right when mpv reports it."""
    def __init__(self, audio): self.a, self.queue, self.i, self.playing, self.pos, self.at, self.vol, self.fails = audio, [], 0, False, 0, 0, 40, 0; audio.volume(self.vol)
    @property
    def track(self): return self.queue[self.i] if self.queue else None
    def position(self):
        p = self.pos + (time.monotonic() - self.at if self.playing else 0)
        return min(p, self.track.length) if self.track else 0
    def mark(self, s): self.pos, self.at = max(0, s), time.monotonic()
    def load(self): self.mark(0); self.a.load(self.track.path, not self.playing)
    def start(self, queue, i): self.queue, self.i, self.playing, self.fails = queue, i, True, 0; self.load()
    def toggle(self):
        if self.track: self.mark(self.position()); self.playing = not self.playing; self.a.pause(not self.playing)
    def seek(self, s): self.mark(min(s, max(0, self.track.length - 1))); self.a.seek(self.pos)
    def volume(self, v): self.vol = max(0, min(v, 100)); self.a.volume(self.vol)
    def skip(self, d):
        if not self.track: return
        if d < 0 and self.position() > 3: self.seek(0); return
        if 0 <= self.i + d < len(self.queue): self.i += d
        elif d > 0: self.i, self.playing = 0, False     # end of the queue
        self.load()
    def play_next(self, t): self.queue = self.queue[:self.i + 1] + [t] + self.queue[self.i + 1:]
    def event(self, e):
        """True if the iPod has to hear about it."""
        k = e.get('event')
        if k == 'playback-restart': self.fails = 0; self.a.ask_position()
        elif k == 'end-file' and e.get('reason') in ('eof', 'error') and self.track:
            if e['reason'] == 'error':
                log('cannot play', self.track.path, e.get('file_error')); self.fails += 1
                if self.fails > 3: self.playing = False; return 'Cannot play this'
            self.skip(1); return True
        elif e.get('request_id') == 7 and isinstance(e.get('data'), (int, float)):
            moved = abs(self.position() - e['data']) > .3; self.mark(e['data']); return moved

class Session:
    """The iPod's screens: a stack of lists, with now playing on top."""
    def __init__(self, player, library, art):
        self.p, self.lib, self.art, self.out = player, library, art, bytearray()
        self.art_wait = self.art_sent = self.amb = None
        self.ids, self.open, self.np, self.stack, self.nums, self.keys = 0, False, False, [], {'': 0}, ['']
        self.push(Node('WreckBox', self.home(), 1))
    def num(self, key):     # covers have small numbers on the iPod
        if key not in self.nums: self.nums[key] = len(self.keys); self.keys.append(key)
        return self.nums[key]
    def home(self):
        e = [Entry('My Library', 'n', node=self.lib.root, sub=f'{len(self.lib.tracks)} songs'),
             Entry('Spotify', 's', action='Spotify is not connected yet', sub='Not connected yet'), Entry('YouTube Music', 'y', action='YouTube is not connected yet', sub='Not connected yet')]
        if self.p.track: e.insert(0, Entry('Now Playing', 'r', action='np', sub=self.p.track.title, art=self.p.track.art))
        return e
    def push(self, node): self.ids += 1; self.stack.append([self.ids, node, 0])
    def send(self, *f): self.out += '\t'.join(clean(x) for x in f).encode() + b'\n'
    def refresh_home(self):
        top, e = self.stack[0], self.home(); d = len(e) - len(top[1].items)
        if d: self.ids += 1; top[0] = self.ids; top[2] = max(0, min(top[2] + d, len(e) - 1))
        top[1] = Node('WreckBox', e, 1); return d
    def show_list(self):
        self.np = False
        if len(self.stack) == 1: self.refresh_home()
        i, n, sel = self.stack[-1]; self.send('L', i, len(n.items), sel, n.style, n.title); self.current(); self.items(i, sel // 32 * 32, 32)
        if sel % 32 > 24: self.items(i, sel // 32 * 32 + 32, 32)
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
        self.send('N', 1 if p.playing else 2, int(p.position() * 1000), int(t.length * 1000), p.vol, self.num(t.art), p.i, len(p.queue), t.source, t.title, t.artist or 'Unknown artist', t.album, t.format)
        if self.amb != t.art:
            d = self.art.get(t.art, 'amb') if t.art else None; self.raw(('D', *AMB) if d else ('D', 0, 0), d or b''); self.amb = t.art
        self.send_art()
        if not self.np:
            if len(self.stack) == 1: self.refresh_home(); self.items(self.stack[0][0], 0, 8)
            self.current()
    def send_art(self):
        t = self.p.track
        if t and t.art and self.art_wait is None and self.art_sent != t.art and (d := self.art.get(t.art, 'big')): self.raw(('A', self.num(t.art), BIG, BIG), d); self.art_wait = t.art
    def show_np(self):
        if not self.p.track: self.send('M', 'Nothing is playing'); return
        self.np = True; self.state(); self.send('P')
    def handle(self, line):
        f = line.split('\t'); c = f[0]
        if c not in ('VOL', 'TH', 'G', 'ART'): log('iPod:', *f)
        try: n = [int(x) for x in f[1:]]
        except ValueError: n = []
        if c in ('NP', 'BYE') and len(n) == 2 and n[0] == self.stack[-1][0] and n[1] >= 0: self.stack[-1][2] = n[1]
        if c == 'HELLO':
            if f[1:2] != ['3']: self.open = False; log('the iPod has an older version'); return
            self.open, self.art_wait, self.art_sent, self.amb = True, None, None, None
            self.out[:] = b'\n'     # drop what the iPod missed; end any half sent line
            np = self.np; self.np = True; self.state(); self.show_np() if np and self.p.track else self.show_list()
        elif c == 'BYE': self.open = False
        elif c == 'G' and len(n) == 3: self.items(*n)
        elif c == 'TH' and n and 0 < n[0] < len(self.keys):
            if d := self.art.get(self.keys[n[0]], 'thumb'): self.raw(('T', n[0], THUMB, THUMB), d)
        elif c in ('O', 'H') and len(n) == 2 and n[0] == self.stack[-1][0] and 0 <= n[1] < len(self.stack[-1][1].items):
            top = self.stack[-1]; top[2] = n[1]; e = top[1].items[n[1]]
            if c == 'H':
                if e.track and self.p.track: self.p.play_next(e.track); self.state(); self.send('M', 'Plays next')
            elif e.action == 'np': self.show_np()
            elif e.action == 'shuffle':
                if self.lib.tracks: self.p.start(random.sample(self.lib.tracks, len(self.lib.tracks)), 0); self.show_np()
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
    art = Art(); lib = Library(a.folders, art); audio = Audio(['--ao=null'] if a.silent else ['--ao=alsa', '--audio-device=alsa/plughw:CARD=IQaudIODAC,DEV=0'])
    s = Session(Player(audio), lib, art); fd, buf = None, b''
    # the kernel tells us when the iPod comes and goes; music goes on without it
    nl = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 15); nl.bind((0, 1)); check = time.monotonic(); hello = None
    try:
        while True:
            now = time.monotonic()
            if fd is None and check is not None and now >= check:
                check = None
                if p := find(a.tty):
                    try: fd = os.open(p, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK); tty.setraw(fd); termios.tcflush(fd, termios.TCIOFLUSH)
                    except (OSError, termios.error) as e:
                        log('cannot open', p, e); check = now + 2
                        if fd is not None: os.close(fd); fd = None
                    else: log('iPod connected', p); s.out.clear(); s.open = False; buf = b''; hello = now + 1.2    # after 1 s of silence the iPod starts afresh
            if hello is not None and now >= hello: hello = None; s.out += b'Q\n' if not s.open else b''
            waits = [x - now for x in (check if fd is None else None, hello) if x is not None]
            r, w, _ = select.select([nl, audio.s] + ([fd] if fd is not None else []), [fd] if fd is not None and s.out else [], [], max(0, min(waits)) if waits else None)
            if nl in r and b'ttyACM' in nl.recv(16384) and fd is None: check = time.monotonic() + .5     # let udev set the permissions
            if audio.s in r:
                for e in audio.events():
                    x = s.p.event(e)
                    if x and s.open: s.state()
                    if isinstance(x, str) and s.open: s.send('M', x)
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
    finally: audio.close()

if __name__ == '__main__':
    a = argparse.ArgumentParser(); a.add_argument('--tty'); a.add_argument('--silent', action='store_true'); a.add_argument('folders', nargs='*', default=['~/ipod-backup/files', '~/Music'])
    main(a.parse_args())
