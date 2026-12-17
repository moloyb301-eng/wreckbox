"""The user's own music: folders of files, and iPods (or copies of one). Nothing is ever written to them.
What was read is kept in CACHE, so only new files are opened at the next start."""
import hashlib, io, json, os, re, struct, sys, time, urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable
import mutagen
from PIL import Image, ImageEnhance, ImageFilter
import itunesdb

CACHE = os.path.expanduser('~/.cache/wreckbox-pod/v4'); VERSION = 3
KINDS = ('.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wav', '.aif', '.aiff', '.wma')
BIG, THUMB, AMB = 120, 36, (20, 15)
def log(*a): print(time.strftime('%T'), *a, flush=True)

@dataclass
class Entry:
    text: str; icon: str = 'p'; node: Callable = None; track: Any = None; action: str = ''; sub: str = ''; right: str = ''; art: str = ''
@dataclass
class Node: title: str; items: list = field(default_factory=list); style: int = 0; load: Callable = None     # style: 1 home, 2 sorted A-Z, 4 covers side by side; load() gives the items later
@dataclass(eq=False)
class Track:
    path: str; title: str; artist: str; album: str; albumartist: str; number: int; length: float; format: str; art: str = ''; source: str = 'l'

def first(tags, k):
    v = (tags or {}).get(k); return str(v[0]).strip() if v else ''
def embedded(m):
    """The cover inside a file, as bytes."""
    t = m.tags or {}
    if getattr(m, 'pictures', None): return m.pictures[0].data
    for k in t.keys():
        if str(k).startswith('APIC'): return t[k].data
        if k == 'covr' and t[k]: return bytes(t[k][0])
class Art:
    """Covers, cut square and kept as files named after what is in them."""
    def __init__(self): os.makedirs(CACHE, exist_ok=True); self.mem = {}
    def add(self, img, key):
        key = key if isinstance(key, str) else hashlib.sha1(key).hexdigest()[:16]
        if os.path.exists(f'{CACHE}/{key}.amb'): return key
        img = img.convert('RGB'); s = min(img.size); x, y = (img.width - s) // 2, (img.height - s) // 2; img = img.crop((x, y, x + s, y + s))
        for n, ext in ((BIG, 'big'), (THUMB, 'thumb')): self.write(key, ext, rgb565(img.resize((n, n), Image.LANCZOS)))
        self.write(key, 'amb', ambient(img)); return key
    @staticmethod
    def key(url): return 'u' + hashlib.sha1(url.encode()).hexdigest()[:16] if url else ''
    def fetch(self, url):
        """Downloads a cover, unless it is here already (for another thread)."""
        key = self.key(url)
        if not os.path.exists(f'{CACHE}/{key}.amb'):
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=15) as r: self.add(Image.open(io.BytesIO(r.read(8 << 20))), key)
        return key
    def write(self, key, ext, data):
        with open(f'{CACHE}/{key}.{ext}.new', 'wb') as f: f.write(data)
        os.replace(f'{CACHE}/{key}.{ext}.new', f'{CACHE}/{key}.{ext}')
    def get(self, key, ext):
        k = key + '.' + ext
        if k not in self.mem:
            if len(self.mem) > 400: self.mem.clear()
            try: self.mem[k] = open(f'{CACHE}/{k}', 'rb').read()
            except OSError: return None
        return self.mem[k]
def rgb565(img):
    b = img.tobytes(); return b''.join(struct.pack('<H', b[i] >> 3 << 11 | b[i + 1] >> 2 << 5 | b[i + 2] >> 3) for i in range(0, len(b), 3))
def ambient(img):
    """The cover, huge, blurred and darkened downwards, as WreckBox draws it behind everything."""
    w, h = AMB; c = img.resize((80, 80), Image.LANCZOS).crop((0, 10, 80, 70)).filter(ImageFilter.GaussianBlur(11)).resize((w, h), Image.BILINEAR)
    c = ImageEnhance.Color(c).enhance(1.3).tobytes(); out = bytearray(); bg = (8, 8, 10)
    for i in range(w * h):
        a = .45 * (1 - (.25 + .63 * (i // w) / (h - 1)))
        out += bytes(int(bg[k] + (c[i * 3 + k] - bg[k]) * a) for k in range(3))
    return bytes(out)

def fold(s): return re.sub(r'^(the|a|an)\s+', '', s.casefold())
def alpha(s): k = fold(s); return (not k[:1].isalpha(), k)
def clock(s): return f'{int(s) // 60}:{int(s) % 60:02d}'

class Library:
    name, icon = 'My Library', 'n'
    def __init__(self, folders, art):
        self.art, self.tracks, self.lists, known = art, [], [], {}; t0 = time.time(); index = CACHE + '/index.json'
        try:
            d = json.load(open(index)); known = d['files'] if d['version'] == VERSION else {}
        except (OSError, ValueError, KeyError): pass
        seen = {}
        for root in folders:
            root = os.path.expanduser(root); names, imgs, lists = {}, {}, []
            if not os.path.isdir(root): log('no such folder:', root); continue
            try: names, lists = itunesdb.read(root); imgs = itunesdb.covers(root)
            except (OSError, ValueError, struct.error): pass
            by_path = {}
            for d, ds, fs in os.walk(root):
                ds[:] = [x for x in ds if not x.startswith('.')]
                for f in fs:
                    if not f.lower().endswith(KINDS) or f.startswith('.'): continue
                    p = os.path.join(d, f); rel = os.path.relpath(p, root)
                    if names and rel not in names: continue            # ringtones and leftovers the iPod did not list
                    st = os.stat(p); sig = [st.st_size, int(st.st_mtime)]; k = known.get(p)
                    if not k or k['sig'] != sig: k = self.read(p, sig, names.get(rel), imgs)
                    if k.get('bad'): seen[p] = k; continue
                    seen[p] = k; t = Track(p, *[k[x] for x in ('title', 'artist', 'album', 'albumartist', 'number', 'length', 'format', 'art')]); self.tracks.append(t); by_path[rel] = t
            self.lists += [(n, [by_path[i] for i in l if i in by_path]) for n, l in lists]
        self.tracks.sort(key=lambda t: alpha(t.title))
        with open(index + '.new', 'w') as f: json.dump({'version': VERSION, 'files': seen}, f)
        os.replace(index + '.new', index)
        log(f'library: {len(self.tracks)} songs, {sum(bool(t.art) for t in self.tracks)} with covers, {sum("bad" in k for k in seen.values())} unreadable, {time.time() - t0:.1f} s')
    def read(self, p, sig, db, imgs):
        db = db or {}
        try:
            m = mutagen.File(p); e = mutagen.File(p, easy=True)
            if m is None: raise ValueError('not a music file')
        except Exception as x: log('cannot read', p, x); return dict(sig=sig, bad=1)
        g = lambda k: (db.get(k) or first(e, k)).strip(); i = m.info; art = ''
        try:
            pic = embedded(m)
            if pic: art = self.art.add(Image.open(io.BytesIO(pic)), pic)
        except Exception as x: log('bad cover in', p, x)
        if not art and db.get('art') in imgs:
            f, off, size, w, h, _ = imgs[db['art']]
            try:
                with open(f, 'rb') as fh: fh.seek(off); raw = fh.read(size)
                if len(raw) == w * h * 2 == size: art = self.art.add(Image.frombytes('RGB', (w, h), raw, 'raw', 'BGR;16'), raw)
            except Exception as x: log('bad cover for', p, x)
        kind = {'m4a': 'AAC', 'aif': 'AIFF'}.get(os.path.splitext(p)[1][1:].lower()) or os.path.splitext(p)[1][1:].upper()
        if 'alac' in str(getattr(i, 'codec', '')): kind = 'ALAC'
        rate, kbps, bits = getattr(i, 'sample_rate', 0), getattr(i, 'bitrate', 0) // 1000, getattr(i, 'bits_per_sample', 0)
        fmt = kind + (f' {bits}/{rate / 1000:g}' if kind in ('FLAC', 'ALAC', 'WAV', 'AIFF') and bits else (f' {kbps} KBPS' if kbps else '') + (f' {rate / 1000:g} KHZ' if rate else ''))
        n = db.get('track') or first(e, 'tracknumber').split('/')[0]
        return dict(sig=sig, title=g('title') or os.path.splitext(os.path.basename(p))[0], artist=g('artist'), album=g('album'), albumartist=g('albumartist') or g('artist'), number=int(n) if str(n).isdigit() else 0, length=float(getattr(i, 'length', 0) or 0), format=fmt, art=art)
    # screens
    def songs(self, title, ts, style=0, by_album=False):
        return Node(title, [Entry(t.title, 'n', track=t, sub=' - '.join(x for x in ((t.artist,) if by_album else (t.artist, t.album if t.album != t.title else '')) if x) or 'Unknown artist', right=clock(t.length), art=t.art) for t in ts], style)
    def group(self, key):
        g = {}
        for t in self.tracks: g.setdefault(key(t).casefold(), []).append(t) if key(t) else None
        return g
    def album_entries(self, ts):
        g = {}
        for t in ts:
            if t.album: g.setdefault((t.album.casefold(), t.albumartist.casefold()), []).append(t)
        out = []
        for l in g.values():
            l.sort(key=lambda t: (t.number or 999, alpha(t.title))); t = l[0]
            out.append(Entry(t.album, 'D', node=lambda l=l, t=t: self.songs(t.album, l, by_album=True), sub=t.albumartist or 'Unknown artist', right=str(len(l)), art=next((x.art for x in l if x.art), '')))
        return sorted(out, key=lambda e: alpha(e.text))
    def artists(self):
        out = []
        for l in self.group(lambda t: t.artist).values():
            def node(l=l):
                a = self.album_entries(l); return Node(l[0].artist, [Entry('All songs', 'n', node=lambda: self.songs(l[0].artist, l, 2), right=str(len(l)))] + a) if len(a) > 1 else self.songs(l[0].artist, l, 2)
            out.append(Entry(l[0].artist, 'A', node=node, sub=f'{len(l)} song' + 's' * (len(l) > 1), art=next((x.art for x in l if x.art), '')))
        return Node('Artists', sorted(out, key=lambda e: alpha(e.text)), 2)
    def root(self):
        n = len(self.tracks); items = [Entry('Shuffle everything', 'x', action='shuffle', node=lambda: self.tracks, sub='A different order each time'), Entry('Songs', 'n', node=lambda: self.songs('Songs', self.tracks, 2), right=str(n)),
            Entry('Artists', 'A', node=self.artists, right=str(len(self.group(lambda t: t.artist)))), Entry('Albums', 'D', node=lambda: Node('Albums', self.album_entries(self.tracks), 6), right=str(len(self.album_entries(self.tracks))))]
        return Node(self.name, items + [Entry(name, 'p', node=lambda name=name, l=l: self.songs(name, l), right=str(len(l))) for name, l in self.lists if l])
