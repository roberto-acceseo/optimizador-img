"""Optimizacion con ImageMagick (funciona con la 7, `magick`, y con la 6, `convert`)."""
import shutil
import subprocess
from pathlib import Path

_MAGICK = shutil.which("magick")
_PNGQUANT = shutil.which("pngquant")


def _orden(nombre):
    """`magick identify` en IM7; `identify`/`convert` en IM6 (Debian/Ubuntu)."""
    if _MAGICK:
        return [_MAGICK] if nombre == "convert" else [_MAGICK, nombre]
    binario = shutil.which(nombre)
    if not binario:
        raise RuntimeError("No se encuentra ImageMagick. Instala el paquete imagemagick.")
    return [binario]


def tiene_pngquant():
    return bool(_PNGQUANT)


def version():
    try:
        salida = subprocess.run(_orden("convert") + ["-version"], capture_output=True, text=True, timeout=10)
        return salida.stdout.splitlines()[0].replace("Version: ", "")
    except Exception as e:  # noqa: BLE001
        return f"No disponible ({e})"


def identificar(ruta):
    """Devuelve {ancho, alto, formato, fotogramas} de la imagen."""
    r = subprocess.run(
        _orden("identify") + ["-format", "%w %h %m\n", str(ruta)],
        capture_output=True, text=True, timeout=60,
    )
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(r.stderr.strip()[:300] or "ImageMagick no reconoce la imagen")
    lineas = r.stdout.strip().splitlines()
    ancho, alto, formato = lineas[0].split()
    return {"ancho": int(ancho), "alto": int(alto), "formato": formato, "fotogramas": len(lineas)}


def argumentos(ajustes, formato_salida):
    """Argumentos de ImageMagick segun los ajustes de la interfaz."""
    args = ["-auto-orient"]
    ancho, alto = int(ajustes.get("ancho_max") or 0), int(ajustes.get("alto_max") or 0)
    if ancho or alto:
        # El ">" solo reduce: nunca amplia una imagen pequena.
        args += ["-resize", f"{ancho or ''}x{alto or ''}>"]
    if ajustes.get("quitar_metadatos", True):
        # Quita EXIF, XMP, miniaturas... pero conserva el perfil de color (ICC).
        args += ["+profile", "!icc,*"]
    calidad = str(int(ajustes.get("calidad") or 82))
    if formato_salida in ("jpg", "jpeg"):
        args += ["-quality", calidad, "-sampling-factor", "4:2:0"]
        if ajustes.get("progresivo", True):
            args += ["-interlace", "Plane"]
    elif formato_salida == "png":
        if ajustes.get("png_perdida") and not _PNGQUANT:
            # Sin pngquant: paleta de 256 colores con ImageMagick (algo menos fino).
            args += ["-dither", "FloydSteinberg", "-colors", "256"]
        args += ["-define", "png:compression-level=9", "-define", "png:compression-filter=5",
                 "-define", "png:compression-strategy=1"]
    elif formato_salida == "webp":
        args += ["-quality", calidad, "-define", "webp:method=6"]
    return args


def optimizar(entrada, salida, ajustes, formato_salida):
    entrada, salida = Path(entrada), Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    orden = _orden("convert") + [str(entrada)] + argumentos(ajustes, formato_salida) + [f"{formato_salida}:{salida}"]
    r = subprocess.run(orden, capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not salida.exists():
        raise RuntimeError(r.stderr.strip()[:300] or "ImageMagick fallo")
    if formato_salida == "png" and ajustes.get("png_perdida") and _PNGQUANT:
        _pngquant(salida, int(ajustes.get("calidad") or 82))
    return salida


def _pngquant(ruta, calidad):
    """Paleta de colores con pngquant: suele quitar un 60-80 % a un PNG sin que se note.
    Si no alcanza la calidad minima, deja el PNG sin perdida."""
    minima = max(40, calidad - 20)
    tmp = ruta.with_suffix(".pq.png")
    r = subprocess.run([_PNGQUANT, f"--quality={minima}-{min(100, calidad + 10)}", "--speed", "1",
                        "--strip", "--force", "--output", str(tmp), str(ruta)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode == 0 and tmp.exists() and tmp.stat().st_size < ruta.stat().st_size:
        tmp.replace(ruta)
    elif tmp.exists():
        tmp.unlink()
