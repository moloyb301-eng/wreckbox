"""WreckBox's music on an Android phone, over the USB cable (adb). Only ever read from.
A song is copied into this machine's memory and played from there, the next one ready beside it."""
import json, os, shlex, shutil, socket, subprocess, tempfile, threading, time
import mutagen
from library import KINDS, Entry, Library, Track, alpha, embedded, log
ROOT = '/storage/emulated/0/Music/WreckBox'
def describe(p):
    """What the song is, in WreckBox's words, and how long."""
    m = mutagen.File(p); i = m.info; kind = os.path.splitext(p)[1][1:].upper(); kind = {'M4A': 'AAC', 'AIF': 'AIFF'}.get(kind, kind)
    if 'alac' in str(getattr(i, 'codec', '')): kind = 'ALAC'
    if i.__class__.__name__ == 'MP4Info' and str(i.codec).startswith('ec-3'): kind = 'E-AC3'
    bits, rate, kbps = getattr(i, 'bits_per_sample', 0), getattr(i, 'sample_rate', 0), getattr(i, 'bitrate', 0) // 1000
    if not kbps and i.length:       # Opus does not say: what is left without the cover
        pics = sum(len(x) for x in (m.tags or {}).get('metadata_block_picture', [])) if kind in ('OPUS', 'OGG') else len(embedded(m) or b'')
        kbps = round((os.path.getsize(p) - pics) * 8 / i.length / 1000)
    return kind + (f' {bits}/{rate / 1000:g}' if kind in ('FLAC', 'ALAC', 'WAV', 'AIFF') and bits else f' {kbps} KBPS' if kbps else ''), float(i.length or 0)
class Phone(Library):
    name, icon = 'Phone', 'n'
    def __init__(self, work, art, changed):
        self.work, self.art, self.changed, self.tracks, self.lists, self.serial, self.sizes = work, art, changed, [], [], None, {}
        self.dir = tempfile.mkdtemp(prefix='wreckbox-phone-', dir='/dev/shm'); self.have, self.lock, self.keep = {}, threading.Lock(), set()
        threading.Thread(target=self.watch, daemon=True).start()
    ready = property(lambda self: bool(self.serial and self.tracks))
    def close(self): shutil.rmtree(self.dir, ignore_errors=True)
    def adb(self, *a, **k): return subprocess.run(['adb', '-s', k.pop('serial', self.serial), *a], stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True).stdout
    def watch(self):
        """adb's server says when a phone comes and goes."""
        while True:
            try:
                subprocess.run(['adb', 'start-server'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
                with socket.create_connection(('127.0.0.1', 5037), 5) as s:
                    s.settimeout(None); f = s.makefile('rb'); q = b'host:track-devices'; s.sendall(b'%04x' % len(q) + q)
                    if f.read(4) != b'OKAY': raise OSError('adb refused')
                    while n := f.read(4):
                        l = [x.split('\t') for x in f.read(int(n, 16)).decode().splitlines()]; on = next((x[0] for x in l if x[1] == 'device'), None)
                        if on and on != self.serial: self.came(on)
                        elif not on and self.serial: log('phone gone'); self.serial = None; self.work.post(self.changed)
            except Exception as e: log('phone:', type(e).__name__, str(e)[:120])
            time.sleep(5)       # only after the adb server itself has gone away
    def came(self, serial):
        t0 = time.time(); ls = self.adb('shell', f"find {ROOT}/Tracks -type f -exec stat -c '%s|%n' {{}} +", serial=serial).decode('utf8', 'replace').replace('\r', '')
        sizes = {p: int(n) for n, _, p in (x.partition('|') for x in ls.splitlines()) if p.lower().endswith(KINDS) and not os.path.basename(p).startswith('.')}
        lib, state = ({}, {})
        try: lib, state = (json.loads(self.adb('exec-out', f'cat {ROOT}/{n}.json', serial=serial)) for n in ('library', 'state'))
        except Exception as e: log('no WreckBox catalogue:', type(e).__name__)
        info = {t['id']: t for t in lib.get('tracks', [])}; by_id, seen = {}, set()
        for i, s in state.get('tracks', {}).items():
            p, t = s.get('localPath'), info.get(i)
            if not t or p not in sizes: continue
            a = t.get('artists') or ['']; by_id[i] = Track('phone:' + p, t['title'], ', '.join(a), t.get('album') or '', a[0], 0, (t.get('durationMs') or 0) / 1000, '', t.get('artworkURL') or ''); seen.add(p)
        for p in sizes.keys() - seen:
            a, _, t = os.path.splitext(os.path.basename(p))[0].partition(' - '); by_id[p] = Track('phone:' + p, t or a, a if t else '', '', a if t else '', 0, 0, '')
        tracks = sorted(by_id.values(), key=lambda t: alpha(t.title)); lists = [(l['name'], [by_id[i] for i in l['trackIDs'] if i in by_id]) for l in lib.get('playlists', [])]
        def done(): self.sizes, self.tracks, self.lists, self.serial = sizes, tracks, lists, serial; log(f'phone: {len(tracks)} songs, {sum(bool(l) for _, l in lists)} playlists, {time.time() - t0:.1f} s'); self.changed()
        self.work.post(done)
    def copy(self, t):
        """The song as a file in memory (for other threads)."""
        with self.lock:
            if t.path in self.have: return self.have[t.path]
            src = t.path[6:]
            if not self.serial: raise ConnectionError('the phone is not connected')
            for p in [p for p in self.have if p not in self.keep]: os.unlink(self.have.pop(p))
            out = f'{self.dir}/{time.monotonic_ns()}{os.path.splitext(src)[1].lower()}'
            try:
                with open(out, 'wb') as f: subprocess.run(['adb', '-s', self.serial, 'exec-out', 'cat ' + shlex.quote(src)], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.DEVNULL, timeout=120)
                if os.path.getsize(out) != self.sizes.get(src): raise ConnectionError('the song did not come over whole')
                t.format, length = describe(out); t.length = length or t.length
            except Exception: os.unlink(out); raise
            self.have[t.path] = out; return out
