#!/usr/bin/python3
import os, glob, fcntl, struct
# NEC frames as delivered by this receiver's hisi_ir driver.
# Only the Octagon address is added; other addresses are untouched.
KEYS = {
    0x14:116, 0x03:103, 0x02:108, 0x0e:105, 0x1a:106,
    0x07:28, 0x13:1, 0x00:139, 0x1c:113,
    0x41:115, 0x42:114, 0xef:402, 0xee:403,
    0x12:11, 0x09:2, 0x1d:3, 0x1f:4, 0x0d:5,
    0x19:6, 0x1b:7, 0x11:8, 0x15:9, 0x17:10,
    0x10:398, 0x16:399, 0x05:400, 0x62:401,
    0x1e:358, 0x01:158, 0x63:365,
    0xea:388, 0x4d:370, 0x5d:377, 0x43:364,
    0x50:207, 0x0a:119, 0x48:167, 0x53:208, 0x54:392,
}
fmt='=BBHI32s'
def apply():
    paths=[]
    for p in glob.glob('/sys/class/input/event*'):
        try:
            name=open(p+'/device/name').read().strip()
            phys=open(p+'/device/phys').read().strip()
            if name=='dreambox advanced remote control' and 'hisiir' in phys:
                paths.append('/dev/input/'+os.path.basename(p))
        except OSError:
            pass
    if len(paths)!=1:
        raise RuntimeError('Expected one HiSilicon IR input, got %r'%paths)
    fd=os.open(paths[0],os.O_RDWR|os.O_NONBLOCK)
    def ctl(op,scan,key=0):
        b=bytearray(struct.pack(fmt,0,4,0,key,struct.pack('=I',scan)))
        fcntl.ioctl(fd,op,b,True)
        return struct.unpack(fmt,b)[3]
    changes=[]
    try:
        for cmd,key in KEYS.items():
            scan=0x05fa0000 | (cmd<<8) | (cmd^255)
            old=ctl(0x80284504,scan)
            if old==key: continue
            ctl(0x40284504,scan,key)
            changes.append((scan,old))
            if ctl(0x80284504,scan)!=key:
                raise RuntimeError('Verification failed for %08x'%scan)
        # Clear any keycode mappings for translated (0x09D1xxxx) scans.
        # The GUI must only see the raw EV_KEY path; translated frames
        # emitted by the mapper must not become extra key presses.
        for cmd in range(256):
            scan=0x09d10000 | (cmd<<8) | (cmd^255)
            ctl(0x40284504,scan,0)
        print('Mapped %d Octagon buttons on %s'%(len(KEYS),paths[0]))
    except Exception:
        for scan,old in reversed(changes):
            ctl(0x40284504,scan,old)
        raise
    finally:
        os.close(fd)
if __name__=='__main__':
    apply()
