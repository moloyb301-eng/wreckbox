"""Sound, through mpv. mpv tells us when something changes; nothing here polls."""
import json, os, socket, subprocess, tempfile, time
class Audio:
    def __init__(self, device):
        self.path = os.path.join(tempfile.mkdtemp(prefix='wreckbox-'), 'mpv'); self.buf = b''
        self.proc = subprocess.Popen(['mpv', '--no-config', '--idle=yes', '--no-video', '--no-terminal', '--audio-display=no', '--gapless-audio=weak', '--volume-max=100', f'--input-ipc-server={self.path}'] + device, stdin=subprocess.DEVNULL)
        self.s = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try: self.s.connect(self.path); break
            except OSError: time.sleep(.1)
        else: raise RuntimeError('mpv did not start')
        self.s.setblocking(False)
    def cmd(self, *a, id=0): self.s.sendall(json.dumps({'command': a, 'request_id': id, 'async': True}).encode() + b'\n')
    def load(self, path, paused=False): self.cmd('set_property', 'pause', paused); self.cmd('loadfile', path, 'replace')
    def pause(self, on): self.cmd('set_property', 'pause', on)
    def stop(self): self.cmd('stop')
    def seek(self, s): self.cmd('seek', s, 'absolute')
    def volume(self, v): self.cmd('set_property', 'volume', v)
    def ask_position(self): self.cmd('get_property', 'playback-time', id=7)
    def events(self):
        """What mpv said since last time; raises OSError when it is gone."""
        try: d = self.s.recv(65536)
        except BlockingIOError: return []
        if not d: raise OSError('mpv stopped')
        *l, self.buf = (self.buf + d).split(b'\n'); return [json.loads(x) for x in l if x]
    def close(self): self.proc.terminate()
