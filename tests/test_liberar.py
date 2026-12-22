import stat
import subprocess
import sys

from capataz import trabajo


def modo(ruta):
    return stat.S_IMODE(ruta.lstat().st_mode)


def test_el_script_abre_lo_que_creo_el_mismo_usuario(tmp_path):
    base = tmp_path / ".pytest_cache" / "tmpbase"
    base.mkdir(parents=True)
    (base / "dato").write_text("x", encoding="utf-8")
    (base / "dato").chmod(0o600)
    base.chmod(0o700)
    fuera = tmp_path.parent / f"{tmp_path.name}-fuera"
    fuera.write_text("x", encoding="utf-8")
    fuera.chmod(0o600)
    (tmp_path / "enlace").symlink_to(fuera)
    subprocess.run([sys.executable, "-I", "-B", "-c", trabajo.LIBERAR, str(tmp_path)], check=True)
    assert modo(base) == 0o777 and modo(base / "dato") == 0o666
    assert modo(fuera) == 0o600  # no sigue enlaces


def test_liberar_usa_sudo_como_el_worker(tmp_path, monkeypatch):
    llamadas = []
    monkeypatch.setattr(trabajo.subprocess, "run", lambda orden, **k: llamadas.append(orden))
    trabajo.liberar(tmp_path, "worker", "/srv/venv-worker/bin/python")
    assert llamadas[0][:7] == ["sudo", "-n", "-u", "worker", "--", "/srv/venv-worker/bin/python", "-I"]
    trabajo.liberar(tmp_path, None, "/srv/venv-worker/bin/python")
    assert len(llamadas) == 1


def test_liberar_sin_sudo_no_revienta(tmp_path, monkeypatch):
    def falla(*a, **k):
        raise FileNotFoundError("sudo")
    monkeypatch.setattr(trabajo.subprocess, "run", falla)
    trabajo.liberar(tmp_path, "worker", "python")
