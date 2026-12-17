"""Genera tmp/ui_demo.html a partir de la interfaz real para la demostración."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "expurgo" / "ui" / "web" / "index.html"
OUTPUT = ROOT / "tmp" / "ui_demo.html"


def build_html(source_text: str) -> str:
    """Cambia las rutas de index.html y añade el servicio simulado de la demo."""
    html = source_text
    html = html.replace('href="tema.css"', 'href="../expurgo/ui/web/tema.css"')
    html = html.replace('href="estilo.css"', 'href="../expurgo/ui/web/estilo.css"')
    html = html.replace('src="app.js"', 'src="../expurgo/ui/web/app.js"')
    html = html.replace(
        "</body>",
        '  <script src="../tests/ui_demo.js"></script>\n</body>',
    )
    return html


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(build_html(SOURCE.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
