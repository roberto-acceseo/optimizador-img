"""Rutas y ajustes de la herramienta.

Todo lo del usuario (perfiles, cache, copias, registro) vive en una carpeta de datos
fuera del proyecto: $OPTIMIZADOR_DATOS o, si no existe, ~/.optimizador-imagenes.
"""
import os
from pathlib import Path

VERSION = "0.1.0"

DATOS = Path(os.environ.get("OPTIMIZADOR_DATOS", Path.home() / ".optimizador-imagenes")).expanduser()
PERFILES = DATOS / "perfiles.json"
KNOWN_HOSTS = DATOS / "known_hosts"
CERTIFICADOS_FTP = DATOS / "certificados_ftp.json"
CACHE = DATOS / "cache"
COPIAS = DATOS / "copias"
SSH_KNOWN_HOSTS = Path(os.environ.get("OPTIMIZADOR_SSH_KNOWN_HOSTS", Path.home() / ".ssh" / "known_hosts")).expanduser()
SSH_CONFIG = Path(os.environ.get("OPTIMIZADOR_SSH_CONFIG", Path.home() / ".ssh" / "config")).expanduser()

EXTENSIONES = (".jpg", ".jpeg", ".png", ".webp", ".gif")
OPTIMIZABLES = (".jpg", ".jpeg", ".png", ".webp")

# Por debajo de este ahorro (fraccion) no compensa subir la imagen.
AHORRO_MINIMO = 0.03

HILOS_OPTIMIZACION = int(os.environ.get("OPTIMIZADOR_HILOS", "4"))

# Carpetas de imagenes habituales, para los atajos de la interfaz.
ATAJOS = {
    "wordpress": ["wp-content/uploads"],
    "prestashop": ["img/cms", "img/p", "img/c", "img/m", "img/su", "img/st", "modules", "themes"],
    "joomla": ["images"],
    "drupal": ["sites/default/files"],
    "estatica": ["img", "images", "assets"],
}


def preparar_carpetas():
    for carpeta in (DATOS, CACHE, COPIAS):
        carpeta.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATOS, 0o700)
    except OSError:
        pass
