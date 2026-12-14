"""Modo "Convertir a WebP y cambiar la web" para webs estaticas (HTML, CSS y JS sin base de datos).

No necesita ayudante: lee los archivos de texto por la conexion (SFTP, FTP o local), resuelve
cada ruta de imagen que aparece (relativa al archivo, a la raiz o con el dominio) y cambia solo
las que apuntan a una imagen convertida. Copia de cada archivo antes de tocarlo.
"""
import hashlib
import posixpath
import re
import shutil
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import config, imagenes, servidor
from .trabajos import _guardar_registro, _relativa, _rutas_cache, carpeta_lotes
from .wordpress import _webp

TEXTOS = (".html", ".htm", ".css", ".js", ".xml", ".json", ".php", ".shtml")
MAXIMO_TEXTO = 5_000_000
# Una ruta de imagen dentro de HTML, CSS o JS: empieza tras comillas, parentesis, espacio, "=" o coma
# y acaba en .jpg/.jpeg/.png (antes de comillas, ?, #, espacio, parentesis, coma o "&").
PATRON = re.compile(r'''(?<=[\s"'(=,])([^\s"'()<>,]+?\.(?:jpe?g|png))(?=[\s"')<>,?#&\\]|$)''', re.I)


def _rel(raiz, ruta):
    raiz = raiz.rstrip("/")
    return ruta[len(raiz) + 1:] if raiz and ruta.startswith(raiz + "/") else ruta.lstrip("/")


def _host(netloc):
    h = netloc.lower()
    return h[4:] if h.startswith("www.") else h


def _resolver(token, dir_texto, url):
    """Ruta (relativa a la raiz) a la que apunta `token`, o None si es de otro dominio."""
    sitio = urlparse(url) if url else None
    base_url = (sitio.path if sitio else "/").rstrip("/") + "/"
    t = token
    if t.startswith("//"):
        t = "http:" + t
    if re.match(r"^[a-z][a-z0-9+.-]*:", t, re.I):
        u = urlparse(t)
        if u.scheme not in ("http", "https") or not sitio or _host(u.netloc) != _host(sitio.netloc):
            return []
        t = u.path
    if t.startswith("/"):
        if not t.startswith(base_url):
            return []
        return [posixpath.normpath(t[len(base_url):])]
    # Relativa: al propio archivo (HTML y CSS) y, por si es JS, a la raiz.
    return list(dict.fromkeys([posixpath.normpath(posixpath.join(dir_texto, t)), posixpath.normpath(t)]))


def _cambiar(texto, dir_texto, url, convertidas):
    """Devuelve (texto nuevo, {rel_imagen: veces}, [tokens antiguos])."""
    cuenta, viejos = {}, []

    def sustituir(m):
        token = m.group(1)
        for rel in _resolver(token, dir_texto, url):
            if rel in convertidas:
                cuenta[rel] = cuenta.get(rel, 0) + 1
                viejos.append(token)
                return token[: -len(Path(token).suffix)] + ".webp"
        return token

    return PATRON.sub(sustituir, texto), cuenta, viejos


def _sha(datos):
    return hashlib.sha256(datos).hexdigest()


def simular(t, origen, perfil, elementos, ajustes):
    raiz = perfil.get("raiz") or ""
    url = (perfil.get("url") or "").strip()
    ajustes = dict(ajustes, ancho_max=0, alto_max=0)
    t.extra = {"ajustes": ajustes, "modo": "estatica", "cms": "estatica"}
    t.total = len(elementos)
    descartes, trabajo = [], []
    for el in elementos:
        ruta = el["ruta"]
        if not ruta.lower().endswith((".jpg", ".jpeg", ".png")):
            descartes.append({"ruta": ruta, "estado": "no_soportada", "motivo": "Solo JPG y PNG se convierten"})
            continue
        info = origen.info(ruta)
        if info is None:
            descartes.append({"ruta": ruta, "estado": "error", "motivo": "Ya no existe en el servidor"})
            continue
        rel = _rel(raiz, ruta)
        original, _ = _rutas_cache(perfil["nombre"], ruta, "webp")
        origen.descargar(ruta, original)
        trabajo.append({"ruta": ruta, "rel": rel, "destino": ruta[: -len(Path(ruta).suffix)] + ".webp",
                        "antes": info[0], "mtime": info[1]})
        t.mensaje = f"Descargando {len(trabajo)}/{t.total}"

    def convertir(res):
        try:
            if origen.info(res["destino"]) is not None:
                raise RuntimeError(f"Ya existe {posixpath.basename(res['destino'])} en el servidor: no se pisa")
            original, optimizada = _rutas_cache(perfil["nombre"], res["ruta"], "webp")
            info = imagenes.identificar(original)
            if info["fotogramas"] > 1:
                return dict(res, estado="no_soportada", motivo="Imagen animada")
            imagenes.optimizar(original, optimizada, ajustes, "webp")
            res.update(ancho=info["ancho"], alto=info["alto"], ancho_nuevo=info["ancho"], alto_nuevo=info["alto"],
                       despues=optimizada.stat().st_size)
            res["ahorro"] = round(1 - res["despues"] / res["antes"], 4) if res["antes"] else 0
            res["estado"] = "mejora" if res["ahorro"] >= config.AHORRO_MINIMO else "sin_mejora"
            if res["estado"] == "sin_mejora":
                res["motivo"] = "El WebP no pesa menos"
        except Exception as e:  # noqa: BLE001
            res.update(estado="error", motivo=str(e))
        return res

    convertidos = []
    with ThreadPoolExecutor(max_workers=config.HILOS_OPTIMIZACION) as pool:
        for res in pool.map(convertir, trabajo):
            convertidos.append(res)
            t.hechos += 1
            t.mensaje = f"Convirtiendo {t.hechos}/{t.total}"

    # Archivos de texto que podrian enlazar las imagenes.
    t.mensaje = "Buscando referencias en los archivos HTML, CSS y JS"
    convertidas = {r["rel"]: r for r in convertidos if r["estado"] == "mejora"}
    textos = []
    if convertidas:
        for item in origen.listar(raiz, extensiones=TEXTOS):
            if item["tamano"] > MAXIMO_TEXTO:
                continue
            datos = origen.leer(item["ruta"], MAXIMO_TEXTO)
            texto = datos.decode("utf-8", errors="surrogateescape")
            rel_texto = _rel(raiz, item["ruta"])
            nuevo, cuenta, viejos = _cambiar(texto, posixpath.dirname(rel_texto), url, convertidas)
            if cuenta:
                textos.append({"ruta": item["ruta"], "rel": rel_texto, "tamano": item["tamano"], "mtime": item["mtime"],
                               "sha": _sha(datos), "cuenta": cuenta, "viejos": sorted(set(viejos))})
                cache = _rutas_cache(perfil["nombre"], item["ruta"], "texto")[1]
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(nuevo.encode("utf-8", errors="surrogateescape"))
                for rel, n in cuenta.items():
                    convertidas[rel]["referencias"] = convertidas[rel].get("referencias", 0) + n
    for r in convertidas.values():
        if not r.get("referencias"):
            r.update(estado="no_soportada", motivo="Ningun archivo HTML, CSS o JS la enlaza: no se convierte")

    t.resultados.extend(convertidos + descartes)
    mejoran = [r for r in t.resultados if r.get("estado") == "mejora"]
    paginas = [{"url": url.rstrip("/") + "/" + x["rel"], "titulo": x["rel"]} for x in textos
               if url and x["rel"].lower().endswith((".html", ".htm", ".shtml", ".php"))]
    t.extra.update(mejoran=len(mejoran), bytes_antes=sum(r["antes"] for r in mejoran),
                   bytes_despues=sum(r["despues"] for r in mejoran), textos=textos,
                   referencias={x["rel"]: sum(x["cuenta"].values()) for x in textos}, paginas=paginas[:25])
    t.mensaje = f"Simulacion lista: {len(mejoran)} imagenes en {len(textos)} archivos"


def _verificar(paginas, viejos):
    salida = []
    for pg in paginas[:25]:
        try:
            pet = urllib.request.Request(pg["url"], headers={"User-Agent": "acceseo-optimizador/" + config.VERSION,
                                                              "Cache-Control": "no-cache"})
            with urllib.request.urlopen(pet, timeout=60) as r:
                html = r.read().decode("utf-8", errors="replace")
            quedan = [v for v in viejos if re.search(r'''(?<=[\s"'(=,])''' + re.escape(v) + r'''(?=[\s"')<>,?#&\\]|$)''', html)]
            salida.append({"url": pg["url"], "ok": not quedan, "quedan": quedan[:5]})
        except Exception as e:  # noqa: BLE001
            salida.append({"url": pg["url"], "ok": False, "error": str(e)[:200]})
    return salida


def aplicar(t, origen, perfil, simulacion, rutas, retirar_antiguos=False):
    elegidas = set(rutas)
    pendientes = [r for r in simulacion.resultados if r["ruta"] in elegidas and r.get("estado") == "mejora"]
    textos = simulacion.extra.get("textos", [])
    t.total = len(pendientes) + len(textos)
    lote = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + t.id[:4]
    carpeta = carpeta_lotes(perfil["nombre"]) / lote
    carpeta.mkdir(parents=True, exist_ok=True)
    registro = {"lote": lote, "perfil": perfil["nombre"], "fecha": datetime.now().isoformat(timespec="seconds"),
                "modo": "estatica", "cms": "estatica", "ajustes": simulacion.extra.get("ajustes"),
                "retirar_antiguos": retirar_antiguos, "archivos": [], "imagenes": [], "textos": [], "verificacion": []}
    t.extra = {"lote": lote}
    _guardar_registro(carpeta, registro)

    # Si no se aplican todas las imagenes simuladas, los textos llevarian rutas a WebP que no existen.
    simuladas = {r["ruta"] for r in simulacion.resultados if r.get("estado") == "mejora"}
    if simuladas - elegidas:
        raise RuntimeError("En una web estatica se aplican todas las imagenes de la simulacion juntas "
                           "(los archivos ya tienen las rutas cambiadas). Selecciona todas o vuelve a simular.")

    # 1. Comprobar que nada ha cambiado desde la simulacion.
    for r in pendientes:
        actual = origen.info(r["ruta"])
        if actual is None or actual[0] != r["antes"] or actual[1] != r["mtime"]:
            raise RuntimeError(f"{r['rel']} ha cambiado desde la simulacion: vuelve a simular")
    for x in textos:
        if _sha(origen.leer(x["ruta"], MAXIMO_TEXTO)) != x["sha"]:
            raise RuntimeError(f"{x['rel']} ha cambiado desde la simulacion: vuelve a simular")

    # 2. Imagenes: copia y subida de los .webp.
    for r in pendientes:
        original, optimizada = _rutas_cache(perfil["nombre"], r["ruta"], "webp")
        copia = carpeta / "originales" / _relativa(r["ruta"])
        copia.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, copia)
        if origen.info(r["destino"]) is not None:
            raise RuntimeError(f"Ya existe {posixpath.basename(r['destino'])}: no se pisa")
        origen.subir(optimizada, r["destino"])
        registro["archivos"].append({"ruta": r["ruta"], "destino": r["destino"], "accion": "creada", "imagen": r["ruta"],
                                     "antes": r["antes"], "despues": r["despues"],
                                     "copia": str(copia.relative_to(carpeta)), "estado": "aplicada"})
        registro["imagenes"].append({"ruta": r["ruta"], "antes": r["antes"], "despues": r["despues"], "estado": "subida"})
        _guardar_registro(carpeta, registro)
        t.hechos += 1
        t.mensaje = f"Subiendo WebP {t.hechos}/{len(pendientes)}"

    # Antes de cambiar ningun archivo: el servidor tiene que entregar los .webp.
    url = (perfil.get("url") or "").strip()
    if url and pendientes:
        raiz = perfil.get("raiz") or ""
        ok, comprobacion = servidor.asegurar_servidos(origen, raiz, lambda d: url.rstrip("/") + "/" + _rel(raiz, d),
                                                      [r["destino"] for r in pendientes], carpeta, registro)
        registro["servidos"] = comprobacion
        if not ok:
            for r in pendientes:
                if origen.info(r["destino"]) is not None:
                    origen.eliminar_creado(r["destino"])
            servidor.restaurar_htaccess(origen, registro, carpeta)
            registro["aviso"] = "El servidor no entrega los .webp: se han retirado y no se ha cambiado ningun archivo"
            for a in registro["archivos"]:
                a["estado"] = "retirada"
            _guardar_registro(carpeta, registro)
            raise RuntimeError(registro["aviso"])

    # 3. Archivos de texto: copia y subida del texto cambiado.
    viejos = set()
    for x in textos:
        copia = carpeta / "textos" / _relativa(x["ruta"])
        copia.parent.mkdir(parents=True, exist_ok=True)
        copia.write_bytes(origen.leer(x["ruta"], MAXIMO_TEXTO))
        nuevo = _rutas_cache(perfil["nombre"], x["ruta"], "texto")[1]
        origen.subir(nuevo, x["ruta"])
        registro["textos"].append({"ruta": x["ruta"], "rel": x["rel"], "copia": str(copia.relative_to(carpeta)),
                                   "sha_antes": x["sha"], "sha_despues": _sha(nuevo.read_bytes()), "cuenta": x["cuenta"]})
        viejos.update(x["viejos"])
        _guardar_registro(carpeta, registro)
        t.hechos += 1
        t.mensaje = f"Cambiando rutas en {x['rel']}"
    for i in registro["imagenes"]:
        i["estado"] = "aplicada"

    # 4. Verificacion en vivo y retirada opcional.
    registro["verificacion"] = _verificar(simulacion.extra.get("paginas", []), sorted(viejos))
    if retirar_antiguos:
        if all(v["ok"] for v in registro["verificacion"]):
            for a in registro["archivos"]:
                origen.eliminar_creado(a["ruta"])
                a["antiguo_retirado"] = True
        else:
            registro["aviso"] = "La verificacion encontro restos: los archivos antiguos se conservan"
    _guardar_registro(carpeta, registro)
    t.resultados.extend(registro["imagenes"])
    t.extra.update(aplicadas=len(registro["imagenes"]), referencias=sum(sum(x["cuenta"].values()) for x in textos),
                   verificacion=registro["verificacion"], aviso=registro.get("aviso"))
    t.mensaje = f"Lote {lote}: {len(registro['imagenes'])} imagenes y {len(textos)} archivos"


def restaurar(t, origen, perfil, lote, registro, carpeta):
    t.extra = {"lote": lote}
    textos = [x for x in registro.get("textos", []) if not x.get("restaurada")]
    archivos = [a for a in registro["archivos"] if not a.get("restaurada")]
    t.total = len(textos) + len(archivos)
    conflictos = 0
    for x in textos:
        try:
            actual = _sha(origen.leer(x["ruta"], MAXIMO_TEXTO))
            if actual == x["sha_antes"]:
                pass
            elif actual != x["sha_despues"]:
                raise RuntimeError("Alguien lo ha cambiado despues: no se toca")
            else:
                origen.subir(carpeta / x["copia"], x["ruta"])
            x["restaurada"] = datetime.now().isoformat(timespec="seconds")
            t.resultados.append({"ruta": x["ruta"], "estado": "restaurada"})
        except Exception as e:  # noqa: BLE001
            conflictos += 1
            t.resultados.append({"ruta": x["ruta"], "estado": "error", "motivo": str(e)})
        t.hechos += 1
        _guardar_registro(carpeta, registro)
    for a in archivos:
        try:
            if a.get("antiguo_retirado"):
                origen.subir(carpeta / a["copia"], a["ruta"])
            if conflictos:
                raise RuntimeError("Hay archivos que no se pudieron restaurar: se conserva el .webp")
            if origen.info(a["destino"]) is not None:
                origen.eliminar_creado(a["destino"])
            a["restaurada"] = datetime.now().isoformat(timespec="seconds")
            t.resultados.append({"ruta": a["destino"], "estado": "restaurada"})
        except Exception as e:  # noqa: BLE001
            t.resultados.append({"ruta": a["destino"], "estado": "error", "motivo": str(e)})
        t.hechos += 1
        _guardar_registro(carpeta, registro)
    if not conflictos:
        t.resultados.extend(servidor.restaurar_htaccess(origen, registro, carpeta))
        for i in registro["imagenes"]:
            i["restaurada"] = datetime.now().isoformat(timespec="seconds")
    _guardar_registro(carpeta, registro)
    t.mensaje = f"{sum(1 for r in t.resultados if r['estado'] == 'restaurada')} elementos restaurados"
