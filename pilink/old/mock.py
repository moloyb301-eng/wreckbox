"""Made-up music for trying the screens. Nothing here is a real artist."""
import math, random, struct, zlib
from dataclasses import dataclass, field
from typing import Any, Callable
@dataclass
class Entry: text: str; icon: str = 's'; node: Callable = None; track: Any = None; action: str = ''
@dataclass
class Node: title: str; items: list = field(default_factory=list)
@dataclass(eq=False)
class Track:
    title: str; artist: str; album: str; length: float; source: str
    @property
    def art(self): return zlib.crc32((self.source + self.album).encode()) % 1000000 + 1
    def picture(self, n=130):
        """A pattern in two colours made from the album's name: RGB565, little endian."""
        r = random.Random(self.art); a, b = ([r.randint(30, 235) for _ in range(3)] for _ in '12'); cx, cy, k = r.randint(0, n), r.randint(0, n), r.uniform(8, 24); out = bytearray()
        for y in range(n):
            for x in range(n):
                t = (math.sin(math.hypot(x - cx, y - cy) / k) + 1) / 2; c = [int(p + (q - p) * t) for p, q in zip(a, b)]
                out += struct.pack('<H', c[0] >> 3 << 11 | c[1] >> 2 << 5 | c[2] >> 3)
        return n, n, bytes(out)
SERVICES = [('Spotify', 'a', 1), ('YouTube Music', 'r', 2), ('My Library', 'f', 3)]
A = 'Paper Midnight Slow Electric Velvet Broken Golden Distant Quiet Neon Winter Hollow'.split()
B = 'Harbour Lanterns Satellites Garden Echoes Parade Rivers Machines Letters Orchard Signals Tides'.split()
class Provider:
    def __init__(self, name, icon, seed):
        self.name, self.icon = name, icon; r = random.Random(seed); pair = lambda: r.choice(A) + ' ' + r.choice(B)
        self.albums = []
        for _ in range(40):
            artist, album = 'The ' + pair(), pair()
            self.albums.append((album, artist, [Track(pair(), artist, album, r.randint(12, 320), name) for _ in range(r.randint(6, 14))]))
        self.albums[0][2][0].title = 'A Very Long Song Title That Has To Scroll Across The Screen (Café Señor Mix)'
        self.songs = [t for a in self.albums for t in a[2]]; self.mixes = [('Morning Drive', r.sample(self.songs, 25)), ('Late Night Study', r.sample(self.songs, 40)), ('Everything, Three Times Over', self.songs * 3)]
    def tracks(self, title, ts, artist=True): return Node(title, [Entry(f'{t.title} - {t.artist}' if artist else t.title, 'a', track=t) for t in ts])
    def root(self):
        e = lambda t, i, f: Entry(t, i, node=f)
        return Node(self.name, [
            e('Playlists', 'p', lambda: Node('Playlists', [e(n, 'p', lambda n=n, ts=ts: self.tracks(n, ts)) for n, ts in self.mixes])),
            e('Albums', 'f', lambda: Node('Albums', [e(f'{n} - {a}', 'f', lambda n=n, ts=ts: self.tracks(n, ts, False)) for n, a, ts in self.albums])),
            e('Songs', 'a', lambda: self.tracks('Songs', self.songs)),
            e('Liked Songs', 'a', lambda: self.tracks('Liked Songs', self.songs[:12])),
            e('Empty playlist', 'p', lambda: Node('Empty playlist', []))])
