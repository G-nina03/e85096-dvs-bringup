"""Seal and restore the COM5 board's project credentials in RAM using OpenSSL."""
import base64
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

CLIENT = Path('/tmp/ondevice-ssh')
FILES = (CLIENT / 'ina_ed25519', Path('/.ssh/known_hosts'), Path('/tmp/comsys5g-profile.conf'))
HOST = b'fe80::200:fff:fe08:f54c%wlan0'
FINGERPRINT = b'+luT7wlVXvrAKywQ4fZ8lQlrcAbMm3R4g0YZHg2m1sw'
CID_HASH = '87e913b141798791ffac0768cc047a2121e1f54a8ba1c1c95185df0c288e5aeb'


def require(ok):
    if not ok:
        raise ValueError('Recovery check failed')


def wrap(key, data, encrypt):
    # RFC 5649 AES key wrap with padding. Unwrap verifies integrity before use.
    lib = c.CDLL('libcrypto.so.3')
    lib.EVP_CIPHER_CTX_new.restype = c.c_void_p
    lib.EVP_aes_256_wrap_pad.restype = c.c_void_p
    ctx = c.c_void_p(lib.EVP_CIPHER_CTX_new())
    require(ctx.value)
    try:
        cipher = c.c_void_p(lib.EVP_aes_256_wrap_pad())
        require(cipher.value and len(key) == 32 and 0 < len(data) <= 8192)
        require(lib.EVP_CipherInit_ex(ctx, cipher, None, key, None, int(encrypt)) == 1)
        result = c.create_string_buffer(len(data) + 32)
        length, tail = c.c_int(), c.c_int()
        require(lib.EVP_CipherUpdate(ctx, result, c.byref(length), data, len(data)) == 1)
        require(lib.EVP_CipherFinal_ex(ctx, c.byref(result, length.value), c.byref(tail)) == 1)
        return result.raw[:length.value + tail.value]
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)


def validate(parts):
    private, known, wifi = parts
    require(len(private) == 83 and private.startswith(b'\0\0\0\x0bssh-ed25519'))
    records = [line.split() for line in known.splitlines() if line.startswith(HOST + b' ')]
    require(len(records) == 1 and records[0][1] == b'ssh-ed25519')
    key_hash = hashlib.sha256(base64.b64decode(records[0][2], validate=True)).digest()
    require(base64.b64encode(key_hash).rstrip(b'=') == FINGERPRINT)
    require(re.fullmatch(rb'network=\{\n  ssid="comsys5G"\n  psk=[0-9a-f]{64}\n  priority=-10\n\}\n', wifi))


def main(mode):
    os.umask(0o077)
    cid = Path('/sys/class/block/mmcblk0/device/cid').read_bytes()
    require(hashlib.sha256(cid).hexdigest() == CID_HASH)
    if mode in ('save', 'verify'):
        current = [path.read_bytes() for path in FILES]
        validate(current)
    print('READY_SECURE', flush=True)
    key = base64.b64decode(input(), validate=True)
    if mode == 'save':
        raw = json.dumps([part.hex() for part in current]).encode()
        sealed = wrap(key, raw, True)
        require(wrap(key, sealed, False) == raw)
        print('SEALED ' + base64.b64encode(sealed).decode(), flush=True)
        return
    sealed = base64.b64decode(input(), validate=True)
    parts = [bytes.fromhex(x) for x in json.loads(wrap(key, sealed, False))]
    validate(parts)
    if mode == 'verify':
        require(parts == current)
        return
    require(mode == 'restore')
    for path, data in zip(FILES, parts):
        require(not path.parent.is_symlink() and not path.is_symlink())
        require(not path.exists() or path.read_bytes() == data)
    for path, data in zip(FILES, parts):
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if not path.exists():
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                f.write(data)
            os.replace(f.name, path)
        require(path.read_bytes() == data)


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except Exception as err:
        print('RECOVERY_ERROR ' + type(err).__name__, flush=True)
        sys.exit(1)
