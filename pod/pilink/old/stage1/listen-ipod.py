import glob,os,re,select,struct,sys,time
names={}
for l in open('/usr/include/linux/input-event-codes.h') if os.path.exists('/usr/include/linux/input-event-codes.h') else []:
    m=re.match(r'#define\s+((?:KEY|BTN)_\w+)\s+(0x[0-9a-fA-F]+|\d+)\b',l)
    if m: names.setdefault(int(m[2],0),m[1])
fds={}
for e in glob.glob('/sys/class/input/event*'):
    n=open(e+'/device/name').read().strip()
    if 'Rockbox' in n: fds[os.open('/dev/input/'+os.path.basename(e),os.O_RDONLY)]=n.split()[-1]
print('listening on',sorted(fds.values()),flush=True)
F='llHHi'; S=struct.calcsize(F); end=time.time()+1200
while fds and time.time()<end:
    for fd in select.select(list(fds),[],[],5)[0]:
        try: d=os.read(fd,S*64)
        except OSError: print('iPod disconnected',flush=True); del fds[fd]; continue
        for i in range(0,len(d),S):
            s,u,t,c,v=struct.unpack(F,d[i:i+S]); ts=time.strftime('%T',time.localtime(s))
            if t==1 and v: print(ts,names.get(c,c),'repeat' if v==2 else '',flush=True)
            elif t==2: print(ts,{0:'move x',1:'move y',8:'wheel'}.get(c,'rel%d'%c),v,flush=True)
