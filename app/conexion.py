"""Acceso a las imagenes: carpeta local o servidor por SFTP (SSH).

Ningun metodo borra archivos del servidor salvo `eliminar_creado`, que solo se usa para
retirar un archivo que la propia herramienta creo (p. ej. un .webp nuevo) y que consta en
el registro del lote.
"""
import os
import threading
import posixpath
import shlex
import shutil
import stat
import uuid
from pathlib import Path

import paramiko

from . import config


class ErrorConexion(Exception):
    pass


class HostDesconocido(ErrorConexion):
    def __init__(self, host, tipo, huella):
        super().__init__(f"El servidor {host} no esta en known_hosts")
        self.host, self.tipo, self.huella, self.puerto, self.protocolo = host, tipo, huella, 22, "ssh"


def normalizar_ruta(raiz, ruta):
    """Devuelve la ruta remota absoluta y comprueba que no se sale de la raiz."""
    raiz = posixpath.normpath(raiz)
    completa = posixpath.normpath(posixpath.join(raiz, ruta))
    if completa != raiz and not completa.startswith(raiz.rstrip("/") + "/"):
        raise ValueError(f"Ruta fuera de la carpeta raiz: {ruta}")
    return completa


def _es_imagen(nombre, extensiones=None):
    return nombre.lower().endswith(tuple(extensiones or config.EXTENSIONES))


class Origen:
    tipo = "base"

    def listar(self, raiz, al_avanzar=None, extensiones=None):
        """Archivos con esas extensiones (por defecto, imagenes) bajo `raiz`."""
        raise NotImplementedError

    def leer(self, ruta, maximo=5_000_000):
        """Contenido de un archivo pequeno (texto de configuracion, HTML...)."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            destino = Path(d) / "a"
            self.descargar(ruta, destino)
            datos = destino.read_bytes()
        return datos[:maximo]

    def info(self, ruta):
        """(tamano, mtime) o None si no existe."""
        raise NotImplementedError

    def descargar(self, ruta, destino):
        raise NotImplementedError

    def subir(self, origen_local, ruta):
        """Sube de forma atomica: archivo temporal y renombrado, conservando permisos."""
        raise NotImplementedError

    def eliminar_creado(self, ruta):
        raise NotImplementedError

    def crear_carpeta(self, ruta):
        """Crea la carpeta si no existe. Devuelve True si la ha creado."""
        raise NotImplementedError

    def eliminar_carpeta_vacia(self, ruta):
        raise NotImplementedError

    def describir(self, ruta):
        """Texto con dueno y permisos de `ruta` (para el diagnostico), o None si no existe."""
        return None

    def diagnostico(self, carpetas):
        """Por cada carpeta: si existe, dueno y permisos, y si se puede crear un archivo (se prueba y se borra)."""
        import posixpath
        import tempfile
        import uuid
        salida = []
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".txt") as f:
            f.write("prueba del optimizador de imagenes de acceseo: se borra al momento\n")
        try:
            for c in carpetas:
                d = {"carpeta": c, "detalle": None, "existe": False, "escribible": False, "error": ""}
                try:
                    d["detalle"] = self.describir(c)
                    d["existe"] = d["detalle"] is not None or self._es_carpeta(c)
                    if d["existe"]:
                        prueba = posixpath.join(c, f"acc-prueba-{uuid.uuid4().hex[:6]}.txt")
                        try:
                            self.subir(Path(f.name), prueba)
                            d["escribible"] = True
                        except Exception as e:  # noqa: BLE001
                            d["error"] = str(e)[:200]
                        finally:
                            try:
                                if self.info(prueba) is not None:
                                    self.eliminar_creado(prueba)
                            except Exception:  # noqa: BLE001
                                pass
                except Exception as e:  # noqa: BLE001
                    d["error"] = str(e)[:200]
                salida.append(d)
        finally:
            os.unlink(f.name)
        return salida

    def _es_carpeta(self, ruta):
        return False

    def carpetas(self, ruta):
        """Nombres de las subcarpetas de `ruta` (para el explorador)."""
        raise NotImplementedError

    def inicio(self):
        """Carpeta en la que empieza la conexion (la de inicio del usuario)."""
        return "/"

    def nombres(self, ruta):
        """Nombres de todo lo que hay en `ruta`, sin entrar en subcarpetas."""
        raise NotImplementedError

    def escribir_texto(self, ruta, texto):
        import tempfile
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".tmp", encoding="utf-8") as f:
            f.write(texto)
        try:
            self.subir(f.name, ruta)
        finally:
            os.unlink(f.name)

    def cerrar(self):
        pass


class OrigenLocal(Origen):
    """Carpeta del propio equipo (pruebas o webs montadas en local)."""

    tipo = "local"

    def listar(self, raiz, al_avanzar=None, extensiones=None):
        base = Path(raiz)
        if not base.is_dir():
            raise ErrorConexion(f"No existe la carpeta {raiz}")
        n = 0
        for actual, _dirs, archivos in os.walk(base):
            for nombre in archivos:
                if not _es_imagen(nombre, extensiones):
                    continue
                p = Path(actual) / nombre
                st = p.stat()
                n += 1
                if al_avanzar and n % 500 == 0:
                    al_avanzar(n)
                yield {"ruta": str(p), "tamano": st.st_size, "mtime": int(st.st_mtime)}

    def info(self, ruta):
        try:
            st = os.stat(ruta)
        except FileNotFoundError:
            return None
        return st.st_size, int(st.st_mtime)

    def descargar(self, ruta, destino):
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ruta, destino)

    def subir(self, origen_local, ruta):
        temporal = f"{ruta}.opt-{uuid.uuid4().hex[:8]}.tmp"
        modo = os.stat(ruta).st_mode if os.path.exists(ruta) else None
        shutil.copyfile(origen_local, temporal)
        if modo is not None:
            os.chmod(temporal, stat.S_IMODE(modo))
        os.replace(temporal, ruta)

    def eliminar_creado(self, ruta):
        os.remove(ruta)

    def crear_carpeta(self, ruta):
        if os.path.isdir(ruta):
            return False
        os.makedirs(ruta)
        return True

    def eliminar_carpeta_vacia(self, ruta):
        os.rmdir(ruta)

    def carpetas(self, ruta):
        return sorted(e.name for e in os.scandir(ruta) if e.is_dir(follow_symlinks=False))

    def nombres(self, ruta):
        return sorted(os.listdir(ruta))

    def inicio(self):
        return os.path.expanduser("~")

    def describir(self, ruta):
        if not os.path.exists(ruta):
            return None
        import stat as st
        s = os.stat(ruta)
        return f"{st.filemode(s.st_mode)} uid={s.st_uid}"


class _PoliticaHuella(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        raise HostDesconocido(hostname, key.get_name(), key.get_fingerprint().hex(":"))


def hosts_ssh_config():
    """Alias de ~/.ssh/config, para elegirlos en la interfaz."""
    if not config.SSH_CONFIG.exists():
        return []
    cfg = paramiko.SSHConfig.from_path(str(config.SSH_CONFIG))
    return sorted(h for h in cfg.get_hostnames() if not any(c in h for c in "*?!"))


class _SFTPSeguro:
    """Envuelve el cliente SFTP para que solo un hilo hable a la vez por el canal.

    paramiko no admite peticiones simultaneas desde varios hilos sobre el mismo SFTPClient: se
    quedan esperando la respuesta de otro y la simulacion se cuelga.
    """

    def __init__(self, sftp):
        self._sftp = sftp
        self._lock = threading.RLock()

    def __getattr__(self, nombre):
        valor = getattr(self._sftp, nombre)
        if not callable(valor):
            return valor

        def llamada(*a, **k):
            with self._lock:
                return valor(*a, **k)
        return llamada


class OrigenSFTP(Origen):
    tipo = "sftp"

    def __init__(self, perfil, contrasena=None):
        host = perfil["host"]
        opciones = {}
        if config.SSH_CONFIG.exists():
            opciones = paramiko.SSHConfig.from_path(str(config.SSH_CONFIG)).lookup(host)
        self.host = opciones.get("hostname", host)
        puerto = int(perfil.get("puerto") or opciones.get("port") or 22)
        usuario = perfil.get("usuario") or opciones.get("user")
        claves = [perfil["clave"]] if perfil.get("clave") else opciones.get("identityfile")

        self.cliente = paramiko.SSHClient()
        if config.SSH_KNOWN_HOSTS.exists():
            self.cliente.load_host_keys(str(config.SSH_KNOWN_HOSTS))
        if config.KNOWN_HOSTS.exists():
            self.cliente.load_host_keys(str(config.KNOWN_HOSTS))
        self.cliente.set_missing_host_key_policy(_PoliticaHuella())
        try:
            self.cliente.connect(
                self.host, port=puerto, username=usuario, password=contrasena or None,
                key_filename=[os.path.expanduser(k) for k in claves] if claves else None,
                timeout=20, banner_timeout=20, auth_timeout=20,
            )
        except HostDesconocido as e:
            e.host, e.puerto = self.host, puerto
            raise
        except paramiko.AuthenticationException as e:
            raise ErrorConexion("Autenticacion rechazada: revisa usuario, clave o contrasena") from e
        except Exception as e:  # red, DNS, puerto...
            if "No authentication methods available" in str(e):
                # No hay clave SSH en el equipo ni contrasena: la interfaz debe pedir la contrasena.
                raise ErrorConexion("Autenticacion necesaria: el servidor pide contrasena o clave SSH") from e
            raise ErrorConexion(f"No se pudo conectar con {self.host}:{puerto}: {e}") from e
        self.sftp = _SFTPSeguro(self.cliente.open_sftp())
        self._puede_exec = None

    # --- listado ---------------------------------------------------------------
    def _listar_con_find(self, raiz, extensiones=None):
        """Mucho mas rapido que recorrer por SFTP. Solo si el servidor deja ejecutar."""
        patrones = " -o ".join(f"-iname '*{e}'" for e in (extensiones or config.EXTENSIONES))
        orden = f"find {shlex.quote(raiz)} -type f \\( {patrones} \\) -printf '%s\\t%T@\\t%p\\n'"
        _in, salida, errores = self.cliente.exec_command(orden, timeout=600)
        for linea in salida:
            partes = linea.rstrip("\n").split("\t", 2)
            if len(partes) == 3:
                yield {"ruta": partes[2], "tamano": int(partes[0]), "mtime": int(float(partes[1]))}
        if salida.channel.recv_exit_status() not in (0, 1):
            raise ErrorConexion(errores.read().decode(errors="replace")[:300])

    def _find_disponible(self):
        if self._puede_exec is None:
            try:
                _in, salida, _err = self.cliente.exec_command("find --version", timeout=15)
                self._puede_exec = salida.channel.recv_exit_status() == 0
            except Exception:
                self._puede_exec = False
        return self._puede_exec

    def listar(self, raiz, al_avanzar=None, extensiones=None):
        try:
            self.sftp.stat(raiz)
        except IOError as e:
            raise ErrorConexion(f"No existe la carpeta remota {raiz}") from e
        if self._find_disponible():
            n = 0
            for item in self._listar_con_find(raiz, extensiones):
                n += 1
                if al_avanzar and n % 500 == 0:
                    al_avanzar(n)
                yield item
            return
        pendientes, n = [raiz], 0
        while pendientes:
            carpeta = pendientes.pop()
            for a in self.sftp.listdir_attr(carpeta):
                ruta = posixpath.join(carpeta, a.filename)
                if stat.S_ISDIR(a.st_mode):
                    pendientes.append(ruta)
                elif stat.S_ISREG(a.st_mode) and _es_imagen(a.filename, extensiones):
                    n += 1
                    if al_avanzar and n % 500 == 0:
                        al_avanzar(n)
                    yield {"ruta": ruta, "tamano": a.st_size, "mtime": int(a.st_mtime)}

    # --- archivos --------------------------------------------------------------
    def info(self, ruta):
        try:
            a = self.sftp.stat(ruta)
        except IOError:
            return None
        return a.st_size, int(a.st_mtime)

    def descargar(self, ruta, destino):
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        self.sftp.get(ruta, str(destino))

    def subir(self, origen_local, ruta):
        temporal = f"{ruta}.opt-{uuid.uuid4().hex[:8]}.tmp"
        modo = None
        try:
            modo = stat.S_IMODE(self.sftp.stat(ruta).st_mode)
        except IOError:
            pass
        self.sftp.put(str(origen_local), temporal, confirm=True)
        try:
            if modo is not None:
                self.sftp.chmod(temporal, modo)
            self.sftp.posix_rename(temporal, ruta)
        except IOError:
            try:
                self.sftp.remove(temporal)
            finally:
                raise

    def eliminar_creado(self, ruta):
        self.sftp.remove(ruta)

    def crear_carpeta(self, ruta):
        try:
            self.sftp.stat(ruta)
            return False
        except IOError:
            self.sftp.mkdir(ruta, mode=0o755)
            return True

    def eliminar_carpeta_vacia(self, ruta):
        self.sftp.rmdir(ruta)

    def carpetas(self, ruta):
        return sorted(a.filename for a in self.sftp.listdir_attr(ruta) if stat.S_ISDIR(a.st_mode or 0))

    def nombres(self, ruta):
        return sorted(self.sftp.listdir(ruta))

    def inicio(self):
        try:
            return self.sftp.normalize(".")
        except IOError:
            return "/"

    def describir(self, ruta):
        try:
            s = self.sftp.stat(ruta)
        except IOError:
            return None
        return f"{stat.filemode(s.st_mode)} uid={s.st_uid} gid={s.st_gid}"

    def cerrar(self):
        try:
            self.sftp.close()
        finally:
            self.cliente.close()


def confiar_huella(host, puerto, tipo_esperado, huella_esperada):
    """Guarda la clave del servidor en el known_hosts propio, tras comprobar la huella."""
    transporte = paramiko.Transport((host, int(puerto or 22)))
    try:
        transporte.start_client(timeout=20)
        clave = transporte.get_remote_server_key()
    finally:
        transporte.close()
    if clave.get_fingerprint().hex(":") != huella_esperada or clave.get_name() != tipo_esperado:
        raise ErrorConexion("La huella del servidor ha cambiado desde que se mostro. No se guarda.")
    hk = paramiko.HostKeys()
    if config.KNOWN_HOSTS.exists():
        hk.load(str(config.KNOWN_HOSTS))
    nombre = host if int(puerto or 22) == 22 else f"[{host}]:{puerto}"
    hk.add(nombre, clave.get_name(), clave)
    config.KNOWN_HOSTS.parent.mkdir(parents=True, exist_ok=True)
    hk.save(str(config.KNOWN_HOSTS))


def abrir(perfil, contrasena=None):
    if perfil.get("tipo") == "local":
        return OrigenLocal()
    if perfil.get("tipo") == "ftp":
        from .conexion_ftp import OrigenFTP
        return OrigenFTP(perfil, contrasena)
    return OrigenSFTP(perfil, contrasena)
