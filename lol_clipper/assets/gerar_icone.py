"""Gera assets/lol-clipper.ico (hexágono dourado com "play"), sem bibliotecas de imagem."""

import struct
import zlib
from pathlib import Path


def inside(px, py, poly):
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > py) != (y2 > py) and px < x1 + (py - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def png(size: int) -> bytes:
    s = size / 32
    hexagon = [(16 * s, 1 * s), (29 * s, 8.5 * s), (29 * s, 23.5 * s), (16 * s, 31 * s), (3 * s, 23.5 * s), (3 * s, 8.5 * s)]
    play = [(13 * s, 10.5 * s), (22.5 * s, 16 * s), (13 * s, 21.5 * s)]
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            cov = sum(inside(x + dx, y + dy, hexagon) for dx in (0.25, 0.75) for dy in (0.25, 0.75)) / 4
            if inside(x + 0.5, y + 0.5, play):
                rgba = (7, 11, 18, 255)
            elif cov:
                t = y / size  # dourado claro em cima, escuro embaixo
                rgba = (int(240 - 120 * t), int(220 - 130 * t), int(160 - 110 * t), int(255 * cov))
            else:
                rgba = (0, 0, 0, 0)
            row += bytes(rgba)
        rows.append(bytes(row))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


sizes = [16, 32, 48, 256]
images = [png(n) for n in sizes]
header = struct.pack("<HHH", 0, 1, len(sizes))
offset = 6 + 16 * len(sizes)
entries = b""
for n, data in zip(sizes, images):
    entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), offset)
    offset += len(data)
out = Path(__file__).resolve().parent / "lol-clipper.ico"
out.write_bytes(header + entries + b"".join(images))
print(out)
