# Optimizador de imágenes · acceseo

Herramienta local para reducir el peso de las imágenes de una web directamente en el servidor, sin
instalar plugins en producción. Primero simula, después aplica con copia de seguridad y todo se puede
restaurar.

- **Conexión:** SSH/SFTP, FTP/FTPS o carpeta local.
- **Webs:** WordPress, PrestaShop (1.6, 1.7 y 8), Joomla, Drupal, webs estáticas y cualquier otra.
  Detecta sola el tipo de web y la carpeta donde está.
- **Qué hace:** recomprime JPG, PNG y WebP (también PNG con pérdida), quita metadatos, reduce medidas y
  convierte a WebP cambiando las referencias de la web (base de datos o HTML) con copia de cada cambio.
- **Seguridad:** nada se sube sin simular antes; se guarda copia de cada original; se puede restaurar un
  lote o una sola imagen; nunca pisa lo que ha cambiado después.

## Arranque rápido

Con Docker:

```bash
git clone https://github.com/roberto-acceseo/optimizador-img.git
cd optimizador-img
docker compose up --build
```

Abre http://localhost:8080.

Sin Docker (Python 3.9+ e ImageMagick 6 o 7):

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m app
```

## Cómo se usa

1. **Proyecto:** nombre, servidor y URL de la web. La carpeta de la web se busca sola al conectar.
2. **Imágenes:** lista, filtra por peso y formato, ordena y selecciona.
3. **Simulación:** compara el antes y el después. No se sube nada.
4. **Aplicar y restaurar:** solo lo que marques, con copia de seguridad.

Las contraseñas no se guardan: se piden al conectar y solo se usan en esa sesión. Los perfiles, copias
e historial se guardan fuera del proyecto, en `~/.optimizador-imagenes`.

## Documentación

- [LEEME.md](LEEME.md): guía completa (modos, WordPress, PrestaShop, avisos por CMS, desarrollo).
- Pestaña **Documentación técnica** dentro de la herramienta (`app/static/docs.html`): para
  programadores que la adapten a un servidor (Nginx, cortafuegos, CDN, permisos, API).

## Pruebas

```bash
pip install -r requirements-dev.txt
python -m pytest -q tests
```

Las pruebas de WordPress, PrestaShop y Joomla usan sitios de prueba en Docker: ver
`tests/wordpress/preparar.sh` y `tests/cms/preparar.sh`.
