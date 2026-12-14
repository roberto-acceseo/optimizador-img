"""Catalogo de PrestaShop (img/p, img/c, img/m...): servir el WebP sin cambiar ninguna URL.

PrestaShop monta la URL de las fotos de producto con ".jpg" fijo en su codigo. Por eso aqui no se
cambian referencias: se crea "foto.webp" junto a "foto.jpg" (modo "Crear copia WebP al lado") y una
regla del .htaccess entrega el WebP a los navegadores que lo aceptan, con la misma URL.

- simular_regla: dice si el servidor es Apache, si la regla ya esta, cuantas copias WebP hay y
  muestra el bloque y donde iria. No sube nada.
- activar_regla: copia del .htaccess, inserta el bloque antes del bloque de PrestaShop
  (PrestaShop conserva lo que hay fuera de "~~start~~ ... ~~end~~" al regenerarlo), comprueba en
  vivo (portada 200 y una foto servida como image/webp) y, si algo falla, deja el .htaccess como estaba.
- restaurar: devuelve el .htaccess original (o quita solo el bloque si alguien lo cambio despues).
"""
import hashlib
import posixpath
import re
import urllib.error
import urllib.request
from datetime import datetime

from . import config, servidor
from .trabajos import _guardar_registro, carpeta_lotes

INICIO = "# BEGIN acceseo-webp (Optimizador de imagenes)"
FIN = "# END acceseo-webp"
BLOQUE = f"""{INICIO}
# Entrega foto.webp en lugar de foto.jpg/.png a los navegadores que aceptan WebP, si existe.
# La URL no cambia. Para quitarlo, borra desde BEGIN hasta END.
<IfModule mod_rewrite.c>
RewriteEngine On
RewriteCond %{{HTTP_ACCEPT}} image/webp
RewriteCond %{{REQUEST_FILENAME}} ^(.+)\\.(jpe?g|png)$
RewriteCond %1.webp -f
RewriteRule ^(img/.+)\\.(jpe?g|png)$ $1.webp [T=image/webp,E=acc_webp:1,L]
</IfModule>
<IfModule mod_headers.c>
Header append Vary Accept env=acc_webp
Header append Vary Accept env=REDIRECT_acc_webp
</IfModule>
<IfModule mod_mime.c>
AddType image/webp .webp
</IfModule>
{FIN}
"""
CARPETAS = ("img/p", "img/c", "img/m", "img/su", "img/st")


def _sha(datos):
    return hashlib.sha256(datos).hexdigest()


def _pedir(url, webp=True, metodo="GET"):
    cab = {"User-Agent": "acceseo-optimizador/" + config.VERSION, "Cache-Control": "no-cache",
           "Accept": "image/avif,image/webp,image/*,*/*;q=0.8" if webp else "image/jpeg,image/png,*/*;q=0.5"}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=cab, method=metodo), timeout=30) as r:
            return r.status, r.headers.get("Content-Type", ""), r.headers.get("Server", ""), r.headers.get("Vary", "")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.headers.get("Server", ""), ""


def quitar_bloque(texto):
    return re.sub(r"\n?" + re.escape(INICIO) + r".*?" + re.escape(FIN) + r"\n?", "\n", texto, flags=re.S).lstrip("\n")


def con_bloque(texto):
    texto = quitar_bloque(texto)
    marca = "# ~~start~~"
    if marca in texto:
        i = texto.index(marca)
        return texto[:i] + BLOQUE + "\n" + texto[i:]
    return BLOQUE + "\n" + texto


def _ruta_htaccess(perfil):
    return posixpath.join((perfil.get("raiz") or "").rstrip("/") or "/", ".htaccess")


def _muestras(origen, perfil, maximo=400):
    """Copias .webp de catalogo que tienen su .jpg/.png al lado (para contar y para la prueba en vivo)."""
    raiz = (perfil.get("raiz") or "").rstrip("/")
    pares = []
    for carpeta in CARPETAS:
        ruta = posixpath.join(raiz, carpeta)
        try:
            todas = {x["ruta"] for x in origen.listar(ruta, extensiones=(".webp", ".jpg", ".jpeg", ".png"))}
        except Exception:  # noqa: BLE001  (la carpeta no existe)
            continue
        for r in sorted(todas):
            if r.endswith(".webp"):
                for ext in (".jpg", ".jpeg", ".png"):
                    if r[:-5] + ext in todas:
                        pares.append(r[:-5] + ext)
                        break
            if len(pares) >= maximo:
                return pares
    return pares


def simular_regla(t, origen, perfil, deteccion):
    url = (perfil.get("url") or "").rstrip("/") + "/"
    if not perfil.get("url"):
        raise RuntimeError("Falta la URL de la web en el proyecto")
    t.mensaje = "Leyendo el .htaccess y buscando las copias WebP del catalogo"
    ruta = _ruta_htaccess(perfil)
    existe = origen.info(ruta) is not None
    texto = origen.leer(ruta).decode("utf-8", errors="surrogateescape") if existe else ""
    muestras = _muestras(origen, perfil)
    estado, _, servidor, _ = _pedir(url, webp=False)
    raiz = (perfil.get("raiz") or "").rstrip("/")
    t.extra = {
        "modo": "regla", "cms": deteccion.get("cms"), "version": deteccion.get("version"),
        "webp_nativo": deteccion.get("webp_nativo"), "htaccess": ruta, "existe": existe,
        "ya_activa": INICIO in texto, "tiene_prestashop": "# ~~start~~" in texto,
        "servidor": servidor, "portada": estado, "copias_webp": len(muestras),
        "ejemplo": url + muestras[0][len(raiz) + 1:] if muestras else None,
        "bloque": BLOQUE, "posicion": "antes del bloque de PrestaShop (~~start~~)" if "# ~~start~~" in texto
        else "al principio del archivo",
    }
    avisos = []
    if "nginx" in servidor.lower():
        avisos.append("El servidor es Nginx: no lee el .htaccess. Pasa la regla para Nginx al tecnico (Documentacion).")
    if not muestras:
        avisos.append("No hay copias WebP en el catalogo. Primero crea las copias con el modo \"Crear copia WebP al lado\" "
                      "sobre img/p, img/c y img/m.")
    if deteccion.get("webp_nativo"):
        avisos.append("PrestaShop 8 puede generar WebP por si mismo: Parametros avanzados > Funciones nuevas y "
                      "experimentales > \"Multiple image formats\", despues Diseno > Ajustes de imagenes > WebP y "
                      "regenerar miniaturas. Es la opcion preferida si el tema la usa.")
    # PrestaShop 8: si el WebP nativo esta activo y si el tema lo usa (necesita el ayudante para leer la configuracion).
    if deteccion.get("cms") == "prestashop":
        from .wordpress import Ayudante
        with Ayudante(origen, perfil.get("raiz") or "", perfil["url"], cms="prestashop") as ayu:
            estado_ps = ayu.llamar("estado")
        conf = estado_ps.get("configuracion", {})
        formatos = conf.get("PS_IMAGE_FORMAT") or ""
        activo = bool(estado_ps.get("feature_flag_formatos")) and "webp" in formatos.split(",")
        tema = estado_ps.get("tema")
        tema_webp = None
        if tema:
            plantilla = posixpath.join(raiz or "/", "themes", tema, "templates/catalog/_partials/miniatures/product.tpl")
            if origen.info(plantilla) is not None:
                tema_webp = "sources.webp" in origen.leer(plantilla).decode("utf-8", errors="replace")
        t.extra.update(webp_nativo_activo=activo, formatos=formatos, tema=tema, tema_usa_webp=tema_webp,
                       feature_flag=estado_ps.get("feature_flag_formatos"))
        if deteccion.get("webp_nativo"):
            if activo and tema_webp:
                avisos.append("El WebP nativo de PrestaShop esta activo y el tema lo usa: no hace falta la regla.")
            elif activo and tema_webp is False:
                avisos.append(f"El WebP nativo esta activo, pero el tema \"{tema}\" no lo usa (no tiene <source> WebP). "
                              "La regla del servidor si funciona con este tema.")
    t.extra["avisos"] = avisos
    t.mensaje = "Revision lista" + (" (la regla ya esta activa)" if t.extra["ya_activa"] else "")


def activar_regla(t, origen, perfil):
    url = (perfil.get("url") or "").rstrip("/") + "/"
    ruta = _ruta_htaccess(perfil)
    raiz = (perfil.get("raiz") or "").rstrip("/")
    muestras = _muestras(origen, perfil, 5)
    if not muestras:
        raise RuntimeError("No hay copias WebP en el catalogo: crealas primero")
    lote = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + t.id[:4]
    carpeta = carpeta_lotes(perfil["nombre"]) / lote
    carpeta.mkdir(parents=True, exist_ok=True)
    existe = origen.info(ruta) is not None
    antes = origen.leer(ruta) if existe else b""
    (carpeta / "htaccess.original").write_bytes(antes)
    nuevo = con_bloque(antes.decode("utf-8", errors="surrogateescape")).encode("utf-8", errors="surrogateescape")
    (carpeta / "htaccess.nuevo").write_bytes(nuevo)
    registro = {"lote": lote, "perfil": perfil["nombre"], "fecha": datetime.now().isoformat(timespec="seconds"),
                "modo": "regla", "archivo_htaccess": ruta, "existia": existe, "sha_antes": _sha(antes), "sha_despues": _sha(nuevo),
                "archivos": [], "verificacion": []}
    t.extra = {"lote": lote}
    _guardar_registro(carpeta, registro)

    # Primero, que el servidor entregue los .webp directamente (si no, la regla serviria errores 403).
    t.mensaje = "Comprobando que el servidor entrega los WebP"
    webps = [posixpath.splitext(m)[0] + ".webp" for m in muestras]
    ok, comprobacion = servidor.asegurar_servidos(origen, raiz, lambda d: url + d[len(raiz) + 1:], webps, carpeta, registro)
    registro["servidos"] = comprobacion
    if not ok:
        servidor.restaurar_htaccess(origen, registro, carpeta)
        registro["deshecho"] = True
        registro["aviso"] = "El servidor no entrega los .webp ni permitiendolos en el .htaccess: no se ha activado nada"
        _guardar_registro(carpeta, registro)
        t.resultados.extend(comprobacion)
        t.extra.update(verificacion=comprobacion, aviso=registro["aviso"], deshecho=True)
        t.mensaje = "No se activo: la web sigue igual"
        return
    _guardar_registro(carpeta, registro)

    t.mensaje = "Subiendo el .htaccess con la regla"
    origen.subir(carpeta / "htaccess.nuevo", ruta)
    comprobaciones = []
    estado, _, _, _ = _pedir(url, webp=False)
    comprobaciones.append({"url": url, "ok": estado < 500, "detalle": f"Portada: {estado}"})
    for m in muestras[:3]:
        enlace = url + m[len(raiz) + 1:]
        e1, tipo_webp, _, vary = _pedir(enlace, webp=True)
        e2, tipo_jpg, _, _ = _pedir(enlace, webp=False)
        ok = e1 == 200 and "webp" in tipo_webp and e2 == 200 and "webp" not in tipo_jpg
        comprobaciones.append({"url": enlace, "ok": ok, "detalle": f"Con WebP: {e1} {tipo_webp}; sin WebP: {e2} {tipo_jpg}"
                               + ("; Vary: Accept" if "accept" in vary.lower() else "; falta Vary: Accept")})
    registro["verificacion"] = comprobaciones
    if not all(c["ok"] for c in comprobaciones):
        # Vuelta atras inmediata: la web queda exactamente como estaba.
        if existe:
            origen.subir(carpeta / "htaccess.original", ruta)
        else:
            origen.eliminar_creado(ruta)
        servidor.restaurar_htaccess(origen, registro, carpeta)
        registro["deshecho"] = True
        registro["aviso"] = ("La comprobacion en vivo no ha salido bien y el .htaccess se ha dejado como estaba. "
                             "Puede que el servidor no use .htaccess (Nginx) o no tenga mod_rewrite.")
    else:
        registro["archivos"].append({"ruta": ruta, "destino": ruta, "accion": "htaccess", "estado": "aplicada",
                                     "antes": len(antes), "despues": len(nuevo)})
    _guardar_registro(carpeta, registro)
    t.resultados.extend(comprobaciones)
    t.extra.update(verificacion=comprobaciones, aviso=registro.get("aviso"), deshecho=registro.get("deshecho", False))
    t.mensaje = "Regla activada y comprobada" if not registro.get("deshecho") else "No se activo: la web sigue igual"


def restaurar(t, origen, perfil, lote, registro, carpeta):
    t.extra = {"lote": lote}
    ruta = registro["archivo_htaccess"]
    t.total = 1
    try:
        actual = origen.leer(ruta) if origen.info(ruta) is not None else b""
        if _sha(actual) == registro["sha_despues"]:
            if registro["existia"]:
                origen.subir(carpeta / "htaccess.original", ruta)
            else:
                origen.eliminar_creado(ruta)
            detalle = "devuelto el .htaccess original"
        else:
            # Alguien (o PrestaShop) lo ha cambiado despues: se quita solo el bloque.
            limpio = quitar_bloque(actual.decode("utf-8", errors="surrogateescape")).encode("utf-8", errors="surrogateescape")
            (carpeta / "htaccess.limpio").write_bytes(limpio)
            origen.subir(carpeta / "htaccess.limpio", ruta)
            detalle = "quitado solo el bloque (el resto del .htaccess habia cambiado)"
        for a in registro["archivos"]:
            a["restaurada"] = datetime.now().isoformat(timespec="seconds")
        t.resultados.append({"ruta": ruta, "estado": "restaurada", "motivo": detalle})
        t.resultados.extend(servidor.restaurar_htaccess(origen, registro, carpeta))
    except Exception as e:  # noqa: BLE001
        t.resultados.append({"ruta": ruta, "estado": "error", "motivo": str(e)})
    t.hechos = 1
    _guardar_registro(carpeta, registro)
    t.mensaje = t.resultados[-1].get("motivo", "")
