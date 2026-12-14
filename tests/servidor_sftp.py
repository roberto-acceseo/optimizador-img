"""Servidor SFTP minimo para las pruebas (sirve una carpeta local). Usuario: prueba / clave: prueba."""
import os
import socket
import threading

import paramiko
from paramiko import SFTPAttributes, SFTPHandle, SFTPServer, SFTPServerInterface
from paramiko.sftp import SFTP_OK, SFTP_NO_SUCH_FILE


class _Servidor(paramiko.ServerInterface):
    def check_auth_password(self, usuario, clave):
        return paramiko.AUTH_SUCCESSFUL if (usuario, clave) == ("prueba", "prueba") else paramiko.AUTH_FAILED

    def get_allowed_auths(self, usuario):
        return "password"

    def check_channel_request(self, tipo, chanid):
        return paramiko.OPEN_SUCCEEDED


class _Handle(SFTPHandle):
    def stat(self):
        return SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))

    def chattr(self, attr):
        return SFTP_OK


class _SFTP(SFTPServerInterface):
    raiz = "/"

    def _r(self, ruta):
        return os.path.join(self.raiz, self.canonicalize(ruta).lstrip("/"))

    def list_folder(self, ruta):
        d = self._r(ruta)
        salida = []
        for n in os.listdir(d):
            a = SFTPAttributes.from_stat(os.stat(os.path.join(d, n)))
            a.filename = n
            salida.append(a)
        return salida

    def stat(self, ruta):
        try:
            return SFTPAttributes.from_stat(os.stat(self._r(ruta)))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)

    lstat = stat

    def open(self, ruta, flags, attr):
        r = self._r(ruta)
        try:
            fd = os.open(r, flags | getattr(os, "O_BINARY", 0), 0o644)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        modo = "r+b" if flags & os.O_RDWR else "wb" if flags & os.O_WRONLY else "rb"
        if flags & os.O_APPEND:
            modo = "ab"
        f = os.fdopen(fd, modo)
        h = _Handle(flags)
        h.readfile = h.writefile = f
        return h

    def remove(self, ruta):
        try:
            os.remove(self._r(ruta))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return SFTP_OK

    def rename(self, a, b):
        os.rename(self._r(a), self._r(b))
        return SFTP_OK

    def posix_rename(self, a, b):
        os.replace(self._r(a), self._r(b))
        return SFTP_OK

    def chattr(self, ruta, attr):
        if attr.st_mode is not None:
            os.chmod(self._r(ruta), attr.st_mode)
        return SFTP_OK

    def mkdir(self, ruta, attr):
        os.mkdir(self._r(ruta))
        return SFTP_OK


def arrancar(carpeta):
    """Arranca el servidor en un puerto libre. Devuelve (puerto, clave_del_host)."""
    clave = paramiko.RSAKey.generate(2048)
    _SFTP.raiz = str(carpeta)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    s.listen(10)

    def atender(con):
        t = paramiko.Transport(con)
        t.add_server_key(clave)
        t.set_subsystem_handler("sftp", SFTPServer, _SFTP)
        t.start_server(server=_Servidor())

    def bucle():
        while True:
            con, _ = s.accept()
            threading.Thread(target=atender, args=(con,), daemon=True).start()

    threading.Thread(target=bucle, daemon=True).start()
    return s.getsockname()[1], clave
