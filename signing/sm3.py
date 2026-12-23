# 纯 Python SM3（国密哈希），替代 gmssl 依赖，保持工具零依赖。
# 接口与 gmssl.sm3.sm3_hash 一致：入参为字节列表，返回 hex 字符串。
import struct

_IV = [0x7380166F, 0x4914B2B9, 0x172442D7, 0xDA8A0600,
       0xA96F30BC, 0x163138AA, 0xE38DEE4D, 0xB0FB0E4E]
_T = [0x79CC4519] * 16 + [0x7A879D8A] * 48
_MASK = 0xFFFFFFFF


def _rol(x, n):
    n %= 32
    return ((x << n) | (x >> (32 - n))) & _MASK if n else x & _MASK


def _ff(x, y, z, j):
    return (x ^ y ^ z) if j < 16 else ((x & y) | (x & z) | (y & z))


def _gg(x, y, z, j):
    return (x ^ y ^ z) if j < 16 else ((x & y) | ((~x & _MASK) & z))


def _p0(x):
    return x ^ _rol(x, 9) ^ _rol(x, 17)


def _p1(x):
    return x ^ _rol(x, 15) ^ _rol(x, 23)


def sm3_hash(data_list):
    data = bytes(data_list)
    bit_len = len(data) * 8
    data += b"\x80"
    while len(data) % 64 != 56:
        data += b"\x00"
    data += struct.pack(">Q", bit_len)
    v = _IV[:]
    for off in range(0, len(data), 64):
        block = data[off:off + 64]
        w = list(struct.unpack(">16I", block))
        for j in range(16, 68):
            w.append(_p1(w[j - 16] ^ w[j - 9] ^ _rol(w[j - 3], 15))
                     ^ _rol(w[j - 13], 7) ^ w[j - 6])
        w1 = [w[j] ^ w[j + 4] for j in range(64)]
        a, b, c, d, e, f, g, h = v
        for j in range(64):
            ss1 = _rol((_rol(a, 12) + e + _rol(_T[j], j)) & _MASK, 7)
            ss2 = ss1 ^ _rol(a, 12)
            tt1 = (_ff(a, b, c, j) + d + ss2 + w1[j]) & _MASK
            tt2 = (_gg(e, f, g, j) + h + ss1 + w[j]) & _MASK
            d, c = c, _rol(b, 9)
            b, a = a, tt1
            h, g = g, _rol(f, 19)
            f, e = e, _p0(tt2)
        v = [x ^ y for x, y in zip(v, [a, b, c, d, e, f, g, h])]
    return "".join(f"{x:08x}" for x in v)
