"""Modo WordPress contra el WordPress de prueba (tests/wordpress, docker compose).

Se salta si no esta arrancado: tests/wordpress/preparar.sh
"""
import hashlib
import json
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from tests.test_flujo import _esperar, entorno  # noqa: F401  (fixture compartida)

WP = Path(__file__).parent / "wordpress"
SITIO = WP / "sitio"
URL = "http://localhost:8088"


def _wp_activo():
    try:
        urllib.request.urlopen(URL, timeout=3)
        return (SITIO / "wp-content/uploads").exists()
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _wp_activo(), reason="WordPress de prueba apagado (tests/wordpress/preparar.sh)")


def wp(*args):
    r = subprocess.run(["docker", "compose", "run", "--rm", "cli", *args], cwd=WP, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _html(ruta):
    with urllib.request.urlopen(URL + ruta + f"?nocache={time.time()}", timeout=30) as r:
        return r.read().decode()


def _md5s():
    return {p.name: hashlib.md5(p.read_bytes()).hexdigest() for p in (SITIO / "wp-content/uploads").rglob("*") if p.is_file()}


def test_convertir_y_restaurar(entorno):  # noqa: F811
    c = entorno
    antes = _md5s()
    assert not any(n.endswith(".webp") for n in antes), "El WordPress de prueba ya tiene WebP: vuelve a prepararlo"
    contenido_antes = wp("post", "list", "--post_type=post", "--fields=ID,post_content", "--format=json")
    elementor_antes = wp("post", "meta", "get", "7", "_elementor_data")
    widget_antes = wp("option", "get", "widget_media_image", "--format=json")

    c.post("/api/perfiles", json={"nombre": "wp", "tipo": "local", "raiz": str(SITIO), "url": URL})
    assert c.post("/api/conectar", json={"perfil": "wp"}).json()["ok"]
    lista = _esperar(c, c.post("/api/listar", json={"perfil": "wp", "raiz": str(SITIO / "wp-content/uploads")}).json())
    principales = [x for x in lista["resultados"] if Path(x["ruta"]).name in ("sofa-salon.jpg", "logo-grande.png", "cocina.jpg")]
    assert len(principales) == 3

    sim = _esperar(c, c.post("/api/simular", json={
        "perfil": "wp", "raiz": str(SITIO), "elementos": principales, "ajustes": {"modo": "wordpress", "calidad": 80}}).json())
    mejoran = [r for r in sim["resultados"] if r["estado"] == "mejora"]
    assert len(mejoran) == 3, sim["resultados"]
    refs = sim["extra"]["referencias"]
    assert refs.get("posts.post_content") and refs.get("postmeta.meta_value") and refs.get("options.option_value"), refs
    assert any("entrada-con-imagenes" in p["url"] for p in sim["extra"]["paginas"])
    # La simulacion no ha tocado nada y el ayudante ya no esta.
    assert _md5s() == antes
    assert not list((SITIO / "wp-content/mu-plugins").glob("acc-opt-*.php"))

    ap = _esperar(c, c.post("/api/aplicar", json={"perfil": "wp", "simulacion": sim["id"],
                                                  "rutas": [r["ruta"] for r in mejoran], "retirar_antiguos": True}).json())
    assert ap["extra"]["aplicadas"] == 3, ap
    assert all(v["ok"] for v in ap["extra"]["verificacion"]), ap["extra"]["verificacion"]
    assert not list((SITIO / "wp-content/mu-plugins").glob("acc-opt-*.php"))

    # La web usa los WebP en todas partes.
    html = _html("/entrada-con-imagenes/")
    assert "sofa-salon.webp" in html and "sofa-salon-300x200.webp" in html and "logo-grande.webp" in html
    import re
    viejas = re.findall(r"wp-content/uploads/[^\"' )]+\.(?:jpe?g|png)", html)
    assert not viejas, viejas  # ninguna imagen antigua en la pagina (incluido srcset y destacada)
    assert "cocina-" in html
    assert "cocina-1024x683.webp" in wp("post", "meta", "get", "7", "_elementor_data")
    assert "logo-grande.webp" in wp("option", "get", "widget_media_image", "--format=json")
    assert wp("post", "get", "4", "--field=post_mime_type") == "image/webp"
    meta = json.loads(wp("post", "meta", "get", "4", "_wp_attachment_metadata", "--format=json"))
    assert meta["file"].endswith(".webp") and all(s["file"].endswith(".webp") for s in meta["sizes"].values())
    meta6 = json.loads(wp("post", "meta", "get", "6", "_wp_attachment_metadata", "--format=json"))
    assert meta6["file"].endswith("cocina-scaled.webp") and meta6["original_image"] == "cocina.webp"
    with urllib.request.urlopen(URL + "/wp-content/uploads/2026/12/sofa-salon.webp") as r:
        assert r.headers["Content-Type"] == "image/webp"
    # Antiguos retirados.
    ahora = _md5s()
    assert "sofa-salon.jpg" not in ahora and "sofa-salon.webp" in ahora

    # Restaurar el lote: todo como estaba.
    lote = ap["extra"]["lote"]
    res = _esperar(c, c.post("/api/restaurar", json={"perfil": "wp", "lote": lote}).json())
    assert all(r["estado"] == "restaurada" for r in res["resultados"]), res["resultados"]
    assert _md5s() == antes
    assert wp("post", "list", "--post_type=post", "--fields=ID,post_content", "--format=json") == contenido_antes
    assert wp("post", "meta", "get", "7", "_elementor_data") == elementor_antes
    assert wp("option", "get", "widget_media_image", "--format=json") == widget_antes
    assert wp("post", "get", "4", "--field=post_mime_type") == "image/jpeg"
    assert "sofa-salon.jpg" in _html("/entrada-con-imagenes/")
    assert not list((SITIO / "wp-content/mu-plugins").glob("acc-opt-*.php"))
