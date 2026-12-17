"""Pi Player: feeds the iPod's lists and now playing screen over USB serial.

Stage 2: the music is made up (see mock.py). A provider has
  name, icon, root() -> Node; Node(title, items); items are Entry objects
so real services can replace it without changing the iPod. Stdlib only.
Usage: player.py [--tty PATH]"""
import argparse, glob, os, select, socket, termios, time, tty
import mock

def log(*a): print(time.strftime('%T'), *a, flush=True)
def clean(s, n=95):
    s = ''.join(c if c.isprintable() else ' ' for c in str(s))
    return s.encode()[:n].decode('utf8', 'ignore')

class Player:
    """What is playing. Time is worked out from the clock, not counted."""
    def __init__(self): self.queue, self.i, self.playing, self.pos, self.at, self.vol = [], 0, False, 0, 0, 60
    @property
    def track(self): return self.queue[self.i] if self.queue else None
    def position(self):
        p = self.pos + (time.monotonic() - self.at if self.playing else 0)
        return min(p, self.track.length) if self.track else 0
    def seek(self, s): self.pos, self.at = max(0, s), time.monotonic()
    def start(self, queue, i): self.queue, self.i, self.playing = queue, i, True; self.seek(0)
    def toggle(self):
        if self.track: self.seek(self.position()); self.playing = not self.playing
    def skip(self, d):
        if not self.track: return
        if d < 0 and self.position() > 3: self.seek(0); return
        if 0 <= self.i + d < len(self.queue): self.i += d
        elif d > 0: self.i, self.playing = 0, False     # end of the queue
        self.seek(0)
    def left(self): return self.track.length - self.position() if self.track and self.playing else None

class Session:
    """The iPod's screens: a stack of lists, plus now playing on top."""
    def __init__(self, player, providers):
        self.p, self.providers, self.out, self.art_wait, self.art_want, self.art_sent = player, providers, bytearray(), None, None, None
        self.ids, self.open, self.np, self.stack = 0, False, False, []
        self.push(mock.Node('Pi Player', self.home()))
    def home(self):
        e = [mock.Entry(x.name, x.icon, node=x.root) for x in self.providers]
        if self.p.track: e.insert(0, mock.Entry('Now Playing', 'w', action='np'))
        return e
    def push(self, node): self.ids += 1; self.stack.append([self.ids, node, 0])
    def send(self, *f): self.out += '\t'.join(clean(x) for x in f).encode() + b'\n'
    def show_list(self):
        self.np = False
        if len(self.stack) == 1:
            top, e = self.stack[0], self.home()
            if len(e) != len(top[1].items):     # Now Playing came or went
                self.ids += 1; self.stack[0] = [self.ids, mock.Node('Pi Player', e), min(top[2] + len(e) - len(top[1].items), len(e) - 1)]
        i, n, sel = self.stack[-1]
        self.send('L', i, len(n.items), max(sel, 0), n.title); self.items(i, sel // 32 * 32, 32)
    def items(self, i, start, count):
        for lid, n, _ in self.stack:
            if lid == i:
                for k in range(max(0, start), min(len(n.items), start + min(count, 64))): self.send('I', i, k, n.items[k].icon, n.items[k].text)
                self.send('R', i)
    def state(self):
        t, p = self.p.track, self.p
        if not t: self.send('N', 0, 0, 0, p.vol, 0, '', '', '', ''); return
        self.send('N', 1 if p.playing else 2, int(p.position() * 1000), int(t.length * 1000), p.vol, t.art, t.title, t.artist, t.album, t.source)
        self.art_want = t; self.send_art()
    def send_art(self):
        t = self.art_want
        if t and self.art_wait is None and self.art_sent != t.art:
            w, h, d = t.picture(); self.send('A', t.art, w, h); self.out += d; self.art_wait = t.art
    def show_np(self):
        if not self.p.track: self.send('M', 'Nothing is playing'); return
        self.np = True; self.state(); self.send('P')
    def handle(self, line):
        f = line.split('\t'); log('iPod:', *f); c = f[0]
        try: n = [int(x) for x in f[1:]]
        except ValueError: n = []
        if c in ('NP', 'BYE') and len(n) == 2 and n[0] == self.stack[-1][0]: self.stack[-1][2] = n[1]
        if c == 'HELLO':
            self.open, self.art_wait, self.art_sent = True, None, None
            self.out[:] = b'\n'     # drop what the iPod missed; end any half sent line
            self.state(); self.show_np() if self.np and self.p.track else self.show_list()
        elif c == 'BYE': self.open = False
        elif c == 'G' and len(n) == 3: self.items(*n)
        elif c in 'OH' and len(n) == 2 and n[0] == self.stack[-1][0] and 0 <= n[1] < len(self.stack[-1][1].items):
            top = self.stack[-1]; top[2] = n[1]; e = top[1].items[n[1]]
            if c == 'H': self.send('M', e.text)
            elif e.action == 'np': self.show_np()
            elif e.node: self.push(e.node()); self.show_list()
            elif e.track:
                q = [x.track for x in top[1].items if x.track]; self.p.start(q, q.index(e.track)); self.show_np()
        elif c == 'BACK':
            if self.np: self.show_list()
            elif len(self.stack) > 1: self.stack.pop(); self.show_list()
            else: self.send('M', 'Hold MENU to leave')
        elif c == 'NP': self.show_np()
        elif c == 'B' and len(f) > 1:
            if f[1] == 'next': self.p.skip(1)
            elif f[1] == 'prev': self.p.skip(-1)
            else: self.p.toggle()
            self.state()
        elif c == 'VOL' and n: self.p.vol = max(0, min(n[0], 100))
        elif c == 'SEEK' and n and self.p.track: self.p.seek(min(n[0] / 1000, self.p.track.length)); self.state()
        elif c == 'ART' and n: self.art_wait, self.art_sent = None, n[0]; self.send_art()

def find(path):
    if path: return path if os.path.exists(path) else None
    for t in glob.glob('/sys/class/tty/ttyACM*'):
        try:
            if open(t + '/device/../manufacturer').read().strip() == 'Rockbox.org': return '/dev/' + os.path.basename(t)
        except OSError: pass

def wait_device(path):
    """Sleeps until the iPod shows up; woken by the kernel, not by polling."""
    s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 15); s.bind((0, 1))
    with s:
        while not (p := find(path)):
            while b'ttyACM' not in s.recv(8192): pass
            time.sleep(.5)      # let udev set the permissions
    return p

def run(path):
    s = Session(Player(), [mock.Provider(*x) for x in mock.SERVICES])
    while True:
        p = wait_device(path)
        try:
            fd = os.open(p, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK); tty.setraw(fd); termios.tcflush(fd, termios.TCIOFLUSH)
        except (OSError, termios.error) as e: log('cannot open', p, e); time.sleep(2); continue
        log('connected', p); time.sleep(1.2); s.out[:] = b'Q\n'; s.open = False; buf = b''     # after 1 s of silence the iPod starts afresh
        try:
            while True:
                r, w, _ = select.select([fd], [fd] if s.out else [], [], s.p.left())
                if w: del s.out[:os.write(fd, s.out[:4096])]
                if r:
                    d = os.read(fd, 4096)
                    if not d: raise OSError('closed')
                    *lines, buf = (buf + d).split(b'\n'); buf = buf[-512:]
                    for l in lines: s.handle(l.decode('utf8', 'replace').strip('\r'))
                if s.p.left() is not None and s.p.left() <= 0:
                    s.p.skip(1)
                    if s.open: s.state()
        except OSError as e: log('disconnected:', e)
        os.close(fd)

if __name__ == '__main__':
    a = argparse.ArgumentParser(); a.add_argument('--tty'); run(a.parse_args().tty)
