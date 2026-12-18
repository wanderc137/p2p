# P2P Auto

> Bot local para mantener tu anuncio de Binance P2P en el top por precio: lee el mercado, calcula el objetivo a un tick de la posición elegida y, solo con `--execute`, actualiza tu anuncio con la API oficial SAPI Agent.

![Panel local de P2P Auto con mercado, precio objetivo y control del bot](docs/assets/screenshots/p2p.webp)

**Software & IA · trading P2P local** · **Python 3.9+** · **requests** · **HMAC SHA256** · **claves fuera del repositorio**

## Qué es

P2P Auto reúne un bot CLI (`p2p_bot.py`), un panel web local (`p2p_panel.py` + `p2p_panel.html`) y dos utilidades (`analizar_rival.py`, `export_orders_csv.py`) para trabajar con Binance P2P sin depender de la interfaz web para cada ajuste.

El repositorio **no incluye claves reales ni `.env`**. Las credenciales de Binance son personales: se cargan desde `.env` local (ignorado por Git) o variables de entorno. `.env.example` solo contiene marcadores `x`.

## El problema

### Un tick decide quién aparece primero.

En Binance P2P los anuncios compiten por precio y posición. Cuando un rival baja un tick, tu anuncio queda fuera del top y deja de recibir consultas. Revisar el mercado a mano todo el día no escala y pegar claves en scripts públicos es un riesgo innecesario.

- **Lectura:** el bot consulta el mercado P2P del par elegido. Con claves usa la búsqueda autenticada SAPI Agent; sin claves usa la API pública.
- **Cálculo:** toma el precio de la posición `--rank` (1 = mejor) y pone tu precio un tick mejor.
- **Actualización:** con `--execute` obtiene el detalle de tu anuncio, consulta el precio de referencia y llama a `update` mediante SAPI Agent.
- **Seguridad:** por defecto todo es simulación de solo lectura; el bot nunca coloca órdenes de compra/venta.

## Cómo funciona

1. **Leer el mercado** — Lista anuncios rivales del par (por ejemplo USDT/CLP o USDT/VES). `--public` fuerza la búsqueda pública para comparar.
2. **Calcular el objetivo** — Infiere el tick por los decimales del mercado o lo fija con `--tick`; aplica `--rank`.
3. **Filtrar y proteger** — Guardia anti-outlier, piso/techo (`--price-floor` / `--price-cap`), filtros `--pay`, `--amount`, `--country`, `--merchants`.
4. **Publicar o actualizar** — `--create` publica un anuncio al precio objetivo; `--execute` mantiene el precio del anuncio existente con SAPI Agent.
5. **Vigilar** — `--watch` repite el ciclo con `--cooldown` y salida JSON opcional (`--json`). El panel local inicia en simulación y pausa el bot si hay una orden activa.

## Arquitectura

`Panel web (p2p_panel.py)` → `Motor (p2p_bot.py)` → `Binance P2P / SAPI Agent` → `Estado local (.env / CSV)`

- **Sin claves en Git**: `.env` está en `.gitignore`; `.env.example` documenta las variables con marcadores `x`.
- **Simulación por defecto**: sin `--execute` ni `--create` el bot no toca el anuncio; el panel también inicia en modo simulación.
- **Estrategia explícita**: rank, tick, outlier, piso/techo y desviación máxima configurable; el bot no compra ni vende cripto.

## Capturas

![Panel local de P2P Auto](docs/assets/screenshots/p2p.webp)

*Panel local con datos de demostración: mercado, precio objetivo, simulación activa y registro.*

## Stack

Python 3.9+, `requests`, `http.server`, HTML/CSS/JS vanilla y HMAC SHA256.

## Instalación rápida

```bash
pip install requests
cp .env.example .env
chmod 600 .env
# editar .env con tus claves personales solo si vas a usar --execute/--create

# Mirar el mercado sin claves
python3 p2p_bot.py --fiat VES --market

# Abrir el panel local
python3 p2p_panel.py   # http://127.0.0.1:8765
```

## Uso

```bash
# Ver el mercado igual que la web (sin claves)
python3 p2p_bot.py --fiat VES --market
python3 p2p_bot.py --fiat CLP --market --pay BancoEstado --only comprar --amount 500000

# Precio objetivo sin tocar nada
python3 p2p_bot.py --fiat VES --side sell --rank 3 --pay BNCBancoNacional

# Vigilar cada 30 s (solo lectura)
python3 p2p_bot.py --fiat VES --side sell --watch 30

# Operar de verdad: requiere API key/secret con permisos P2P/merchant
export BINANCE_API_KEY=tu_api_key
export BINANCE_API_SECRET=tu_secret
python3 p2p_bot.py --fiat VES --side sell --adv-no 12910519452852056064 \
    --watch 30 --price-floor 1000 --execute

# Crear el anuncio al precio competitivo y mantenerlo
python3 p2p_bot.py --fiat VES --side sell --list-pay-methods
python3 p2p_bot.py --fiat VES --side sell --create --init-amount 500 \
    --min-amount 100 --max-amount 2000 --pay-id 123456 --watch 30 --execute
```

Opciones útiles: `--rows`, `--cooldown`, `--outlier-pct 0`, `--tick`, `--max-deviation-pct`, `--block-on-deviation`, `--json`, `--adv-no`.

## Panel web local

```bash
python3 p2p_panel.py     # http://127.0.0.1:8765
```

- Login con API key/secret (quedan en memoria; opcionalmente se guardan en `.env` local).
- Lista órdenes P2P, tu anuncio y el mercado en vivo con caché.
- Precio objetivo = mejor rival ajustado por el `%` configurado (por defecto 5 %).
- Bot on/off, ciclo fijo de 5 s o aleatorio entre 3 y 30 s, y modo simulación por defecto.
- Si entra una orden activa (no pagada, pagada o apelación), el bot se pausa solo y avisa en pantalla.
- Botón para exportar el historial del mes a CSV.

## Estructura del repositorio

```text
p2p/
├── p2p_bot.py            # motor CLI: mercado, objetivo y SAPI Agent
├── p2p_panel.py          # panel local (http.server) + hilo del bot
├── p2p_panel.html        # interfaz del panel
├── analizar_rival.py     # muestreo de un anunciante rival → CSV
├── export_orders_csv.py  # historial P2P de los últimos N días → CSV
├── .env.example          # marcadores x (el .env real no se versiona)
├── docs/                 # página, datasheet, developer y video asciinema
└── README.md
```

## Límites y decisiones

- **Requiere comerciante verificado**: con `--execute` o `--create`, la cuenta necesita permisos P2P/merchant y saldo suficiente.
- **Claves personales**: nunca se suben al repositorio; se recomienda restringir la API por IP y usar `.env` con `chmod 600`.
- **No coloca órdenes**: solo mantiene el precio de tu anuncio; no compra ni vende cripto.
- **Rate limits**: no bajar de `--watch 5` ni correr varias instancias; Binance puede limitar la API (`-1003`).
- **Guerra de precios**: bajar un tick invita a que el rival haga lo mismo; usar `--cooldown`, piso/techo y probar primero en simulación.
- **Sin promesa de ganancias**: comisiones de maker, spread y condiciones del mercado pueden reducir el margen.

## Preguntas frecuentes

**¿Necesito una API key?**

Para mirar el mercado y calcular el precio objetivo no. Para `--execute`, `--create`, listar métodos de pago o exportar órdenes sí: necesitás una API key con permisos P2P/merchant.

**¿Dónde se guardan mis claves?**

En `.env` local (ignorado por Git) o variables de entorno. El panel puede guardarlas en `.env` o mantenerlas solo en memoria.

**¿El bot coloca órdenes?**

No. Solo lee el mercado y actualiza el precio de tu anuncio; nunca coloca órdenes de compra/venta.

**¿Puedo probar sin riesgo?**

Sí. Por defecto todo es simulación de solo lectura: usá `--market` o corré sin `--execute`.

## Seguridad

El repositorio se publica sin `.env` ni claves de Binance. `.env.example` solo contiene `x` como marcador. Si vas a desplegar o usar el bot, creá tus propias credenciales locales, no las compartas y no las subas a Git. Las capturas y el video usan datos de demostración.

## Documentación

- [Datasheet](docs/datasheet.md): qué hace, cómo se usa y qué límites tiene.
- [Developer](docs/developer.md): arquitectura, archivos, endpoints y puntos de extensión.
- [Página del proyecto](https://wanderc137.github.io/p2p/): capturas, video y guía visual.

## Licencia

MIT © wanderc137. El código se comparte para estudio y reutilización; los datos de terceros conservan sus propias licencias.
