"""Diagnostico de permisos por FTP y limpieza del ayudante cuando no se puede subir."""
import os

import pytest

from tests.servidor_ftp import arrancar
from tests.test_flujo import _esperar, entorno  # noqa: F401  (fixture compartida)


def test_diagnostico_ftp(entorno, tmp_path):  # noqa: F811
    c = entorno
    web = tmp_path / "ftp" / "web"
    for d in ("wp-includes", "wp-content/uploads", "wp-content/mu-plugins"):
        (web / d).mkdir(parents=True)
    (web / "wp-config.php").write_text("<?php")
    os.chmod(web / "wp-content/mu-plugins", 0o555)  # como si fuera del usuario del servidor web
    try:
        puerto, _srv = arrancar(tmp_path / "ftp")
        c.post("/api/perfiles", json={"nombre": "diag", "tipo": "ftp", "host": "127.0.0.1", "puerto": puerto,
                                      "usuario": "prueba", "tls": "no", "raiz": "/web", "url": "http://127.0.0.1:9"})
        assert c.post("/api/conectar", json={"perfil": "diag", "contrasena": "prueba"}).json()["cms"]["cms"] == "wordpress"
        r = c.post("/api/diagnostico", json={"perfil": "diag"}).json()
        por = {x["carpeta"]: x for x in r["carpetas"]}
        assert por["/web/wp-content/uploads"]["escribible"]
        assert por["/web/wp-content/mu-plugins"]["existe"] and not por["/web/wp-content/mu-plugins"]["escribible"]
        assert "r-x" in (por["/web/wp-content/mu-plugins"]["detalle"] or "")
        # No deja archivos de prueba.
        assert not [p for p in web.rglob("acc-prueba-*")]
    finally:
        os.chmod(web / "wp-content/mu-plugins", 0o755)


def test_ayudante_limpia_si_falla(tmp_path, monkeypatch):
    from app import conexion, wordpress
    web = tmp_path / "web"
    (web / "wp-content").mkdir(parents=True)
    origen = conexion.OrigenLocal()
    monkeypatch.setattr(origen, "escribir_texto", lambda *a: (_ for _ in ()).throw(PermissionError("553")))
    with pytest.raises(wordpress.ErrorAyudante, match="permisos"):
        with wordpress.Ayudante(origen, str(web), "http://127.0.0.1:9"):
            pass
    assert not (web / "wp-content/mu-plugins").exists(), "La carpeta mu-plugins creada debe quitarse"


def test_buscar_web_y_explorar(entorno, tmp_path):  # noqa: F811
    c = entorno
    casa = tmp_path / "casa"
    (casa / "logs").mkdir(parents=True)
    (casa / "httpdocs/wp-content/uploads").mkdir(parents=True)
    (casa / "httpdocs/wp-config.php").write_text("<?php")
    (casa / "otra/public_html/config").mkdir(parents=True)
    (casa / "otra/public_html/config/settings.inc.php").write_text("<?php")
    c.post("/api/perfiles", json={"nombre": "buscar", "tipo": "local", "raiz": str(casa)})
    assert c.post("/api/conectar", json={"perfil": "buscar"}).json()["cms"]["cms"] == "desconocido"
    t = _esperar(c, c.post("/api/buscar_web", json={"perfil": "buscar", "desde": str(casa)}).json())
    webs = {w["ruta"]: w["cms"] for w in t["resultados"]}
    assert webs == {str(casa / "httpdocs"): "wordpress", str(casa / "otra/public_html"): "prestashop"}
    r = c.get("/api/carpetas", params={"perfil": "buscar", "ruta": str(casa / "httpdocs")}).json()
    assert r["cms"] == "WordPress" and [x["nombre"] for x in r["carpetas"]] == ["wp-content"]
    assert r["padre"] == str(casa)


def test_sftp_en_paralelo_no_se_cuelga(entorno, tmp_path):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from app import main
    from tests.servidor_sftp import arrancar as arrancar_sftp
    from tests.test_flujo import _conectar_confiando
    web = tmp_path / "srv" / "var" / "www"
    web.mkdir(parents=True)
    for i in range(30):
        (web / f"f{i}.txt").write_text("x")
    puerto, _ = arrancar_sftp(tmp_path / "srv")
    entorno.post("/api/perfiles", json={"nombre": "par", "tipo": "sftp", "host": "127.0.0.1", "puerto": puerto,
                                        "usuario": "prueba", "raiz": "/var/www"})
    _conectar_confiando(entorno, "par")
    o = main.origen_de("par")
    with ThreadPoolExecutor(8) as pool:
        res = list(pool.map(lambda i: o.info(f"/var/www/f{i % 40}.txt"), range(200)))
    assert sum(r is not None for r in res) == 150


def test_quita_ayudantes_que_quedaron(entorno, tmp_path):  # noqa: F811
    web = tmp_path / "web"
    (web / "wp-content/mu-plugins").mkdir(parents=True)
    (web / "wp-config.php").write_text("<?php")
    (web / "wp-content/mu-plugins/acc-opt-1a2b3c4d.php").write_text("<?php")
    (web / "wp-content/mu-plugins/otro-plugin.php").write_text("<?php")
    entorno.post("/api/perfiles", json={"nombre": "restos", "tipo": "local", "raiz": str(web)})
    r = entorno.post("/api/conectar", json={"perfil": "restos"}).json()
    assert [p.rsplit("/", 1)[1] for p in r["restos_quitados"]] == ["acc-opt-1a2b3c4d.php"]
    assert sorted(p.name for p in (web / "wp-content/mu-plugins").iterdir()) == ["otro-plugin.php"]
