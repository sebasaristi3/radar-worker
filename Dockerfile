# Radar worker: la imagen oficial de gosom (scraper + Playwright) con Python encima.
# Un solo servicio en Railway. Sin puertos ni dominio público.
FROM gosom/google-maps-scraper:v1.30.1

USER root

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Atajo "gosom" al binario del scraper, sin depender de dónde lo puso la imagen.
RUN set -eu; \
    p="$(find / -xdev -type f -name 'google-maps-scraper' -perm -u+x 2>/dev/null | head -n 1)"; \
    test -n "$p"; \
    ln -sf "$p" /usr/local/bin/gosom; \
    echo "gosom encontrado en $p"

# Calentamiento: una corrida mínima para que gosom descargue ahora los navegadores de
# Playwright y no en la primera búsqueda real. Si falla, no importa: los descargará al usarse.
RUN printf 'pizzería en Medellín\n' > /tmp/q.txt \
 && (DISABLE_TELEMETRY=1 timeout 300 gosom -input /tmp/q.txt -results /tmp/r.csv \
        -depth 1 -exit-on-inactivity 30s > /tmp/calentamiento.log 2>&1 || true) \
 && rm -f /tmp/q.txt /tmp/r.csv /tmp/calentamiento.log

WORKDIR /app
COPY radar/ ./radar/
COPY app/ ./app/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DISABLE_TELEMETRY=1 \
    RADAR_WORKDIR=/tmp/radar

ENTRYPOINT ["python3", "-m", "app.main"]
