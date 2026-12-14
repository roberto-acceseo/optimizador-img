"""Detecta el CMS mirando los archivos de la carpeta raiz y dice que modos tienen sentido."""
import posixpath
import re

NOMBRES = {"wordpress": "WordPress", "prestashop": "PrestaShop", "joomla": "Joomla", "drupal": "Drupal",
           "estatica": "Web estática (HTML)", "desconocido": "CMS no reconocido"}

# Modos de la pestana de ajustes que se ofrecen en cada caso.
MODOS = {
    "wordpress": ["mismo", "webp", "wordpress"],
    "prestashop": ["mismo", "webp", "contenido"],
    "joomla": ["mismo", "webp", "contenido"],
    "drupal": ["mismo", "webp", "contenido"],
    "estatica": ["mismo", "webp", "estatica"],
    "desconocido": ["mismo", "webp"],
}


def _texto(origen, ruta, maximo=400_000):
    try:
        return origen.leer(ruta, maximo).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""


def _version(texto, patron):
    m = re.search(patron, texto)
    return m.group(1) if m else ""


MARCAS = {"wp-config.php": "wordpress", "app/config/parameters.php": "prestashop", "config/settings.inc.php": "prestashop",
          "configuration.php": "joomla", "sites/default/settings.php": "drupal"}
NOMBRES_WEB = ("httpdocs", "public_html", "htdocs", "www", "web", "html", "public", "site", "wwwroot")
SALTAR = {"wp-content", "wp-includes", "wp-admin", "node_modules", "vendor", ".git", "cache", "logs", "log", "tmp",
          "img", "images", "modules", "themes", "uploads", "var", "proc", "sys", "dev", "usr", "lib", "bin", "etc",
          "classes", "controllers", "src", "app", "administrator", "libraries", "components", "media", "core"} - {"var"}


def buscar_webs(origen, desde, profundidad=5, maximo=300, al_avanzar=None):
    """Busca carpetas con un CMS bajo `desde` (primero las que suelen ser la web: httpdocs, public_html...)."""
    encontradas, cola, vistas = [], [(desde.rstrip("/") or "/", 0)], 0
    while cola and vistas < maximo:
        carpeta, nivel = cola.pop(0)
        vistas += 1
        if al_avanzar:
            al_avanzar(carpeta)
        try:
            hijos = origen.carpetas(carpeta)
        except Exception:  # noqa: BLE001  (sin permiso)
            continue
        base = carpeta.rstrip("/")
        for marca, cms in MARCAS.items():
            primera = marca.split("/")[0]
            if (primera in hijos or "/" not in marca) and origen.info(f"{base}/{marca}") is not None:
                encontradas.append({"ruta": carpeta, "cms": cms, "nombre": NOMBRES[cms]})
                break
        else:
            if nivel < profundidad:
                orden = sorted((h for h in hijos if h not in SALTAR and not h.startswith(".")),
                               key=lambda h: (h.lower() not in NOMBRES_WEB, h.lower()))
                prioritarias = [(f"{base}/{h}", nivel + 1) for h in orden if h.lower() in NOMBRES_WEB]
                resto = [(f"{base}/{h}", nivel + 1) for h in orden if h.lower() not in NOMBRES_WEB]
                cola = prioritarias + cola + resto
    return encontradas


def detectar(origen, raiz, forzado=None):
    def r(rel):
        return posixpath.join(raiz, rel) if not raiz.endswith("/") else raiz + rel

    def existe(rel):
        try:
            return origen.info(r(rel)) is not None
        except Exception:  # noqa: BLE001
            return False

    cms, version, extra = "desconocido", "", {}
    if existe("wp-config.php") or existe("wp-includes/version.php"):
        cms = "wordpress"
        version = _version(_texto(origen, r("wp-includes/version.php")), r"\$wp_version\s*=\s*'([^']+)'")
    elif existe("app/AppKernel.php") and existe("app/config/parameters.php"):
        cms = "prestashop"
        version = (_version(_texto(origen, r("app/AppKernel.php")), r"const VERSION\s*=\s*'([^']+)'")
                   or _version(_texto(origen, r("src/Core/Version.php")), r"const VERSION\s*=\s*'([^']+)'"))
    elif existe("config/settings.inc.php"):
        cms = "prestashop"
        version = _version(_texto(origen, r("config/settings.inc.php")), r"_PS_VERSION_'\s*,\s*'([^']+)'")
    elif existe("configuration.php") and (existe("libraries/src/Version.php") or existe("libraries/cms/version/version.php")):
        cms = "joomla"
        t = _texto(origen, r("libraries/src/Version.php")) or _texto(origen, r("libraries/cms/version/version.php"))
        partes = [_version(t, rf"{k}\s*=\s*'?(\d+)") for k in ("MAJOR_VERSION", "MINOR_VERSION", "PATCH_VERSION")]
        version = ".".join(p for p in partes if p) or _version(t, r"RELEASE\s*=\s*'([^']+)'")
    elif existe("sites/default/settings.php"):
        cms = "drupal"
        version = _version(_texto(origen, r("core/lib/Drupal.php")), r"const VERSION\s*=\s*'([^']+)'")
    elif (existe("index.html") or existe("index.htm")) and not existe("index.php"):
        cms = "estatica"

    if cms == "prestashop":
        mayor = version.split(".")[0] if version else ""
        extra["webp_nativo"] = mayor.isdigit() and int(mayor) >= 8
        extra["rama"] = "1.6" if version.startswith("1.6") else "1.7" if version.startswith("1.7") else mayor

    detectado = cms
    if forzado and forzado in MODOS and forzado != cms:
        cms = forzado
    return {"cms": cms, "detectado": detectado, "forzado": bool(forzado and forzado != detectado),
            "nombre": NOMBRES[cms], "version": version, "modos": MODOS[cms], **extra}
