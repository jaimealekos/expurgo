"""Funciones de ayuda para construir cachés sintéticas en las pruebas."""

import os
import subprocess
import time
import xml.etree.ElementTree as ET

import pytest


def make_mcdb(root: str, name: str, original: str, items: list[str]) -> str:
    """Escribe `Media Cache/<name>.mcdb` con el XML de una ficha de Premiere."""
    db_dir = os.path.join(root, "Media Cache")
    os.makedirs(db_dir, exist_ok=True)

    premiere_data = ET.Element("PremiereData", Version="3")
    ET.SubElement(premiere_data, "MediaAcceleratorDatabaseEntry", ObjectRef="1")
    entry = ET.SubElement(
        premiere_data,
        "MediaAcceleratorDatabaseEntry",
        ObjectID="1",
        ClassID="e727e14d-731c-47f8-9d24-2cb69e8c5323",
        Version="4",
    )
    for index, item in enumerate(items, 1):
        ET.SubElement(entry, f"Item.WinPath{index}").text = item
        ET.SubElement(entry, f"Item.Path{index}").text = item
    ET.SubElement(entry, "OriginalWinPath").text = original
    ET.SubElement(entry, "OriginalPath").text = original

    path = os.path.join(db_dir, f"{name}.mcdb")
    ET.ElementTree(premiere_data).write(path, encoding="UTF-8", xml_declaration=True)
    return path


def make_file(path: str, size: int, age_days: float = 0) -> str:
    """Crea un fichero de `size` bytes con mtime `age_days` días en el pasado."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as handle:
        handle.truncate(size)
    mtime = time.time() - age_days * 86400
    os.utime(path, (mtime, mtime))
    return path


def make_junction(link, target) -> None:
    """Crea una junction de Windows o salta la prueba si no se puede."""
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not os.path.isjunction(str(link)):
        pytest.skip("No se pudo crear la junction")
