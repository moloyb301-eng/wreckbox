"""Reads song names and covers from an iPod's iTunesDB and ArtworkDB (read only)."""
import os, struct
U4 = lambda b, o: struct.unpack_from('<I', b, o)[0]
STR = {1: 'title', 2: 'path', 3: 'album', 4: 'artist', 5: 'genre', 22: 'albumartist'}
def chunks(b, o, end):
    while o + 12 <= end:
        tag, head, total = b[o:o + 4], U4(b, o + 4), U4(b, o + 8)
        if not tag.startswith(b'mh') or head < 12: return
        yield tag, o, head, total
        o += head if tag in (b'mhlt', b'mhlp', b'mhla', b'mhli', b'mhlf', b'mhlp') else max(total, head)
def read(root):
    """{path relative to the iPod's root: {title, artist, ..., track, ms, art}} and playlists [(name, [paths])]"""
    b = open(os.path.join(root, 'iPod_Control/iTunes/iTunesDB'), 'rb').read()
    if b[:4] != b'mhbd': raise ValueError('not an iTunesDB')
    songs, ids, lists = {}, {}, []
    for tag, o, head, total in chunks(b, U4(b, 4), len(b)):
        if tag != b'mhsd': continue
        kind = U4(b, o + 12)
        for t2, o2, h2, tot2 in chunks(b, o + head, o + total):
            if kind == 1 and t2 == b'mhit':
                s = dict(track=U4(b, o2 + 44), ms=U4(b, o2 + 40), art=U4(b, o2 + 0x160) if h2 > 0x164 else 0)
                for t3, o3, h3, _ in chunks(b, o2 + h2, o2 + tot2):
                    k = STR.get(U4(b, o3 + 12))
                    if t3 == b'mhod' and k: s[k] = b[o3 + h3 + 16:o3 + h3 + 16 + U4(b, o3 + h3 + 4)].decode('utf-16-le', 'replace')
                p = s.pop('path', '').replace(':', '/').lstrip('/')
                if p: songs[p] = s; ids[U4(b, o2 + 16)] = p
            elif kind == 2 and t2 == b'mhyp':
                name, items, master = '', [], b[o2 + 20]
                for t3, o3, h3, _ in chunks(b, o2 + h2, o2 + tot2):
                    if t3 == b'mhod' and U4(b, o3 + 12) == 1: name = b[o3 + h3 + 16:o3 + h3 + 16 + U4(b, o3 + h3 + 4)].decode('utf-16-le', 'replace')
                    if t3 == b'mhip' and U4(b, o3 + 24) in ids: items.append(ids[U4(b, o3 + 24)])
                if not master and items: lists.append((name, items))
    return songs, lists
def covers(root):
    """{image id: (ithmb path, offset, size, width, height, format)}, the biggest of each"""
    b = open(os.path.join(root, 'iPod_Control/Artwork/ArtworkDB'), 'rb').read(); out = {}; i = 0
    while (i := b.find(b'mhii', i)) >= 0:
        img, end, j = U4(b, i + 16), i + U4(b, i + 8), i
        while 0 <= (j := b.find(b'mhni', j, end)):
            fmt, off, size, (h, w) = U4(b, j + 16), U4(b, j + 20), U4(b, j + 24), struct.unpack_from('<HH', b, j + 32)
            if size > out.get(img, (0, 0, 0))[2]: out[img] = (os.path.join(root, f'iPod_Control/Artwork/F{fmt}_1.ithmb'), off, size, w, h, fmt)
            j += 4
        i += 4
    return out
