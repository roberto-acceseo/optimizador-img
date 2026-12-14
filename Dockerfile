FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends imagemagick pngquant openssh-client \
 && rm -rf /var/lib/apt/lists/* \
 # Debian limita mucho la memoria de ImageMagick: fotos grandes fallarian.
 && sed -i -e 's/name="memory" value="[^"]*"/name="memory" value="1GiB"/' \
           -e 's/name="disk" value="[^"]*"/name="disk" value="4GiB"/' \
           -e 's/name="width" value="[^"]*"/name="width" value="32KP"/' \
           -e 's/name="height" value="[^"]*"/name="height" value="32KP"/' /etc/ImageMagick-6/policy.xml

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

# Dentro del contenedor escucha en todas las interfaces; docker-compose solo publica en 127.0.0.1.
ENV OPTIMIZADOR_HOST=0.0.0.0 \
    OPTIMIZADOR_DATOS=/datos \
    OPTIMIZADOR_SSH_CONFIG=/root/.ssh/config \
    PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "-m", "app"]
