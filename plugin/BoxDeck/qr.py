"""QR codes (ISO/IEC 18004), written here since the box has no QR library: byte mode, error
correction level M (15 % of the code can be damaged), versions 1 to 10 (up to 213 bytes, plenty for
a URL), the mask with the lowest penalty. png() draws one as a grayscale PNG with zlib.

encode("http://192.168.1.20:8099/") -> rows of booleans (True = dark), no quiet zone."""
from __future__ import annotations
import struct
import zlib

Matrix = list[list[bool]]

MAX_VERSION = 10
# Level M, per version (index 0 unused): error correction codewords per block, and blocks
_ECC_PER_BLOCK = (0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26)
_BLOCKS = (0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5)
_LEVEL_M = 0  # the format bits' code for level M


def _raw_modules(ver: int) -> int:
    """Modules left for data and error correction once the function patterns are drawn."""
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        align = ver // 7 + 2
        n -= (25 * align - 10) * align - 55
        if ver >= 7:
            n -= 36
    return n


def _data_codewords(ver: int) -> int:
    return _raw_modules(ver) // 8 - _ECC_PER_BLOCK[ver] * _BLOCKS[ver]


def capacity(ver: int) -> int:
    """Bytes a version holds in byte mode (4 bits of mode, 8 or 16 of length)."""
    return (_data_codewords(ver) * 8 - 4 - (8 if ver < 10 else 16)) // 8


# ---------------------------------------------------------------- Reed-Solomon over GF(256)

def _mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _divisor(degree: int) -> list[int]:
    """The generator polynomial's coefficients, highest power first (the leading 1 left out)."""
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _mul(root, 0x02)
    return result


def _remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _mul(coef, factor)
    return result


# ---------------------------------------------------------------- codewords

def _codewords(data: bytes, ver: int) -> list[int]:
    """Data with mode, length, terminator and padding, split in blocks, error correction added,
    interleaved."""
    bits: list[int] = []

    def put(value: int, n: int) -> None:
        bits.extend((value >> i) & 1 for i in range(n - 1, -1, -1))

    put(0b0100, 4)  # byte mode
    put(len(data), 8 if ver < 10 else 16)
    for b in data:
        put(b, 8)
    room = _data_codewords(ver) * 8
    put(0, min(4, room - len(bits)))  # terminator
    put(0, -len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < room // 8:
        words.append(pad)
        pad ^= 0xEC ^ 0x11

    nblocks, ecc_len = _BLOCKS[ver], _ECC_PER_BLOCK[ver]
    raw = _raw_modules(ver) // 8
    short = nblocks - raw % nblocks  # blocks with one data codeword fewer
    short_len = raw // nblocks
    divisor = _divisor(ecc_len)
    blocks = []
    k = 0
    for i in range(nblocks):
        n = short_len - ecc_len + (0 if i < short else 1)
        dat = words[k:k + n]
        k += n
        ecc = _remainder(dat, divisor)
        if i < short:
            dat.append(0)  # a placeholder, skipped when interleaving
        blocks.append(dat + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != short_len - ecc_len or j >= short:
                out.append(blk[i])
    return out


# ---------------------------------------------------------------- the matrix

class _Grid:
    def __init__(self, ver: int) -> None:
        self.ver = ver
        self.size = ver * 4 + 17
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.fixed = [[False] * self.size for _ in range(self.size)]  # function patterns

    def set(self, x: int, y: int, dark: bool) -> None:
        self.dark[y][x] = dark
        self.fixed[y][x] = True

    def draw_patterns(self) -> None:
        size = self.size
        for i in range(size):  # timing
            self.set(6, i, i % 2 == 0)
            self.set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):  # finders and their separators
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < size and 0 <= y < size:
                        self.set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = self._alignment_positions()
        last = len(pos) - 1
        for i, ay in enumerate(pos):
            for j, ax in enumerate(pos):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue  # on a finder
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)  # reserves the area; drawn for real once the mask is chosen
        if self.ver >= 7:
            rem = self.ver
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.ver << 12 | rem
            for i in range(18):
                bit = (bits >> i) & 1 == 1
                a, b = size - 11 + i % 3, i // 3
                self.set(a, b, bit)
                self.set(b, a, bit)

    def _alignment_positions(self) -> list[int]:
        if self.ver == 1:
            return []
        n = self.ver // 7 + 2
        step = (self.ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
        return [6] + sorted(self.size - 7 - i * step for i in range(n - 1))

    def draw_format(self, mask: int) -> None:
        data = _LEVEL_M << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412

        def bit(i: int) -> bool:
            return (bits >> i) & 1 == 1
        size = self.size
        for i in range(6):
            self.set(8, i, bit(i))
        self.set(8, 7, bit(6))
        self.set(8, 8, bit(7))
        self.set(7, 8, bit(8))
        for i in range(9, 15):
            self.set(14 - i, 8, bit(i))
        for i in range(8):
            self.set(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set(8, size - 15 + i, bit(i))
        self.set(8, size - 8, True)  # always dark

    def draw_codewords(self, words: list[int]) -> None:
        i = 0
        total = len(words) * 8
        right = self.size - 1
        while right >= 1:
            if right == 6:
                right = 5  # skip the vertical timing column
            upward = (right + 1) & 2 == 0
            for vert in range(self.size):
                y = self.size - 1 - vert if upward else vert
                for x in (right, right - 1):
                    if not self.fixed[y][x] and i < total:
                        self.dark[y][x] = (words[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        for y in range(self.size):
            for x in range(self.size):
                if not self.fixed[y][x] and _MASKS[mask](x, y):
                    self.dark[y][x] = not self.dark[y][x]


_MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def penalty(m: Matrix) -> int:
    """The standard's score of how hard a symbol is to read (lower is better)."""
    size = len(m)
    score = 0
    lines = m + [list(col) for col in zip(*m)]
    finder = (True, False, True, True, True, False, True)
    for line in lines:
        run = 1
        for i in range(1, size + 1):  # N1: runs of 5 or more of one colour
            if i < size and line[i] == line[i - 1]:
                run += 1
                continue
            if run >= 5:
                score += run - 2
            run = 1
        padded = [False] * 4 + line + [False] * 4  # N3: finder-like patterns with 4 light beside
        for i in range(len(padded) - 6):
            if tuple(padded[i:i + 7]) == finder:
                light_before = i >= 4 and not any(padded[i - 4:i])
                light_after = i + 11 <= len(padded) and not any(padded[i + 7:i + 11])
                if light_before or light_after:
                    score += 40
    for y in range(size - 1):  # N2: 2x2 blocks of one colour
        for x in range(size - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, m))  # N4: balance of dark and light
    total = size * size
    k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
    return score + max(k, 0) * 10


def encode(text: str | bytes, mask: int | None = None) -> Matrix:
    """The smallest version that holds text (UTF-8), the mask with the lowest penalty unless
    given. Raises ValueError if text is too long."""
    data = text.encode("utf-8") if isinstance(text, str) else text
    ver = next((v for v in range(1, MAX_VERSION + 1) if len(data) <= capacity(v)), 0)
    if not ver:
        raise ValueError("Too long for a QR code here: %d bytes, %d at most" % (len(data), capacity(MAX_VERSION)))
    grid = _Grid(ver)
    grid.draw_patterns()
    grid.draw_codewords(_codewords(data, ver))
    best: tuple[int, Matrix] | None = None
    for m in range(8) if mask is None else (mask,):
        grid.apply_mask(m)
        grid.draw_format(m)
        candidate = [row[:] for row in grid.dark]
        score = penalty(candidate)
        if best is None or score < best[0]:
            best = (score, candidate)
        grid.apply_mask(m)  # undo
    assert best is not None
    return best[1]


def png(m: Matrix, width: int, quiet: int = 4) -> bytes:
    """The symbol as a square grayscale PNG width pixels wide: whole pixels per module (as large as
    fits with a quiet zone of `quiet` modules), centred on white."""
    n = len(m) + 2 * quiet
    scale = max(1, width // n)
    width = max(width, n * scale)
    off = (width - len(m) * scale) // 2
    white = b"\xff" * width
    rows = []
    for y in range(width):
        my = (y - off) // scale
        if 0 <= y - off < len(m) * scale:
            row = bytearray(white)
            for mx, dark in enumerate(m[my]):
                if dark:
                    row[off + mx * scale:off + (mx + 1) * scale] = b"\x00" * scale
            rows.append(b"\x00" + bytes(row))  # filter type 0
        else:
            rows.append(b"\x00" + white)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))
