<?php
/**
 * Ayudante temporal del Optimizador de imagenes (acceseo) para PrestaShop, Joomla y Drupal.
 *
 * Lo sube la herramienta a la raiz de la web, lo usa unos minutos y lo borra.
 * - Solo atiende peticiones POST firmadas con una clave secreta de un solo uso. Al resto: 404.
 * - Caduca solo: pasada la hora limite se borra en la siguiente visita.
 * - Lee la conexion a la base de datos del archivo de configuracion del propio CMS. Las
 *   credenciales no salen del servidor.
 * - No guarda nada en la web: la copia de cada fila que cambia viaja en la respuesta.
 *   Lo unico temporal es la lista de peticiones usadas (carpeta temporal de PHP), que se borra al retirarlo.
 * - Solo hace las acciones de la lista. No ejecuta SQL ni PHP que le llegue de fuera.
 * - Compatible con PHP 5.6 o superior (tiendas PrestaShop 1.6 antiguas).
 */
if (time() > __EXPIRA__) {
    @unlink(__FILE__);
    header('HTTP/1.1 404 Not Found');
    exit;
}
if (!isset($_SERVER['REQUEST_METHOD']) || $_SERVER['REQUEST_METHOD'] !== 'POST' || !isset($_POST['__PARAM__'])) {
    header('HTTP/1.1 404 Not Found');
    exit;
}

define('ACC_OPT_CMS', '__CMS__');
define('ACC_OPT_RAIZ', __DIR__);

acc_opt_atender();

function acc_opt_atender()
{
    $cuerpo = (string) $_POST['__PARAM__'];
    $firma = isset($_POST['firma']) ? (string) $_POST['firma'] : '';
    if (!hash_equals(hash_hmac('sha256', $cuerpo, '__SECRETO__'), $firma)) {
        header('HTTP/1.1 404 Not Found');
        exit;
    }
    $p = json_decode($cuerpo, true);
    if (!is_array($p) || abs(time() - (int) acc_opt_valor($p, 'ts', 0)) > 300) {
        acc_opt_responder(array('error' => 'Peticion caducada: revisa la hora del equipo'), 400);
    }
    $archivo_usadas = sys_get_temp_dir() . '/acc_opt___ID___usadas.json';
    $usadas = is_file($archivo_usadas) ? json_decode((string) @file_get_contents($archivo_usadas), true) : array();
    $usadas = is_array($usadas) ? $usadas : array();
    $nonce = (string) acc_opt_valor($p, 'nonce', '');
    if ($nonce === '' || in_array($nonce, $usadas, true)) {
        acc_opt_responder(array('error' => 'Peticion repetida'), 400);
    }
    $usadas[] = $nonce;
    @file_put_contents($archivo_usadas, json_encode(array_slice($usadas, -500)), LOCK_EX);

    @set_time_limit(300);
    $datos = acc_opt_valor($p, 'datos', array());
    $datos = is_array($datos) ? $datos : array();
    $acciones = array(
        'estado' => 'acc_opt_estado',
        'reemplazar' => 'acc_opt_reemplazar',
        'nombres' => 'acc_opt_nombres',
        'restaurar' => 'acc_opt_restaurar',
        'cache' => 'acc_opt_cache',
        'retirar' => 'acc_opt_retirar',
    );
    $accion = (string) acc_opt_valor($p, 'accion', '');
    if (!isset($acciones[$accion])) {
        acc_opt_responder(array('error' => 'Accion no permitida'), 400);
    }
    try {
        acc_opt_responder(call_user_func($acciones[$accion], $datos));
    } catch (Exception $e) {
        acc_opt_responder(array('error' => $e->getMessage()), 500);
    }
}

function acc_opt_valor($a, $k, $defecto)
{
    return is_array($a) && array_key_exists($k, $a) ? $a[$k] : $defecto;
}

function acc_opt_responder($datos, $codigo = 200)
{
    header('HTTP/1.1 ' . $codigo . ' ' . ($codigo === 200 ? 'OK' : 'Error'));
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode(array('acc_opt' => true, 'datos' => $datos));
    exit;
}

/* ---------- conexion a la base de datos, leida de la configuracion del CMS ---------- */

function acc_opt_config()
{
    $r = ACC_OPT_RAIZ;
    if (ACC_OPT_CMS === 'prestashop') {
        if (is_file("$r/app/config/parameters.php")) { // PrestaShop 1.7 y 8
            $c = include "$r/app/config/parameters.php";
            $c = $c['parameters'];
            return array('host' => $c['database_host'], 'puerto' => $c['database_port'], 'bd' => $c['database_name'],
                         'usuario' => $c['database_user'], 'clave' => $c['database_password'],
                         'prefijo' => $c['database_prefix']);
        }
        require "$r/config/settings.inc.php"; // PrestaShop 1.6: solo define() constantes
        return array('host' => _DB_SERVER_, 'puerto' => '', 'bd' => _DB_NAME_, 'usuario' => _DB_USER_,
                     'clave' => _DB_PASSWD_, 'prefijo' => _DB_PREFIX_);
    }
    if (ACC_OPT_CMS === 'joomla') {
        define('_JEXEC', 1);
        require "$r/configuration.php"; // solo la clase JConfig
        $c = new JConfig();
        return array('host' => $c->host, 'puerto' => '', 'bd' => $c->db, 'usuario' => $c->user,
                     'clave' => $c->password, 'prefijo' => $c->dbprefix);
    }
    if (ACC_OPT_CMS === 'drupal') {
        $app_root = $r;
        $site_path = 'sites/default';
        $databases = array();
        $settings = array();
        require "$r/sites/default/settings.php";
        $c = $databases['default']['default'];
        if (isset($c['driver']) && $c['driver'] !== 'mysql') {
            throw new Exception('Solo se admite Drupal con MySQL o MariaDB');
        }
        return array('host' => $c['host'], 'puerto' => isset($c['port']) ? $c['port'] : '', 'bd' => $c['database'],
                     'usuario' => $c['username'], 'clave' => $c['password'],
                     'prefijo' => isset($c['prefix']) && is_string($c['prefix']) ? $c['prefix'] : '');
    }
    throw new Exception('CMS no admitido');
}

function acc_opt_bd()
{
    static $pdo = null;
    static $prefijo = null;
    if ($pdo === null) {
        $c = acc_opt_config();
        $host = (string) $c['host'];
        $puerto = (string) $c['puerto'];
        if ($puerto === '' && preg_match('/^(.+):(\d+)$/', $host, $m)) {
            $host = $m[1];
            $puerto = $m[2];
        }
        if ($host !== '' && $host[0] === '/' || strpos($host, ':/') !== false) {
            $socket = $host[0] === '/' ? $host : substr($host, strpos($host, ':') + 1);
            $dsn = "mysql:unix_socket=$socket;dbname={$c['bd']};charset=utf8mb4";
        } else {
            $dsn = "mysql:host=$host;dbname={$c['bd']};charset=utf8mb4" . ($puerto !== '' ? ";port=$puerto" : '');
        }
        $pdo = new PDO($dsn, $c['usuario'], $c['clave'], array(PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION));
        $prefijo = (string) $c['prefijo'];
    }
    return array($pdo, $prefijo);
}

/** Tablas del CMS (con su prefijo), sin registros ni estadisticas, que no guardan contenido. */
function acc_opt_tablas()
{
    list($pdo, $prefijo) = acc_opt_bd();
    $sentencia = $pdo->prepare('SHOW TABLES LIKE ?');
    $sentencia->execute(array(str_replace(array('\\', '_', '%'), array('\\\\', '\\_', '\\%'), $prefijo) . '%'));
    $ignorar = '/^(connections|connections_source|connections_page|guest|log|pagenotfound|statssearch|search_word|'
        . 'search_index|mail|smarty_cache|smarty_lazy_cache|page_viewed|date_range|action_logs|session|'
        . 'cache_[a-z_]+|watchdog|sessions|redirect_404|cart|cart_product)$/';
    $salida = array();
    foreach ($sentencia->fetchAll(PDO::FETCH_COLUMN) as $t) {
        if (!preg_match($ignorar, substr($t, strlen($prefijo)))) {
            $salida[] = $t;
        }
    }
    return $salida;
}

/** Columnas de texto y clave primaria (simple o compuesta) de una tabla. */
function acc_opt_columnas($tabla)
{
    list($pdo) = acc_opt_bd();
    $pk = array();
    $textos = array();
    $todas = array();
    foreach ($pdo->query("SHOW COLUMNS FROM `$tabla`")->fetchAll(PDO::FETCH_ASSOC) as $c) {
        $todas[] = $c['Field'];
        if ($c['Key'] === 'PRI') {
            $pk[] = $c['Field'];
        }
        if (preg_match('/char|text/i', $c['Type'])) {
            $textos[] = $c['Field'];
        }
    }
    return array($pk, $textos, $todas);
}

/* ---------- lectura ---------- */

function acc_opt_estado($d)
{
    list($pdo, $prefijo) = acc_opt_bd();
    $salida = array('cms' => ACC_OPT_CMS, 'php' => PHP_VERSION, 'prefijo' => $prefijo,
                    'mysql' => $pdo->query('SELECT VERSION()')->fetchColumn(), 'tablas' => count(acc_opt_tablas()));
    if (ACC_OPT_CMS === 'prestashop') {
        $conf = array();
        $claves = array('PS_SHOP_DOMAIN', 'PS_SSL_ENABLED', 'PS_REWRITING_SETTINGS', 'PS_MULTISHOP_FEATURE_ACTIVE',
                        'PS_IMAGE_FORMAT', 'PS_SMARTY_CACHE', 'PS_HTACCESS_DISABLE_MULTIVIEWS');
        $marcas = implode(',', array_fill(0, count($claves), '?'));
        $s = $pdo->prepare("SELECT name, value FROM `{$prefijo}configuration` WHERE name IN ($marcas) OR name LIKE 'PS\\_%WEBP%' OR name LIKE 'PS\\_%AVIF%'");
        $s->execute($claves);
        foreach ($s->fetchAll(PDO::FETCH_ASSOC) as $f) {
            $conf[$f['name']] = $f['value'];
        }
        $salida['configuracion'] = $conf;
        try {
            $salida['tema'] = $pdo->query("SELECT theme_name FROM `{$prefijo}shop` ORDER BY id_shop LIMIT 1")->fetchColumn();
        } catch (Exception $e) {
            $salida['tema'] = null; // PrestaShop 1.6: tema en otra tabla
        }
        // PrestaShop 8: formatos de imagen que genera (WebP nativo).
        try {
            $flag = $pdo->query("SELECT state FROM `{$prefijo}feature_flag` WHERE name = 'multiple_image_format'")->fetchColumn();
            $salida['feature_flag_formatos'] = $flag === false ? null : (bool) $flag;
        } catch (Exception $e) {
            $salida['feature_flag_formatos'] = null;
        }
    }
    return $salida;
}

/** Busca valores que son solo el nombre del archivo (sin carpeta): los usan modulos que montan la ruta. */
function acc_opt_nombres($d)
{
    list($pdo, $prefijo) = acc_opt_bd();
    $nombres = array_slice(array_map('strval', (array) acc_opt_valor($d, 'nombres', array())), 0, 200);
    if (!$nombres) {
        return array();
    }
    $marcas = implode(',', array_fill(0, count($nombres), '?'));
    $salida = array();
    foreach (acc_opt_tablas() as $tabla) {
        list($pk, $textos) = acc_opt_columnas($tabla);
        foreach ($textos as $col) {
            $s = $pdo->prepare("SELECT `$col` AS v, COUNT(*) AS n FROM `$tabla` WHERE `$col` IN ($marcas) GROUP BY `$col`");
            $s->execute($nombres);
            foreach ($s->fetchAll(PDO::FETCH_ASSOC) as $f) {
                $salida[] = array('nombre' => $f['v'], 't' => substr($tabla, strlen($prefijo)), 'c' => $col, 'n' => (int) $f['n']);
            }
        }
    }
    return $salida;
}

/* ---------- cambio de referencias ---------- */

function acc_opt_es_serializado($v)
{
    if (!is_string($v) || strlen($v) < 4 || $v[1] !== ':') {
        return false;
    }
    if ($v === 'b:0;' || $v === 'N;') {
        return true;
    }
    return (bool) preg_match('/^(a:\d+:\{.*\}|O:\d+:".*|s:\d+:".*";|[bid]:[^;]+;)$/s', $v);
}

function acc_opt_deserializar($v)
{
    if (PHP_VERSION_ID >= 70000) {
        return @unserialize($v, array('allowed_classes' => false));
    }
    if (preg_match('/(^|[;{])[OC]:\d+:"/', $v)) {
        return false; // PHP 5: no se abre nada que lleve objetos
    }
    return @unserialize($v);
}

function acc_opt_cambiar_valor($valor, $patrones, &$problema)
{
    if (acc_opt_es_serializado($valor)) {
        $datos = acc_opt_deserializar($valor);
        if ($datos === false && $valor !== 'b:0;') {
            if (preg_replace($patrones[0], $patrones[1], $valor) !== $valor) {
                $problema = 'serializado que no se puede abrir con seguridad';
            }
            return $valor;
        }
        $nuevo = acc_opt_recorrer($datos, $patrones, $problema);
        return $problema ? $valor : serialize($nuevo);
    }
    return preg_replace($patrones[0], $patrones[1], $valor);
}

function acc_opt_recorrer($dato, $patrones, &$problema)
{
    if (is_string($dato)) {
        return acc_opt_cambiar_valor($dato, $patrones, $problema);
    }
    if (is_array($dato)) {
        $salida = array();
        foreach ($dato as $k => $v) {
            $salida[$k] = acc_opt_recorrer($v, $patrones, $problema);
        }
        return $salida;
    }
    if (is_object($dato)) {
        $plano = serialize($dato);
        if (preg_replace($patrones[0], $patrones[1], $plano) !== $plano) {
            $problema = 'objeto serializado';
        }
    }
    return $dato;
}

function acc_opt_patrones($pares)
{
    $buscar = array();
    $poner = array();
    foreach ($pares as $par) {
        // Forma normal y forma escapada de JSON ("\/").
        foreach (array(array($par[0], $par[1]), array(str_replace('/', '\\/', $par[0]), str_replace('/', '\\/', $par[1]))) as $v) {
            // Delante no puede haber letra, cifra, "_" o "-" (otra carpeta que acaba igual);
            // detras, nada que alargue el nombre.
            $buscar[] = '~(?<![A-Za-z0-9_\-])' . preg_quote($v[0], '~') . '(?![A-Za-z0-9_.\-])~';
            $poner[] = str_replace(array('\\', '$'), array('\\\\', '\\$'), $v[1]);
        }
    }
    return array($buscar, $poner);
}

/** Cambia las rutas antiguas por las nuevas en todas las tablas del CMS. */
function acc_opt_reemplazar($d)
{
    list($pdo, $prefijo) = acc_opt_bd();
    $pares = array();
    foreach ((array) acc_opt_valor($d, 'pares', array()) as $par) {
        if (is_array($par) && count($par) === 2 && preg_match('/\.(jpe?g|png|gif)$/i', (string) $par[0])
            && preg_match('/\.webp$/i', (string) $par[1])) {
            $pares[] = array((string) $par[0], (string) $par[1]);
        }
    }
    if (!$pares) {
        throw new Exception('Sin pares que cambiar');
    }
    $ensayo = (bool) acc_opt_valor($d, 'ensayo', false);
    $patrones = acc_opt_patrones($pares);
    $likes = array();
    foreach ($pares as $par) {
        foreach (array($par[0], str_replace('/', '\\/', $par[0])) as $v) {
            $likes[] = '%' . str_replace(array('\\', '_', '%'), array('\\\\', '\\_', '\\%'), $v) . '%';
        }
    }
    $likes = array_values(array_unique($likes));

    $filas = array();
    $problemas = array();
    $resumen = array();
    foreach (acc_opt_tablas() as $tabla) {
        list($pk, $textos) = acc_opt_columnas($tabla);
        if (!$textos) {
            continue;
        }
        $condiciones = array();
        $valores = array();
        foreach ($textos as $col) {
            foreach ($likes as $l) {
                $condiciones[] = "`$col` LIKE ?";
                $valores[] = $l;
            }
        }
        $sel = array();
        foreach (array_unique(array_merge($pk, $textos)) as $c) {
            $sel[] = "`$c`";
        }
        $s = $pdo->prepare('SELECT ' . implode(',', $sel) . " FROM `$tabla` WHERE " . implode(' OR ', $condiciones));
        $s->execute($valores);
        $corto = substr($tabla, strlen($prefijo));
        foreach ($s->fetchAll(PDO::FETCH_ASSOC) as $r) {
            $id = array();
            foreach ($pk as $c) {
                $id[$c] = $r[$c];
            }
            foreach ($textos as $col) {
                if ($r[$col] === null || $r[$col] === '') {
                    continue;
                }
                $problema = '';
                $nuevo = acc_opt_cambiar_valor($r[$col], $patrones, $problema);
                if ($problema || ($nuevo !== $r[$col] && !$pk)) {
                    $problemas[] = array('t' => $corto, 'id' => $id, 'c' => $col,
                                         'motivo' => $problema ? $problema : 'tabla sin clave primaria');
                    continue;
                }
                if ($nuevo === $r[$col]) {
                    continue;
                }
                if (!$ensayo) {
                    if (acc_opt_actualizar($tabla, $id, $col, $r[$col], $nuevo) !== 1) {
                        $problemas[] = array('t' => $corto, 'id' => $id, 'c' => $col, 'motivo' => 'cambio a la vez: no se toca');
                        continue;
                    }
                }
                $filas[] = array('t' => $tabla, 'pk' => $pk, 'id' => $id, 'c' => $col, 'antes' => $r[$col], 'despues' => $nuevo);
                $clave = $corto . '.' . $col;
                $resumen[$clave] = (isset($resumen[$clave]) ? $resumen[$clave] : 0) + 1;
            }
        }
    }
    return array('filas' => $filas, 'resumen' => (object) $resumen, 'problemas' => $problemas);
}

/** UPDATE con comprobacion optimista: solo si el valor sigue siendo el esperado. */
function acc_opt_actualizar($tabla, $id, $col, $antes, $despues)
{
    list($pdo) = acc_opt_bd();
    $donde = array("`$col` = ?");
    $valores = array($despues, $antes);
    foreach ($id as $c => $v) {
        $donde[] = "`$c` = ?";
        $valores[] = $v;
    }
    $s = $pdo->prepare("UPDATE `$tabla` SET `$col` = ? WHERE " . implode(' AND ', $donde) . ' LIMIT 1');
    $s->execute($valores);
    return $s->rowCount();
}

/** Devuelve los valores originales, solo donde nadie los ha cambiado despues. */
function acc_opt_restaurar($d)
{
    list($pdo) = acc_opt_bd();
    $tablas = acc_opt_tablas();
    $resultado = array();
    foreach ((array) acc_opt_valor($d, 'filas', array()) as $f) {
        $t = (string) acc_opt_valor($f, 't', '');
        $c = (string) acc_opt_valor($f, 'c', '');
        $id = (array) acc_opt_valor($f, 'id', array());
        if (!in_array($t, $tablas, true)) {
            $resultado[] = array('estado' => 'error', 'motivo' => "Tabla desconocida $t");
            continue;
        }
        list($pk, $textos, $todas) = acc_opt_columnas($t);
        if (!in_array($c, $textos, true) || !$id || array_diff(array_keys($id), $pk) || array_diff($pk, array_keys($id))) {
            $resultado[] = array('estado' => 'error', 'motivo' => "Columna o clave desconocida en $t");
            continue;
        }
        $donde = array();
        $valores = array();
        foreach ($id as $k => $v) {
            $donde[] = "`$k` = ?";
            $valores[] = $v;
        }
        $s = $pdo->prepare("SELECT `$c` FROM `$t` WHERE " . implode(' AND ', $donde));
        $s->execute($valores);
        $actual = $s->fetchColumn();
        if ($actual === $f['antes']) {
            $resultado[] = array('estado' => 'ya_estaba');
            continue;
        }
        if ($actual !== $f['despues']) {
            $resultado[] = array('estado' => 'conflicto', 'motivo' => "Alguien cambio $t $c despues: no se toca");
            continue;
        }
        $ok = acc_opt_actualizar($t, $id, $c, $f['despues'], $f['antes']);
        $resultado[] = array('estado' => $ok === 1 ? 'restaurada' : 'error', 'motivo' => $ok === 1 ? '' : 'no se pudo escribir');
    }
    return $resultado;
}

/* ---------- caches ---------- */

function acc_opt_vaciar_carpeta($carpeta, &$n)
{
    if (!is_dir($carpeta)) {
        return false;
    }
    $proteger = array('index.php', 'index.html', '.htaccess', 'web.config');
    foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($carpeta, FilesystemIterator::SKIP_DOTS),
                                           RecursiveIteratorIterator::CHILD_FIRST) as $f) {
        if ($f->isFile() && !in_array($f->getFilename(), $proteger, true) && @unlink($f->getPathname())) {
            $n++;
        }
    }
    return true;
}

/** Vacia las caches de plantillas y de paginas del CMS (lo mismo que su boton "vaciar cache"). */
function acc_opt_cache($d)
{
    list($pdo, $prefijo) = acc_opt_bd();
    $r = ACC_OPT_RAIZ;
    $hecho = array();
    $n = 0;
    $carpetas = array();
    if (ACC_OPT_CMS === 'prestashop') {
        $carpetas = array('cache/smarty/cache', 'cache/smarty/compile', 'var/cache/prod/smarty/cache',
                          'var/cache/prod/smarty/compile', 'var/cache/dev/smarty/cache', 'var/cache/dev/smarty/compile');
        foreach (array('smarty_cache', 'smarty_lazy_cache') as $t) {
            try {
                $pdo->exec("DELETE FROM `{$prefijo}$t`");
                $hecho[] = $t;
            } catch (Exception $e) {
                // la tabla no existe en esta version
            }
        }
    } elseif (ACC_OPT_CMS === 'joomla') {
        $carpetas = array('cache', 'administrator/cache');
    } elseif (ACC_OPT_CMS === 'drupal') {
        foreach (array('cache_page', 'cache_render', 'cache_dynamic_page_cache', 'cache_entity', 'cache_data') as $t) {
            try {
                $pdo->exec("DELETE FROM `{$prefijo}$t`");
                $hecho[] = $t;
            } catch (Exception $e) {
                // no existe
            }
        }
    }
    foreach ($carpetas as $c) {
        if (acc_opt_vaciar_carpeta("$r/$c", $n)) {
            $hecho[] = $c;
        }
    }
    if (function_exists('opcache_reset')) {
        @opcache_reset();
    }
    return array('caches' => $hecho, 'archivos' => $n);
}

function acc_opt_retirar($d)
{
    @unlink(sys_get_temp_dir() . '/acc_opt___ID___usadas.json');
    return array('borrado' => @unlink(__FILE__));
}
