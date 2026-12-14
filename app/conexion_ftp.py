"""Acceso por FTP o FTPS (FTP con TLS explicito), para hostings sin SSH.

- Por defecto cifra (AUTH TLS). Sin cifrar solo si el perfil lo pide expresamente.
- El certificado se fija en el primer uso (como la huella SSH): si cambia, no se conecta.
- Subida segura: archivo temporal y renombrado. Si el servidor no deja renombrar encima de
  un archivo existente, aparta el antiguo, renombra y solo entonces lo retira.
"""
import calendar
import ftplib
import hashlib
import json
import posixpath
import socket
import ssl
import threading
import time
import uuid
from pathlib import Path

from . import config
from .conexion import ErrorConexion, HostDesconocido, Origen, _es_imagen

TIPO_HUELLA = "certificado TLS (SHA-256)"


class _FTP_TLS(ftplib.FTP_TLS):
    """FTP_TLS que reutiliza la sesion TLS en las conexiones de datos.

    Muchos servidores (vsftpd, ProFTPD, Pure-FTPd) lo exigen y sin esto fallan con
    "522 session reuse required"."""

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def _contexto():
    ctx = ssl.create_default_context()
    # La confianza se decide por huella fijada: los hostings compartidos suelen tener
    # certificados a nombre del servidor y no del dominio.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _clave(host, puerto):
    return f"{host}:{puerto}"


def _leer_certificados():
    if config.CERTIFICADOS_FTP.exists():
        return json.loads(config.CERTIFICADOS_FTP.read_text(encoding="utf-8"))
    return {}


def _huella(sock):
    der = sock.getpeercert(binary_form=True)
    h = hashlib.sha256(der).hexdigest()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def _abrir_tls(host, puerto):
    ftp = _FTP_TLS(context=_contexto(), timeout=30)
    ftp.encoding = "utf-8"
    try:
        ftp.connect(host, puerto)
        ftp.auth()
    except ftplib.error_perm as e:
        ftp.close()
        raise ErrorConexion(
            f"El servidor no admite FTP cifrado ({str(e)[:80]}). Si no hay otra opcion, edita el "
            "proyecto y elige 'FTP sin cifrar' (la contrasena viajara en claro).") from e
    except (OSError, EOFError) as e:
        ftp.close()
        raise ErrorConexion(f"No se pudo conectar con {host}:{puerto}: {e}") from e
    return ftp


def confiar_certificado(host, puerto, huella_esperada):
    ftp = _abrir_tls(host, puerto)
    try:
        huella = _huella(ftp.sock)
    finally:
        ftp.close()
    if huella != huella_esperada:
        raise ErrorConexion("El certificado del servidor ha cambiado desde que se mostro. No se guarda.")
    certs = _leer_certificados()
    certs[_clave(host, puerto)] = huella
    config.CERTIFICADOS_FTP.parent.mkdir(parents=True, exist_ok=True)
    config.CERTIFICADOS_FTP.write_text(json.dumps(certs, indent=1))


def _fecha_ftp(texto):
    """'20261210135057' o '20261210135057.123' (UTC) -> epoch."""
    texto = texto.strip().split(".")[0]
    return calendar.timegm(time.strptime(texto[:14], "%Y%m%d%H%M%S"))


class OrigenFTP(Origen):
    tipo = "ftp"

    def __init__(self, perfil, contrasena=None):
        self.host = perfil["host"].strip()
        self.puerto = int(perfil.get("puerto") or 21)
        self.usuario = perfil.get("usuario") or "anonymous"
        self.contrasena = contrasena or ""
        self.cifrado = perfil.get("tls", "explicito") != "no"
        self._lock = threading.RLock()
        self._mlsd = None
        self.ftp = None
        self._conectar()

    # --- conexion --------------------------------------------------------------
    def _conectar(self):
        if self.cifrado:
            ftp = _abrir_tls(self.host, self.puerto)
            huella = _huella(ftp.sock)
            fijada = _leer_certificados().get(_clave(self.host, self.puerto))
            if fijada != huella:
                ftp.close()
                e = HostDesconocido(self.host, TIPO_HUELLA, huella)
                e.puerto, e.protocolo = self.puerto, "ftp"
                if fijada:
                    raise ErrorConexion(
                        "El certificado del servidor ha cambiado desde la ultima vez. Puede ser una renovacion "
                        f"normal o un ataque. Huella nueva: {huella}. Si es correcta, borra la entrada de "
                        f"{config.CERTIFICADOS_FTP.name} y vuelve a conectar.")
                raise e
        else:
            ftp = ftplib.FTP(timeout=30)
            ftp.encoding = "utf-8"
            try:
                ftp.connect(self.host, self.puerto)
            except (OSError, EOFError) as e:
                raise ErrorConexion(f"No se pudo conectar con {self.host}:{self.puerto}: {e}") from e
        try:
            ftp.login(self.usuario, self.contrasena)
            if self.cifrado:
                ftp.prot_p()
            ftp.set_pasv(True)
            ftp.voidcmd("TYPE I")
        except ftplib.error_perm as e:
            ftp.close()
            if str(e).startswith("530"):
                raise ErrorConexion("Autenticacion rechazada: revisa usuario y contrasena") from e
            raise ErrorConexion(f"El servidor rechaza la conexion: {e}") from e
        self.ftp = ftp

    def _vivo(self):
        """Los servidores FTP cortan las conexiones inactivas: reconecta si hace falta.
        Llamar justo antes de cada orden."""
        try:
            # Sirve de comprobacion y deja el modo binario: LIST y MLSD lo cambian a ASCII
            # y muchos servidores no dan SIZE en ASCII.
            self.ftp.voidcmd("TYPE I")
        except (ftplib.all_errors + (AttributeError,)):
            try:
                self.ftp.close()
            except Exception:  # noqa: BLE001
                pass
            self._conectar()
        return self.ftp

    # --- listado ---------------------------------------------------------------
    def _entradas(self, carpeta):
        """[(nombre, es_carpeta, tamano, mtime)] de una carpeta."""
        ftp = self._vivo()
        if self._mlsd is not False:
            try:
                salida = []
                for nombre, f in ftp.mlsd(carpeta, facts=["type", "size", "modify"]):
                    tipo = f.get("type", "").lower()
                    if tipo in ("cdir", "pdir") or nombre in (".", ".."):
                        continue
                    mtime = _fecha_ftp(f["modify"]) if f.get("modify") else 0
                    salida.append((nombre, tipo == "dir", int(f.get("size", 0) or 0), mtime))
                self._mlsd = True
                return salida
            except ftplib.error_perm as e:
                if self._mlsd or not str(e).startswith(("500", "501", "502", "504")):
                    raise
                self._mlsd = False
        # Servidores antiguos sin MLSD: LIST en formato Unix.
        lineas = []
        ftp.retrlines(f"LIST {carpeta}", lineas.append)
        salida = []
        for linea in lineas:
            partes = linea.split(None, 8)
            if len(partes) < 9 or partes[8] in (".", ".."):
                continue
            nombre = partes[8].split(" -> ")[0]
            salida.append((nombre, linea.startswith("d"), int(partes[4]) if partes[4].isdigit() else 0, 0))
        return salida

    def listar(self, raiz, al_avanzar=None, extensiones=None):
        with self._lock:
            ftp = self._vivo()
            try:
                ftp.cwd(raiz)
                ftp.cwd("/")
            except ftplib.error_perm as e:
                raise ErrorConexion(f"No existe la carpeta remota {raiz}") from e
            pendientes, n = [raiz], 0
            while pendientes:
                carpeta = pendientes.pop()
                for nombre, es_carpeta, tamano, mtime in self._entradas(carpeta):
                    ruta = posixpath.join(carpeta, nombre)
                    if es_carpeta:
                        pendientes.append(ruta)
                    elif _es_imagen(nombre, extensiones):
                        n += 1
                        if al_avanzar and n % 200 == 0:
                            al_avanzar(n)
                        yield {"ruta": ruta, "tamano": tamano, "mtime": mtime}

    # --- archivos --------------------------------------------------------------
    def info(self, ruta):
        with self._lock:
            ftp = self._vivo()
            try:
                tamano = ftp.size(ruta)
            except ftplib.error_perm:
                return None
            try:
                mtime = _fecha_ftp(ftp.voidcmd(f"MDTM {ruta}").split()[-1])
            except (ftplib.error_perm, ValueError):
                mtime = 0
            return tamano, mtime

    def descargar(self, ruta, destino):
        with self._lock:
            Path(destino).parent.mkdir(parents=True, exist_ok=True)
            parcial = Path(str(destino) + ".parcial")
            with open(parcial, "wb") as f:
                self._vivo().retrbinary(f"RETR {ruta}", f.write)
            parcial.replace(destino)

    def subir(self, origen_local, ruta):
        with self._lock:
            ftp = self._vivo()
            sufijo = uuid.uuid4().hex[:8]
            temporal, apartado = f"{ruta}.opt-{sufijo}.tmp", f"{ruta}.opt-{sufijo}.old"
            with open(origen_local, "rb") as f:
                ftp.storbinary(f"STOR {temporal}", f)
            if ftp.size(temporal) != Path(origen_local).stat().st_size:
                ftp.delete(temporal)
                raise ErrorConexion("La subida llego incompleta: no se ha tocado la imagen")
            try:
                ftp.rename(temporal, ruta)
                return
            except ftplib.error_perm:
                pass
            # El servidor no renombra encima de un archivo existente (p. ej. IIS).
            existe = self._existe(ftp, ruta)
            if existe:
                ftp.rename(ruta, apartado)
            try:
                ftp.rename(temporal, ruta)
            except ftplib.error_perm:
                if existe:
                    ftp.rename(apartado, ruta)
                ftp.delete(temporal)
                raise
            if existe:
                ftp.delete(apartado)  # el original ya esta en la copia local

    @staticmethod
    def _existe(ftp, ruta):
        try:
            ftp.size(ruta)
            return True
        except ftplib.error_perm:
            return False

    def eliminar_creado(self, ruta):
        with self._lock:
            self._vivo().delete(ruta)

    def crear_carpeta(self, ruta):
        with self._lock:
            ftp = self._vivo()
            try:
                ftp.cwd(ruta)
                ftp.cwd("/")
                return False
            except ftplib.error_perm:
                ftp.mkd(ruta)
                return True

    def eliminar_carpeta_vacia(self, ruta):
        with self._lock:
            self._vivo().rmd(ruta)

    def carpetas(self, ruta):
        with self._lock:
            return sorted(n for n, es_dir, _t, _m in self._entradas(ruta) if es_dir)

    def nombres(self, ruta):
        with self._lock:
            return sorted(n for n, _d, _t, _m in self._entradas(ruta))

    def inicio(self):
        with self._lock:
            try:
                return self._vivo().pwd()
            except ftplib.all_errors:
                return "/"

    def _es_carpeta(self, ruta):
        with self._lock:
            ftp = self._vivo()
            try:
                ftp.cwd(ruta)
                ftp.cwd("/")
                return True
            except ftplib.error_perm:
                return False

    def describir(self, ruta):
        """Linea de LIST de la carpeta padre para `ruta` (permisos y dueno)."""
        import posixpath
        padre, nombre = posixpath.dirname(ruta.rstrip("/")) or "/", posixpath.basename(ruta.rstrip("/"))
        with self._lock:
            ftp = self._vivo()
            lineas = []
            try:
                ftp.retrlines(f"LIST -a {padre}", lineas.append)
            except ftplib.error_perm:
                ftp.retrlines(f"LIST {padre}", lineas.append)
        for l in lineas:
            partes = l.split(None, 8)
            if len(partes) >= 9 and partes[8].split(" -> ")[0] == nombre:
                return " ".join(partes[:4]) + " " + partes[8]
        return None

    def cerrar(self):
        try:
            if self.ftp:
                self.ftp.quit()
        except (ftplib.all_errors + (AttributeError, socket.error)):
            pass
