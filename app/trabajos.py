"""Trabajos en segundo plano: listar, simular, aplicar y restaurar.

Flujo seguro:
1. listar    -> solo lectura.
2. simular   -> descarga a la cache local y optimiza en local. No sube nada.
3. aplicar   -> por cada imagen: comprueba que no ha cambiado en el servidor, guarda copia
               del original, sube la optimizada (temporal + renombrado) y verifica el tamano.
4. restaurar -> devuelve los originales de un lote (o retira los .webp que creo).
"""
import json
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import config, imagenes


def id_seguro(texto):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", texto).strip("_") or "perfil"


def _relativa(ruta):
    """Ruta remota convertida en ruta relativa segura para la cache local."""
    partes = [p for p in Path(ruta.replace("\\", "/")).parts if p not in ("/", "..", ".")]
    return Path(*partes)


def formato_de(ruta):
    ext = Path(ruta).suffix.lower().lstrip(".")
    return "jpg" if ext == "jpeg" else ext


class Trabajo:
    def __init__(self, tipo, perfil):
        self.id = uuid.uuid4().hex[:12]
        self.tipo, self.perfil = tipo, perfil
        self.estado, self.mensaje, self.error = "en_curso", "", None
        self.total, self.hechos = 0, 0
        self.resultados, self.extra = [], {}
        self.cancelar = False
        self.inicio, self.fin = time.time(), None

    def resumen(self, con_resultados=True):
        d = {k: getattr(self, k) for k in ("id", "tipo", "perfil", "estado", "mensaje", "error",
                                            "total", "hechos", "inicio", "fin")}
        d["extra"] = self.extra
        if con_resultados:
            d["resultados"] = self.resultados
        return d


class Gestor:
    def __init__(self):
        self.trabajos = {}
        self._cerrojos = {}
        self._lock = threading.Lock()

    def cerrojo(self, perfil):
        with self._lock:
            return self._cerrojos.setdefault(perfil, threading.Lock())

    def lanzar(self, tipo, perfil, funcion, *args):
        t = Trabajo(tipo, perfil)
        self.trabajos[t.id] = t

        def ejecutar():
            try:
                with self.cerrojo(perfil):
                    funcion(t, *args)
                if t.estado == "en_curso":
                    t.estado = "cancelado" if t.cancelar else "terminado"
            except Exception as e:  # noqa: BLE001
                t.estado, t.error = "error", str(e)
            finally:
                t.fin = time.time()

        threading.Thread(target=ejecutar, daemon=True).start()
        return t


# --- operaciones ------------------------------------------------------------------

def listar(t, origen, raiz):
    def avance(n):
        t.mensaje = f"{n} imagenes encontradas..."
    for item in origen.listar(raiz, avance):
        if t.cancelar:
            break
        item["formato"] = formato_de(item["ruta"])
        t.resultados.append(item)
    t.resultados.sort(key=lambda x: -x["tamano"])
    t.total = t.hechos = len(t.resultados)
    t.extra = {"raiz": raiz, "bytes": sum(x["tamano"] for x in t.resultados)}
    t.mensaje = f"{len(t.resultados)} imagenes"


def _rutas_cache(perfil, ruta, formato_salida):
    base = config.CACHE / id_seguro(perfil)
    rel = _relativa(ruta)
    original = base / "original" / rel
    optimizada = base / "optimizada" / rel
    if formato_salida == "webp" and rel.suffix.lower() != ".webp":
        optimizada = optimizada.with_suffix(rel.suffix + ".webp")
    return original, optimizada


def destino_remoto(ruta, modo):
    """En modo webp, la version nueva va junto al original: foto.jpg -> foto.webp."""
    if modo == "webp" and not ruta.lower().endswith(".webp"):
        return ruta[: -len(Path(ruta).suffix)] + ".webp"
    return ruta


def simular(t, origen, perfil, elementos, ajustes):
    """elementos: [{ruta, tamano, mtime}] del listado."""
    modo = ajustes.get("modo", "mismo")
    t.total = len(elementos)
    t.extra = {"ajustes": ajustes}

    # 1. Descarga secuencial (una sola conexion SFTP).
    descargados = []
    for el in elementos:
        if t.cancelar:
            return
        ruta = el["ruta"]
        formato = formato_de(ruta)
        salida_fmt = "webp" if modo == "webp" else formato
        original, optimizada = _rutas_cache(perfil, ruta, salida_fmt)
        res = {"ruta": ruta, "antes": el.get("tamano"), "mtime": el.get("mtime"),
               "destino": destino_remoto(ruta, modo)}
        if not ruta.lower().endswith(config.OPTIMIZABLES):
            res.update(estado="no_soportada", motivo="Formato no optimizable (GIF)")
            t.resultados.append(res)
            t.hechos += 1
            continue
        try:
            info = origen.info(ruta)
            if info is None:
                raise RuntimeError("Ya no existe en el servidor")
            res["antes"], res["mtime"] = info
            origen.descargar(ruta, original)  # siempre fresca: la cache no decide nada
            descargados.append((res, original, optimizada, salida_fmt))
        except Exception as e:  # noqa: BLE001
            res.update(estado="error", motivo=str(e))
            t.resultados.append(res)
            t.hechos += 1
        t.mensaje = f"Descargando {len(descargados)}/{t.total}"

    # 2. Optimizacion en paralelo (solo en local).
    def procesar(args):
        res, original, optimizada, salida_fmt = args
        if t.cancelar:
            return res
        try:
            info = imagenes.identificar(original)
            res.update(ancho=info["ancho"], alto=info["alto"])
            if info["fotogramas"] > 1:
                res.update(estado="no_soportada", motivo="Imagen animada")
                return res
            imagenes.optimizar(original, optimizada, ajustes, salida_fmt)
            nueva = imagenes.identificar(optimizada)
            despues = optimizada.stat().st_size
            res.update(despues=despues, ancho_nuevo=nueva["ancho"], alto_nuevo=nueva["alto"])
            ahorro = 1 - despues / res["antes"] if res["antes"] else 0
            res["ahorro"] = round(ahorro, 4)
            res["estado"] = "mejora" if ahorro >= config.AHORRO_MINIMO else "sin_mejora"
            if res["estado"] == "sin_mejora":
                res["motivo"] = "Ya estaba optimizada"
        except Exception as e:  # noqa: BLE001
            res.update(estado="error", motivo=str(e))
        return res

    with ThreadPoolExecutor(max_workers=config.HILOS_OPTIMIZACION) as pool:
        for res in pool.map(procesar, descargados):
            t.resultados.append(res)
            t.hechos += 1
            t.mensaje = f"Optimizando {t.hechos}/{t.total}"

    antes = sum(r["antes"] for r in t.resultados if r.get("estado") == "mejora")
    despues = sum(r["despues"] for r in t.resultados if r.get("estado") == "mejora")
    t.extra.update(mejoran=sum(1 for r in t.resultados if r.get("estado") == "mejora"),
                   bytes_antes=antes, bytes_despues=despues)
    t.mensaje = f"Simulacion lista: {t.extra['mejoran']} imagenes mejoran"


# --- lotes (copias y registro) ------------------------------------------------------

def carpeta_lotes(perfil):
    return config.COPIAS / id_seguro(perfil)


def _guardar_registro(carpeta, registro):
    tmp = carpeta / "registro.json.tmp"
    tmp.write_text(json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(carpeta / "registro.json")


def aplicar(t, origen, perfil, simulacion, rutas):
    modo = simulacion.extra.get("ajustes", {}).get("modo", "mismo")
    elegidas = set(rutas)
    pendientes = [r for r in simulacion.resultados if r["ruta"] in elegidas and r.get("estado") == "mejora"]
    t.total = len(pendientes)

    lote = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + t.id[:4]
    carpeta = carpeta_lotes(perfil) / lote
    carpeta.mkdir(parents=True, exist_ok=True)
    registro = {"lote": lote, "perfil": perfil, "fecha": datetime.now().isoformat(timespec="seconds"),
                "modo": modo, "ajustes": simulacion.extra.get("ajustes"), "archivos": []}
    t.extra = {"lote": lote}

    for r in pendientes:
        if t.cancelar:
            break
        ruta = r["ruta"]
        salida_fmt = "webp" if modo == "webp" else formato_de(ruta)
        original, optimizada = _rutas_cache(perfil, ruta, salida_fmt)
        destino = r["destino"]
        res = {"ruta": ruta, "destino": destino, "antes": r["antes"], "despues": r["despues"]}
        try:
            actual = origen.info(ruta)
            if actual is None or actual[0] != r["antes"] or actual[1] != r["mtime"]:
                raise RuntimeError("Ha cambiado en el servidor desde la simulacion: vuelve a simular")
            if not original.exists() or original.stat().st_size != r["antes"]:
                raise RuntimeError("La copia local del original no cuadra: vuelve a simular")
            if modo == "webp" and destino != ruta:
                if origen.info(destino) is not None:
                    raise RuntimeError(f"Ya existe {Path(destino).name}: no se sobrescribe")
                accion = "creada"
            else:
                accion = "reemplazada"
            copia = carpeta / "originales" / _relativa(ruta)
            copia.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, copia)
            if copia.stat().st_size != r["antes"]:
                raise RuntimeError("No se pudo guardar la copia de seguridad")
            origen.subir(optimizada, destino)
            subida = origen.info(destino)
            if subida is None or subida[0] != optimizada.stat().st_size:
                raise RuntimeError("La comprobacion tras subir no cuadra: revisa esta imagen")
            res.update(estado="aplicada", accion=accion, copia=str(copia.relative_to(carpeta)),
                       mtime_nuevo=subida[1])
        except Exception as e:  # noqa: BLE001
            res.update(estado="error", motivo=str(e))
        registro["archivos"].append(res)
        _guardar_registro(carpeta, registro)
        t.resultados.append(res)
        t.hechos += 1
        t.mensaje = f"Aplicando {t.hechos}/{t.total}"

    ok = [x for x in t.resultados if x["estado"] == "aplicada"]
    t.extra.update(aplicadas=len(ok), ahorro=sum(x["antes"] - x["despues"] for x in ok if x["accion"] == "reemplazada"))
    registro["resumen"] = t.extra
    _guardar_registro(carpeta, registro)
    t.mensaje = f"Lote {lote}: {len(ok)} aplicadas"


def lotes(perfil):
    salida = []
    base = carpeta_lotes(perfil)
    if not base.exists():
        return salida
    for carpeta in sorted(base.iterdir(), reverse=True):
        f = carpeta / "registro.json"
        if f.exists():
            reg = json.loads(f.read_text(encoding="utf-8"))
            if reg.get("modo") == "regla":
                salida.append({"lote": reg["lote"], "fecha": reg["fecha"], "modo": "regla",
                               "aplicadas": len(reg.get("archivos", [])),
                               "restauradas": sum(1 for a in reg.get("archivos", []) if a.get("restaurada")),
                               "ahorro": 0, "verificacion": reg.get("verificacion", []), "aviso": reg.get("aviso"),
                               "archivos": reg.get("archivos", [])})
                continue
            if reg.get("modo") in ("wordpress", "contenido", "estatica"):
                imgs = reg.get("imagenes", [])
                hechas = [i for i in imgs if i.get("estado") == "aplicada"]
                referencias = (sum(sum(x["cuenta"].values()) for x in reg.get("textos", [])) if reg["modo"] == "estatica"
                               else sum(1 for x in reg.get("filas", []) if x.get("paso") == "reemplazar"))
                salida.append({
                    "lote": reg["lote"], "fecha": reg["fecha"], "modo": reg["modo"], "cms": reg.get("cms", "wordpress"),
                    "aplicadas": len(hechas), "restauradas": sum(1 for i in hechas if i.get("restaurada")),
                    "ahorro": sum(i["antes"] - i["despues"] for i in hechas if not i.get("restaurada")),
                    "referencias": referencias,
                    "verificacion": reg.get("verificacion", []), "aviso": reg.get("aviso"),
                    "archivos": [dict(i, destino=i["ruta"]) for i in imgs],
                })
                continue
            archivos = reg.get("archivos", [])
            salida.append({
                "lote": reg["lote"], "fecha": reg["fecha"], "modo": reg.get("modo"),
                "aplicadas": sum(1 for a in archivos if a.get("estado") == "aplicada"),
                "restauradas": sum(1 for a in archivos if a.get("restaurada")),
                "ahorro": sum(a["antes"] - a["despues"] for a in archivos
                              if a.get("estado") == "aplicada" and a.get("accion") == "reemplazada"
                              and not a.get("restaurada")),
                "archivos": archivos,
            })
    return salida


def restaurar(t, origen, perfil_dict, lote, rutas=None, forzar=False):
    perfil = perfil_dict["nombre"]
    carpeta = carpeta_lotes(perfil) / id_seguro(lote)
    registro = json.loads((carpeta / "registro.json").read_text(encoding="utf-8"))
    if registro.get("modo") in ("wordpress", "contenido"):
        from . import wordpress
        return wordpress.restaurar(t, origen, perfil_dict, lote, registro, carpeta)
    if registro.get("modo") == "estatica":
        from . import estatica
        return estatica.restaurar(t, origen, perfil_dict, lote, registro, carpeta)
    if registro.get("modo") == "regla":
        from . import catalogo
        return catalogo.restaurar(t, origen, perfil_dict, lote, registro, carpeta)
    candidatos = [a for a in registro["archivos"] if a.get("estado") == "aplicada" and not a.get("restaurada")
                  and (rutas is None or a["ruta"] in rutas)]
    t.total = len(candidatos)
    t.extra = {"lote": lote}
    for a in candidatos:
        if t.cancelar:
            break
        res = {"ruta": a["ruta"], "destino": a["destino"]}
        try:
            actual = origen.info(a["destino"])
            if actual is None:
                raise RuntimeError("Ya no existe en el servidor")
            if actual[0] != a["despues"] and not forzar:
                raise RuntimeError("Alguien la ha cambiado despues de optimizarla: no se toca (usa forzar)")
            if a["accion"] == "creada":
                origen.eliminar_creado(a["destino"])
                res["accion"] = "retirada la version creada"
            else:
                copia = carpeta / a["copia"]
                origen.subir(copia, a["ruta"])
                if origen.info(a["ruta"])[0] != copia.stat().st_size:
                    raise RuntimeError("La comprobacion tras restaurar no cuadra")
                res["accion"] = "original devuelto"
            a["restaurada"] = datetime.now().isoformat(timespec="seconds")
            res["estado"] = "restaurada"
        except Exception as e:  # noqa: BLE001
            res.update(estado="error", motivo=str(e))
        _guardar_registro(carpeta, registro)
        t.resultados.append(res)
        t.hechos += 1
        t.mensaje = f"Restaurando {t.hechos}/{t.total}"
    t.mensaje = f"{sum(1 for r in t.resultados if r['estado'] == 'restaurada')} restauradas"
