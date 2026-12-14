"""Servidores FTP y FTPS de prueba (pyftpdlib). Usuario: prueba / contrasena: prueba."""
import subprocess
import threading

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler, TLS_FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import ThreadedFTPServer


def arrancar(carpeta, tls=False, certificado=None, sin_mlsd=False):
    aut = DummyAuthorizer()
    aut.add_user("prueba", "prueba", str(carpeta), perm="elradfmwMT")
    base = TLS_FTPHandler if tls else FTPHandler

    class Manejador(base):
        pass

    Manejador.authorizer = aut
    Manejador.passive_ports = range(60000, 60200)
    if sin_mlsd:  # simula un servidor antiguo
        Manejador.proto_cmds = {k: v for k, v in base.proto_cmds.items() if k not in ("MLSD", "MLST")}
    if tls:
        Manejador.certfile = str(certificado)
        Manejador.tls_control_required = True
        Manejador.tls_data_required = True
    servidor = ThreadedFTPServer(("127.0.0.1", 0), Manejador, ioloop=IOLoop())  # un bucle propio por servidor
    threading.Thread(target=servidor.serve_forever, kwargs={"blocking": True}, daemon=True).start()
    return servidor.address[1], servidor


def certificado(destino):
    """Certificado autofirmado (clave y certificado en el mismo .pem)."""
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                    "-subj", "/CN=prueba", "-keyout", str(destino), "-out", str(destino)],
                   check=True, capture_output=True)
    return destino
