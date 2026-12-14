"""Comprobaciones en vivo de que el servidor entrega los .webp, y permiso de WebP en los .htaccess.

Algunas carpetas tienen un .htaccess que solo deja servir una lista de extensiones (PrestaShop 1.6
en img/cms, PrestaShop 1.7 en img). Sin "webp" en esa lista, el servidor responde 403 y la web
enseñaria imagenes rotas. Por eso, ANTES de cambiar ninguna referencia:
1. se piden por URL algunos .webp recien subidos;
2. si fallan, se anade "webp" a esas listas (copia guardada en el lote) y se vuelve a probar;
3. si siguen fallando, se para: no se cambia nada en la web.
"""
import hashlib
import posixpath
import re
import urllib.error
import urllib.request
from datetime import datetime

from . import config

# <Files ~ "(?i)^.*\.(jpg|jpeg|gif|png|...)$">  o  <FilesMatch "\.(jpe?g|png)$">
LISTA = re.compile(r'(<Files(?:Match)?\s+(?:~\s*)?"[^"\n]*?\\\.\()([^)"\n]*\bjpe?g\b[^)"\n]*)(\)[^"\n]*">)', re.I)


def _sha(datos):
    return hashlib.sha256(datos).hexdigest()


def pedir(url, acepta="image/avif,image/webp,image/*,*/*;q=0.8"):
    cab = {"User-Agent": "acceseo-optimizador/" + config.VERSION, "Accept": acepta, "Cache-Control": "no-cache"}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=cab), timeout=30) as r:
            r.read(64)
            return r.status, r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", "")
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:120]


def comprobar(urls):
    salida = []
    for u in urls:
        estado, tipo = pedir(u)
        salida.append({"url": u, "ok": estado == 200 and "html" not in tipo, "estado": estado, "tipo": tipo,
                       "aviso": "" if "webp" in tipo else f"El servidor lo entrega como {tipo or 'sin tipo'}"})
    return salida


def con_webp(texto):
    def anadir(m):
        if re.search(r"\bwebp\b", m.group(2), re.I):
            return m.group(0)
        return m.group(1) + m.group(2) + "|webp" + m.group(3)
    return LISTA.sub(anadir, texto)


TIPO = ("\n# BEGIN acceseo-webp-tipo (Optimizador de imagenes)\n<IfModule mod_mime.c>\nAddType image/webp .webp\n"
        "</IfModule>\n# END acceseo-webp-tipo\n")


def con_tipo(texto):
    return texto if re.search(r"AddType\s+image/webp", texto, re.I) else texto.rstrip("\n") + "\n" + TIPO


def permitir_webp(origen, raiz, rutas, carpeta, registro, tipo=False):
    """Anade "webp" a las listas de extensiones de los .htaccess de las carpetas de `rutas` y, si `tipo`,
    el tipo image/webp en el .htaccess mas cercano (servidores antiguos que no lo conocen)."""
    raiz = raiz.rstrip("/")
    revisados = {h["ruta"] for h in registro.setdefault("htaccess", [])}
    cambiados = []
    for ruta in rutas:
        d = posixpath.dirname(ruta)
        falta_tipo = tipo
        while d.startswith(raiz) and len(d) >= len(raiz):
            h = posixpath.join(d, ".htaccess")
            existe = origen.info(h) is not None
            if h in revisados:
                falta_tipo = falta_tipo and not existe
            else:
                revisados.add(h)
                if existe:
                    antes = origen.leer(h)
                    texto = antes.decode("utf-8", errors="surrogateescape")
                    nuevo = con_webp(texto)
                    if falta_tipo:
                        nuevo = con_tipo(nuevo)
                        falta_tipo = False
                    if nuevo != texto:
                        n = len(registro["htaccess"])
                        (carpeta / f"htaccess-{n}.original").write_bytes(antes)
                        (carpeta / f"htaccess-{n}.nuevo").write_bytes(nuevo.encode("utf-8", errors="surrogateescape"))
                        origen.subir(carpeta / f"htaccess-{n}.nuevo", h)
                        registro["htaccess"].append({"ruta": h, "copia": f"htaccess-{n}.original",
                                                     "sha_antes": _sha(antes), "sha_despues": _sha(nuevo.encode("utf-8", errors="surrogateescape"))})
                        cambiados.append(h)
            if d == raiz or d in ("", "/"):
                break
            d = posixpath.dirname(d)
    return cambiados


def asegurar_servidos(origen, raiz, url_de, rutas, carpeta, registro, maximo=3):
    """Comprueba que se sirven los .webp subidos (`url_de(ruta)` da su URL). Devuelve (ok, detalle)."""
    muestra = rutas[:maximo]
    urls = [url_de(r) for r in muestra]
    if not urls:
        return True, []
    resultado = comprobar(urls)
    if all(r["ok"] and "webp" in r["tipo"] for r in resultado):
        return True, resultado
    cambiados = permitir_webp(origen, raiz, muestra, carpeta, registro,
                              tipo=any(r["ok"] and "webp" not in r["tipo"] for r in resultado))
    if cambiados:
        resultado = comprobar(urls)
        for r in resultado:
            r["permitido_en"] = cambiados
    return all(r["ok"] for r in resultado), resultado


def restaurar_htaccess(origen, registro, carpeta):
    """Devuelve los .htaccess cambiados para permitir WebP (si nadie los ha tocado despues)."""
    salida = []
    for h in registro.get("htaccess", []):
        if h.get("restaurada"):
            continue
        actual = origen.leer(h["ruta"]) if origen.info(h["ruta"]) is not None else b""
        if _sha(actual) == h["sha_despues"]:
            origen.subir(carpeta / h["copia"], h["ruta"])
            h["restaurada"] = datetime.now().isoformat(timespec="seconds")
            salida.append({"ruta": h["ruta"], "estado": "restaurada"})
        elif _sha(actual) == h["sha_antes"]:
            h["restaurada"] = datetime.now().isoformat(timespec="seconds")
        else:
            salida.append({"ruta": h["ruta"], "estado": "error", "motivo": "Ha cambiado despues: se deja como esta"})
    return salida
