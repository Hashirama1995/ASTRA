"""Palit RTX 3090. MSI Afterburner SDK MACM 2.3 only."""
import ctypes as c
import json, struct, sys, time
from pathlib import Path
from contextlib import contextmanager
root=Path(__file__).resolve().parents[1]
mode=sys.argv[1]
power_mode=mode in ('pl70','pl80','pl85')
startup=mode=='startup'
if startup:
    sys.stdout=sys.stderr=(root/'05-monitor'/'logs'/'uv3090-startup.log').open('a',buffering=1)
    print(time.strftime('%Y-%m-%d %H:%M:%S'),'startup')
k=c.windll.kernel32
k.MapViewOfFile.restype=c.c_void_p
for _ in range(90 if startup else 1):
    handle=k.OpenFileMappingW(6,0,'MACMSharedMemory')
    if handle: break
    if startup: time.sleep(2)
if startup and handle: time.sleep(10)
p=k.MapViewOfFile(handle,6,0,0,0)
m=k.CreateMutexW(None,False,r'Global\Access_MACMSharedMemory')
def check(ok,msg):
    if not ok: raise RuntimeError(msg)
check(p and m,'Start MSI Afterburner')
@contextmanager
def lock():
    check(k.WaitForSingleObject(m,3000)==0,'mutex')
    try: yield
    finally: k.ReleaseMutex(m)
def word(a): return c.c_uint32.from_address(a)
def read():
    sig,ver,h,n,size,master,flags,stamp,cmd=struct.unpack('<9I',c.string_at(p,36))
    check((sig,ver,h,n,size,master,cmd)==(0x4d41434d,0x20003,36,3,3760,1,0),'unexpected layout/master or busy')
    entries=[p+h+i*size for i in range(n)]
    a=entries[1]
    check(c.string_at(a+3500,58).startswith(b'VEN_10DE&DEV_2204&SUBSYS_22041569&REV_A1&BUS_1&'),'wrong GPU')
    check(not any(word(x).value&0x80000000 for x in entries if x!=a),'linked GPU')
    check(word(a).value&0x20000 and word(a+284).value==127 and not word(a+3360).value,'curve unavailable/locked')
    pts=list(struct.iter_unpack('<IIi',c.string_at(a+288,127*12)))
    check(all(v==450000+i*6250 for i,(v,f,d) in enumerate(pts)),'grid')
    return a,pts
def wait():
    for _ in range(120):
        time.sleep(.1)
        if not word(p+32).value: return
    raise RuntimeError('SDK timeout, check Afterburner')
with lock():
    read()
    word(p+32).value=0xab0000
wait()
if mode in ('mem0','mem-250','mem-500','meminfo'):
    with lock():
        a,pts=read()
        check(word(a).value&0x1000 and word(a).value&0x40000 and word(a+172).value==80,'expected memory control, UV, PL80')
        cur,lo,hi,default=struct.unpack('<4i',c.string_at(a+204,16))
        print('memory kHz current/min/max/default',cur,lo,hi,default)
        if mode=='meminfo': sys.exit()
        target=int(mode[3:])*1000
        check(lo<=target<=hi and cur in (0,-250000,-500000),'unexpected memory offset')
        c.c_int32.from_address(a+204).value=target
        word(p+32).value=0xab0001
    wait()
    with lock():
        a,after=read()
        check(c.c_int32.from_address(a+204).value==target and word(a+172).value==80 and pts==after,'memory/PL/curve readback')
        print('verified memory kHz',target)
    sys.exit()
if power_mode:
    target=int(mode[2:])
    with lock():
        a,pts=read()
        offsets=[d for v,f,d in pts]
        check(word(a).value&0x40000 and word(a+172).value in (70,80,85),'expected UV and PL70/80/85')
        check(word(a+176).value<=target<=word(a+180).value,'invalid PL')
        word(a+172).value=target
        word(p+32).value=0xab0001
    wait()
    with lock():
        a,pts=read()
        check(word(a+172).value==target and word(a).value&0x40000 and offsets==[d for v,f,d in pts],'check PL and curve')
        print('PL verified',target,'curve unchanged')
    sys.exit()
with lock():
    a,pts=read()
    print('flags',hex(word(a).value),'PL',word(a+172).value,'points',pts[51:54],pts[64],pts[-1])
    if startup:
        pl=word(a+172).value
        if pl==80 and word(a).value&0x40000 and all(abs(f+d-1455000)<=45000 for v,f,d in pts if v>=775000) and not any(d for v,f,d in pts if v<775000):
            print('Already active')
            sys.exit()
        check(pl in (80,85,100) and not any(d for v,f,d in pts),'custom profile; leaving unchanged')
        check(not word(a+188).value and not word(a+204).value,'custom clocks')
        mode='apply'
    if mode=='show': sys.exit()
    check(mode in ('apply','reset'),'mode')
    if mode=='apply':
        check(not any(d for v,f,d in pts) and (startup or word(a+172).value in (80,85)),'expected stock offsets and PL80/85')
        check(1410000<=pts[52][1]<=1455000 and pts[51][1]<=1455000,'unexpected curve')
        path=Path(__file__).resolve().parents[1]/'05-monitor'/'logs'/('stock3090-'+str(time.time_ns())+'.json')
        path.write_text(json.dumps(pts))
        print(path)
    offsets=[1455000-f if mode=='apply' and v>=775000 else 0 for v,f,d in pts]
    check(max(offsets)<=45000 and min(offsets)>=-650000,'offset range')
    if startup:
        word(a+172).value=80
    for i,d in enumerate(offsets): c.c_int32.from_address(a+296+i*12).value=d
    word(a).value=(word(a).value&~0x40000)|(0x40000 if mode=='apply' else 0)
    word(p+32).value=0xab0001
wait()
with lock():
    a,pts=read()
    print('readback',hex(word(a).value),pts[51:54],pts[64],pts[-1])

    check([d for v,f,d in pts]==offsets,'unexpected readback')
    if startup: check(word(a+172).value==80,'power limit mismatch')
