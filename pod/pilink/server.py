"""Pi Player link, stage 1: draws a test screen on the iPod over USB serial and shows its
buttons on a web page. Stdlib only. Usage: server.py <ip> [--tty PATH] [--port N]"""
import argparse,glob,json,os,queue,select,termios,threading,time,tty
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
A=argparse.ArgumentParser(); A.add_argument('ip'); A.add_argument('--tty'); A.add_argument('--port',type=int,default=8095); A=A.parse_args()
clients=set(); lock=threading.Lock(); out=queue.Queue(); wake=os.pipe()
S={'connected':False,'open':False,'wheel':0,'last':'nothing yet','text':'Type a message on the web page'}
def web(m):
    with lock:
        for q in clients: q.put(m)
def log(*a): print(time.strftime('%T'),*a,flush=True)
def find():
    if A.tty: return A.tty if os.path.exists(A.tty) else None
    for t in glob.glob('/sys/class/tty/ttyACM*'):
        try:
            if open(t+'/device/../manufacturer').read().strip()=='Rockbox.org': return '/dev/'+os.path.basename(t)
        except OSError: pass
def clean(s): return ''.join(c if c.isprintable() else ' ' for c in s)[:60]
def screen():
    rows=['Hello from your Pi!','Last button: '+S['last'],'Wheel: %+d'%S['wheel'],'',S['text'],'','Hold MENU to leave']
    return 'C\n'+''.join(f'T {i} {clean(r)}\n' for i,r in enumerate(rows))+'S 4\nR\n'
def handle(l):
    log('iPod:',l); w=l.split()
    if not w: return
    web({'t':'raw','v':l}); draw=True
    if w[0]=='HELLO': S['open']=True
    elif w[0]=='BYE': S['open']=draw=False
    elif w[0]=='W' and len(w)>1:
        try: n=int(w[1])
        except ValueError: return
        S['wheel']+=n; S['last']='wheel'; web({'t':'key','k':'cw' if n>0 else 'ccw'})
    elif w[0] in 'BH' and len(w)>1: S['last']=w[1]+(' (held)' if w[0]=='H' else ''); web({'t':'key','k':w[1]})
    else: return
    web({'t':'conn','v':S['connected'],'open':S['open']})
    return draw
def link():
    while True:
        p=find()
        if not p: time.sleep(1); continue
        try:
            fd=os.open(p,os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK); tty.setraw(fd); termios.tcflush(fd,termios.TCIOFLUSH)
        except (OSError,termios.error) as e: log('open failed',e); time.sleep(1); continue
        S['connected']=True; log('connected',p); web({'t':'conn','v':True,'open':False}); buf=b''; pend=b'Q\n'
        try:
            while True:
                r,w,_=select.select([fd,wake[0]],[fd] if pend else [],[])
                if w: pend=pend[os.write(fd,pend):]
                if wake[0] in r:
                    os.read(wake[0],64)
                    if S['open'] : pend+=screen().encode()
                if fd in r:
                    d=os.read(fd,4096)
                    if not d: raise OSError('closed')
                    buf+=d; *lines,buf=buf.split(b'\n'); buf=buf[-256:]
                    need=[handle(l.decode('utf8','replace').strip()) for l in lines]
                    if any(need) and S['open'] and len(pend)<2048: pend+=screen().encode()
        except OSError as e: log('disconnected',e)
        os.close(fd); S['connected']=S['open']=False; web({'t':'conn','v':False,'open':False}); time.sleep(1)
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        n=int(self.headers.get('Content-Length') or 0)
        if self.path!='/text' or n>1000 or self.headers.get('Content-Type')!='application/json': self.send_error(400); return
        try: S['text']=clean(str(json.loads(self.rfile.read(n))['text']))
        except (ValueError,KeyError,TypeError): self.send_error(400); return
        log('web text:',S['text']); os.write(wake[1],b'x'); self.send_response(204); self.end_headers()
    def do_GET(self):
        if self.path=='/':
            b=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'index.html'),'rb').read()
            self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b); return
        if self.path!='/events': self.send_error(404); return
        q=queue.Queue()
        with lock: clients.add(q)
        try:
            self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Cache-Control','no-store'); self.end_headers()
            m={'t':'conn','v':S['connected'],'open':S['open']}
            while True:
                self.wfile.write(('data: '+json.dumps(m)+'\n\n').encode() if m else b': ping\n\n'); self.wfile.flush()
                try: m=q.get(timeout=20)
                except queue.Empty: m=None
        except OSError: pass
        finally:
            with lock: clients.discard(q)
threading.Thread(target=link,daemon=True).start()
ThreadingHTTPServer((A.ip,A.port),H).serve_forever()
