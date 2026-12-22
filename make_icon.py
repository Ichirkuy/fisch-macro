"""Draws the Fisch Macro icon (teal rounded square + white fish + bobber) -> assets/icon.png/.ico"""

import io
import os
import struct

import mss.tools
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))


def draw(size):
    s = size * 4  # supersample, then average down for smooth edges
    y, x = np.mgrid[0:s, 0:s].astype(np.float32) / s
    img = np.zeros((s, s, 4), np.float32)

    # rounded square with a diagonal teal -> deep blue gradient
    r, m = 0.22, 0.04
    qx, qy = np.clip(np.abs(x - 0.5) - (0.5 - m - r), 0, None), np.clip(np.abs(y - 0.5) - (0.5 - m - r), 0, None)
    square = (qx ** 2 + qy ** 2) <= r ** 2
    t = np.clip((x + y) / 2, 0, 1)[..., None]
    top, bottom = np.array([45, 212, 191]), np.array([30, 64, 175])
    img[..., :3] = top * (1 - t) + bottom * t
    img[..., 3] = square * 255

    # subtle wave highlight
    wave = (np.abs(y - (0.74 + 0.035 * np.sin(x * 14))) < 0.018) & square
    img[wave, :3] = img[wave, :3] * 0.55 + 255 * 0.45

    white = np.array([255, 255, 255])
    # fish body (ellipse) + tail (triangle) + eye
    body = ((x - 0.47) / 0.25) ** 2 + ((y - 0.5) / 0.14) ** 2 <= 1
    tail = (x > 0.66) & (x < 0.86) & (np.abs(y - 0.5) < (x - 0.66) * 0.85)
    fish = (body | tail) & square
    img[fish, :3] = white
    eye = ((x - 0.33) ** 2 + (y - 0.47) ** 2) <= 0.028 ** 2
    img[eye, :3] = bottom
    # bobber above the fish
    bob = ((x - 0.47) ** 2 + (y - 0.2) ** 2) <= 0.06 ** 2
    img[bob & (y < 0.2), :3] = [248, 113, 113]
    img[bob & (y >= 0.2), :3] = white
    line = (np.abs(x - 0.47) < 0.008) & (y > 0.26) & (y < 0.37)
    img[line, :3] = white

    small = img.reshape(size, 4, size, 4, 4).mean(axis=(1, 3))
    return np.clip(small, 0, 255).astype(np.uint8)


def png_bytes(rgba):
    h, w = rgba.shape[:2]
    # mss.tools.to_png writes RGB only; build an RGBA PNG by hand
    import zlib
    raw = b"".join(b"\x00" + rgba[row].tobytes() for row in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    out = os.path.join(HERE, "assets")
    os.makedirs(out, exist_ok=True)
    sizes = [256, 64, 48, 32, 16]
    pngs = {s: png_bytes(draw(s)) for s in sizes}
    with open(os.path.join(out, "icon.png"), "wb") as f:
        f.write(pngs[64])
    with open(os.path.join(out, "icon_256.png"), "wb") as f:
        f.write(pngs[256])
    # ICO container with PNG-compressed entries
    header = struct.pack("<HHH", 0, 1, len(sizes))
    entries, data, offset = b"", b"", 6 + 16 * len(sizes)
    for s in sizes:
        p = pngs[s]
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(p), offset)
        data += p
        offset += len(p)
    with open(os.path.join(out, "icon.ico"), "wb") as f:
        f.write(header + entries + data)
    print("wrote", out)


if __name__ == "__main__":
    main()
