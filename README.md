# radar-worker

Backend worker de Radar: busca negocios en Google Maps con
[gosom/google-maps-scraper](https://github.com/gosom/google-maps-scraper), les pone un puntaje
según cuál de tus servicios les sirve más y los deja en una hoja de Google para que los
contactes uno por uno.

Corre en GitHub Actions con un botón. No necesita servidor, Docker en tu PC ni Railway.

> **Hay dos modos en este repositorio.** Lo de abajo es el modo de GitHub Actions + hoja de
> Google, para tu propia prospección. El **worker de Radar** (Railway + Supabase, para la
> herramienta con usuarios) vive en `app/` y se explica en [docs/worker.md](docs/worker.md).

## Qué hace cada búsqueda

1. gosom busca en Maps lo que escribas (por ejemplo `comidas rápidas en Laureles Medellín`).
2. `radar/procesar.py` limpia los datos:
   - quita negocios repetidos, cerrados y sin teléfono ni correo;
   - deja el teléfono sin +57 y marca si es celular, con su link de WhatsApp;
   - distingue si el negocio no tiene web, solo tiene una red social o tiene web propia.
3. Le pone a cada negocio un puntaje de 0 a 100 para cada servicio y escoge el más alto:
   - **TransfeOK:** comida o tiendas con domicilio, pedidos en línea, celular y muchas reseñas.
   - **Cotizador:** instaladores y técnicos en campo con celular y sin web.
   - **Landing:** sin web o solo con red social, buena calificación y reseñas.
   - **Chatbot:** clínicas, estética y similares, sobre todo si las reseñas dicen que no contestan.

   La columna `razones` explica en palabras por qué sacó ese puntaje.
4. `radar/enviar_hoja.py` manda a la hoja los que pasan el puntaje mínimo. Los que ya estaban
   no se repiten, así tus notas y estados no se pierden.

## Configuración (una sola vez)

### 1. La hoja de Google

1. Crea una hoja nueva en tu Drive, por ejemplo `Radar prospectos`.
2. Ve a **Extensiones > Apps Script**, borra lo que haya y pega `apps-script/Codigo.gs`. Guarda.
3. En **Configuración del proyecto** (engranaje) > **Propiedades del script**, agrega
   `TOKEN` con una clave larga que inventes (por ejemplo 30 letras y números al azar).
4. **Implementar > Nueva implementación**, tipo **Aplicación web**.
   - Ejecutar como: **Yo**.
   - Quién tiene acceso: **Cualquier persona** (la clave TOKEN es la que protege la hoja).
5. Autoriza los permisos y copia la **URL de la aplicación web**.

### 2. Los secretos en GitHub

En este repositorio: **Settings > Secrets and variables > Actions > New repository secret**.

| Nombre | Valor |
| --- | --- |
| `RADAR_HOJA_URL` | La URL de la aplicación web del paso anterior |
| `RADAR_HOJA_TOKEN` | La misma clave que pusiste en `TOKEN` |

## Cómo buscar

**Actions > Buscar negocios > Run workflow**, escribe la búsqueda y dale **Run workflow**.

- **profundidad:** 1 trae pocos negocios y es rápido; 10 trae muchos y gasta más minutos. Empieza con 3.
- **emails:** visita la web de cada negocio para buscar correos. Es más lento.
- **modo rápido:** más veloz pero sin reseñas (el Chatbot pierde su mejor señal). Necesita
  coordenadas, por ejemplo `6.2442,-75.5812` para el centro de Medellín.
- **puntaje mínimo:** 40 por defecto. Súbelo si llegan demasiados.

Cuando termine, el registro muestra solo cuántos negocios encontró, cuántos descartó y cuántos
llegaron a la hoja. Los nombres y teléfonos solo quedan en tu hoja.

## Importante

- **El repositorio es público.** Nunca subas resultados, CSV ni claves. El `.gitignore` ya los
  excluye y el flujo no imprime ni guarda datos de negocios en GitHub.
- **Los términos de Google no permiten el scraping.** Úsalo en volúmenes pequeños, para tu
  propia prospección.
- **Contacta a mano**, uno por uno, desde tu WhatsApp, en los horarios de la Ley 2300
  (lunes a viernes de 7 a. m. a 7 p. m., sábados de 8 a. m. a 3 p. m.). Si alguien dice que no,
  márcalo en la hoja y no le vuelvas a escribir.

## Pruebas

```bash
python3 -m unittest -v
```

Usan datos inventados en `tests/datos/ejemplo.csv`.
