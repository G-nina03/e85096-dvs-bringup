"""Read module version CRCs without executing or loading the ELF."""
import json
from pathlib import Path
import struct
import sys

data=Path(sys.argv[1]).read_bytes()
assert data[:6]==b'\x7fELF\x02\x01'
offset=struct.unpack_from('<Q',data,40)[0]
entry,count,strings=struct.unpack_from('<HHH',data,58)
sections=[struct.unpack_from('<IIQQQQIIQQ',data,offset+i*entry) for i in range(count)]
names=data[sections[strings][4]:sections[strings][4]+sections[strings][5]]
versions={}
vermagic=None
for section in sections:
    name=names[section[0]:].split(b'\0',1)[0]
    block=data[section[4]:section[4]+section[5]]
    if name==b'__versions':
        for pos in range(0,len(block),64):
            crc=struct.unpack_from('<Q',block,pos)[0]
            symbol=block[pos+8:pos+64].split(b'\0',1)[0].decode()
            versions[symbol]=hex(crc)
    if name==b'.modinfo':
        vermagic=next((x.decode()[9:] for x in block.split(b'\0') if x.startswith(b'vermagic=')),None)
print(json.dumps(dict(vermagic=vermagic,versions=versions),sort_keys=True))
