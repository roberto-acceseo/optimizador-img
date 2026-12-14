"""Modo "Convertir a WebP en WordPress": convierte cada imagen de la biblioteca (con todos sus
tamanos) y cambia sus referencias en la web, usando el ayudante temporal (ayudante.php).

Simular: sube el ayudante, ensaya (no escribe nada) y lo retira.
Aplicar: copia local de originales, sube los .webp, apunta la ficha de cada imagen al WebP,
         cambia las referencias, vacia caches, verifica en vivo y retira el ayudante.
Restaurar: devuelve las filas originales, los archivos retirados y quita los .webp creados.
"""
import hashlib
import hmac
import json
import posixpath
import re
import secrets
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import config, imagenes, servidor
from .trabajos import (_guardar_registro, _relativa, _rutas_cache, carpeta_lotes)

PLANTILLA = Path(__file__).with_name("ayudante.php")
PLANTILLA_BD = Path(__file__).with_name("ayudante_bd.php")
LOTE_PETICION = 8  # imagenes por llamada al ayudante (evita tiempos de espera del hosting)


class ErrorAyudante(Exception):
    pass


# --- ayudante -------------------------------------------------------------------------

RESTO = re.compile(r"^acc-opt-[0-9a-f]{8,}\.php$")


def restos(origen, raiz_web, cms):
    """Ayudantes que se quedaron en el servidor (un corte, un cuelgue...). Rutas completas."""
    base = raiz_web.rstrip("/")
    carpeta = f"{base}/wp-content/mu-plugins" if cms == "wordpress" else base
    try:
        return [f"{carpeta}/{n}" for n in origen.nombres(carpeta) if RESTO.match(n)]
    except Exception:  # noqa: BLE001  (no existe la carpeta o no se puede leer)
        return []


def quitar_restos(origen, raiz_web, cms):
    quitados = []
    for ruta in restos(origen, raiz_web, cms):
        origen.eliminar_creado(ruta)
        quitados.append(ruta)
    return quitados


class Ayudante:
    """Sube el ayudante, habla con el y lo retira siempre (usar con `with`)."""

    def __init__(self, origen, raiz_web, url_web, minutos=60, cms="wordpress"):
        """WordPress: mu-plugin en wp-content/mu-plugins y se llama a la portada.
        Otros CMS (ayudante_bd.php): archivo suelto en la raiz y se llama a su propia URL."""
        self.origen = origen
        ident = secrets.token_hex(4)
        self.param = "acc_" + secrets.token_hex(5)
        self.secreto = secrets.token_hex(32)
        nombre = f"acc-opt-{ident}.php"
        if cms == "wordpress":
            plantilla = PLANTILLA
            self.ruta_mu = posixpath.join(raiz_web.rstrip("/"), "wp-content", "mu-plugins")
            self.url = url_web.rstrip("/") + "/"
        else:
            plantilla = PLANTILLA_BD
            self.ruta_mu = raiz_web.rstrip("/") or "/"
            self.url = url_web.rstrip("/") + "/" + nombre
        self.ruta = posixpath.join(self.ruta_mu, nombre)
        codigo = plantilla.read_text(encoding="utf-8")
        for clave, valor in {"__EXPIRA__": str(int(time.time()) + minutos * 60), "__PARAM__": self.param,
                             "__SECRETO__": self.secreto, "__ID__": ident, "__CMS__": cms}.items():
            codigo = codigo.replace(clave, valor)
        self.codigo = codigo
        self.carpeta_creada = False

    def __enter__(self):
        try:
            if self.ruta_mu.endswith("mu-plugins"):
                self.carpeta_creada = self.origen.crear_carpeta(self.ruta_mu)
            self.origen.escribir_texto(self.ruta, self.codigo)
        except Exception as e:
            self._limpiar()
            raise ErrorAyudante(
                f"No se pudo subir el ayudante a {self.ruta_mu} ({e}). Suele ser por permisos: la carpeta es del "
                "usuario del servidor web y no del de FTP/SFTP. No se ha cambiado nada en la web. "
                "Usa \"Diagnosticar permisos\" para ver qué carpetas admiten escritura.") from e
        return self

    def _limpiar(self):
        """Quita lo que se haya podido crear al subir (archivo y carpeta mu-plugins nueva)."""
        try:
            if self.origen.info(self.ruta) is not None:
                self.origen.eliminar_creado(self.ruta)
        except Exception:  # noqa: BLE001
            pass
        if self.carpeta_creada:
            try:
                self.origen.eliminar_carpeta_vacia(self.ruta_mu)
                self.carpeta_creada = False
            except Exception:  # noqa: BLE001
                pass

    def __exit__(self, *exc):
        self.retirar()

    def llamar(self, accion, datos=None, timeout=300):
        cuerpo = json.dumps({"accion": accion, "datos": datos or {}, "ts": int(time.time()),
                             "nonce": secrets.token_hex(12)}, separators=(",", ":"))
        firma = hmac.new(self.secreto.encode(), cuerpo.encode(), hashlib.sha256).hexdigest()
        envio = urllib.parse.urlencode({self.param: cuerpo, "firma": firma}).encode()
        peticion = urllib.request.Request(self.url, data=envio, method="POST", headers={
            "User-Agent": "acceseo-optimizador/" + config.VERSION,
            "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(peticion, timeout=timeout) as r:
                texto = r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            texto = e.read().decode("utf-8", errors="replace")
        except urllib.error.URLError as e:
            raise ErrorAyudante(f"No se pudo contactar con {self.url}: {e.reason}") from e
        try:
            respuesta = json.loads(texto[texto.index("{"):])
        except ValueError:
            respuesta = None
        if not isinstance(respuesta, dict) or not respuesta.get("acc_opt"):
            raise ErrorAyudante(
                "La web no responde al ayudante. Puede ser un cortafuegos (Wordfence, Imunify, "
                "Cloudflare) o que la URL de la web o la carpeta raiz del proyecto no coincidan. "
                f"Respuesta: {texto[:160]!r}")
        datos = respuesta.get("datos")
        if isinstance(datos, dict) and datos.get("error"):
            raise ErrorAyudante(datos["error"])
        return datos

    def retirar(self):
        try:
            self.llamar("retirar", timeout=30)
        except Exception:  # noqa: BLE001
            pass
        if self.origen.info(self.ruta) is not None:
            self.origen.eliminar_creado(self.ruta)
        if self.origen.info(self.ruta) is not None:
            raise ErrorAyudante(f"No se pudo borrar el ayudante: borralo a mano en {self.ruta}")
        if self.carpeta_creada:  # la carpeta mu-plugins la creo la herramienta: se quita si queda vacia
            try:
                self.origen.eliminar_carpeta_vacia(self.ruta_mu)
            except Exception:  # noqa: BLE001
                pass


# --- utilidades --------------------------------------------------------------------------

def _rel_subidas(ruta):
    """'/web/wp-content/uploads/2026/12/a.jpg' -> '2026/12/a.jpg'"""
    marca = "wp-content/uploads/"
    i = ruta.find(marca)
    return ruta[i + len(marca):] if i >= 0 else None


def _webp(nombre):
    return nombre[: -len(Path(nombre).suffix)] + ".webp" if Path(nombre).suffix else nombre + ".webp"


def _ruta_remota(raiz_subidas, rel):
    return posixpath.join(raiz_subidas, rel)


def _pares(adjunto):
    """Pares de rutas (sin dominio) antigua -> nueva de todos los archivos de una imagen."""
    return [["uploads/" + a["rel"], "uploads/" + a["rel_nueva"]] for a in adjunto["archivos"]]


def _estado_web(ayu):
    estado = ayu.llamar("estado")
    if estado.get("multisitio"):
        raise ErrorAyudante("WordPress multisitio todavia no esta soportado")
    return estado


# --- simular -----------------------------------------------------------------------------

def simular(t, origen, perfil, elementos, ajustes):
    raiz = perfil.get("raiz") or ""
    url = (perfil.get("url") or "").strip()
    if not url:
        raise ErrorAyudante("Falta la URL de la web en el proyecto (para hablar con WordPress)")
    marca = "wp-content/uploads/"
    rels = {}
    fuera = []
    for el in elementos:
        rel = _rel_subidas(el["ruta"])
        (rels.__setitem__(rel, el) if rel else fuera.append(el["ruta"]))
    if not rels:
        raise ErrorAyudante("En este modo solo se convierten imagenes de wp-content/uploads")
    raiz_subidas = elementos[0]["ruta"][: elementos[0]["ruta"].find(marca) + len(marca)].rstrip("/")
    ajustes = dict(ajustes, ancho_max=0, alto_max=0)  # nunca se cambian medidas en WordPress
    t.extra = {"ajustes": ajustes, "modo": "wordpress", "raiz_subidas": raiz_subidas}

    t.mensaje = "Subiendo el ayudante temporal y consultando WordPress"
    with Ayudante(origen, raiz, url) as ayu:
        estado = _estado_web(ayu)
        t.extra["wordpress"] = estado
        respuesta = ayu.llamar("adjuntos", {"rutas": list(rels)})
        adjuntos = respuesta["adjuntos"]
        t.total = len(adjuntos)

        # Descarga y conversion de todos los archivos de cada imagen.
        trabajo = []
        for adj in adjuntos:
            if t.cancelar:
                return
            if adj.get("mime") == "image/webp":
                continue
            archivos = []
            for rel in adj["archivos"]:
                remota = _ruta_remota(raiz_subidas, rel)
                info = origen.info(remota)
                if info is None:
                    archivos.append({"rel": rel, "falta": True})
                    continue
                original, optimizada = _rutas_cache(perfil["nombre"], remota, "webp")
                origen.descargar(remota, original)
                archivos.append({"rel": rel, "rel_nueva": posixpath.join(posixpath.dirname(rel), _webp(posixpath.basename(rel))),
                                 "remota": remota, "antes": info[0], "mtime": info[1]})
            trabajo.append((adj, archivos))
            t.mensaje = f"Descargando {len(trabajo)}/{t.total} imagenes (con todos sus tamanos)"

        def convertir(par):
            adj, archivos = par
            res = {"ruta": _ruta_remota(raiz_subidas, adj["archivo"]), "id": adj["id"], "titulo": adj["titulo"],
                   "archivo": adj["archivo"], "archivos": archivos, "mime": adj["mime"]}
            try:
                faltan = [a["rel"] for a in archivos if a.get("falta")]
                if faltan:
                    raise RuntimeError(f"Faltan archivos en el servidor: {', '.join(faltan[:3])}")
                for a in archivos:
                    original, optimizada = _rutas_cache(perfil["nombre"], a["remota"], "webp")
                    imagenes.optimizar(original, optimizada, ajustes, "webp")
                    a["despues"] = optimizada.stat().st_size
                    if origen.info(_ruta_remota(raiz_subidas, a["rel_nueva"])) is not None:
                        raise RuntimeError(f"Ya existe {a['rel_nueva']} en el servidor: no se pisa")
                principal = next(a for a in archivos if a["rel"] == adj["archivo"])
                info = imagenes.identificar(_rutas_cache(perfil["nombre"], principal["remota"], "webp")[0])
                res.update(ancho=info["ancho"], alto=info["alto"], ancho_nuevo=info["ancho"], alto_nuevo=info["alto"])
                res["antes"] = sum(a["antes"] for a in archivos)
                res["despues"] = sum(a["despues"] for a in archivos)
                res["ahorro"] = round(1 - res["despues"] / res["antes"], 4) if res["antes"] else 0
                res["estado"] = "mejora" if res["ahorro"] >= config.AHORRO_MINIMO else "sin_mejora"
                if res["estado"] == "sin_mejora":
                    res["motivo"] = "El WebP no pesa menos"
            except Exception as e:  # noqa: BLE001
                res.update(estado="error", motivo=str(e))
            return res

        # Los resultados se publican al final: la interfaz los recoge segun llegan y aun falta
        # anadirles las referencias.
        convertidos = []
        with ThreadPoolExecutor(max_workers=config.HILOS_OPTIMIZACION) as pool:
            for res in pool.map(convertir, trabajo):
                convertidos.append(res)
                t.hechos += 1
                t.mensaje = f"Convirtiendo {t.hechos}/{t.total}"

        # Ensayo del cambio de referencias (no escribe nada).
        t.mensaje = "Contando las referencias que cambiarian"
        candidatos = [r for r in convertidos if r["estado"] == "mejora"]
        resumen, problemas, posts = {}, [], set()
        for i in range(0, len(candidatos), LOTE_PETICION):
            grupo = candidatos[i:i + LOTE_PETICION]
            ensayo = ayu.llamar("reemplazar", {"pares": [p for r in grupo for p in _pares(r)], "ensayo": True})
            for clave, n in (ensayo.get("resumen") or {}).items():
                resumen[clave] = resumen.get(clave, 0) + n
            problemas += ensayo["problemas"]
            posts.update(f["post"] for f in ensayo["filas"] if f.get("post"))
            for r in grupo:
                viejos = [p[0] for p in _pares(r)]
                r["referencias"] = sum(1 for f in ensayo["filas"]
                                       if any(v in f["antes"] or v.replace("/", "\\/") in f["antes"] for v in viejos))
        paginas = ayu.llamar("urls", {"ids": sorted(posts)}) if posts else []

    t.resultados.extend(convertidos)
    sin_adjunto = respuesta.get("sin_adjunto", [])
    for rel in sin_adjunto:
        t.resultados.append({"ruta": _ruta_remota(raiz_subidas, rel), "estado": "no_soportada",
                             "motivo": "No esta en la biblioteca de medios (no se convierte)"})
    for ruta in fuera:
        t.resultados.append({"ruta": ruta, "estado": "no_soportada", "motivo": "Fuera de wp-content/uploads"})
    mejoran = [r for r in t.resultados if r.get("estado") == "mejora"]
    t.extra.update(mejoran=len(mejoran), bytes_antes=sum(r["antes"] for r in mejoran),
                   bytes_despues=sum(r["despues"] for r in mejoran), referencias=resumen,
                   problemas=problemas, paginas=paginas)
    t.mensaje = f"Simulacion lista: {len(mejoran)} imagenes, {sum(resumen.values())} referencias"


# --- aplicar -----------------------------------------------------------------------------

def _verificar(paginas, pares, limite=25):
    """Abre las paginas afectadas: no debe quedar ninguna ruta antigua."""
    salida = []
    viejos = [p[0] for p in pares]
    for pg in paginas[:limite]:
        try:
            peticion = urllib.request.Request(pg["url"], headers={"User-Agent": "acceseo-optimizador/" + config.VERSION,
                                                                   "Cache-Control": "no-cache"})
            with urllib.request.urlopen(peticion, timeout=60) as r:
                html = r.read().decode("utf-8", errors="replace")
            quedan = [v for v in viejos if re.search(re.escape(v) + r"(?![A-Za-z0-9_.\-])", html)]
            salida.append({"url": pg["url"], "ok": not quedan, "quedan": quedan[:5]})
        except Exception as e:  # noqa: BLE001
            salida.append({"url": pg["url"], "ok": False, "error": str(e)[:200]})
    return salida


def aplicar(t, origen, perfil, simulacion, rutas, retirar_antiguos=False):
    elegidas = set(rutas)
    pendientes = [r for r in simulacion.resultados if r["ruta"] in elegidas and r.get("estado") == "mejora"]
    t.total = len(pendientes)
    raiz_subidas = simulacion.extra["raiz_subidas"]
    lote = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + t.id[:4]
    carpeta = carpeta_lotes(perfil["nombre"]) / lote
    carpeta.mkdir(parents=True, exist_ok=True)
    registro = {"lote": lote, "perfil": perfil["nombre"], "fecha": datetime.now().isoformat(timespec="seconds"),
                "modo": "wordpress", "ajustes": simulacion.extra.get("ajustes"), "retirar_antiguos": retirar_antiguos,
                "archivos": [], "imagenes": [], "filas": [], "verificacion": []}
    t.extra = {"lote": lote}
    _guardar_registro(carpeta, registro)

    with Ayudante(origen, perfil.get("raiz") or "", perfil["url"]) as ayu:
        estado_wp = _estado_web(ayu)
        listas = []
        # 1. Archivos: comprobar, copiar, subir los .webp.
        for r in pendientes:
            if t.cancelar:
                break
            img = {"ruta": r["ruta"], "id": r["id"], "titulo": r["titulo"], "antes": r["antes"], "despues": r["despues"]}
            try:
                for a in r["archivos"]:
                    actual = origen.info(a["remota"])
                    if actual is None or actual[0] != a["antes"] or actual[1] != a["mtime"]:
                        raise RuntimeError(f"{a['rel']} ha cambiado desde la simulacion: vuelve a simular")
                subidos = []
                for a in r["archivos"]:
                    original, optimizada = _rutas_cache(perfil["nombre"], a["remota"], "webp")
                    copia = carpeta / "originales" / _relativa(a["remota"])
                    copia.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(original, copia)
                    destino = _ruta_remota(raiz_subidas, a["rel_nueva"])
                    if origen.info(destino) is not None:
                        raise RuntimeError(f"Ya existe {a['rel_nueva']}: no se pisa")
                    origen.subir(optimizada, destino)
                    if origen.info(destino)[0] != optimizada.stat().st_size:
                        raise RuntimeError(f"La subida de {a['rel_nueva']} no cuadra")
                    subidos.append(destino)
                    registro["archivos"].append({"ruta": a["remota"], "destino": destino, "accion": "creada",
                                                 "imagen": r["ruta"],
                                                 "antes": a["antes"], "despues": optimizada.stat().st_size,
                                                 "copia": str(copia.relative_to(carpeta)), "estado": "aplicada"})
                img["estado"] = "subida"
                listas.append(r)
            except Exception as e:  # noqa: BLE001
                img.update(estado="error", motivo=str(e))
            registro["imagenes"].append(img)
            _guardar_registro(carpeta, registro)
            t.hechos += 0.5
            t.mensaje = f"Subiendo WebP {len(registro['imagenes'])}/{t.total}"

        # Antes de tocar la base de datos: el servidor tiene que entregar los .webp.
        t.mensaje = "Comprobando que el servidor entrega los WebP"
        subidas_url = estado_wp["subidas_url"].rstrip("/") + "/"
        def destinos_de(r):
            return [_ruta_remota(raiz_subidas, a["rel_nueva"]) for a in r["archivos"]]
        principales = [_ruta_remota(raiz_subidas, next(a["rel_nueva"] for a in r["archivos"] if a["rel"] == r["archivo"]))
                       for r in listas]
        ok, comprobacion = servidor.asegurar_servidos(origen, perfil.get("raiz") or "",
                                                      lambda d: subidas_url + d[len(raiz_subidas) + 1:],
                                                      principales, carpeta, registro)
        registro["servidos"] = comprobacion
        if not ok:
            for r in listas:
                for d in destinos_de(r):
                    if origen.info(d) is not None:
                        origen.eliminar_creado(d)
            for i in registro["imagenes"]:
                if i["estado"] == "subida":
                    i.update(estado="error", motivo="El servidor no entrega los WebP: no se ha cambiado nada")
            for a in registro["archivos"]:
                a["estado"] = "retirada"
            servidor.restaurar_htaccess(origen, registro, carpeta)
            registro["aviso"] = ("El servidor no entrega los .webp (" + ", ".join(
                f"{x['estado']} {x['tipo']}" for x in comprobacion if not x["ok"])[:200]
                + "). Se han retirado y la web no se ha tocado. Revisa la configuracion del servidor (Documentacion).")
            listas = []
        _guardar_registro(carpeta, registro)

        # 2. Ficha de cada imagen en la biblioteca.
        registradas = []
        for r in listas:
            img = next(i for i in registro["imagenes"] if i["ruta"] == r["ruta"])
            mapa = {posixpath.basename(a["rel"]): [posixpath.basename(a["rel_nueva"]), a["despues"]] for a in r["archivos"]}
            try:
                res = ayu.llamar("registrar", {"id": r["id"], "archivo_esperado": r["archivo"],
                                                "nuevo": {"archivos": mapa}})
                registro["filas"] += [dict(f, paso="registrar") for f in res["filas"]]
                img["estado"] = "registrada"
                registradas.append(r)
            except Exception as e:  # noqa: BLE001
                img.update(estado="error", motivo=f"No se pudo actualizar la ficha: {e}")
            _guardar_registro(carpeta, registro)

        # 3. Referencias en toda la web.
        t.mensaje = "Cambiando las referencias en la web"
        pares_total, posts = [], set()
        for i in range(0, len(registradas), LOTE_PETICION):
            grupo = registradas[i:i + LOTE_PETICION]
            pares = [p for r in grupo for p in _pares(r)]
            res = ayu.llamar("reemplazar", {"pares": pares})
            registro["filas"] += [dict(f, paso="reemplazar") for f in res["filas"]]
            registro.setdefault("problemas", []).extend(res["problemas"])
            posts.update(f["post"] for f in res["filas"] if f.get("post"))
            pares_total += pares
            for r in grupo:
                next(i for i in registro["imagenes"] if i["ruta"] == r["ruta"])["estado"] = "aplicada"
            _guardar_registro(carpeta, registro)
            t.hechos += len(grupo) / 2

        # 4. Caches y verificacion en vivo.
        t.mensaje = "Vaciando caches y verificando la web"
        registro["caches"] = ayu.llamar("cache")
        paginas = ayu.llamar("urls", {"ids": sorted(posts)}) if posts else []
        registro["verificacion"] = _verificar(paginas, pares_total)
        _guardar_registro(carpeta, registro)

    # 5. Retirar los archivos antiguos (opcional y solo si la verificacion ha ido bien).
    if retirar_antiguos:
        if all(v["ok"] for v in registro["verificacion"]):
            aplicadas = {i["ruta"] for i in registro["imagenes"] if i["estado"] == "aplicada"}
            for a in registro["archivos"]:
                if a["imagen"] in aplicadas and origen.info(a["ruta"]) is not None:
                    origen.eliminar_creado(a["ruta"])
                    a["antiguo_retirado"] = True
        else:
            registro["aviso"] = "La verificacion encontro restos: los archivos antiguos se conservan"
    _guardar_registro(carpeta, registro)

    ok = [i for i in registro["imagenes"] if i["estado"] == "aplicada"]
    for i in registro["imagenes"]:
        t.resultados.append(i)
    t.extra.update(aplicadas=len(ok), referencias=sum(1 for f in registro["filas"] if f["paso"] == "reemplazar"),
                   verificacion=registro["verificacion"], aviso=registro.get("aviso"))
    t.hechos = t.total
    t.mensaje = f"Lote {lote}: {len(ok)} imagenes convertidas"


# --- restaurar -----------------------------------------------------------------------------

def restaurar(t, origen, perfil, lote, registro, carpeta):
    t.extra = {"lote": lote}
    filas = [f for f in registro["filas"] if not f.get("restaurada")]
    archivos = [a for a in registro["archivos"] if not a.get("restaurada")]
    t.total = len(filas) + len(archivos)
    cms = registro.get("cms", "wordpress")
    with Ayudante(origen, perfil.get("raiz") or "", perfil["url"], cms=cms) as ayu:
        # 1. Base de datos, en orden inverso (primero referencias, luego fichas).
        for i in range(0, len(filas), 50):
            grupo = list(reversed(filas))[i:i + 50]
            res = ayu.llamar("restaurar", {"filas": grupo})
            for f, r in zip(grupo, res):
                if r["estado"] in ("restaurada", "ya_estaba"):
                    f["restaurada"] = datetime.now().isoformat(timespec="seconds")
                ident = ", ".join(f"{k}={v}" for k, v in f["id"].items()) if isinstance(f["id"], dict) else f["id"]
                t.resultados.append({"ruta": f"{f['t']} #{ident} ({f['c']})", "estado": "restaurada"
                                     if r["estado"] in ("restaurada", "ya_estaba") else "error",
                                     "motivo": r.get("motivo", "")})
                t.hechos += 1
            _guardar_registro(carpeta, registro)
        conflictos = [f for f in filas if not f.get("restaurada")]
        # 2. Archivos: devolver los retirados y quitar los .webp (si la base de datos ya no los usa).
        for a in archivos:
            try:
                if a.get("antiguo_retirado"):
                    origen.subir(carpeta / a["copia"], a["ruta"])
                if conflictos:
                    raise RuntimeError("Hay filas que no se pudieron restaurar: se conserva el .webp")
                if origen.info(a["destino"]) is not None:
                    origen.eliminar_creado(a["destino"])
                a["restaurada"] = datetime.now().isoformat(timespec="seconds")
                t.resultados.append({"ruta": a["destino"], "estado": "restaurada"})
            except Exception as e:  # noqa: BLE001
                t.resultados.append({"ruta": a["destino"], "estado": "error", "motivo": str(e)})
            t.hechos += 1
            _guardar_registro(carpeta, registro)
        ayu.llamar("cache")
    if not conflictos:
        t.resultados.extend(servidor.restaurar_htaccess(origen, registro, carpeta))
    for i in registro["imagenes"]:
        if i.get("estado") == "aplicada" and not conflictos:
            i["restaurada"] = datetime.now().isoformat(timespec="seconds")
    _guardar_registro(carpeta, registro)
    t.mensaje = f"{sum(1 for r in t.resultados if r['estado'] == 'restaurada')} elementos restaurados"
