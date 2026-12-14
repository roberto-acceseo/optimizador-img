#!/bin/sh
# Monta el WordPress de prueba con contenido que usa imagenes de todas las formas habituales.
set -e
cd "$(dirname "$0")"
mkdir -p medios
M=$(command -v magick || command -v convert)
$M -size 2400x1600 plasma:fractal -quality 95 medios/sofa-salon.jpg
$M -size 1600x1000 gradient:#06046A-#1ED746 -fill white -draw "circle 800,500 800,300" medios/logo-grande.png
$M -size 3000x2000 plasma:tomato-steelblue -quality 96 medios/cocina.jpg
docker compose up -d db wp
echo "Esperando a WordPress..."
for i in $(seq 1 60); do
  if docker compose run --rm cli core is-installed >/dev/null 2>&1 || docker compose run --rm cli db check >/dev/null 2>&1; then break; fi
  sleep 2
done
W="docker compose run --rm cli"
$W core install --url=http://localhost:8088 --title=Prueba --admin_user=admin --admin_password=admin-prueba --admin_email=admin@example.com --skip-email
$W rewrite structure '/%postname%/'
SOFA=$($W media import /medios/sofa-salon.jpg --porcelain | tr -d '\r')
LOGO=$($W media import /medios/logo-grande.png --porcelain | tr -d '\r')
COCINA=$($W media import /medios/cocina.jpg --porcelain | tr -d '\r')
U_SOFA=$($W eval "echo wp_get_attachment_url($SOFA);" | tr -d '\r')
U_SOFA_M=$($W eval "echo wp_get_attachment_image_url($SOFA,'medium');" | tr -d '\r')
U_LOGO=$($W eval "echo wp_get_attachment_url($LOGO);" | tr -d '\r')
U_COCINA_L=$($W eval "echo wp_get_attachment_image_url($COCINA,'large');" | tr -d '\r')
CONTENIDO="<!-- wp:image {\"id\":$SOFA} --><figure class=\"wp-block-image\"><img src=\"$U_SOFA\" class=\"wp-image-$SOFA\"/></figure><!-- /wp:image --><p>Texto con <a href=\"$U_LOGO\">enlace al logo</a> y miniatura <img src=\"$U_SOFA_M\"></p>"
POST=$($W post create --post_title="Entrada con imagenes" --post_status=publish --post_content="$CONTENIDO" --porcelain | tr -d '\r')
$W post meta set $POST _thumbnail_id $COCINA
# Datos al estilo Elementor (JSON con barras escapadas)
$W eval "update_post_meta($POST, '_elementor_data', wp_slash(wp_json_encode([['elType'=>'widget','settings'=>['image'=>['url'=>'$U_COCINA_L','id'=>$COCINA]]]])));"
# Opcion serializada al estilo de un widget o del tema
$W option update widget_media_image "{\"2\":{\"url\":\"$U_LOGO\",\"attachment_id\":$LOGO}}" --format=json
echo "IDS sofa=$SOFA logo=$LOGO cocina=$COCINA post=$POST"
