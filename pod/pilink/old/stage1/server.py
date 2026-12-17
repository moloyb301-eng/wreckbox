"""iPod button tester: shows what the Pi receives from Rockbox over USB HID. Stdlib only."""
import glob,json,os,queue,select,struct,sys,threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
KEYS={115:'cw',114:'ccw',113:'select',164:'play',163:'next',165:'prev',166:'menu',128:'menu'}
clients=set(); lock=threading.Lock(); state={'connected':False}
def send(m):
    print(time.strftime('%T'),m,flush=True)
    with lock:
        for q in clients: q.put(m)
def find():
    r={}
    for e in glob.glob('/sys/class/input/event*')+glob.glob('/sys/class/hidraw/hidraw*'):
        try:
            hid='hidraw' in e
            t=open(e+('/device/uevent' if hid else '/device/name')).read()
            if 'Rockbox' in t: r[os.open(('/dev/' if hid else '/dev/input/')+os.path.basename(e),os.O_RDONLY|os.O_NONBLOCK)]=hid
        except OSError: pass
    return r
def reader():
    F='llHHi'; S=struct.calcsize(F)
    while True:
        fds=find()
        if not fds: time.sleep(1); continue
        state['connected']=True; send({'t':'conn','v':True}); alive=True
        while alive:
            for fd in select.select(list(fds),[],[])[0]:
                try: d=os.read(fd,S*64)
                except BlockingIOError: continue
                except OSError: alive=False; break
                if fds[fd]: send({'t':'raw','v':d.hex(' ')}); continue
                for i in range(0,len(d),S):
                    _,_,t,c,v=struct.unpack(F,d[i:i+S])
                    if t==1 and v: send({'t':'key','k':KEYS.get(c,'other'),'c':c})
        for fd in fds: os.close(fd)
        state['connected']=False; send({'t':'conn','v':False}); time.sleep(1)
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        if self.path=='/':
            b=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'index.html'),'rb').read()
            self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b); return
        if self.path!='/events': self.send_error(404); return
        q=queue.Queue()
        with lock: clients.add(q)
        try:
            self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Cache-Control','no-store'); self.end_headers()
            m={'t':'conn','v':state['connected']}
            while True:
                self.wfile.write(('data: '+json.dumps(m)+'\n\n').encode() if m else b': ping\n\n'); self.wfile.flush()
                try: m=q.get(timeout=20)
                except queue.Empty: m=None
        except OSError: pass
        finally:
            with lock: clients.discard(q)
threading.Thread(target=reader,daemon=True).start()
ip=sys.argv[1]
if ip!='127.0.0.1': threading.Thread(target=ThreadingHTTPServer(('127.0.0.1',8095),H).serve_forever,daemon=True).start()
ThreadingHTTPServer((ip,8095),H).serve_forever()
