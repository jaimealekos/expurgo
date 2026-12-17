"""Genera recursos/expurgo.ico a partir de los dos renders PNG de 512 px del icono.

Uso: python recursos/hacer_icono.py <render grande.png> <render pequeño.png>
El diseño grande se usa de 48 px en adelante; el simplificado (rejilla de 32), por debajo.
"""
import os
import sys

from PIL import Image

LARGE_SIZES = (48, 64, 96, 128, 256)
SMALL_SIZES = (16, 20, 24, 32)


def main(large_png: str, small_png: str) -> None:
    large = Image.open(large_png).convert("RGBA")
    small = Image.open(small_png).convert("RGBA")
    frames = [small.resize((s, s), Image.LANCZOS) for s in SMALL_SIZES]
    frames += [large.resize((s, s), Image.LANCZOS) for s in LARGE_SIZES]
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "expurgo.ico")
    frames[-1].save(out, format="ICO", sizes=[f.size for f in frames], append_images=frames[:-1])
    frames[-1].save(os.path.join(os.path.dirname(out), "expurgo-256.png"))
    print(f"Icono escrito: {out}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Uso: python recursos/hacer_icono.py <grande.png> <pequeño.png>")
    main(sys.argv[1], sys.argv[2])
