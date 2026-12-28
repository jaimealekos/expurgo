"""Genera recursos/expurgo.ico a partir de los renders PNG del icono.

Uso: python recursos/hacer_icono.py <grande.png> <pequeño.png> <16.png>
Son icono.svg e icono-pequeno.svg a 512 px, e icono-16.svg a 16 px. El grande se usa de 48 px
en adelante; el pequeño, de 20 a 32; el de 16 va dibujado píxel a píxel y no se reduce.
"""
import os
import sys

from PIL import Image

LARGE_SIZES = (48, 64, 96, 128, 256)
SMALL_SIZES = (20, 24, 32)


def main(large_png: str, small_png: str, tiny_png: str) -> None:
    large = Image.open(large_png).convert("RGBA")
    small = Image.open(small_png).convert("RGBA")
    frames = [Image.open(tiny_png).convert("RGBA")]
    frames += [small.resize((s, s), Image.LANCZOS) for s in SMALL_SIZES]
    frames += [large.resize((s, s), Image.LANCZOS) for s in LARGE_SIZES]
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "expurgo.ico")
    frames[-1].save(out, format="ICO", sizes=[f.size for f in frames], append_images=frames[:-1])
    frames[-1].save(os.path.join(os.path.dirname(out), "expurgo-256.png"))
    print(f"Icono escrito: {out}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("Uso: python recursos/hacer_icono.py <grande.png> <pequeño.png> <16.png>")
    main(*sys.argv[1:])
