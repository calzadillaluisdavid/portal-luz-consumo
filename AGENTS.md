# AGENTS.md — LuzHoy (`https://luz.utilhoy.com.es/`)

## Propósito y público
Consulta diaria del precio oficial de la luz PVPC en España (`es-ES`) conectado a Red Eléctrica de España (REE) hora a hora, junto con calculadoras de coste real en euros de 12 electrodomésticos.

## Stack y estructura
- SSG Python 3.12 + Jinja2 (`build.py` -> `dist/`) + script/flujo de actualización diaria de precios PVPC + Vanilla JS en cliente.
- Despliegue: GitHub Actions hacia `/var/www/luz.utilhoy.com.es/`.

## Identidad visual (intocable)
- Fondo crema cálido luminoso, semáforo horario de 3 colores (verde barato, ámbar medio, rojo caro) y gráfica limpia de 24 barras sin librerías pesadas de gráficos.

## Reglas técnicas y SEO intocables
- **No romper la ingestión ni el formato de precios PVPC de REE** ni los workflows programados que refrescan el precio diario.
- Conservar intactas todas las URLs indexadas de electrodomésticos (`/cuanto-gasta-.../`).
- Asegurar siempre fallback legible si la API externa tarda o devuelve datos parciales.

## Roles disponibles
Consulta `.agents/seo.md`, `.agents/desarrollo.md`, `.agents/estilos.md`, `.agents/test.md` y `.agents/especialista.md`.
