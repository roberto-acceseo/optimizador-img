#!/bin/sh
# Deja las webs de prueba en un estado conocido (se puede repetir). Requiere: docker compose up -d
set -e
cd "$(dirname "$0")"
MAGICK=$(command -v magick || command -v convert)
sql() { docker exec -i optimizador-cms-prueba-bd-1 mariadb -uroot -pprueba "$1"; }
foto() { # foto <destino> <ancho>x<alto>
  mkdir -p "$(dirname "$1")"; rm -f "${1%.*}.webp"
  $MAGICK -size "$2" plasma:fractal -seed 7 -blur 0x1 -quality 95 "$1"
}

for s in ps16:8091 ps17:8092 ps8:8093; do
  d=${s%%:*}; puerto=${s##*:}
  foto $d/img/cms/banner-tienda.jpg 1600x900
  foto $d/img/cms/plano.png 900x600
  foto $d/img/cms/suelta.jpg 800x600          # no la enlaza nadie: no debe convertirse
  slider=modules/ps_imageslider/images; [ $d = ps16 ] && slider=modules/homeslider/images
  foto $d/$slider/sample-1.jpg 1200x500       # el slider la guarda solo por nombre: no debe tocarse
  rm -f $d/.htaccess.acc-prueba
  sql $d <<SQL
UPDATE ps_cms_lang SET content = '<h2>Sobre nosotros</h2><p><img src="/img/cms/banner-tienda.jpg" alt="Tienda" width="1600" height="900" /></p><p><img src="http://localhost:$puerto/img/cms/plano.png" alt="Plano" /></p>' WHERE id_cms = 4;
DELETE FROM ps_configuration WHERE name LIKE 'ACC_PRUEBA%';
INSERT INTO ps_configuration (name, value, date_add, date_upd) VALUES
 ('ACC_PRUEBA_SERIAL', 'a:2:{s:6:"imagen";s:25:"img/cms/banner-tienda.jpg";s:5:"texto";s:4:"hola";}', NOW(), NOW()),
 ('ACC_PRUEBA_JSON', '{"img":"\\\\/img\\\\/cms\\\\/plano.png"}', NOW(), NOW()),
 ('ACC_PRUEBA_SENUELO', 'otraimg/cms/banner-tienda.jpg y img/cms/banner-tienda.jpgx', NOW(), NOW());
SQL
done

# Joomla: un articulo con imagen en el texto y en su campo de imagen (JSON con #joomlaImage).
foto joomla/images/prueba/portada.jpg 1600x900
foto joomla/images/prueba/detalle.png 900x600
sql joomla <<'SQL'
DELETE FROM joom_content WHERE alias = 'articulo-prueba';
INSERT INTO joom_content (id, asset_id, title, alias, introtext, `fulltext`, state, catid, created, created_by, modified, modified_by,
  publish_up, images, urls, attribs, metakey, metadesc, metadata, access, language, featured, version, hits, note)
VALUES (900, 0, 'Articulo de prueba', 'articulo-prueba',
  '<p><img src="images/prueba/portada.jpg" alt="Portada"></p><p><img src="/images/prueba/detalle.png" alt="Detalle"></p>', '', 1, 2,
  NOW(), 0, NOW(), 0, NOW(),
  '{"image_intro":"images\\/prueba\\/portada.jpg#joomlaImage:\\/\\/local-images\\/prueba\\/portada.jpg?width=1600&height=900","image_intro_alt":"","float_intro":"","image_intro_caption":"","image_fulltext":"","image_fulltext_alt":"","float_fulltext":"","image_fulltext_caption":""}',
  '{}', '{}', '', '', '{}', 1, '*', 0, 1, 0, '');
SQL
echo "Listo"
