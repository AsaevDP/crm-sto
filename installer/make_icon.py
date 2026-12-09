"""Значок ярлыка CRM СТО (09.12.2026): синий скруглённый квадрат с белым «СТО», как логотип на экране входа.
Без сторонних библиотек: рисуем пиксели сами (с запасом в 4 раза — края сглажены), пишем PNG и собираем .ico.
Запуск: python installer/make_icon.py [куда.ico]  (build.py вызывает сам)."""
import struct
import sys
import zlib
from pathlib import Path

BLUE = (0, 122, 255)
WHITE = (255, 255, 255)


def _render(size: int, ss: int = 4, radius: float = 0.22) -> bytes:
    """RGBA size×size: скруглённый синий квадрат + «СТО» (у 16 px — одна «С»)."""
    big = size * ss
    r = max(big * radius, 0.5)         # радиус скругления (0 — квадрат: iPhone скругляет сам)
    text = "СТО" if size >= 24 else "С"
    # гладкие буквы: «О» — кольцо, «С» — кольцо с вырезом справа, «Т» — две полосы
    lw = big * (0.2 if size >= 24 else 0.42)       # ширина буквы
    lh = big * (0.3 if size >= 24 else 0.5)        # высота
    gap = big * 0.06
    w = big * (0.055 if size >= 24 else 0.1)       # толщина линии
    total = len(text) * lw + (len(text) - 1) * gap
    lx0, ly0 = (big - total) / 2, (big - lh) / 2
    boxes = [(ch, lx0 + i * (lw + gap)) for i, ch in enumerate(text)]

    def ring(x, y, cx, cy, a, b):
        o = ((x - cx) / a) ** 2 + ((y - cy) / b) ** 2
        i = ((x - cx) / max(a - w, 1)) ** 2 + ((y - cy) / max(b - w, 1)) ** 2
        return o <= 1 and i >= 1

    def ink_at(x, y):
        if not (ly0 <= y <= ly0 + lh):
            return False
        for ch, bx in boxes:
            if not (bx <= x <= bx + lw):
                continue
            cx, cy, a, b = bx + lw / 2, ly0 + lh / 2, lw / 2, lh / 2
            if ch == "О":
                return ring(x, y, cx, cy, a, b)
            if ch == "С":
                return ring(x, y, cx, cy, a, b) and not (x > cx + a * 0.3 and abs(y - cy) < b * 0.42)
            if ch == "Т":
                return y <= ly0 + w or abs(x - cx) <= w / 2
        return False

    def inside(x, y):   # точка внутри скруглённого квадрата
        cx = min(max(x, r), big - r)
        cy = min(max(y, r), big - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    out = bytearray()
    for py in range(size):
        out.append(0)   # фильтр строки PNG
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    x, y = px * ss + sx + 0.5, py * ss + sy + 0.5
                    if not inside(x, y):
                        continue
                    col = WHITE if ink_at(x, y) else BLUE
                    acc[0] += col[0]
                    acc[1] += col[1]
                    acc[2] += col[2]
                    acc[3] += 255
            n = ss * ss
            a = acc[3] // n
            if acc[3]:
                k = acc[3] // 255
                out += bytes((acc[0] // k, acc[1] // k, acc[2] // k, a))
            else:
                out += b"\0\0\0\0"
    return bytes(out)


def _png(size: int, radius: float = 0.22) -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(_render(size, radius=radius), 9)) + chunk(b"IEND", b"")


def make(path: Path, sizes=(16, 24, 32, 48, 64, 256)) -> Path:
    pngs = [_png(s) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    off = 6 + 16 * len(sizes)
    dirs = b""
    for s, p in zip(sizes, pngs):
        dirs += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(p), off)
        off += len(p)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + dirs + b"".join(pngs))
    return path


if __name__ == "__main__":
    print(make(Path(sys.argv[1] if len(sys.argv) > 1 else "crm.ico")))
