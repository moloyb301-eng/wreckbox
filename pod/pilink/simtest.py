"""Runs the iPod simulator against player.py without a display and saves screenshots.
Usage: simtest.py OUTDIR"""
import os, pty, struct, subprocess, sys, threading, time, tty, zlib
OUT = os.path.abspath(sys.argv[1]); os.makedirs(OUT, exist_ok=True)
HERE = os.path.dirname(os.path.abspath(__file__)); SIM = os.path.expanduser('~/rockbox-dev/rockbox/build-sim')
REL, REP = 0x02000000, 0x04000000
K = dict(select=1, menu=2, prev=4, next=8, down=0x10, up=0x20, play=0x40)
am, a = pty.openpty(); bm, b = pty.openpty(); tty.setraw(a); tty.setraw(b)
fifo = OUT + '/ctl'
if os.path.exists(fifo): os.unlink(fifo)
os.mkfifo(fifo); ctl = os.open(fifo, os.O_RDWR)
def pump(s, d):
    try:
        while True:
            x = os.read(s, 4096)
            while x: x = x[os.write(d, x):]
    except OSError: pass
for s, d in ((am, bm), (bm, am)): threading.Thread(target=pump, args=(s, d), daemon=True).start()
def ctlw(l): os.write(ctl, l.encode() + b'\n')
def press(k): ctlw(f'K {K[k]:x}'); time.sleep(.05); ctlw(f'K {K[k] | REL:x}'); time.sleep(.5)
def hold(k, n=1):
    ctlw(f'K {K[k]:x}')
    for _ in range(n): time.sleep(.05); ctlw(f'K {K[k] | REP:x}')
    time.sleep(.05); ctlw(f'K {K[k] | REL:x}'); time.sleep(.6)
def wheel(k, n, gap=.04):
    for _ in range(n): ctlw(f'K {K[k]:x}'); time.sleep(gap)
    time.sleep(.5)
def shot(name):
    f = f'{OUT}/raw'
    if os.path.exists(f): os.unlink(f)
    ctlw('D ' + f)
    for _ in range(40):
        time.sleep(.05)
        if os.path.exists(f) and os.path.getsize(f) == 153600: break
    px = struct.unpack('<76800H', open(f, 'rb').read()); rows = b''
    for y in range(240):
        rows += b'\0' + b''.join(bytes(((p >> 11) * 255 // 31, (p >> 5 & 63) * 255 // 63, (p & 31) * 255 // 31)) for p in px[y * 320:y * 320 + 320])
    ch = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    open(f'{OUT}/{name}.png', 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', 320, 240, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(rows)) + ch(b'IEND', b''))
    print('shot', name, flush=True)
plog, slog = open(OUT + '/player.log', 'w'), open(OUT + '/sim.log', 'w')
sim = subprocess.Popen(['./rockboxui'], cwd=SIM, stdout=slog, stderr=slog, env=dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy', PILINK_TTY=os.ttyname(b), PILINK_CTL=fifo))
pl = None
try:
    pl = subprocess.Popen([HERE + '/venv/bin/python', HERE + '/player.py', '--silent', '--tty', os.ttyname(a)], stdout=plog, stderr=plog, env=dict(os.environ, WRECKBOX_CONFIG=OUT + '/config'))
    exec(open(HERE + '/simsteps.py').read())
    print('simulator alive:', sim.poll() is None, ' player alive:', pl.poll() is None)
finally:
    print('simulator exit code:', sim.poll())
    for p in (sim, pl):
        if p and p.poll() is None: p.terminate()
