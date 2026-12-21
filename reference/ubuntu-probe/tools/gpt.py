"""Validate both GPTs, and discard only xorriso's zero padding beyond them."""
import struct, zlib
with open('stage.iso','r+b') as f:
    def read(x,n):f.seek(x);return f.read(n)
    def validate(lba):
        hdr=bytearray(read(lba*512,512));assert hdr[:8]==b'EFI PART'
        size,crc=struct.unpack_from('<II',hdr,12); assert size==92
        hdr[16:20]=bytes(4); assert zlib.crc32(hdr[:size])==crc
        primary,alt=struct.unpack_from('<QQ',hdr,24); assert primary==lba
        start,n,sz,crc=struct.unpack_from('<QIII',hdr,72)
        data=read(start*512,n*sz); assert zlib.crc32(data)==crc
        assert data[sz:sz+16].hex()=='28732ac11ff8d211ba4b00a0c93ec93b'
        return alt,data
    end,table=validate(1); assert validate(end)==(1,table)
    size=(end+1)*512;assert struct.unpack('<I',read(16*2048+80,4))[0]*2048==size
    f.seek(size); assert not any(f.read()); f.truncate(size)
    print('Checked primary and backup GPT headers, partition arrays and EFI type;',size,'bytes')
