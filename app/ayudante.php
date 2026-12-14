<?php
/**
 * Ayudante temporal del Optimizador de imagenes (acceseo).
 *
 * Lo sube la herramienta a wp-content/mu-plugins/, lo usa unos minutos y lo borra.
 * - En una visita normal no hace nada.
 * - Solo atiende peticiones firmadas con una clave secreta de un solo uso.
 * - Caduca solo: pasada la hora limite se borra en la siguiente visita.
 * - No guarda nada en la web: la copia de cada fila que cambia viaja en la respuesta.
 *   Lo unico temporal es la lista de peticiones ya usadas, que se borra al retirarlo.
 * - Solo hace las acciones de la lista. No ejecuta SQL ni PHP que le llegue de fuera.
 */
if (!defined('ABSPATH')) {
    exit;
}

if (time() > __EXPIRA__) {
    @unlink(__FILE__);
    return;
}

if (!isset($_POST['__PARAM__'])) {
    return;
}

add_action('wp_loaded', 'acc_opt___ID___atender', 0);

function acc_opt___ID___atender()
{
    $secreto = '__SECRETO__';
    $cuerpo = wp_unslash($_POST['__PARAM__']);
    $firma = isset($_POST['firma']) ? (string) wp_unslash($_POST['firma']) : '';
    if (!is_string($cuerpo) || !hash_equals(hash_hmac('sha256', $cuerpo, $secreto), $firma)) {
        status_header(404);
        exit;
    }
    $p = json_decode($cuerpo, true);
    if (!is_array($p) || abs(time() - (int) ($p['ts'] ?? 0)) > 300) {
        acc_opt___ID___responder(['error' => 'Peticion caducada: revisa la hora del equipo'], 400);
    }
    $usadas = get_transient('acc_opt___ID___usadas');
    $usadas = is_array($usadas) ? $usadas : [];
    $nonce = (string) ($p['nonce'] ?? '');
    if ($nonce === '' || in_array($nonce, $usadas, true)) {
        acc_opt___ID___responder(['error' => 'Peticion repetida'], 400);
    }
    $usadas[] = $nonce;
    set_transient('acc_opt___ID___usadas', array_slice($usadas, -500), HOUR_IN_SECONDS);

    @set_time_limit(300);
    $datos = is_array($p['datos'] ?? null) ? $p['datos'] : [];
    $acciones = [
        'estado' => 'acc_opt___ID___estado',
        'adjuntos' => 'acc_opt___ID___adjuntos',
        'registrar' => 'acc_opt___ID___registrar',
        'reemplazar' => 'acc_opt___ID___reemplazar',
        'restaurar' => 'acc_opt___ID___restaurar',
        'urls' => 'acc_opt___ID___urls',
        'cache' => 'acc_opt___ID___cache',
        'retirar' => 'acc_opt___ID___retirar',
    ];
    $accion = (string) ($p['accion'] ?? '');
    if (!isset($acciones[$accion])) {
        acc_opt___ID___responder(['error' => 'Accion no permitida'], 400);
    }
    try {
        acc_opt___ID___responder(call_user_func($acciones[$accion], $datos));
    } catch (Throwable $e) {
        acc_opt___ID___responder(['error' => $e->getMessage()], 500);
    }
}

function acc_opt___ID___responder($datos, $codigo = 200)
{
    nocache_headers();
    status_header($codigo);
    header('Content-Type: application/json; charset=utf-8');
    echo wp_json_encode(['acc_opt' => true, 'datos' => $datos]);
    exit;
}

/* ---------- lectura ---------- */

function acc_opt___ID___estado($d)
{
    global $wpdb;
    if (!function_exists('get_plugins')) {
        require_once ABSPATH . 'wp-admin/includes/plugin.php';
    }
    $activos = [];
    foreach ((array) get_option('active_plugins', []) as $p) {
        $activos[] = dirname($p) === '.' ? $p : dirname($p);
    }
    $subidas = wp_get_upload_dir();
    return [
        'wordpress' => get_bloginfo('version'),
        'php' => PHP_VERSION,
        'prefijo' => $wpdb->prefix,
        'multisitio' => is_multisite(),
        'home' => home_url('/'),
        'subidas_url' => $subidas['baseurl'],
        'webp_en_servidor' => wp_image_editor_supports(['mime_type' => 'image/webp']),
        'plugins' => $activos,
    ];
}

/** Busca la ficha de la biblioteca de cada archivo (original, tamano o -scaled). */
function acc_opt___ID___adjuntos($d)
{
    global $wpdb;
    $rutas = array_slice(array_map('strval', (array) ($d['rutas'] ?? [])), 0, 2000);
    $candidatas = [];
    foreach ($rutas as $r) {
        $dir = dirname($r) === '.' ? '' : dirname($r) . '/';
        $info = pathinfo($r);
        $base = preg_replace('/-\d+x\d+$/', '', $info['filename']);
        $ext = isset($info['extension']) ? '.' . $info['extension'] : '';
        foreach ([$r, $dir . $base . $ext, $dir . $base . '-scaled' . $ext,
                  $dir . preg_replace('/-scaled$/', '', $base) . '-scaled' . $ext] as $c) {
            $candidatas[$c] = true;
        }
    }
    if (!$candidatas) {
        return ['adjuntos' => [], 'sin_adjunto' => $rutas];
    }
    $lista = array_keys($candidatas);
    $marcas = implode(',', array_fill(0, count($lista), '%s'));
    $filas = $wpdb->get_results($wpdb->prepare(
        "SELECT post_id, meta_value FROM {$wpdb->postmeta} WHERE meta_key = '_wp_attached_file' AND meta_value IN ($marcas)",
        $lista
    ));
    $adjuntos = [];
    $cubiertas = [];
    foreach ($filas as $f) {
        $id = (int) $f->post_id;
        $meta = wp_get_attachment_metadata($id, true);
        $dir = dirname($f->meta_value) === '.' ? '' : dirname($f->meta_value) . '/';
        $archivos = [$f->meta_value];
        if (is_array($meta)) {
            foreach ((array) ($meta['sizes'] ?? []) as $t) {
                if (!empty($t['file'])) {
                    $archivos[] = $dir . $t['file'];
                }
            }
            if (!empty($meta['original_image'])) {
                $archivos[] = $dir . $meta['original_image'];
            }
        }
        $archivos = array_values(array_unique($archivos));
        $adjuntos[$id] = [
            'id' => $id,
            'titulo' => get_the_title($id),
            'mime' => get_post_mime_type($id),
            'archivo' => $f->meta_value,
            'archivos' => $archivos,
            'meta' => $meta,
        ];
        foreach ($archivos as $a) {
            $cubiertas[$a] = true;
        }
    }
    $sin = [];
    foreach ($rutas as $r) {
        if (!isset($cubiertas[$r])) {
            $sin[] = $r;
        }
    }
    return ['adjuntos' => array_values($adjuntos), 'sin_adjunto' => $sin];
}

function acc_opt___ID___urls($d)
{
    $salida = [];
    foreach (array_slice(array_map('intval', (array) ($d['ids'] ?? [])), 0, 500) as $id) {
        $post = get_post($id);
        if ($post && $post->post_status === 'publish' && is_post_type_viewable($post->post_type)) {
            $salida[] = ['id' => $id, 'titulo' => get_the_title($id), 'tipo' => $post->post_type, 'url' => get_permalink($id)];
        }
    }
    return $salida;
}

/* ---------- escritura ---------- */

/** Hace que la ficha de la imagen apunte al WebP, sin cambiar su numero (ID). */
function acc_opt___ID___registrar($d)
{
    global $wpdb;
    $id = (int) ($d['id'] ?? 0);
    $nuevo = (array) ($d['nuevo'] ?? []);
    $ensayo = !empty($d['ensayo']);
    $post = get_post($id);
    if (!$post || $post->post_type !== 'attachment') {
        throw new Exception("La imagen $id no existe en la biblioteca");
    }
    $archivo_antes = get_post_meta($id, '_wp_attached_file', true);
    if ($archivo_antes !== ($d['archivo_esperado'] ?? null)) {
        throw new Exception("La imagen $id ha cambiado desde la simulacion");
    }
    $meta = wp_get_attachment_metadata($id, true);
    $meta = is_array($meta) ? $meta : [];
    $mapa = (array) ($nuevo['archivos'] ?? []); // nombre antiguo => [nombre nuevo, peso]
    $nuevo_meta = $meta;
    if (!empty($meta['file']) && isset($mapa[basename($meta['file'])])) {
        $nuevo_meta['file'] = dirname($meta['file']) === '.' ? $mapa[basename($meta['file'])][0]
            : dirname($meta['file']) . '/' . $mapa[basename($meta['file'])][0];
        $nuevo_meta['filesize'] = (int) $mapa[basename($meta['file'])][1];
    }
    foreach ((array) ($meta['sizes'] ?? []) as $nombre => $t) {
        if (!empty($t['file']) && isset($mapa[$t['file']])) {
            $nuevo_meta['sizes'][$nombre]['file'] = $mapa[$t['file']][0];
            $nuevo_meta['sizes'][$nombre]['mime-type'] = 'image/webp';
            $nuevo_meta['sizes'][$nombre]['filesize'] = (int) $mapa[$t['file']][1];
        }
    }
    if (!empty($meta['original_image']) && isset($mapa[$meta['original_image']])) {
        $nuevo_meta['original_image'] = $mapa[$meta['original_image']][0];
    }
    if (!isset($mapa[basename($archivo_antes)])) {
        throw new Exception("Falta la version WebP del archivo principal de la imagen $id");
    }
    $dir = dirname($archivo_antes) === '.' ? '' : dirname($archivo_antes) . '/';
    $archivo_nuevo = $dir . $mapa[basename($archivo_antes)][0];

    $cambios = [
        [$wpdb->posts, 'ID', $id, 'post_mime_type', $post->post_mime_type, 'image/webp'],
    ];
    foreach (['_wp_attached_file' => $archivo_nuevo, '_wp_attachment_metadata' => maybe_serialize($nuevo_meta)] as $clave => $valor) {
        $fila = $wpdb->get_row($wpdb->prepare(
            "SELECT meta_id, meta_value FROM {$wpdb->postmeta} WHERE post_id = %d AND meta_key = %s LIMIT 1", $id, $clave));
        if ($fila) {
            $cambios[] = [$wpdb->postmeta, 'meta_id', (int) $fila->meta_id, 'meta_value', $fila->meta_value, $valor];
        }
    }
    $filas = [];
    foreach ($cambios as $c) {
        list($tabla, $pk, $pk_valor, $col, $antes, $despues) = $c;
        if ($antes === $despues) {
            continue;
        }
        if (!$ensayo) {
            $ok = $wpdb->update($tabla, [$col => $despues], [$pk => $pk_valor, $col => $antes]);
            if ($ok !== 1) {
                throw new Exception("No se pudo actualizar $tabla $pk_valor: " . $wpdb->last_error);
            }
        }
        $filas[] = ['t' => $tabla, 'pk' => $pk, 'id' => $pk_valor, 'c' => $col, 'antes' => $antes, 'despues' => $despues, 'post' => $id];
    }
    if (!$ensayo) {
        clean_post_cache($id);
    }
    return ['filas' => $filas];
}

/** Recorre un valor (texto, serializado o JSON escapado) y cambia las rutas. */
function acc_opt___ID___cambiar_texto($texto, $patrones)
{
    return preg_replace($patrones[0], $patrones[1], $texto);
}

function acc_opt___ID___cambiar_valor($valor, $patrones, &$problema)
{
    if (is_serialized($valor)) {
        $datos = @unserialize($valor, ['allowed_classes' => false]);
        if ($datos === false && $valor !== serialize(false)) {
            $problema = 'serializado ilegible';
            return $valor;
        }
        $nuevo = acc_opt___ID___recorrer($datos, $patrones, $problema);
        return $problema ? $valor : serialize($nuevo);
    }
    return acc_opt___ID___cambiar_texto($valor, $patrones);
}

function acc_opt___ID___recorrer($dato, $patrones, &$problema)
{
    if (is_string($dato)) {
        if (is_serialized($dato)) {
            return acc_opt___ID___cambiar_valor($dato, $patrones, $problema);
        }
        return acc_opt___ID___cambiar_texto($dato, $patrones);
    }
    if (is_array($dato)) {
        $salida = [];
        foreach ($dato as $k => $v) {
            $salida[$k] = acc_opt___ID___recorrer($v, $patrones, $problema);
        }
        return $salida;
    }
    if (is_object($dato)) {
        // Objeto de una clase que no cargamos (por seguridad): si dentro esta la ruta, no se toca.
        $plano = serialize($dato);
        if (acc_opt___ID___cambiar_texto($plano, $patrones) !== $plano) {
            $problema = 'objeto serializado';
        }
        return $dato;
    }
    return $dato;
}

function acc_opt___ID___patrones($pares)
{
    $buscar = [];
    $poner = [];
    foreach ($pares as $par) {
        list($viejo, $nuevo) = $par;
        // Forma normal y forma escapada de JSON (Elementor y otros maquetadores guardan "\/").
        foreach ([[$viejo, $nuevo], [str_replace('/', '\\/', $viejo), str_replace('/', '\\/', $nuevo)]] as $v) {
            $buscar[] = '~' . preg_quote($v[0], '~') . '(?![A-Za-z0-9_.\-])~';
            $poner[] = str_replace(['\\', '$'], ['\\\\', '\\$'], $v[1]);
        }
    }
    return [$buscar, $poner];
}

/** Cambia las rutas antiguas por las nuevas en todas las tablas de WordPress. */
function acc_opt___ID___reemplazar($d)
{
    global $wpdb;
    $pares = [];
    foreach ((array) ($d['pares'] ?? []) as $par) {
        if (is_array($par) && count($par) === 2 && strpos((string) $par[0], 'uploads/') !== false) {
            $pares[] = [(string) $par[0], (string) $par[1]];
        }
    }
    if (!$pares) {
        throw new Exception('Sin pares que cambiar');
    }
    $ensayo = !empty($d['ensayo']);
    $patrones = acc_opt___ID___patrones($pares);
    // Una sola busqueda por imagen: la raiz comun de todos sus tamanos ("2020/07/foto" cubre
    // foto.jpg, foto-300x200.jpg y foto-scaled.jpg). El cambio exacto lo hacen despues los patrones.
    $raices = [];
    foreach ($pares as $par) {
        $sin_ext = preg_replace('/\.[A-Za-z0-9]+$/', '', $par[0]);
        $raiz = preg_replace('/(-\d+x\d+|-scaled|-rotated|-e\d{10,})+$/', '', $sin_ext);
        $raices[$raiz] = true;
    }
    $likes = [];
    foreach (array_keys($raices) as $raiz) {
        $likes[] = '%' . $wpdb->esc_like($raiz) . '%';
        $likes[] = '%' . $wpdb->esc_like(str_replace('/', '\\/', $raiz)) . '%';
    }

    $filas = [];
    $problemas = [];
    $resumen = [];
    $tablas = $wpdb->get_col($wpdb->prepare('SHOW TABLES LIKE %s', $wpdb->esc_like($wpdb->prefix) . '%'));
    $ignorar = '/^(wf|wfls_|actionscheduler_logs|woocommerce_sessions|woocommerce_log|wc_admin_notes|wc_rate_limits|'
        . 'wc_order_stats|wc_order_product_lookup|wc_customer_lookup|wc_webhooks|wc_download_log|'
        . 'redirection_logs|redirection_404|yoast_seo_links|yoast_migrations|mail_queue|fsmpt_email_logs|fsmpt_|'
        . 'litespeed_|itsec_|aiowps_|simple_history|wpmailsmtp_|statistics|slim_|koko_|wp_rocket_|e_submissions|'
        . 'gf_entry|frmt_|imunify)/i';
    foreach ($tablas as $tabla) {
        $corto = substr($tabla, strlen($wpdb->prefix));
        if (preg_match($ignorar, $corto) || preg_match('/(_logs?|_log_|_stats|_sessions|_cache)$/i', $corto)) {
            continue;
        }
        $columnas = $wpdb->get_results("SHOW COLUMNS FROM `$tabla`");
        $pk = null;
        $textos = [];
        foreach ($columnas as $c) {
            if ($c->Key === 'PRI') {
                $pk = $pk === null ? $c->Field : false; // clave compuesta: no se toca
            }
            if (preg_match('/text/i', $c->Type)
                || (preg_match('/char\((\d+)\)/i', $c->Type, $m) && (int) $m[1] >= 40)) {
                $textos[] = $c->Field;
            }
        }
        if (!$pk || !$textos) {
            continue;
        }
        foreach ($textos as $col) {
            if ($tabla === $wpdb->posts && $col === 'guid') {
                continue; // el guid no se cambia nunca (recomendacion de WordPress)
            }
            $donde = implode(' OR ', array_fill(0, count($likes), "`$col` LIKE %s"));
            $extra = '';
            if ($tabla === $wpdb->posts) {
                $extra = ", `post_type`";
            } elseif ($tabla === $wpdb->postmeta) {
                $extra = ", `post_id`";
            }
            $resultado = $wpdb->get_results($wpdb->prepare(
                "SELECT `$pk` AS pk, `$col` AS valor$extra FROM `$tabla` WHERE $donde", $likes));
            foreach ($resultado as $r) {
                if ($tabla === $wpdb->posts && isset($r->post_type) && $r->post_type === 'revision') {
                    continue; // las revisiones antiguas se quedan como estaban
                }
                $problema = '';
                $nuevo = acc_opt___ID___cambiar_valor($r->valor, $patrones, $problema);
                if ($problema) {
                    $problemas[] = ['t' => $tabla, 'id' => $r->pk, 'c' => $col, 'motivo' => $problema];
                    continue;
                }
                if ($nuevo === $r->valor) {
                    continue;
                }
                if (!$ensayo) {
                    $ok = $wpdb->update($tabla, [$col => $nuevo], [$pk => $r->pk, $col => $r->valor]);
                    if ($ok !== 1) {
                        $problemas[] = ['t' => $tabla, 'id' => $r->pk, 'c' => $col, 'motivo' => 'cambio a la vez: no se toca'];
                        continue;
                    }
                }
                $post = $tabla === $wpdb->posts ? (int) $r->pk : (isset($r->post_id) ? (int) $r->post_id : null);
                $filas[] = ['t' => $tabla, 'pk' => $pk, 'id' => $r->pk, 'c' => $col,
                            'antes' => $r->valor, 'despues' => $nuevo, 'post' => $post];
                $clave = str_replace($wpdb->prefix, '', $tabla) . '.' . $col;
                $resumen[$clave] = ($resumen[$clave] ?? 0) + 1;
                if ($post && !$ensayo) {
                    clean_post_cache($post);
                }
            }
        }
    }
    if (!$ensayo) {
        wp_cache_flush();
    }
    return ['filas' => $filas, 'resumen' => (object) $resumen, 'problemas' => $problemas];
}

/** Devuelve los valores originales, solo donde nadie los ha cambiado despues. */
function acc_opt___ID___restaurar($d)
{
    global $wpdb;
    $tablas = $wpdb->get_col($wpdb->prepare('SHOW TABLES LIKE %s', $wpdb->esc_like($wpdb->prefix) . '%'));
    $resultado = [];
    foreach ((array) ($d['filas'] ?? []) as $f) {
        $t = (string) ($f['t'] ?? '');
        $pk = (string) ($f['pk'] ?? '');
        $c = (string) ($f['c'] ?? '');
        if (!in_array($t, $tablas, true)) {
            $resultado[] = ['estado' => 'error', 'motivo' => "Tabla desconocida $t"];
            continue;
        }
        $cols = $wpdb->get_col("SHOW COLUMNS FROM `$t`");
        if (!in_array($pk, $cols, true) || !in_array($c, $cols, true)) {
            $resultado[] = ['estado' => 'error', 'motivo' => "Columna desconocida $c"];
            continue;
        }
        $actual = $wpdb->get_var($wpdb->prepare("SELECT `$c` FROM `$t` WHERE `$pk` = %s", $f['id']));
        if ($actual === $f['antes']) {
            $resultado[] = ['estado' => 'ya_estaba'];
            continue;
        }
        if ($actual !== $f['despues']) {
            $resultado[] = ['estado' => 'conflicto', 'motivo' => "Alguien cambio $t $c {$f['id']} despues: no se toca"];
            continue;
        }
        $ok = $wpdb->update($t, [$c => $f['antes']], [$pk => $f['id'], $c => $f['despues']]);
        $resultado[] = ['estado' => $ok === 1 ? 'restaurada' : 'error', 'motivo' => $ok === 1 ? '' : $wpdb->last_error];
        if (!empty($f['post'])) {
            clean_post_cache((int) $f['post']);
        }
    }
    wp_cache_flush();
    return $resultado;
}

/** Vacia las caches que haya. */
function acc_opt___ID___cache($d)
{
    $hecho = ['wordpress'];
    wp_cache_flush();
    if (class_exists('\Elementor\Plugin') && isset(\Elementor\Plugin::$instance->files_manager)) {
        \Elementor\Plugin::$instance->files_manager->clear_cache();
        $hecho[] = 'elementor';
    }
    if (function_exists('rocket_clean_domain')) {
        rocket_clean_domain();
        $hecho[] = 'wp-rocket';
    }
    if (has_action('litespeed_purge_all') || defined('LSCWP_V')) {
        do_action('litespeed_purge_all');
        $hecho[] = 'litespeed';
    }
    if (function_exists('w3tc_flush_all')) {
        w3tc_flush_all();
        $hecho[] = 'w3tc';
    }
    if (function_exists('wp_cache_clear_cache')) {
        wp_cache_clear_cache();
        $hecho[] = 'wp-super-cache';
    }
    if (function_exists('sg_cachepress_purge_cache')) {
        sg_cachepress_purge_cache();
        $hecho[] = 'siteground';
    }
    return $hecho;
}

function acc_opt___ID___retirar($d)
{
    delete_transient('acc_opt___ID___usadas');
    $borrado = @unlink(__FILE__);
    return ['borrado' => $borrado];
}
