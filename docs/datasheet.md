# P2P Auto · datasheet

**Software & IA · trading P2P local**

P2P Auto — Bot local para mantener tu anuncio de Binance P2P en el top por precio: lee el mercado, calcula el objetivo a un tick de la posición elegida y actualiza tu anuncio con SAPI Agent cuando lo pedís explícitamente.

## Ficha

| Métrica | Valor |
|---|---|
| 1 tick | margen competitivo |
| top-N | posición configurable con `--rank` |
| HMAC SHA256 | firma de llamadas SAPI Agent |
| 0 | claves reales en el repositorio |

## Qué resuelve

En Binance P2P los anuncios compiten por precio y posición. Un tick de diferencia cambia quién aparece primero; vigilar el mercado a mano todo el día no escala. P2P Auto automatiza la lectura del mercado y el ajuste de precio sin colocar órdenes de compra/venta.

## Cómo se opera

1. **Instalar dependencias** — `pip install requests`.
2. **Mirar el mercado** — `python3 p2p_bot.py --fiat VES --market` (sin claves).
3. **Calcular el objetivo** — `python3 p2p_bot.py --fiat VES --side sell --rank 3`.
4. **Abrir el panel** — `python3 p2p_panel.py` y entrar a `http://127.0.0.1:8765`.
5. **Operar de verdad** — solo con credenciales locales en `.env` o variables de entorno y `--execute`.

## Flujo técnico

| Etapa | Qué ocurre |
|---|---|
| Leer | Lista anuncios rivales del par. Con claves usa SAPI Agent; sin claves usa la API pública. |
| Calcular | Infiere el tick y toma la posición `--rank`; pone tu precio un tick mejor. |
| Proteger | Guardia anti-outlier, piso/techo y control de desviación contra precio de referencia. |
| Publicar / actualizar | `--create` publica el anuncio; `--execute` obtiene el detalle y llama a `update` por SAPI Agent. |
| Vigilar | `--watch` repite el ciclo con cooldown y salida JSON opcional; el panel pausa si hay orden activa. |

## Capturas

![Panel local de P2P Auto](assets/screenshots/p2p.webp)

*Panel local con datos de demostración: mercado, precio objetivo, simulación activa y registro.*

## Límites

| Límite | Detalle |
|---|---|
| Comerciante verificado | Publicar o actualizar anuncios requiere cuenta de comerciante verificado y permisos P2P/merchant. |
| Claves personales | Nunca se incluyen en el repo; `.env` está ignorado y `.env.example` usa marcadores `x`. |
| No coloca órdenes | Solo mantiene el precio de tu anuncio; no compra ni vende cripto. |
| Rate limits | No bajar de `--watch 5` ni correr varias instancias; riesgo de error `-1003`. |
| Sin promesa de ganancias | Comisiones, spread y competencia pueden reducir el margen. |

## Preguntas frecuentes

**¿Necesito una API key?**

Para mirar el mercado y calcular el precio objetivo no. Para `--execute`, `--create`, listar métodos de pago o exportar órdenes sí, con permisos P2P/merchant.

**¿Dónde se guardan mis claves?**

En `.env` local (ignorado por Git) o variables de entorno. El panel puede guardarlas en `.env` o mantenerlas solo en memoria.

**¿El bot coloca órdenes?**

No. Solo lee el mercado y actualiza el precio de tu anuncio; nunca coloca órdenes de compra/venta.

**¿Puedo probar sin riesgo?**

Sí. Por defecto todo es simulación de solo lectura: usá `--market` o corré sin `--execute`.

## Seguridad

El repo no contiene claves reales de Binance. `.env` está en `.gitignore`; `.env.example` solo tiene `x` como marcador. Las capturas y el video usan datos de demostración.

## Enlaces

- [README](../README.md)
- [Developer](developer.md)
- [Página del proyecto](https://wanderc137.github.io/p2p/)
