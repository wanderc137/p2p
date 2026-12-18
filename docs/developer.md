# P2P Auto · developer

## Mapa del código

```text
p2p/
├── p2p_bot.py            # motor CLI y API SAPI Agent
├── p2p_panel.py          # panel local con http.server e hilo del bot
├── p2p_panel.html        # interfaz del panel (HTML/CSS/JS)
├── analizar_rival.py     # muestreo de un rival y exportación CSV
├── export_orders_csv.py  # exportación de órdenes P2P a CSV
├── .env.example          # variables con marcadores x
└── docs/                 # página, datasheet, developer, video asciinema
```

## Flujo de datos

1. `Panel web` — `p2p_panel.py` / `p2p_panel.html` en `127.0.0.1:8765`.
2. `Motor` — `p2p_bot.py`: lee mercado, calcula objetivo y firma SAPI.
3. `Binance P2P / SAPI Agent` — endpoints públicos y `/sapi/v1/c2c/agent/*`.
4. `Estado local` — `.env` ignorado, cola de log en memoria y CSV exportados.

## Decisiones de diseño

- **Sin claves en Git** (A): las credenciales se leen de `.env` local o del entorno; `.env.example` solo documenta con `x`.
- **Simulación por defecto** (B): sin `--execute` ni `--create` no se modifica el anuncio; el panel también inicia simulado.
- **Estrategia explícita** (C): rank, tick, outlier, piso/techo y desviación máxima configurable; el bot no crea órdenes de compra/venta.

## Stack

Python 3.9+, `requests`, `http.server`, HTML/CSS/JS vanilla y HMAC SHA256. No hay frameworks, base de datos ni build del frontend.

## Endpoints SAPI usados por el bot

| Uso | Endpoint |
|---|---|
| Mercado público | `POST p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search` |
| Mercado autenticado | `POST /sapi/v1/c2c/agent/ads/search` |
| Mis anuncios | `POST /sapi/v1/c2c/agent/ads/listWithPagination` |
| Detalle de mi anuncio | `POST /sapi/v1/c2c/agent/ads/getDetailByNo?advNo=...` |
| Publicar | `POST /sapi/v1/c2c/agent/ads/post` |
| Actualizar precio | `POST /sapi/v1/c2c/agent/ads/update` |
| Mis métodos de pago | `GET /sapi/v1/c2c/agent/ads/getPayMethodByUserId` |
| Precio de referencia | `POST /sapi/v1/c2c/agent/ads/getReferencePrice` |

## Panel local

- `GET /` — sirve `p2p_panel.html`.
- `GET /api/state` — estado completo (`build_state()`).
- `GET /api/creds` — credenciales cargadas en memoria/entorno (solo local).
- `POST /api/login`, `/api/logout`, `/api/config`, `/api/bot`, `/api/create`, `/api/adstatus`, `/api/export_month`, `/api/refresh`.

## Cómo extenderlo

- Mantené la lógica de dominio (mercado, objetivo, SAPI) en `p2p_bot.py` y el panel como capa de estado/HTTP.
- No guardes credenciales fuera de `.env` local o variables de entorno; nunca las incluyas en logs ni ejemplos.
- Agregá pruebas de humo para mercado público, cálculo de objetivo y simulación antes de tocar `--execute`.
- Respetá `--watch >= 5`, `--cooldown` y una sola instancia para no chocar con el rate limit.

## Puesta en marcha

```bash
pip install requests
python3 p2p_bot.py --fiat VES --market
python3 p2p_panel.py --no-open
```

## Seguridad

El repositorio no incluye `.env` ni claves de Binance. `.env.example` usa `x` como marcador. Las capturas y el video usan datos de demostración. Si vas a desplegar, creá tus propias credenciales locales y restringí la API por IP en Binance.

## Enlaces

- [Repositorio](https://github.com/wanderc137/p2p)
- [README](../README.md)
- [Datasheet](datasheet.md)
