"""Punto de entrada del paquete Expurgo."""

import sys

from expurgo import cli


def main() -> None:
    if len(sys.argv) > 1:
        sys.exit(cli.main(sys.argv[1:]))
    from expurgo.ui import app

    app.run()


if __name__ == "__main__":
    main()
