"""Restore the first 128 KiB of a WeChat Channels MP4 using its matching key."""
import struct

# Bob Jenkins' public-domain ISAAC-64. Channels seeds the first word and
# serializes each block in reverse word order, using big-endian words.
MASK = (1 << 64) - 1
GOLDEN = 0x9e3779b97f4a7c13
BLOCK_WORDS = 256
ENCRYPTED_BYTES = 128 * 1024


def _mix(state):
    for i, shift in enumerate((-9, 9, -23, 15, -14, 20, -17, 14)):
        state[i] = (state[i] - state[(i + 4) % 8]) & MASK
        source = (i + 7) % 8
        mixed = state[source] >> -shift if shift < 0 else (state[source] << shift) & MASK
        state[(i + 5) % 8] ^= mixed
        state[source] = (state[source] + state[i]) & MASK


def _keystream(seed):
    memory = [0] * BLOCK_WORDS
    memory[0] = seed
    state = [GOLDEN] * 8
    for _ in range(4):
        _mix(state)
    for _ in range(2):
        for start in range(0, BLOCK_WORDS, 8):
            state = [(a + b) & MASK for a, b in zip(state, memory[start:start + 8])]
            _mix(state)
            memory[start:start + 8] = state

    a = b = counter = 0
    while True:
        counter += 1
        b = (b + counter) & MASK
        result = []
        for i, x in enumerate(memory):
            mode = i % 4
            if mode == 0:
                a = ~(a ^ (a << 21))
            elif mode == 1:
                a ^= a >> 5
            elif mode == 2:
                a ^= a << 12
            else:
                a ^= a >> 33
            a = (a + memory[(i + 128) % BLOCK_WORDS]) & MASK
            y = (memory[(x >> 3) % BLOCK_WORDS] + a + b) & MASK
            memory[i] = y
            b = (memory[(y >> 11) % BLOCK_WORDS] + x) & MASK
            result.append(b)
        yield struct.pack('>256Q', *reversed(result))


def decrypt_mp4(path, decode_key):
    with path.open('r+b') as file:
        prefix = file.read(ENCRYPTED_BYTES)
        if prefix[4:8] == b'ftyp':
            return
        key = str(decode_key).strip() if decode_key is not None else ''
        if not key:
            raise ValueError('媒体文件仍为加密格式，但 TikHub 详情响应中的 decode_key 为空，无法解密。')
        if not key.isascii() or not key.isdecimal() or len(key) > 20 or int(key) > MASK:
            raise ValueError('TikHub 详情响应中的 decode_key 格式无效，无法解密。')
        output = bytearray()
        for block in _keystream(int(key)):
            chunk = prefix[len(output):len(output) + len(block)]
            output.extend(a ^ b for a, b in zip(chunk, block))
            if len(output) == len(prefix):
                break
        if output[4:8] != b'ftyp':
            raise ValueError('视频号媒体解密失败。')
        file.seek(0)
        file.write(output)
