# Worker de Radar (Railway + Supabase)

Servicio que toma búsquedas de la tabla `searches` de Supabase, las ejecuta con gosom, limpia y
puntúa los negocios, y los guarda en `businesses` y `search_results`.

No tiene servidor web ni puertos abiertos. Un solo servicio en Railway, con la imagen de gosom y
Python en el mismo contenedor.

## Qué hace, en orden

1. Cada 10 segundos pide la siguiente búsqueda con `claim_next_search()`. La función la marca
   `running` sin pisarse con otra instancia.
2. **Caché de 30 días:** si hay una búsqueda terminada con el mismo nicho, lugar e idioma (igual o
   más profunda, con correos si ahora se piden), copia sus filas de `search_results` y termina sin
   abrir el navegador.
3. Si no, lanza gosom (`-depth`, `-lang`, `-c 2`, `-exit-on-inactivity 3m`, `-email` si se pidió),
   con un tiempo máximo de 25 minutos. Si se corta por tiempo, guarda lo que alcanzó y lo avisa
   en `searches.error`.
4. `app/enrich.py` limpia cada fila: teléfono (E.164 y si es celular, solo Colombia por ahora),
   tipo de sitio (`none`, `own`, `social`), enlace de WhatsApp, redes y correos. Los correos se
   validan porque gosom a veces trae los de la plantilla web, la plataforma o otros negocios.
5. `app/score.py` calcula el puntaje v1 (0 a 100) con sus razones en español.
6. Guarda los negocios con upsert por `external_id` (no pisa `first_seen_at`) y las filas de
   `search_results` en el orden en que gosom las entregó.
7. Cierra la búsqueda en `completed` o `failed`. Solo si sigue en `running`: si el usuario la
   canceló, se respeta.

Si el servicio se apaga a mitad de una búsqueda (por ejemplo, un nuevo despliegue), la devuelve a la
cola. Si el proceso muere de golpe, una búsqueda en `running` por más de 45 minutos se marca
`failed` con un mensaje para volver a lanzarla.

## Variables de entorno

| Variable | Obligatoria | Qué es |
| --- | --- | --- |
| `SUPABASE_URL` | Sí | `https://<ref>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Sí | Clave `service_role` (o la clave secreta nueva). **Solo en Railway, nunca en el repositorio ni en un chat.** |
| `POLL_SECONDS` | No (10) | Cada cuánto revisa la cola |
| `GOSOM_CONCURRENCY` | No (2) | Valor de `-c` de gosom; más = más memoria |
| `SEARCH_TIMEOUT_MIN` | No (25) | Tiempo máximo por búsqueda |
| `STALE_RUNNING_MIN` | No (45) | A partir de cuándo una búsqueda en `running` se da por perdida |
| `CACHE_DAYS` | No (30) | Días de validez de la caché; `0` la apaga |

## Registros

Los registros solo llevan identificadores cortos y conteos. Nunca nombres, teléfonos ni correos de
negocios.

## Pruebas

```
python3 -m pytest -q tests
```

Las pruebas del worker son `tests/test_worker_*.py`. Las de `tests/test_procesar.py` son de la
versión con GitHub Actions y la hoja de Google, que sigue intacta.

## Lo que el puntaje v1 mide (y lo que no)

Suma: sin sitio web +35 (o solo red social +30), sin enlace de WhatsApp conocido +15, calificación
menor a 4,0 +10, menos de 20 reseñas +10, teléfono móvil +10, sin email público +5. Tope 100.

"Sin enlace de WhatsApp conocido" se mira en el campo del sitio y en los enlaces que gosom
entrega (menú, pedidos, reservas). El worker no visita las páginas de los negocios, así que casi
todos los negocios con sitio propio reciben esos +15. Si en la beta ese dato pesa, se agrega una
visita ligera a la página de inicio como paso opcional.
