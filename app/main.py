"""API y servidor de la interfaz. Arranque: python -m app (o docker compose up)."""
import json
import posixpath
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import catalogo, config, conexion, contenido, detectar, estatica, imagenes, trabajos, wordpress

config.preparar_carpetas()
app = FastAPI(title="Optimizador de imagenes · acceseo", version=config.VERSION)
gestor = trabajos.Gestor()
sesiones = {}  # perfil -> Origen abierto (las contrasenas nunca se guardan en disco)
detecciones = {}  # perfil -> CMS detectado al conectar


# --- perfiles -------------------------------------------------------------------

def leer_perfiles():
    if not config.PERFILES.exists():
        return []
    return json.loads(config.PERFILES.read_text(encoding="utf-8"))


def perfil(nombre):
    for p in leer_perfiles():
        if p["nombre"] == nombre:
            return p
    raise HTTPException(404, f"No existe el perfil {nombre}")


class Perfil(BaseModel):
    nombre: str
    tipo: str = "sftp"  # sftp | ftp | local
    host: str = ""
    puerto: Optional[int] = None
    usuario: str = ""
    clave: str = ""  # ruta a la clave privada (opcional, SSH)
    tls: str = "explicito"  # FTP: explicito | no
    raiz: str = ""
    url: str = ""  # URL publica de la web (modos que cambian la web)
    cms: str = ""  # vacio = detectar solo; o wordpress | prestashop | joomla | drupal | estatica


@app.get("/api/sistema")
def sistema():
    return {"version": config.VERSION, "imagemagick": imagenes.version(), "pngquant": imagenes.tiene_pngquant(), "datos": str(config.DATOS),
            "atajos": config.ATAJOS, "ssh_hosts": conexion.hosts_ssh_config()}


@app.get("/api/perfiles")
def get_perfiles():
    return [dict(p, conectado=p["nombre"] in sesiones) for p in leer_perfiles()]


@app.post("/api/perfiles")
def guardar_perfil(p: Perfil):
    if not p.nombre.strip():
        raise HTTPException(400, "El perfil necesita nombre")
    if p.tipo not in ("sftp", "ftp", "local"):
        raise HTTPException(400, "Tipo de conexion no valido")
    if p.tipo in ("sftp", "ftp") and not p.host.strip():
        raise HTTPException(400, "Falta el servidor (host o alias de ~/.ssh/config)")
    lista = [x for x in leer_perfiles() if x["nombre"] != p.nombre]
    lista.append(p.model_dump())
    config.PERFILES.write_text(json.dumps(sorted(lista, key=lambda x: x["nombre"]), indent=1, ensure_ascii=False))
    return {"ok": True}


@app.delete("/api/perfiles/{nombre}")
def borrar_perfil(nombre: str):
    desconectar(nombre)
    lista = [x for x in leer_perfiles() if x["nombre"] != nombre]
    config.PERFILES.write_text(json.dumps(lista, indent=1, ensure_ascii=False))
    return {"ok": True}


# --- conexion -------------------------------------------------------------------

class Conectar(BaseModel):
    perfil: str
    contrasena: Optional[str] = None


@app.post("/api/conectar")
def conectar(c: Conectar):
    p = perfil(c.perfil)
    desconectar(c.perfil)
    try:
        sesiones[c.perfil] = conexion.abrir(p, c.contrasena)
    except conexion.HostDesconocido as e:
        return {"ok": False, "host_desconocido": {"host": e.host, "puerto": e.puerto, "tipo": e.tipo,
                                                   "huella": e.huella, "protocolo": e.protocolo}}
    except conexion.ErrorConexion as e:
        raise HTTPException(400, str(e))
    cms = deteccion_de(c.perfil, refrescar=True)
    return {"ok": True, "cms": cms, "restos_quitados": _quitar_restos(c.perfil, cms)}


def _quitar_restos(nombre, cms):
    """Quita ayudantes que se quedaron en el servidor por un corte anterior (nunca otra cosa)."""
    raiz = perfil(nombre).get("raiz") or ""
    if not raiz or cms.get("cms") not in ("wordpress", "prestashop", "joomla", "drupal"):
        return []
    try:
        return wordpress.quitar_restos(origen_de(nombre), raiz, cms["cms"])
    except Exception:  # noqa: BLE001
        return []


def deteccion_de(nombre, refrescar=False):
    if refrescar or nombre not in detecciones:
        p = perfil(nombre)
        try:
            detecciones[nombre] = detectar.detectar(origen_de(nombre), p.get("raiz") or "", p.get("cms") or None)
        except Exception as e:  # noqa: BLE001
            detecciones[nombre] = {"cms": "desconocido", "detectado": "desconocido", "nombre": "No se pudo detectar",
                                   "version": "", "modos": detectar.MODOS["desconocido"], "error": str(e)}
    return detecciones[nombre]


@app.get("/api/cms/{nombre}")
def api_cms(nombre: str):
    cms = deteccion_de(nombre, refrescar=True)
    return dict(cms, restos_quitados=_quitar_restos(nombre, cms))


class Confiar(BaseModel):
    host: str
    puerto: int = 22
    tipo: str
    huella: str
    protocolo: str = "ssh"


@app.post("/api/confiar")
def confiar(c: Confiar):
    try:
        if c.protocolo == "ftp":
            from .conexion_ftp import confiar_certificado
            confiar_certificado(c.host, c.puerto, c.huella)
        else:
            conexion.confiar_huella(c.host, c.puerto, c.tipo, c.huella)
    except conexion.ErrorConexion as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/desconectar/{nombre}")
def desconectar(nombre: str):
    detecciones.pop(nombre, None)
    origen = sesiones.pop(nombre, None)
    if origen:
        origen.cerrar()
    return {"ok": True}


def origen_de(nombre):
    if nombre not in sesiones:
        raise HTTPException(409, "Conecta primero el perfil")
    return sesiones[nombre]


# --- trabajos -------------------------------------------------------------------

class Listar(BaseModel):
    perfil: str
    raiz: str


class Elemento(BaseModel):
    ruta: str
    tamano: Optional[int] = None
    mtime: Optional[int] = None


class Ajustes(BaseModel):
    modo: str = "mismo"  # mismo | webp | wordpress | contenido | estatica
    calidad: int = 82
    ancho_max: int = 0
    alto_max: int = 0
    quitar_metadatos: bool = True
    progresivo: bool = True
    png_perdida: bool = False


class Simular(BaseModel):
    perfil: str
    raiz: str
    elementos: List[Elemento]
    ajustes: Ajustes


class Aplicar(BaseModel):
    perfil: str
    simulacion: str
    rutas: List[str]
    retirar_antiguos: bool = False


class Restaurar(BaseModel):
    perfil: str
    lote: str
    rutas: Optional[List[str]] = None
    forzar: bool = False


def _dentro(raiz, ruta):
    try:
        conexion.normalizar_ruta(raiz, ruta)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/listar")
def api_listar(b: Listar):
    o = origen_de(b.perfil)
    return gestor.lanzar("listar", b.perfil, trabajos.listar, o, b.raiz).resumen(False)


@app.post("/api/simular")
def api_simular(b: Simular):
    o = origen_de(b.perfil)
    if not b.elementos:
        raise HTTPException(400, "No hay imagenes seleccionadas")
    if not 30 <= b.ajustes.calidad <= 100:
        raise HTTPException(400, "La calidad va de 30 a 100")
    for el in b.elementos:
        _dentro(b.raiz, el.ruta)
    elementos = [e.model_dump() for e in b.elementos]
    if b.ajustes.modo not in deteccion_de(b.perfil)["modos"]:
        raise HTTPException(400, "Ese modo no sirve para esta web (mira el CMS detectado)")
    if b.ajustes.modo == "wordpress":
        return gestor.lanzar("simular", b.perfil, wordpress.simular, o, perfil(b.perfil), elementos,
                             b.ajustes.model_dump()).resumen(False)
    if b.ajustes.modo == "contenido":
        return gestor.lanzar("simular", b.perfil, contenido.simular, o, perfil(b.perfil), elementos,
                             b.ajustes.model_dump(), deteccion_de(b.perfil)).resumen(False)
    if b.ajustes.modo == "estatica":
        return gestor.lanzar("simular", b.perfil, estatica.simular, o, perfil(b.perfil), elementos,
                             b.ajustes.model_dump()).resumen(False)
    return gestor.lanzar("simular", b.perfil, trabajos.simular, o, b.perfil, elementos,
                         b.ajustes.model_dump()).resumen(False)


@app.post("/api/aplicar")
def api_aplicar(b: Aplicar):
    o = origen_de(b.perfil)
    sim = gestor.trabajos.get(b.simulacion)
    if not sim or sim.tipo != "simular" or sim.estado != "terminado" or sim.perfil != b.perfil:
        raise HTTPException(400, "Simulacion no valida o sin terminar: vuelve a simular")
    modulos = {"wordpress": wordpress, "contenido": contenido, "estatica": estatica}
    if sim.extra.get("modo") in modulos:
        return gestor.lanzar("aplicar", b.perfil, modulos[sim.extra["modo"]].aplicar, o, perfil(b.perfil), sim,
                             b.rutas, b.retirar_antiguos).resumen(False)
    return gestor.lanzar("aplicar", b.perfil, trabajos.aplicar, o, b.perfil, sim, b.rutas).resumen(False)


@app.get("/api/carpetas")
def api_carpetas(perfil: str, ruta: str = ""):
    """Explorador: subcarpetas de `ruta` (o de la carpeta de inicio) y si ahi hay un CMS."""
    o = origen_de(perfil)
    ruta = ruta or o.inicio()
    try:
        hijos = o.carpetas(ruta)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"No se puede abrir {ruta}: {e}")
    base = ruta.rstrip("/")
    cms = None
    for marca, nombre in detectar.MARCAS.items():
        if (marca.split("/")[0] in hijos or "/" not in marca) and o.info(f"{base}/{marca}") is not None:
            cms = detectar.NOMBRES[nombre]
            break
    padre = posixpath.dirname(base) if base not in ("", "/") else None
    return {"ruta": base or "/", "padre": padre or ("/" if padre == "" else padre), "cms": cms,
            "carpetas": [{"nombre": h, "ruta": f"{base}/{h}"} for h in hijos if not h.startswith(".")]}


class Buscar(BaseModel):
    perfil: str
    desde: str = ""


@app.post("/api/buscar_web")
def api_buscar_web(b: Buscar):
    o = origen_de(b.perfil)

    def buscar(t, origen, desde):
        def avance(c):
            t.mensaje = f"Mirando {c}"
        t.resultados.extend(detectar.buscar_webs(origen, desde or origen.inicio(), al_avanzar=avance))
        t.mensaje = f"{len(t.resultados)} webs encontradas"
    return gestor.lanzar("buscar", b.perfil, buscar, o, b.desde).resumen(False)


class Diagnostico(BaseModel):
    perfil: str


@app.post("/api/diagnostico")
def api_diagnostico(b: Diagnostico):
    """Permisos y escritura en las carpetas que usa cada modo (sube un .txt de prueba y lo borra)."""
    o = origen_de(b.perfil)
    p = perfil(b.perfil)
    raiz = (p.get("raiz") or "").rstrip("/")
    cms = deteccion_de(b.perfil)["cms"]
    rel = {"wordpress": ["", "wp-content", "wp-content/mu-plugins", "wp-content/uploads"],
           "prestashop": ["", "img", "img/cms"], "joomla": ["", "images"], "drupal": ["", "sites/default/files"]}
    carpetas = [(raiz + "/" + r).rstrip("/") or "/" for r in rel.get(cms, [""])]
    return {"cms": cms, "carpetas": o.diagnostico(carpetas)}


class Regla(BaseModel):
    perfil: str


@app.post("/api/regla/simular")
def api_regla_simular(b: Regla):
    o = origen_de(b.perfil)
    return gestor.lanzar("regla", b.perfil, catalogo.simular_regla, o, perfil(b.perfil),
                         deteccion_de(b.perfil)).resumen(False)


@app.post("/api/regla/activar")
def api_regla_activar(b: Regla):
    o = origen_de(b.perfil)
    if deteccion_de(b.perfil)["cms"] != "prestashop":
        raise HTTPException(400, "La regla del catalogo es para PrestaShop")
    return gestor.lanzar("regla", b.perfil, catalogo.activar_regla, o, perfil(b.perfil)).resumen(False)


@app.get("/api/lotes/{nombre}")
def api_lotes(nombre: str):
    return trabajos.lotes(nombre)


@app.post("/api/restaurar")
def api_restaurar(b: Restaurar):
    o = origen_de(b.perfil)
    return gestor.lanzar("restaurar", b.perfil, trabajos.restaurar, o, perfil(b.perfil), b.lote,
                         b.rutas, b.forzar).resumen(False)


@app.get("/api/trabajos/{tid}")
def api_trabajo(tid: str, desde: int = 0):
    t = gestor.trabajos.get(tid)
    if not t:
        raise HTTPException(404, "Trabajo no encontrado")
    d = t.resumen(False)
    d["resultados"] = t.resultados[desde:]
    return d


@app.post("/api/trabajos/{tid}/cancelar")
def api_cancelar(tid: str):
    t = gestor.trabajos.get(tid)
    if t:
        t.cancelar = True
    return {"ok": True}


@app.get("/api/vista")
def vista(simulacion: str, ruta: str, cual: str = "original"):
    """Vista previa desde la cache local: nunca pide nada al servidor."""
    sim = gestor.trabajos.get(simulacion)
    if not sim or not any(r["ruta"] == ruta for r in sim.resultados):
        raise HTTPException(404, "No esta en la simulacion")
    modo = sim.extra.get("ajustes", {}).get("modo", "mismo")
    fmt = "webp" if modo in ("webp", "wordpress", "contenido", "estatica") else trabajos.formato_de(ruta)
    original, optimizada = trabajos._rutas_cache(sim.perfil, ruta, fmt)
    archivo = optimizada if cual == "optimizada" else original
    if not archivo.exists():
        raise HTTPException(404, "Sin vista previa")
    tipos = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif"}
    return FileResponse(archivo, media_type=tipos.get(archivo.suffix.lower().lstrip("."), "application/octet-stream"),
                        headers={"Cache-Control": "no-store"})


ESTATICOS = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=ESTATICOS, html=True), name="static")
