# -*- coding: utf-8 -*-
"""生成 assets/icon.ico（多尺寸，无第三方依赖）。

图形：深色圆角方块 + 一个绿色坏点 + 一道斜向白色“面纱”压在上面。
颜色与界面一致（#16181d 底 / #39d353 绿 / #f2f2f2 白）。
"""

import math
import os
import struct

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "assets", "icon.ico")
SIZES = [16, 24, 32, 48, 64, 128, 256]

BG = (22, 24, 29)
EDGE = (44, 48, 58)
GREEN = (57, 211, 83)
WHITE = (242, 242, 242)


def rounded(x, y, n, r):
    """点 (x,y) 是否在半径 r 的圆角方块内。"""
    cx = min(max(x, r), n - 1 - r)
    cy = min(max(y, r), n - 1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def render(n):
    px = []
    r = max(2.0, n * 0.18)
    dot_c = (n * 0.46, n * 0.54)
    dot_r = n * 0.17
    band_w = max(1.2, n * 0.055)
    x0, y0 = n * 0.16, n * 0.84
    x1, y1 = n * 0.84, n * 0.16
    dx, dy = x1 - x0, y1 - y0
    ln = math.hypot(dx, dy)

    for y in range(n):
        row = []
        for x in range(n):
            if not rounded(x + 0.5, y + 0.5, n, r):
                row.append((0, 0, 0, 0))
                continue
            px_c = list(BG)
            if not rounded(x + 0.5, y + 0.5, n, r + 1.5):
                px_c = list(EDGE)
            if (x - dot_c[0]) ** 2 + (y - dot_c[1]) ** 2 <= dot_r ** 2:
                px_c = list(GREEN)
            t = ((x - x0) * dx + (y - y0) * dy) / (ln * ln)
            if 0.0 <= t <= 1.0:
                proj = (x0 + t * dx, y0 + t * dy)
                d = math.hypot(x - proj[0], y - proj[1])
                if d <= band_w:
                    px_c = list(WHITE)
            row.append((px_c[0], px_c[1], px_c[2], 255))
        px.append(row)
    return px


def bmp(px, n):
    header = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, n * n * 4, 0, 0, 0, 0)
    data = bytearray()
    for y in range(n - 1, -1, -1):
        for x in range(n):
            r, g, b, a = px[y][x]
            data += bytes((b, g, r, a))
    mask_row = ((n + 31) // 32) * 4
    data += b"\x00" * (mask_row * n)
    return header + bytes(data)


def _png_preview(n, path):
    import zlib
    px = render(n)
    raw = bytearray()
    for y in range(n):
        raw.append(0)
        for x in range(n):
            r, g, b, a = px[y][x]
            raw += bytes((r, g, b))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")

        def chunk(tag, d):
            c = struct.pack(">I", len(d)) + tag + d
            return c + struct.pack(">I", zlib.crc32(tag + d) & 0xFFFFFFFF)

        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(bytes(raw), 6)))
        f.write(chunk(b"IEND", b""))


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    images = [(n, bmp(render(n), n)) for n in SIZES]
    off = 6 + 16 * len(images)
    head = struct.pack("<HHH", 0, 1, len(images))
    dirs = b""
    for n, img in images:
        dirs += struct.pack("<BBBBHHII", n if n < 256 else 0, n if n < 256 else 0,
                            0, 0, 1, 32, len(img), off)
        off += len(img)
    with open(OUT, "wb") as f:
        f.write(head + dirs + b"".join(img for _, img in images))
    _png_preview(128, os.path.join(os.path.dirname(OUT), "icon_preview.png"))
    print("wrote", OUT, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
