# Optimizador de imágenes · acceseo

Herramienta para reducir el peso de las imágenes de una web (WordPress, PrestaShop, Joomla, Drupal,
web estática o cualquier otra) directamente en el servidor, **sin instalar nada en la web** y sin
riesgo: primero se simula, después se aplica con copia de seguridad, y todo se puede restaurar.

Al conectar, **detecta sola el tipo de web** (y su versión) y solo ofrece lo que tiene sentido para
ella. Dentro de la herramienta hay una pestaña **Documentación** para quien la revise o la adapte a un
servidor (Nginx, cortafuegos, CDN, permisos): también está en `app/static/docs.html`.

Funciona en Linux, macOS y Windows (con Docker o WSL).

## Qué problema resuelve

Las imágenes pesadas son la primera causa de webs lentas y de un mal LCP en Core Web Vitals.
Optimizarlas a mano es lento, y los plugins se instalan en producción, cargan el servidor y
dependen del CMS. Esta herramienta trabaja desde tu equipo por SSH/SFTP o, si el hosting no da más,
por FTP/FTPS:

1. **Lista** todas las imágenes de una carpeta del servidor, con su peso. Filtra las que pasan de X kB.
2. **Simula**: descarga las elegidas, las optimiza en tu equipo con ImageMagick y enseña el antes y el
   después (peso, medidas y comparador visual). **No sube nada.**
3. **Aplica** solo las que marques. Antes de cada cambio guarda copia del original, sube con nombre
   temporal y renombra (nunca queda una imagen a medias), conserva los permisos y comprueba el tamaño.
   Si una imagen ha cambiado en el servidor desde la simulación, la salta.
4. **Restaura** un lote entero o una sola imagen. Si alguien la ha cambiado después, no la pisa.

Qué hace con cada imagen:
- Recomprime JPG y WebP con la calidad que elijas (82 por defecto) y JPG progresivo.
- PNG: compresión sin pérdida o, si lo marcas, **con pérdida** (paleta de colores con `pngquant`):
  mantiene el nombre `.png` y suele quitar un 60-80 %.
- Reduce a un ancho y alto máximos. Nunca amplía.
- Quita los metadatos (EXIF, GPS, miniaturas incrustadas) y conserva el perfil de color.
- Modo WebP: crea `foto.webp` junto a `foto.jpg` sin tocar el original.
- **Convertir a WebP y cambiar la web para que lo use**: en WordPress, en PrestaShop, Joomla y
  Drupal (imágenes del contenido) y en webs estáticas (ver más abajo).
- **Catálogo de PrestaShop**: sirve el WebP con la misma URL mediante una regla del servidor.
- No toca GIF animados ni imágenes que ya están optimizadas (ahorro menor del 3 %).

**Al recomprimir, las URLs no cambian:** cada imagen conserva su nombre, su ruta y su formato, y no
hay que tocar nada en la web. Convertir a WebP sí cambia la URL (`foto.jpg` pasa a `foto.webp`). Por
eso el modo WebP solo crea los archivos, y los modos "Convertir a WebP y cambiar la web" son los que
cambian también las referencias.

## Instalación

### Opción A: Docker (recomendada)

```bash
git clone https://github.com/roberto-acceseo/optimizador-img.git && cd optimizador-img
docker compose up --build
```

Abre http://localhost:8080. El contenedor:
- trae Python e ImageMagick, así que no hay que instalar nada más;
- usa tu `~/.ssh` (config, claves y known_hosts) en solo lectura y tu agente SSH;
- guarda perfiles, copias e historial en `~/.optimizador-imagenes` de tu equipo;
- solo escucha en `127.0.0.1`, así que nadie de la red puede entrar.

En macOS con Docker Desktop, el agente SSH se pasa así:
`SSH_AUTH_SOCK=/run/host-services/ssh-auth.sock docker compose up`.

### Opción B: sin Docker

Requisitos: Python 3.9 o superior e ImageMagick (6 o 7).

```bash
sudo apt install imagemagick        # Debian/Ubuntu  (macOS: brew install imagemagick)
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m app                       # o: python -m app --puerto 9000
```

## Uso

1. **Nuevo proyecto**: nombre, servidor y URL de la web. La carpeta de la web es opcional: si la dejas
   vacía (o no hay web en ella), al conectar **la busca sola** (`httpdocs`, `public_html`...) y, si hay
   varias o ninguna, te deja elegir con un explorador de carpetas.
   - En *Servidor* puedes poner un alias de tu `~/.ssh/config`: usuario, puerto y clave salen de ahí.
   - Si el servidor solo admite contraseña, te la pide al conectar. Se usa solo en esa sesión y no se guarda.
   - La primera vez enseña la huella del servidor para que la confirmes (como `ssh`).
2. **Imágenes**: la carpeta de imágenes del CMS ya viene puesta (`wp-content/uploads`, `img/cms`...).
   Puedes cambiarla con los atajos o con *Explorar*. Lista, filtra y selecciona. Si algo falla al
   subir, *Diagnosticar permisos* dice qué carpetas admiten escritura.
3. **Simulación**: revisa el ahorro y compara las imágenes. Desmarca lo que no te convenza.
4. **Aplicar**: confirma. Queda un lote en el historial.
5. **Historial y restaurar**: para deshacer.

Si el servidor permite ejecutar órdenes por SSH, el listado usa `find` y es muy rápido. Con solo SFTP
también funciona, pero recorre las carpetas una a una.

### Solo con FTP

Elige *Servidor (FTP / FTPS)* al crear el proyecto. Funciona igual (simular, aplicar con copia,
restaurar), con estas diferencias:
- **Cifrado por defecto (FTPS).** La primera vez enseña la huella del certificado para confirmarla, como
  con SSH. Si cambia más adelante, no se conecta. *FTP sin cifrar* existe para hostings antiguos, pero la
  contraseña viaja en claro: úsalo solo si no hay otra opción.
- La contraseña se pide en cada conexión y no se guarda.
- El listado es más lento que con SSH, porque recorre las carpetas una a una. Para webs con muchas
  imágenes, mejor listar por carpetas (por ejemplo `wp-content/uploads/2026`).
- Los permisos de los archivos los pone el servidor FTP (normalmente los mismos que ya tenían).
- Admite servidores modernos (MLSD) y antiguos (LIST), y los que exigen reutilizar la sesión TLS
  (vsftpd, ProFTPD, Pure-FTPd). No admite FTPS implícito (puerto 990), que casi no se usa.
- Si el servidor no deja renombrar encima de un archivo existente, la herramienta aparta el antiguo,
  coloca el nuevo y solo después retira el antiguo (que ya está en la copia local).

## Convertir a WebP en WordPress

Elige *Convertir a WebP y cambiar la web (WordPress)* en los ajustes. El proyecto necesita la
carpeta raíz de WordPress y la **URL de la web**.

Para cada imagen elegida de `wp-content/uploads`:
1. Busca su ficha en la biblioteca de medios y convierte **todos sus tamaños** (`foto.jpg`,
   `foto-300x200.jpg`, `foto-scaled.jpg`...).
2. La ficha pasa a apuntar al WebP **sin cambiar su número (ID)**. Así la imagen destacada, las
   galerías de WooCommerce y los widgets que la enlazan por número siguen funcionando, y WordPress
   genera bien el `srcset`.
3. Cambia las referencias en toda la base de datos: contenido, Elementor y otros maquetadores
   (con sus barras escapadas `\/`), metadatos, widgets y opciones del tema. Respeta los datos
   serializados. No toca las revisiones antiguas ni el `guid`.
4. Vacía las cachés que encuentre (WordPress, Elementor, WP Rocket, LiteSpeed, W3TC, WP Super
   Cache, SiteGround).
5. Abre en vivo las páginas afectadas y comprueba que ya no queda ninguna ruta antigua.
6. Opcional: retira los `.jpg`/`.png` antiguos, solo si la verificación ha ido bien. Por defecto se
   conservan (por enlaces externos y Google Imágenes).

La simulación lo hace todo en modo ensayo: enseña el ahorro, cuántas referencias cambiarían, en qué
tablas y en qué páginas, sin escribir nada.

### El ayudante temporal

WordPress no tiene una forma segura de hacer esto desde fuera sin SSH. Por eso la herramienta sube un
archivo PHP (`app/ayudante.php`) a `wp-content/mu-plugins/`, lo usa unos minutos y lo borra. Funciona
igual por FTP, SFTP o carpeta local. Garantías:
- En una visita normal no hace nada.
- Solo atiende peticiones firmadas con una clave secreta nueva cada vez, con 5 minutos de margen y un
  número de un solo uso (no se pueden repetir).
- Solo hace una lista cerrada de acciones. No ejecuta SQL ni PHP que le llegue de fuera, no lee
  usuarios ni pedidos y no se conecta a ningún sitio.
- Caduca solo a la hora: si se quedara olvidado, se borra en la siguiente visita.
- No deja nada en la web: la copia de cada fila que cambia viaja en la respuesta y se guarda en tu
  equipo, con el lote. Restaurar es devolver esas filas, y solo donde nadie las ha cambiado después.
- La herramienta lo borra siempre al terminar, también si algo falla, y comprueba que ya no está.

Límites:
- Si un cortafuegos (Wordfence, Imunify, Cloudflare) bloquea las peticiones, la herramienta lo dice y
  no toca nada.
- WordPress multisitio todavía no está soportado.
- Los valores guardados como objetos PHP serializados (raro en imágenes) no se tocan y se avisan.
- Solo imágenes de la biblioteca de medios. Las imágenes sueltas del tema no se convierten.

## Convertir a WebP en PrestaShop, Joomla, Drupal y webs estáticas

**Imágenes del contenido** (páginas CMS, descripciones, banners, módulos, artículos): modo
*Convertir a WebP y cambiar la web (contenido)*. Funciona como el de WordPress, con un ayudante
temporal genérico (`app/ayudante_bd.php`) que se sube a la raíz de la web, lee la conexión a la base
de datos del archivo de configuración del propio CMS (así no hay que pedirla), cambia las rutas en
todas las tablas y se borra. Mismas garantías que el de WordPress. Funciona con PHP 5.6 o superior.

No convierte, a propósito:
- las imágenes que no enlaza nadie desde la base de datos (las usará el tema o nadie);
- las que un módulo guarda solo por su nombre (el slider de PrestaShop, por ejemplo): cambiarlas
  rompería el módulo;
- las fotos de catálogo de PrestaShop (`img/p`, `img/c`, `img/m`...), que van por la regla del servidor.

**Webs estáticas**: modo *Convertir a WebP y cambiar la web (HTML, CSS y JS)*. Sin ayudante: cambia
las rutas en los archivos por la propia conexión, resolviendo cada ruta como lo haría el navegador
(relativa, desde la raíz o con el dominio). Copia de cada archivo antes de tocarlo.

**Antes de cambiar ninguna referencia**, la herramienta pide por URL algunos `.webp` recién subidos.
PrestaShop 1.6 y 1.7 tienen un `.htaccess` en `img` que solo deja servir una lista de extensiones sin
WebP (respondería 403 y la web enseñaría imágenes rotas): en ese caso añade `webp` a la lista, con
copia. Si aun así el servidor no los entrega, retira los `.webp` y no toca nada.

## Catálogo de PrestaShop

PrestaShop monta la URL de las fotos de producto con `.jpg` fijo en su código: no hay referencias que
cambiar. Se hace en dos pasos, sin cambiar ninguna URL:

1. Con *Crear copia WebP al lado*, crea `foto.webp` junto a cada miniatura de `img/p`, `img/c` y `img/m`.
2. En la tarjeta *Catálogo de PrestaShop*, **Revisar la regla del servidor** (no cambia nada) y
   **Activar la regla**: un bloque en el `.htaccess`, antes del de PrestaShop, que entrega el WebP a los
   navegadores que lo aceptan. Se comprueba en vivo y, si algo falla, el `.htaccess` vuelve solo a como
   estaba. Se quita desde el historial.

En **PrestaShop 8** la revisión dice además si su WebP propio está activo (función experimental
*Multiple image formats* + WebP en *Ajustes de imágenes*) y si el tema lo usa. Si es así, no hace
falta la regla. En **Nginx** la regla no sirve (no lee `.htaccess`): la equivalente está en la
documentación para el técnico.

## Avisos por CMS

- **WordPress**: guarda en la base de datos las medidas de cada imagen. Si reduces un original con el
  ancho máximo, seguirá creyendo que mide lo de antes (el `srcset` quedará con medidas viejas). Para
  WordPress, lo seguro es recomprimir con el ancho máximo en 0.
- **WordPress**: optimiza también los tamaños generados (`-150x150`, `-768x...`). Si alguien regenera
  las miniaturas, se crean desde el original. Por eso conviene optimizar también el original.
- **PrestaShop**: en `img/p` cada producto tiene el original (`123.jpg`) y sus tamaños
  (`123-home_default.jpg`...). Si se regeneran las miniaturas desde el back office, se pierde lo
  optimizado en los tamaños: optimiza también el original. El filtro *Ocultar miniaturas* ayuda a
  separarlos.
- **WebP**: el modo *Crear copia WebP al lado* crea los archivos, pero la web no los usará hasta que
  el CMS o el servidor los sirva. Para eso están los modos que cambian la web y, en el catálogo de
  PrestaShop, la regla del servidor. PrestaShop tiene WebP propio solo desde la 8.
- **CDN o caché**: el cambio puede tardar en verse hasta que caduque la caché.

## Dónde se guardan los datos

En `~/.optimizador-imagenes` (o en `$OPTIMIZADOR_DATOS`):

| Carpeta | Qué hay |
|---|---|
| `perfiles.json` | Proyectos (sin contraseñas) |
| `known_hosts` | Huellas de servidores aceptadas desde la herramienta |
| `cache/` | Descargas y optimizaciones de la simulación. Se puede borrar sin problema. |
| `copias/<proyecto>/<lote>/` | Originales y `registro.json` de cada lote. **No borrar** si quieres poder restaurar. |

## Para desarrollo

```bash
pip install -r requirements-dev.txt
pytest -q
```

Las pruebas crean imágenes reales con ImageMagick y hacen el flujo completo contra una carpeta local
y contra servidores de prueba SFTP, FTP, FTP antiguo (sin MLSD) y FTPS (simular, aplicar, saltar
cambios, restaurar, WebP).

Las pruebas de WordPress, PrestaShop y Joomla necesitan sus webs de prueba (Docker). Sin ellas, se
saltan:

```bash
tests/wordpress/preparar.sh      # WordPress en http://localhost:8088 con imágenes, entrada, Elementor y widget
pytest -q tests/test_wordpress.py
docker compose -f tests/wordpress/docker-compose.yml down -v   # para borrarlo
```

Comprueba que la página usa los WebP en todas partes (contenido, `srcset`, destacada, Elementor,
widget), que las fichas de la biblioteca quedan bien (también `-scaled`) y que al restaurar todo
vuelve a ser idéntico, byte a byte.

```bash
docker compose -f tests/cms/docker-compose.yml up -d   # PrestaShop 1.6, 1.7, 8 y Joomla 5 (puertos 8091-8094)
tests/cms/preparar.sh                                    # la primera vez, tras unos minutos de instalación
pytest -q tests/test_cms.py
docker compose -f tests/cms/docker-compose.yml down -v   # para borrarlas
```

Hace el ciclo completo en cada versión: simular sin escribir, aplicar retirando los antiguos,
comprobar que los `.webp` se sirven como `image/webp` y que las páginas los usan, y restaurar
comprobando que archivos, filas y `.htaccess` quedan idénticos. Incluye trampas: un valor serializado,
uno en JSON escapado, un señuelo con una ruta parecida, una imagen sin referencias y el slider que
guarda solo el nombre. También prueba la regla del catálogo con la URL amigable de producto y la web
estática.

Estructura:

```
app/
  main.py       API (FastAPI) y servidor de la interfaz
  conexion.py   Carpeta local o SFTP (paramiko), subida atómica
  conexion_ftp.py  FTP y FTPS (ftplib), certificado fijado y reconexión
  imagenes.py   Órdenes de ImageMagick 6/7 y pngquant
  detectar.py   Detección del CMS y de los modos que tienen sentido
  wordpress.py  Modo WordPress: simular, aplicar, verificar y restaurar
  ayudante.php  Ayudante temporal que se sube a mu-plugins
  contenido.py  Modo contenido para PrestaShop, Joomla y Drupal
  ayudante_bd.php  Ayudante temporal genérico (raíz de la web, PHP 5.6+)
  estatica.py   Web estática: cambia rutas en HTML, CSS y JS
  catalogo.py   Catálogo de PrestaShop: regla del .htaccess
  servidor.py   Comprueba que se sirven los .webp y los permite en los .htaccess
  trabajos.py   Listar, simular, aplicar, restaurar; copias y registro
  static/       Interfaz (HTML, CSS y JS sin dependencias) y docs.html (documentación técnica)
tests/          Pruebas, servidores SFTP y FTP de prueba, WordPress de prueba y tests/cms (PrestaShop y Joomla)
```

## Ideas para siguientes versiones

- WordPress multisitio.
- Web de prueba de Drupal (el modo está hecho, falta probarlo).
- Ruta rápida por WP-CLI cuando haya SSH.
- Exportar el informe de ahorro (CSV) para el cliente.
- Programar una pasada mensual sobre las imágenes nuevas.
