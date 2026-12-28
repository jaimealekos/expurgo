import subprocess
import sys
import threading

import pytest

from expurgo import bloqueo
from expurgo.errores import Busy

HOLDER = (
    "import sys\n"
    "from expurgo.bloqueo import exclusive\n"
    "with exclusive(sys.argv[1]):\n"
    "    print('listo', flush=True)\n"
    "    sys.stdin.read()\n"
)


@pytest.fixture
def holder(tmp_path):
    process = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(tmp_path / "cache")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout.readline().strip() == "listo"
    yield process
    process.kill()
    process.communicate()


def test_otro_proceso_recibe_busy_aunque_cambien_las_mayusculas(holder, tmp_path):
    with pytest.raises(Busy):
        with bloqueo.exclusive(str(tmp_path / "CACHE")):
            pass


def test_otra_carpeta_no_se_bloquea(holder, tmp_path):
    with bloqueo.exclusive(str(tmp_path / "otra"), ""):
        pass


def test_si_el_proceso_muere_el_cerrojo_queda_libre(holder, tmp_path):
    holder.kill()
    holder.wait()
    with bloqueo.exclusive(str(tmp_path / "cache")):
        pass


def test_un_fallo_a_medias_suelta_lo_reservado(holder, tmp_path):
    paths = [str(tmp_path / f"c{i}") for i in range(6)]
    with pytest.raises(Busy):
        with bloqueo.exclusive(*paths, str(tmp_path / "cache")):
            pass
    errors = []

    def reserve():
        try:
            with bloqueo.exclusive(*paths):
                pass
        except Busy as exc:
            errors.append(exc)

    thread = threading.Thread(target=reserve)
    thread.start()
    thread.join()
    assert errors == []


def test_reentrante_en_el_mismo_hilo_y_se_suelta_al_salir(tmp_path):
    path = str(tmp_path / "cache")
    with bloqueo.exclusive(path):
        with bloqueo.exclusive(path):
            pass
    with bloqueo.exclusive(path):
        pass


def test_la_misma_carpeta_por_union_o_ruta_relativa_se_bloquea(
    holder, tmp_path, monkeypatch
):
    import _winapi

    (tmp_path / "cache").mkdir()
    _winapi.CreateJunction(str(tmp_path / "cache"), str(tmp_path / "union"))
    monkeypatch.chdir(tmp_path)
    for path in (str(tmp_path / "union"), "cache"):
        with pytest.raises(Busy):
            with bloqueo.exclusive(path):
                pass
