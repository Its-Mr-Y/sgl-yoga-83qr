from pathlib import Path as P
import io, os, stat, subprocess, tarfile
import zstandard as zstd
K='7.4.0-070400-generic'
D='glymur-lenovo-yoga-slim7x.dtb'
M='usr/lib/modules/'+K
F='usr/lib/firmware/'

def readcpio(b):
    pos=0
    while True:
        assert b[pos:pos+6]==b'070701'
        h=[int(b[i:i+8],16) for i in range(pos+6,pos+110,8)]
        n=b[pos+110:pos+109+h[11]].decode(); start=(pos+110+h[11]+3)&~3
        pos=(start+h[6]+3)&~3
        if n=='TRAILER!!!': return
        yield n,h,b[start:start+h[6]]

def emit(fp,n,b=b'',mode=0o100644,header=None):
    name=n.encode()+b'\0'
    h=header or [1000000+fp.tell()//4,mode,0,0,1,1797811200,0,0,0,0,0,0,0]
    h[6]=len(b);h[11]=len(name)
    fp.write(b'070701'+b''.join(b'%08x'%x for x in h)+name);fp.write(bytes(-fp.tell()%4))
    fp.write(b); fp.write(bytes(-fp.tell()%4))

def finish(fp):
    emit(fp,'TRAILER!!!',mode=0); fp.write(bytes(-fp.tell()%512))

def extract():
    b=P('initrd').read_bytes();pos=0
    while b[pos:pos+6]==b'070701':
        n=int(b[pos+94:pos+102],16);s=int(b[pos+54:pos+62],16); name=b[pos+110:pos+109+n]
        pos=((pos+110+n+3)&~3)+s;pos=(pos+3)&~3
        if name==b'TRAILER!!!':
            while pos<len(b) and b[pos]==0:pos+=1
    dec=zstd.ZstdDecompressor();P('main.cpio').write_bytes(dec.decompress(b[pos:]))
    k=next(P('pkg/boot').glob('vmlinuz*')).read_bytes();off=k.index(b'\x28\xb5\x2f\xfd')
    image=dec.decompress(k[off:],max_output_size=128<<20); assert image[56:60]==b'ARMd'
    P('Image').write_bytes(image)
    # Read the original tar stream: four pairs of netfilter modules differ only by case.
    with open('modules.cpio','wb') as fp:
        proc=subprocess.Popen(['tar','xOf',str(next(P('.').glob('linux-modules-*.deb'))),'data.tar'],stdout=subprocess.PIPE)
        count=0
        with tarfile.open(fileobj=proc.stdout,mode='r|') as t:
            for f in t:
                n=f.name.removeprefix('./')
                if n.startswith(M+"/vdso") or not (n==M or n.startswith(M+'/')):continue
                if f.isdir():emit(fp,n,mode=0o40755)
                elif f.isfile():
                    emit(fp,n,t.extractfile(f).read());count+=n.endswith('.ko.zst')
                else:raise ValueError(n)
        proc.stdout.read();assert proc.wait()==0 and count==8804
        finish(fp)
    with open('dep.rd','wb') as out:
        for name in ['main.cpio','modules.cpio']:out.write(P(name).read_bytes())
        emit(out,'build-index',b'''#!/bin/sh
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mkdir -p /proc /sys /dev
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
exec >/dev/console 2>&1
echo "Building module index: $(uname -r)"
cd /usr/lib/modules/$(uname -r) || exit 1
ln -s /usr/bin/kmod /depmod && /depmod -a && wc -l modules.dep && tar cf /dev/vda modules.* && sync && echo INDEX_OK
poweroff -f
''',0o100755)
        finish(out)
    with open('scratch.raw','wb') as f:f.truncate(64<<20)
if __name__=='__main__':extract()
