"""python -m app [--host 127.0.0.1] [--puerto 8080]"""
import argparse
import os

import uvicorn

p = argparse.ArgumentParser(description="Optimizador de imagenes · acceseo")
p.add_argument("--host", default=os.environ.get("OPTIMIZADOR_HOST", "127.0.0.1"),
               help="Por defecto solo escucha en este equipo (127.0.0.1)")
p.add_argument("--puerto", type=int, default=int(os.environ.get("OPTIMIZADOR_PUERTO", "8080")))
a = p.parse_args()
print(f"\n  Optimizador de imagenes · abre http://localhost:{a.puerto}\n")
uvicorn.run("app.main:app", host=a.host, port=a.puerto, log_level="warning")
