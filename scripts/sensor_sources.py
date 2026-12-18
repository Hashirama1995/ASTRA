import ctypes as c,struct
from ctypes import wintypes as w
k=c.WinDLL('kernel32',use_last_error=True)
k.OpenFileMappingW.argtypes=[w.DWORD,w.BOOL,w.LPCWSTR]
k.OpenFileMappingW.restype=w.HANDLE
k.MapViewOfFile.argtypes=[w.HANDLE,w.DWORD,w.DWORD,w.DWORD,c.c_size_t]
k.MapViewOfFile.restype=c.c_void_p
k.UnmapViewOfFile.argtypes=[c.c_void_p]
k.CloseHandle.argtypes=[w.HANDLE]

def shared(name,header,extent):
    handle=k.OpenFileMappingW(4,False,name)
    if not handle:
        return b''
    try:
        for i in range(2):
            ptr=k.MapViewOfFile(handle,4,0,0,header)
            if not ptr:
                return b''
            try:
                raw=c.string_at(ptr,header)
            finally:
                k.UnmapViewOfFile(ptr)
            if i:
                return raw
            header=extent(raw)
            if not 32<=header<=16777216:
                return b''
    finally:
        k.CloseHandle(handle)

def msi():
    def size(data):
        _,_,start,count,stride=struct.unpack_from('<5I',data)
        return start+count*stride if start>=24 and stride>=1304 and count<=5000 else 0
    data=shared('MAHMSharedMemory',32,size)
    if not data or len(data)!=size(data):
        return {}
    _,_,start,count,stride,stamp=struct.unpack_from('<6I',data)
    result={'stamp':stamp}
    for i in range(count):
        pos=start+i*stride
        name=data[pos:pos+260].split(b'\0')[0].decode('mbcs','replace')
        value=struct.unpack_from('<f',data,pos+1300)[0]
        if -1000<value<1e8:
            result[name]=round(value,2)
    return result

if __name__=='__main__':
    print(msi())

def hwinfo():
    def size(data):
        so,ss,sc,ro,rs,rc=struct.unpack_from('<6I',data,20)
        return max(so+ss*sc,ro+rs*rc) if ss>=264 and rs>=316 and sc<4096 and rc<30000 else 0
    data=shared(r'Global\HWiNFO_SENS_SM2',44,size)
    if not data or len(data)!=size(data):
        return {}
    stamp,so,ss,sc,ro,rs,rc=struct.unpack_from('<q6I',data,12)
    def label(start):
        return data[start:start+128].split(b'\0')[0].decode('mbcs','replace')
    readings={'stamp':stamp}
    for i in range(rc):
        pos=ro+i*rs
        kind,index=struct.unpack_from('<II',data,pos)
        if index>=sc or kind not in (1,2,3,5):
            continue
        name=label(so+ss*index+8)+' | '+label(pos+12)
        value=struct.unpack_from('<d',data,pos+284)[0]
        if -1000<value<1e6:
            readings[name]=round(value,3)
    return readings
