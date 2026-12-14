"""Modo "Convertir a WebP y cambiar la web" para PrestaShop, Joomla y Drupal.

Convierte las imagenes que el contenido enlaza por su ruta (paginas CMS, descripciones,
sliders, banners, articulos...) y cambia esas rutas en la base de datos con el ayudante
generico (ayudante_bd.php). Las imagenes de catalogo de PrestaShop (img/p, img/c...) no van
por aqui: su URL la monta PrestaShop y se sirven en WebP con la regla del servidor (catalogo.py).

Simular: ensaya sin escribir. Aplicar: copia, sube los .webp, cambia referencias, vacia caches,
verifica en vivo y (opcional) retira los antiguos. Restaurar: wordpress.restaurar (es el mismo).
"""
import posixpath
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlencode

from . import config, imagenes, servidor
from .trabajos import _guardar_registro, _relativa, _rutas_cache, carpeta_lotes
from .wordpress import LOTE_PETICION, Ayudante, ErrorAyudante, _verificar, _webp

# Carpetas de PrestaShop cuyas imagenes monta el propio PrestaShop (no estan en el contenido).
CATALOGO_PS = ("img/p/", "img/c/", "img/m/", "img/su/", "img/st/", "img/l/", "img/os/", "img/s/",
               "img/genders/", "img/tmp/", "img/co/", "img/order_states/")


def es_catalogo_ps(rel):
    return rel.startswith(CATALOGO_PS)


def _rel(raiz, ruta):
    raiz = raiz.rstrip("/")
    return ruta[len(raiz) + 1:] if raiz and ruta.startswith(raiz + "/") else ruta.lstrip("/")


def _pares(cms, rel, rel_nueva):
    pares = [[rel, rel_nueva]]
    if cms == "joomla" and rel.startswith("images/"):
        # Joomla 4/5 guarda tambien "#joomlaImage://local-images/<ruta>?width=..." en sus campos de imagen.
        pares.append(["local-images/" + rel[7:], "local-images/" + rel_nueva[7:]])
    return pares


def paginas_de(cms, url, filas, limite=25):
    """URLs publicas a revisar a partir de las filas cambiadas (y siempre la portada)."""
    base = url.rstrip("/") + "/"
    vistas, salida = set(), [{"url": base, "titulo": "Portada"}]
    plantillas = {
        "prestashop": {"cms_lang": ("id_cms", "cms"), "product_lang": ("id_product", "product"),
                       "category_lang": ("id_category", "category"), "manufacturer_lang": ("id_manufacturer", "manufacturer"),
                       "supplier_lang": ("id_supplier", "supplier")},
    }
    for f in filas:
        tabla = f["t"]
        ident = f["id"] if isinstance(f["id"], dict) else {}
        enlace = None
        if cms == "prestashop":
            for sufijo, (campo, controlador) in plantillas["prestashop"].items():
                if tabla.endswith(sufijo) and campo in ident:
                    enlace = base + "index.php?" + urlencode({"controller": controlador, campo: ident[campo]})
        elif cms == "joomla" and tabla.endswith("_content") and "id" in ident:
            enlace = base + "index.php?" + urlencode({"option": "com_content", "view": "article", "id": ident["id"]})
        elif cms == "drupal" and "entity_id" in ident and "node" in tabla:
            enlace = base + f"node/{ident['entity_id']}"
        if enlace and enlace not in vistas:
            vistas.add(enlace)
            salida.append({"url": enlace, "titulo": f"{tabla} {ident}"})
    return salida[:limite]


def simular(t, origen, perfil, elementos, ajustes, deteccion):
    raiz = perfil.get("raiz") or ""
    url = (perfil.get("url") or "").strip()
    cms = deteccion["cms"]
    if cms not in ("prestashop", "joomla", "drupal"):
        raise ErrorAyudante("Este modo es para PrestaShop, Joomla o Drupal")
    if not url:
        raise ErrorAyudante("Falta la URL de la web en el proyecto (para hablar con el ayudante)")
    ajustes = dict(ajustes, ancho_max=0, alto_max=0)  # nunca se cambian medidas: el contenido las fija
    t.extra = {"ajustes": ajustes, "modo": "contenido", "cms": cms, "deteccion": deteccion}
    t.total = len(elementos)
    descartes, trabajo = [], []

    for el in elementos:
        if t.cancelar:
            return
        ruta = el["ruta"]
        rel = _rel(raiz, ruta)
        if cms == "prestashop" and es_catalogo_ps(rel):
            descartes.append({"ruta": ruta, "estado": "no_soportada",
                              "motivo": "Imagen de catalogo: va con la regla del servidor, no por aqui"})
            continue
        if not ruta.lower().endswith((".jpg", ".jpeg", ".png")):
            descartes.append({"ruta": ruta, "estado": "no_soportada", "motivo": "Solo JPG y PNG se convierten"})
            continue
        rel_nueva = posixpath.join(posixpath.dirname(rel), _webp(posixpath.basename(rel)))
        info = origen.info(ruta)
        if info is None:
            descartes.append({"ruta": ruta, "estado": "error", "motivo": "Ya no existe en el servidor"})
            continue
        original, _ = _rutas_cache(perfil["nombre"], ruta, "webp")
        origen.descargar(ruta, original)
        trabajo.append({"ruta": ruta, "rel": rel, "rel_nueva": rel_nueva, "destino": posixpath.join(posixpath.dirname(ruta), posixpath.basename(rel_nueva)),
                        "antes": info[0], "mtime": info[1]})
        t.mensaje = f"Descargando {len(trabajo)}/{t.total}"

    def convertir(res):
        try:
            if origen.info(res["destino"]) is not None:
                raise RuntimeError(f"Ya existe {posixpath.basename(res['destino'])} en el servidor: no se pisa")
            original, optimizada = _rutas_cache(perfil["nombre"], res["ruta"], "webp")
            info = imagenes.identificar(original)
            if info["fotogramas"] > 1:
                res.update(estado="no_soportada", motivo="Imagen animada")
                return res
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

    t.mensaje = "Subiendo el ayudante temporal y contando referencias"
    resumen, problemas, filas_todas = {}, [], []
    with Ayudante(origen, raiz, url, cms=cms) as ayu:
        t.extra["estado_web"] = ayu.llamar("estado")
        candidatos = [r for r in convertidos if r["estado"] == "mejora"]
        # Referencias solo por nombre (modulos que montan la ruta): esas imagenes no se tocan.
        sueltos = {}
        for i in range(0, len(candidatos), 100):
            for n in ayu.llamar("nombres", {"nombres": [posixpath.basename(r["rel"]) for r in candidatos[i:i + 100]]}):
                sueltos.setdefault(n["nombre"], []).append(f"{n['t']}.{n['c']}")
        for r in candidatos:
            donde = sueltos.get(posixpath.basename(r["rel"]))
            if donde:
                r.update(estado="no_soportada", motivo="Un modulo la usa solo por su nombre (" + ", ".join(donde[:3])
                         + "): convertirla romperia esa referencia")
        candidatos = [r for r in candidatos if r["estado"] == "mejora"]
        for i in range(0, len(candidatos), LOTE_PETICION):
            grupo = candidatos[i:i + LOTE_PETICION]
            ensayo = ayu.llamar("reemplazar", {"pares": [p for r in grupo for p in _pares(cms, r["rel"], r["rel_nueva"])],
                                               "ensayo": True})
            for clave, n in (ensayo.get("resumen") or {}).items():
                resumen[clave] = resumen.get(clave, 0) + n
            problemas += ensayo["problemas"]
            filas_todas += ensayo["filas"]
            for r in grupo:
                viejos = [p[0] for p in _pares(cms, r["rel"], r["rel_nueva"])]
                r["referencias"] = sum(1 for f in ensayo["filas"]
                                       if any(v in f["antes"] or v.replace("/", "\\/") in f["antes"] for v in viejos))
                if not r["referencias"]:
                    r.update(estado="no_soportada", motivo="No aparece en la base de datos: la usa el tema, "
                             "un archivo o nadie. No se convierte (no cambiaria nada en la web)")

    t.resultados.extend(convertidos + descartes)
    mejoran = [r for r in t.resultados if r.get("estado") == "mejora"]
    t.extra.update(mejoran=len(mejoran), bytes_antes=sum(r["antes"] for r in mejoran),
                   bytes_despues=sum(r["despues"] for r in mejoran), referencias=resumen,
                   problemas=problemas, paginas=paginas_de(cms, url, filas_todas))
    t.mensaje = f"Simulacion lista: {len(mejoran)} imagenes, {sum(resumen.values())} referencias"


def aplicar(t, origen, perfil, simulacion, rutas, retirar_antiguos=False):
    cms = simulacion.extra["cms"]
    elegidas = set(rutas)
    pendientes = [r for r in simulacion.resultados if r["ruta"] in elegidas and r.get("estado") == "mejora"]
    t.total = len(pendientes)
    lote = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + t.id[:4]
    carpeta = carpeta_lotes(perfil["nombre"]) / lote
    carpeta.mkdir(parents=True, exist_ok=True)
    registro = {"lote": lote, "perfil": perfil["nombre"], "fecha": datetime.now().isoformat(timespec="seconds"),
                "modo": "contenido", "cms": cms, "ajustes": simulacion.extra.get("ajustes"),
                "retirar_antiguos": retirar_antiguos, "archivos": [], "imagenes": [], "filas": [], "verificacion": []}
    t.extra = {"lote": lote}
    _guardar_registro(carpeta, registro)

    with Ayudante(origen, perfil.get("raiz") or "", perfil["url"], cms=cms) as ayu:
        ayu.llamar("estado")
        listas = []
        for r in pendientes:
            if t.cancelar:
                break
            img = {"ruta": r["ruta"], "antes": r["antes"], "despues": r["despues"]}
            try:
                actual = origen.info(r["ruta"])
                if actual is None or actual[0] != r["antes"] or actual[1] != r["mtime"]:
                    raise RuntimeError("Ha cambiado desde la simulacion: vuelve a simular")
                if origen.info(r["destino"]) is not None:
                    raise RuntimeError(f"Ya existe {posixpath.basename(r['destino'])}: no se pisa")
                original, optimizada = _rutas_cache(perfil["nombre"], r["ruta"], "webp")
                copia = carpeta / "originales" / _relativa(r["ruta"])
                copia.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, copia)
                origen.subir(optimizada, r["destino"])
                if origen.info(r["destino"])[0] != optimizada.stat().st_size:
                    raise RuntimeError("La subida del WebP no cuadra")
                registro["archivos"].append({"ruta": r["ruta"], "destino": r["destino"], "accion": "creada",
                                             "imagen": r["ruta"], "antes": r["antes"], "despues": r["despues"],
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
        raiz = perfil.get("raiz") or ""
        base = perfil["url"].rstrip("/") + "/"
        def destinos_de(r):
            return [r["destino"]]
        ok, comprobacion = servidor.asegurar_servidos(origen, raiz, lambda d: base + _rel(raiz, d),
                                                      [r["destino"] for r in listas], carpeta, registro)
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

        t.mensaje = "Cambiando las referencias en la base de datos"
        pares_total = []
        for i in range(0, len(listas), LOTE_PETICION):
            grupo = listas[i:i + LOTE_PETICION]
            pares = [p for r in grupo for p in _pares(cms, r["rel"], r["rel_nueva"])]
            res = ayu.llamar("reemplazar", {"pares": pares})
            registro["filas"] += [dict(f, paso="reemplazar") for f in res["filas"]]
            registro.setdefault("problemas", []).extend(res["problemas"])
            pares_total += pares
            for r in grupo:
                next(i for i in registro["imagenes"] if i["ruta"] == r["ruta"])["estado"] = "aplicada"
            _guardar_registro(carpeta, registro)
            t.hechos += len(grupo) / 2

        t.mensaje = "Vaciando caches y verificando la web"
        registro["caches"] = ayu.llamar("cache")
        paginas = paginas_de(cms, perfil["url"], registro["filas"])
        registro["verificacion"] = _verificar(paginas, pares_total)
        _guardar_registro(carpeta, registro)

    if retirar_antiguos:
        if registro["verificacion"] and all(v["ok"] for v in registro["verificacion"]):
            aplicadas = {i["ruta"] for i in registro["imagenes"] if i["estado"] == "aplicada"}
            for a in registro["archivos"]:
                if a["imagen"] in aplicadas and origen.info(a["ruta"]) is not None:
                    origen.eliminar_creado(a["ruta"])
                    a["antiguo_retirado"] = True
        else:
            registro["aviso"] = "La verificacion encontro restos: los archivos antiguos se conservan"
    _guardar_registro(carpeta, registro)

    ok = [i for i in registro["imagenes"] if i["estado"] == "aplicada"]
    t.resultados.extend(registro["imagenes"])
    t.extra.update(aplicadas=len(ok), referencias=len(registro["filas"]),
                   verificacion=registro["verificacion"], aviso=registro.get("aviso"))
    t.hechos = t.total
    t.mensaje = f"Lote {lote}: {len(ok)} imagenes convertidas"
