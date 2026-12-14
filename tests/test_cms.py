"""Modos de PrestaShop, Joomla y web estatica contra las webs de prueba (tests/cms, docker compose).

Las pruebas de CMS se saltan si no estan arrancadas: docker compose -f tests/cms/docker-compose.yml up -d
y despues tests/cms/preparar.sh. La de web estatica no necesita nada.
"""
import hashlib
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from tests.test_flujo import _esperar, entorno  # noqa: F401  (fixture compartida)

CMS = Path(__file__).parent / "cms"
TIENDAS = {"ps16": 8091, "ps17": 8092, "ps8": 8093}


def _activa(puerto, carpeta):
    try:
        urllib.request.urlopen(f"http://localhost:{puerto}/", timeout=3)
        return (CMS / carpeta).exists()
    except Exception:  # noqa: BLE001
        return False


def sql(bd, consulta):
    r = subprocess.run(["docker", "exec", "-i", "optimizador-cms-prueba-bd-1", "mariadb", "-uroot", "-pprueba", "-N", bd],
                       input=consulta, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _html(url):
    with urllib.request.urlopen(url + ("&" if "?" in url else "?") + f"nocache={time.time()}", timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def _md5s(carpeta):
    return {str(p.relative_to(carpeta)): hashlib.md5(p.read_bytes()).hexdigest()
            for p in carpeta.rglob("*") if p.is_file() and p.suffix.lower() in (".jpg", ".png", ".webp")}


def _htaccess(raiz):
    return {str(p.relative_to(raiz)): p.read_bytes() for p in list(raiz.glob("img/**/.htaccess")) + [raiz / ".htaccess"]
            if p.exists()}


def _servido(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "image/webp,*/*"}), timeout=30) as r:
        return r.status, r.headers["Content-Type"]


def _preparar():
    r = subprocess.run(["sh", str(CMS / "preparar.sh")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _conectar(c, nombre, raiz, url):
    c.post("/api/perfiles", json={"nombre": nombre, "tipo": "local", "raiz": str(raiz), "url": url})
    r = c.post("/api/conectar", json={"perfil": nombre}).json()
    assert r["ok"]
    return r["cms"]


def _simular(c, nombre, raiz, carpetas, modo, nombres=None):
    elementos = []
    for carpeta in carpetas:
        lista = _esperar(c, c.post("/api/listar", json={"perfil": nombre, "raiz": str(raiz / carpeta)}).json())
        elementos += [x for x in lista["resultados"] if nombres is None or Path(x["ruta"]).name in nombres]
    sim = _esperar(c, c.post("/api/simular", json={"perfil": nombre, "raiz": str(raiz), "elementos": elementos,
                                                    "ajustes": {"modo": modo, "calidad": 80}}).json())
    assert sim["estado"] == "terminado", sim
    return sim, {Path(r["ruta"]).name: r for r in sim["resultados"]}


def _aplicar_y_restaurar(c, nombre, sim, retirar=True):
    rutas = [r["ruta"] for r in sim["resultados"] if r["estado"] == "mejora"]
    ap = _esperar(c, c.post("/api/aplicar", json={"perfil": nombre, "simulacion": sim["id"], "rutas": rutas,
                                                   "retirar_antiguos": retirar}).json())
    assert ap["estado"] == "terminado", ap
    return ap


@pytest.mark.parametrize("tienda", list(TIENDAS))
def test_prestashop_contenido(entorno, tienda):  # noqa: F811
    puerto = TIENDAS[tienda]
    if not _activa(puerto, tienda):
        pytest.skip("PrestaShop de prueba apagado (tests/cms)")
    _preparar()
    c, raiz, url = entorno, CMS / tienda, f"http://localhost:{puerto}"
    slider = "modules/homeslider/images" if tienda == "ps16" else "modules/ps_imageslider/images"
    md5_antes = _md5s(raiz / "img/cms") | _md5s(raiz / slider)
    consulta = ("SELECT content FROM ps_cms_lang WHERE id_cms=4 ORDER BY id_lang;"
                "SELECT name, value FROM ps_configuration WHERE name LIKE 'ACC_PRUEBA%' ORDER BY name;")
    bd_antes = sql(tienda, consulta)
    ht_antes = _htaccess(raiz)

    cms = _conectar(c, tienda, raiz, url)
    assert cms["cms"] == "prestashop" and cms["version"].startswith(tienda[2:].replace("16", "1.6").replace("17", "1.7"))
    assert "contenido" in cms["modos"] and "wordpress" not in cms["modos"]

    sim, res = _simular(c, tienda, raiz, ["img/cms", slider, "img/p/1"], "contenido",
                        {"banner-tienda.jpg", "plano.png", "suelta.jpg", "sample-1.jpg", "1.jpg"})
    assert res["banner-tienda.jpg"]["estado"] == "mejora" and res["banner-tienda.jpg"]["referencias"] >= 2
    assert res["plano.png"]["estado"] == "mejora"
    assert res["suelta.jpg"]["estado"] == "no_soportada"           # nadie la enlaza
    assert "nombre" in res["sample-1.jpg"]["motivo"]                # el slider la usa por nombre
    assert "catalogo" in res["1.jpg"]["motivo"]                     # foto de producto: va por la regla
    assert not list(raiz.glob("acc-opt-*.php")), "El ayudante debe retirarse tras simular"
    assert sql(tienda, consulta) == bd_antes, "Simular no debe escribir nada"

    ap = _aplicar_y_restaurar(c, tienda, sim)
    assert all(v["ok"] for v in ap["extra"]["verificacion"]), ap["extra"]["verificacion"]
    assert _servido(url + "/img/cms/banner-tienda.webp") == (200, "image/webp")  # no basta con el HTML
    assert _servido(url + "/img/cms/plano.webp") == (200, "image/webp")
    pagina = _html(url + "/index.php?controller=cms&id_cms=4")
    assert "img/cms/banner-tienda.webp" in pagina and "img/cms/plano.webp" in pagina
    assert "banner-tienda.jpg" not in pagina
    despues = sql(tienda, consulta)
    assert 's:26:"img/cms/banner-tienda.webp"' in despues          # serializado con su longitud corregida
    assert "ACC_PRUEBA_JSON" in despues and "plano.webp" in despues.split("ACC_PRUEBA_JSON")[1].splitlines()[0]
    assert "otraimg/cms/banner-tienda.jpg y img/cms/banner-tienda.jpgx" in despues  # el senuelo no se toca
    assert not (raiz / "img/cms/banner-tienda.jpg").exists()       # retirado tras verificar
    assert not list(raiz.glob("acc-opt-*.php"))

    lote = ap["extra"]["lote"]
    rs = _esperar(c, c.post("/api/restaurar", json={"perfil": tienda, "lote": lote}).json())
    assert rs["estado"] == "terminado" and all(r["estado"] == "restaurada" for r in rs["resultados"]), rs
    assert sql(tienda, consulta) == bd_antes
    assert _md5s(raiz / "img/cms") | _md5s(raiz / slider) == md5_antes
    assert _htaccess(raiz) == ht_antes
    assert "img/cms/banner-tienda.jpg" in _html(url + "/index.php?controller=cms&id_cms=4")


def test_prestashop_regla_catalogo(entorno):  # noqa: F811
    """Copias WebP de img/p y regla del .htaccess: misma URL, WebP solo si el navegador lo acepta."""
    tienda, puerto = "ps17", 8092
    if not _activa(puerto, tienda):
        pytest.skip("PrestaShop de prueba apagado (tests/cms)")
    c, raiz, url = entorno, CMS / tienda, f"http://localhost:{puerto}"
    for w in (raiz / "img/p/1").rglob("*.webp"):
        w.unlink()
    htaccess_antes = (raiz / ".htaccess").read_bytes()
    ht_antes = _htaccess(raiz)
    _conectar(c, tienda, raiz, url)
    sim, res = _simular(c, tienda, raiz, ["img/p/1"], "webp")
    _aplicar_y_restaurar(c, tienda, sim, retirar=False)
    assert list((raiz / "img/p/1").rglob("*.webp"))

    revision = _esperar(c, c.post("/api/regla/simular", json={"perfil": tienda}).json())
    assert revision["estado"] == "terminado", revision
    assert revision["extra"]["copias_webp"] > 0 and not revision["extra"]["ya_activa"]
    assert revision["extra"]["tiene_prestashop"]
    assert (raiz / ".htaccess").read_bytes() == htaccess_antes, "Revisar no debe tocar el .htaccess"

    act = _esperar(c, c.post("/api/regla/activar", json={"perfil": tienda}).json())
    assert act["estado"] == "terminado" and not act["extra"]["deshecho"], act
    texto = (raiz / ".htaccess").read_text()
    assert texto.index("acceseo-webp") < texto.index("~~start~~")
    # URL amigable de producto (la monta PrestaShop): con WebP llega WebP; sin WebP, el JPG.
    amigable = url + "/1-home_default/producto.jpg"
    for acepta, tipo in (("image/webp,*/*", "image/webp"), ("image/jpeg,*/*", "image/jpeg")):
        with urllib.request.urlopen(urllib.request.Request(amigable, headers={"Accept": acepta}), timeout=30) as r:
            assert r.headers["Content-Type"] == tipo

    rs = _esperar(c, c.post("/api/restaurar", json={"perfil": tienda, "lote": act["extra"]["lote"]}).json())
    assert rs["estado"] == "terminado"
    assert (raiz / ".htaccess").read_bytes() == htaccess_antes
    assert _htaccess(raiz) == ht_antes
    for w in (raiz / "img/p/1").rglob("*.webp"):
        w.unlink()


def test_joomla_contenido(entorno):  # noqa: F811
    if not _activa(8094, "joomla"):
        pytest.skip("Joomla de prueba apagado (tests/cms)")
    _preparar()
    c, raiz, url = entorno, CMS / "joomla", "http://localhost:8094"
    consulta = "SELECT introtext, images FROM joom_content WHERE id = 900;"
    bd_antes = sql("joomla", consulta)
    md5_antes = _md5s(raiz / "images/prueba")
    cms = _conectar(c, "joomla", raiz, url)
    assert cms["cms"] == "joomla" and cms["version"].startswith("5.")

    sim, res = _simular(c, "joomla", raiz, ["images/prueba"], "contenido")
    assert res["portada.jpg"]["estado"] == "mejora" and res["detalle.png"]["estado"] == "mejora"
    ap = _aplicar_y_restaurar(c, "joomla", sim)
    assert all(v["ok"] for v in ap["extra"]["verificacion"]), ap["extra"]["verificacion"]
    assert _servido(url + "/images/prueba/portada.webp") == (200, "image/webp")
    pagina = _html(url + "/index.php?option=com_content&view=article&id=900")
    assert "images/prueba/portada.webp" in pagina and "portada.jpg" not in pagina
    assert "prueba\\\\/portada.webp?width" in sql("joomla", consulta).replace("\\\\\\\\", "\\\\")

    rs = _esperar(c, c.post("/api/restaurar", json={"perfil": "joomla", "lote": ap["extra"]["lote"]}).json())
    assert rs["estado"] == "terminado" and all(r["estado"] == "restaurada" for r in rs["resultados"]), rs
    assert sql("joomla", consulta) == bd_antes
    assert _md5s(raiz / "images/prueba") == md5_antes


def test_web_estatica(entorno, tmp_path, monkeypatch):  # noqa: F811
    c = entorno
    # ejemplo.test no existe: se da por buena la comprobacion de que el servidor entrega los WebP.
    from app import servidor
    monkeypatch.setattr(servidor, "comprobar", lambda urls: [{"url": u, "ok": True, "estado": 200, "tipo": "image/webp"}
                                                            for u in urls])
    web = tmp_path / "web"
    (web / "img/fotos").mkdir(parents=True)
    (web / "css").mkdir()
    (web / "blog").mkdir()
    magick = subprocess.run(["sh", "-c", "command -v magick || command -v convert"], capture_output=True, text=True).stdout.strip()
    for nombre, medida in (("img/fotos/salon.jpg", "1400x900"), ("img/logo.png", "600x300"), ("img/sobra.jpg", "500x500")):
        subprocess.run([magick, "-size", medida, "plasma:fractal", "-quality", "95", str(web / nombre)], check=True)
    textos = {
        "index.html": '<img src="img/fotos/salon.jpg" srcset="img/fotos/salon.jpg 1x, /img/logo.png 2x">'
                      '<a href="https://www.ejemplo.test/img/logo.png">logo</a><img src="https://otro.test/img/logo.png">'
                      '<img src="img/fotos/salon.jpgx">',
        "blog/entrada.html": '<img src="../img/fotos/salon.jpg?v=2"><img src="fotos/salon.jpg">',
        "css/estilo.css": ".a{background:url('../img/logo.png')} .b{background:url(../img/fotos/salon.jpg)}",
    }
    for ruta, texto in textos.items():
        (web / ruta).write_text(texto)
    antes = {r: (web / r).read_bytes() for r in textos}
    md5_antes = _md5s(web)

    cms = _conectar(c, "estatica", web, "https://ejemplo.test")
    assert cms["cms"] == "estatica" and "estatica" in cms["modos"]
    # La verificacion en vivo necesita la web publicada: aqui se quitan las paginas a verificar.
    sim, res = _simular(c, "estatica", web, ["img"], "estatica")
    assert res["salon.jpg"]["referencias"] == 4 and res["logo.png"]["referencias"] == 3
    assert res["sobra.jpg"]["estado"] == "no_soportada"
    assert (web / "index.html").read_bytes() == antes["index.html"], "Simular no debe escribir"
    from app.main import gestor
    gestor.trabajos[sim["id"]].extra["paginas"] = []
    ap = _aplicar_y_restaurar(c, "estatica", sim, retirar=False)
    assert (web / "index.html").read_text() == (
        '<img src="img/fotos/salon.webp" srcset="img/fotos/salon.webp 1x, /img/logo.webp 2x">'
        '<a href="https://www.ejemplo.test/img/logo.webp">logo</a><img src="https://otro.test/img/logo.png">'
        '<img src="img/fotos/salon.jpgx">')
    assert (web / "blog/entrada.html").read_text() == '<img src="../img/fotos/salon.webp?v=2"><img src="fotos/salon.jpg">'
    assert (web / "css/estilo.css").read_text() == ".a{background:url('../img/logo.webp')} .b{background:url(../img/fotos/salon.webp)}"

    rs = _esperar(c, c.post("/api/restaurar", json={"perfil": "estatica", "lote": ap["extra"]["lote"]}).json())
    assert rs["estado"] == "terminado" and all(r["estado"] == "restaurada" for r in rs["resultados"]), rs
    assert {r: (web / r).read_bytes() for r in textos} == antes
    assert _md5s(web) == md5_antes
