"""Flujo completo (listar, simular, aplicar, restaurar) contra una carpeta local y contra SFTP."""
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _magick(*args):
    binario = "magick" if subprocess.run(["which", "magick"], capture_output=True).returncode == 0 else "convert"
    subprocess.run([binario, *args], check=True, capture_output=True)


def _md5(p):
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def entorno(tmp_path_factory):
    datos = tmp_path_factory.mktemp("datos")
    os.environ["OPTIMIZADOR_DATOS"] = str(datos)
    os.environ["OPTIMIZADOR_SSH_CONFIG"] = str(datos / "no-existe")
    os.environ["OPTIMIZADOR_SSH_KNOWN_HOSTS"] = str(datos / "no-existe")
    from fastapi.testclient import TestClient
    from app import main
    return TestClient(main.app)


def _web(base):
    """Web de prueba con imagenes de verdad: foto grande, PNG, GIF animado y una ya pequena."""
    up = base / "wp-content" / "uploads" / "2026" / "12"
    up.mkdir(parents=True)
    _magick("-size", "3200x2000", "plasma:fractal", "-quality", "98", str(up / "foto-grande.jpg"))
    _magick("-size", "1200x800", "gradient:#06046A-#1ED746", str(up / "degradado.png"))
    _magick("-size", "300x200", "xc:white", "-quality", "60", str(up / "pequena.jpg"))
    _magick("-size", "50x50", "xc:red", "xc:blue", "-loop", "0", str(up / "anim.gif"))
    (up / "nota.txt").write_text("no es imagen")
    os.chmod(up / "foto-grande.jpg", 0o640)
    return base


def _esperar(c, t):
    for _ in range(600):
        d = c.get(f"/api/trabajos/{t['id']}").json()
        if d["estado"] != "en_curso":
            assert d["estado"] == "terminado", d
            return d
        time.sleep(0.1)
    raise AssertionError("El trabajo no termina")


def _flujo(c, perfil, raiz, carpeta_real, permisos=True):
    lista = _esperar(c, c.post("/api/listar", json={"perfil": perfil, "raiz": raiz}).json())
    rutas = {Path(x["ruta"]).name: x for x in lista["resultados"]}
    assert set(rutas) == {"foto-grande.jpg", "degradado.png", "pequena.jpg", "anim.gif"}

    # Una ruta fuera de la raiz se rechaza.
    r = c.post("/api/simular", json={"perfil": perfil, "raiz": raiz, "elementos": [{"ruta": raiz + "/../../etc/passwd"}],
                                      "ajustes": {}})
    assert r.status_code == 400

    original = carpeta_real / "wp-content/uploads/2026/12/foto-grande.jpg"
    md5_antes, tam_antes = _md5(original), original.stat().st_size
    sim = _esperar(c, c.post("/api/simular", json={
        "perfil": perfil, "raiz": raiz, "elementos": list(rutas.values()),
        "ajustes": {"calidad": 80, "ancho_max": 1600}}).json())
    estados = {Path(x["ruta"]).name: x for x in sim["resultados"]}
    assert estados["foto-grande.jpg"]["estado"] == "mejora", estados["foto-grande.jpg"]
    assert estados["foto-grande.jpg"]["ancho_nuevo"] == 1600
    assert estados["anim.gif"]["estado"] == "no_soportada"
    # La simulacion no toca el servidor.
    assert _md5(original) == md5_antes

    # Vista previa desde la cache.
    v = c.get("/api/vista", params={"simulacion": sim["id"], "ruta": estados["foto-grande.jpg"]["ruta"], "cual": "optimizada"})
    assert v.status_code == 200 and v.headers["content-type"] == "image/jpeg"

    ap = _esperar(c, c.post("/api/aplicar", json={
        "perfil": perfil, "simulacion": sim["id"], "rutas": [estados["foto-grande.jpg"]["ruta"]]}).json())
    assert ap["extra"]["aplicadas"] == 1
    assert original.stat().st_size < tam_antes / 2
    if permisos:  # FTP no siempre permite fijar permisos
        assert oct(original.stat().st_mode & 0o777) == "0o640"
    assert not list(original.parent.glob("*.tmp"))

    # Aplicar otra vez la misma simulacion: la imagen ya cambio, se salta.
    ap2 = _esperar(c, c.post("/api/aplicar", json={
        "perfil": perfil, "simulacion": sim["id"], "rutas": [estados["foto-grande.jpg"]["ruta"]]}).json())
    assert ap2["resultados"][0]["estado"] == "error" and "cambiado" in ap2["resultados"][0]["motivo"]

    lotes = c.get(f"/api/lotes/{perfil}").json()
    lote = next(l for l in lotes if l["aplicadas"])["lote"]
    res = _esperar(c, c.post("/api/restaurar", json={"perfil": perfil, "lote": lote}).json())
    assert res["resultados"][0]["estado"] == "restaurada"
    assert _md5(original) == md5_antes

    # Modo WebP: crea foto-grande.webp al lado y restaurar lo retira.
    sim2 = _esperar(c, c.post("/api/simular", json={
        "perfil": perfil, "raiz": raiz, "elementos": [rutas["foto-grande.jpg"]],
        "ajustes": {"modo": "webp", "calidad": 80, "ancho_max": 1600}}).json())
    ap3 = _esperar(c, c.post("/api/aplicar", json={
        "perfil": perfil, "simulacion": sim2["id"], "rutas": [sim2["resultados"][0]["ruta"]]}).json())
    webp = original.with_suffix(".webp")
    assert ap3["extra"]["aplicadas"] == 1 and webp.exists() and _md5(original) == md5_antes
    _esperar(c, c.post("/api/restaurar", json={"perfil": perfil, "lote": ap3["extra"]["lote"]}).json())
    assert not webp.exists()


def test_carpeta_local(entorno, tmp_path):
    c = entorno
    web = _web(tmp_path / "web")
    assert c.post("/api/perfiles", json={"nombre": "local", "tipo": "local", "raiz": str(web)}).status_code == 200
    assert c.post("/api/conectar", json={"perfil": "local"}).json()["ok"]
    _flujo(c, "local", str(web), web)


def test_sftp(entorno, tmp_path):
    from tests.servidor_sftp import arrancar
    c = entorno
    web = _web(tmp_path / "srv" / "var" / "www")
    puerto, _clave = arrancar(tmp_path / "srv")
    c.post("/api/perfiles", json={"nombre": "sftp", "tipo": "sftp", "host": "127.0.0.1", "puerto": puerto,
                                  "usuario": "prueba", "raiz": "/var/www"})
    # Contrasena mala.
    assert c.post("/api/conectar", json={"perfil": "sftp", "contrasena": "mala"}).status_code in (200, 400)
    # Servidor desconocido: pide confirmar la huella.
    r = c.post("/api/conectar", json={"perfil": "sftp", "contrasena": "prueba"}).json()
    assert r["ok"] is False and r["host_desconocido"]["huella"]
    assert c.post("/api/confiar", json=r["host_desconocido"]).json()["ok"]
    # Sin contrasena ni clave en el equipo: el error dice "Autenticacion" para que la interfaz la pida.
    r = c.post("/api/conectar", json={"perfil": "sftp"})
    assert r.status_code == 400 and r.json()["detail"].startswith("Autenticacion"), r.json()
    assert c.post("/api/conectar", json={"perfil": "sftp", "contrasena": "prueba"}).json()["ok"]
    _flujo(c, "sftp", "/var/www", web)


def _conectar_confiando(c, perfil, contrasena="prueba"):
    r = c.post("/api/conectar", json={"perfil": perfil, "contrasena": contrasena}).json()
    if not r["ok"] and r.get("host_desconocido"):
        assert c.post("/api/confiar", json=r["host_desconocido"]).json()["ok"]
        r = c.post("/api/conectar", json={"perfil": perfil, "contrasena": contrasena}).json()
    assert r["ok"], r


def test_ftp_sin_cifrar(entorno, tmp_path):
    from tests.servidor_ftp import arrancar
    c = entorno
    web = _web(tmp_path / "ftp" / "httpdocs")
    puerto, srv = arrancar(tmp_path / "ftp")
    c.post("/api/perfiles", json={"nombre": "ftp", "tipo": "ftp", "host": "127.0.0.1", "puerto": puerto,
                                  "usuario": "prueba", "tls": "no", "raiz": "/httpdocs"})
    r = c.post("/api/conectar", json={"perfil": "ftp", "contrasena": "mala"})
    assert r.status_code == 400 and "Autenticacion" in r.json()["detail"]
    _conectar_confiando(c, "ftp")
    _flujo(c, "ftp", "/httpdocs", web, permisos=False)


def test_ftp_antiguo_sin_mlsd(entorno, tmp_path):
    from tests.servidor_ftp import arrancar
    c = entorno
    web = _web(tmp_path / "ftp2" / "httpdocs")
    puerto, srv = arrancar(tmp_path / "ftp2", sin_mlsd=True)
    c.post("/api/perfiles", json={"nombre": "ftp2", "tipo": "ftp", "host": "127.0.0.1", "puerto": puerto,
                                  "usuario": "prueba", "tls": "no", "raiz": "/httpdocs"})
    _conectar_confiando(c, "ftp2")
    _flujo(c, "ftp2", "/httpdocs", web, permisos=False)


def test_ftps(entorno, tmp_path):
    from tests.servidor_ftp import arrancar, certificado
    c = entorno
    web = _web(tmp_path / "ftps" / "httpdocs")
    puerto, srv = arrancar(tmp_path / "ftps", tls=True, certificado=certificado(tmp_path / "cert.pem"))
    c.post("/api/perfiles", json={"nombre": "ftps", "tipo": "ftp", "host": "127.0.0.1", "puerto": puerto,
                                  "usuario": "prueba", "raiz": "/httpdocs"})
    # Primer uso: pide confirmar el certificado.
    r = c.post("/api/conectar", json={"perfil": "ftps", "contrasena": "prueba"}).json()
    assert r["ok"] is False and r["host_desconocido"]["protocolo"] == "ftp"
    _conectar_confiando(c, "ftps")
    _flujo(c, "ftps", "/httpdocs", web, permisos=False)
