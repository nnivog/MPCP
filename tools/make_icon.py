"""Draw assets/mpcp.ico, the Windows application icon.

    python tools/make_icon.py

The mark is three ascending bars on the Sipradi red: a performance figure going
up, which is what the application is for. It is drawn rather than set in a
typeface on purpose — a letterform needs a font file that may not exist on the
machine doing the build, and at 16px in a taskbar a glyph turns to mush while
three bars stay legible.

Sizes 16 through 256 go into one .ico, because Windows picks a different one for
the taskbar, the title bar, Alt-Tab and the desktop.
"""
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'assets', 'mpcp.ico')
SIZES = [16, 24, 32, 48, 64, 128, 256]

RED = (237, 28, 36, 255)        # the brand red the header uses
INK = (255, 255, 255, 255)


def draw(size):
    """One square at one size, drawn in its own units so nothing is resampled."""
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = max(2, round(size * 0.18))
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=RED)

    # three bars, left to right, each taller than the last
    pad = size * 0.22
    gap = size * 0.07
    w = (size - 2 * pad - 2 * gap) / 3
    base = size - pad
    for i, frac in enumerate((0.30, 0.52, 0.78)):
        x0 = pad + i * (w + gap)
        y0 = base - (size - 2 * pad) * frac
        d.rounded_rectangle([x0, y0, x0 + w, base],
                            radius=max(1, round(w * 0.22)),
                            fill=INK)
    return img


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    frames = [draw(s) for s in SIZES]
    frames[-1].save(OUT, format='ICO', sizes=[(s, s) for s in SIZES])
    print(f'{OUT}  ({", ".join(str(s) for s in SIZES)})')
    print(f'size: {os.path.getsize(OUT)} bytes')


if __name__ == '__main__':
    main()
