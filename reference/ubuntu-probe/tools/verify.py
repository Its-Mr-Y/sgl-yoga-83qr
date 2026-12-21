import hashlib, io, sys
from pathlib import Path
from pycdlib import PyCdlib
p=Path(sys.argv[1]); iso=PyCdlib();iso.open(str(p))
def read(n):
    b=io.BytesIO();iso.get_file_from_iso_fp(b,rr_path=n);return b.getvalue()
manifest=read('/md5sum.txt').decode().splitlines()
for line in manifest:
    expected,name=line.split('  ./',1); digest=hashlib.md5()
    with iso.open_file_from_iso(rr_path='/'+name) as stream:
        while True:
            b=stream.read(1<<20)
            if not b:break
            digest.update(b)
    if digest.hexdigest()!=expected:raise RuntimeError(name)
print('Verified',len(manifest),'files against Casper manifest')
board='glymur-lenovo-yoga-slim7x.dtb';dt=read('/casper/'+board)
assert dt[:4]==bytes.fromhex('d00dfeed') and b'lenovo,yoga-slim7x-gen11' in dt
cfg=read('/boot/grub/grub.cfg');assert board.encode() in cfg and b'module_blacklist=nvme' in cfg
for n in ['/EFI/boot/bootaa64.efi','/EFI/boot/grubaa64.efi','/casper/vmlinuz']:
    b=read(n);e=int.from_bytes(b[60:64],'little');assert b[:2]==b'MZ' and b[e:e+6]==b'PE\0\0\x64\xaa'
print('Verified ARM64 bootloader, GRUB, EFI kernel, board ID and NVMe policy')
iso.close();sha=hashlib.sha256()
with p.open('rb') as f:
    for chunk in iter(lambda:f.read(4<<20),b''):sha.update(chunk)
line=f'{sha.hexdigest()}  {p.name}\n';print(line,end='');p.with_suffix('.iso.sha256').write_text(line)
