"""Genera tmp/ui_demo.html a partir de la interfaz real para la demostración."""

from __future__ import annotations

import json
import re
from pathlib import Path

from expurgo.ui.app import Api

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "expurgo" / "ui" / "web" / "index.html"
OUTPUT = ROOT / "tmp" / "ui_demo.html"


def build_html(source_text: str) -> str:
    """Cambia las rutas de index.html y añade el servicio simulado de la demo."""
    html = re.sub(
        r'(href|src)="([\w-]+\.(?:css|js))"', r'\1="../expurgo/ui/web/\2"', source_text
    )
    about = json.dumps(Api.about(None), ensure_ascii=False)
    return html.replace(
        "</body>",
        f"  <script>window.demoAbout = {about};</script>\n"
        '  <script src="../tests/ui_demo.js"></script>\n</body>',
    )


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(build_html(SOURCE.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
