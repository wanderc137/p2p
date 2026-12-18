#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""p2p_bot.py — mantiene tu anuncio P2P de Binance dentro del top-N por precio.

- Lee el mercado con la API pública de Binance P2P (sin login).
- Calcula el precio objetivo: un tick mejor que el anuncio de la posición --rank.
- Con --execute y una API key de comerciante verificado, actualiza tu anuncio
  con la API oficial SAPI Agent (/sapi/v1/c2c/agent/ads/...).

Con --create publica tu anuncio al precio competitivo calculado y con
--execute lo mantiene re-preciado. No coloca órdenes de compra/venta.

Uso:
    # Ver el mercado igual que la web (compra y venta):
    python3 p2p_bot.py --fiat VES --market

    # Solo mirar el mercado y calcular el precio objetivo:
    python3 p2p_bot.py --fiat VES --side sell

    # Vigilar cada 20 s (sin tocar nada):
    python3 p2p_bot.py --fiat VES --side sell --watch 20

    # Operar de verdad (dry-run por defecto; --execute lo activa):
    export BINANCE_API_KEY=...
    export BINANCE_API_SECRET=...
    python3 p2p_bot.py --fiat VES --side sell --adv-no 1291... --watch 20 --execute

    # Crear el anuncio una vez y dejarlo mantenido:
    python3 p2p_bot.py --fiat VES --side sell --create --init-amount 500 \
        --min-amount 100 --max-amount 2000 --pay-id 123456 --watch 30 --execute

Referencias:
    https://github.com/binance/binance-skills-hub/tree/main/skills/binance/p2p
    (references/agent-sapi-api.md y references/authentication.md)
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.parse
from dataclasses import dataclass
from decimal import Decimal

import requests

PUBLIC_SEARCH_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
SAPI_BASE = "https://api.binance.com"
SKILL_UA = "binance-wallet/1.0.0 (Skill)"
PUBLIC_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)

# tradeType de la BÚSQUEDA es la perspectiva del que TOMA la orden:
#   quiero vender USDT  -> los rivales son anuncios de venta -> taker BUY
#   quiero comprar USDT -> los rivales son anuncios de compra -> taker SELL
TAKER_TRADE_TYPE = {"sell": "BUY", "buy": "SELL"}

# Nota: el filtro por país (--country) reduce mucho el libro de anuncios (en CLP
# pasaba de 20 a 4); por defecto NO se envía, igual que la web.


# --------------------------------------------------------------------------
# Modelo
# --------------------------------------------------------------------------
@dataclass
class Ad:
    adv_no: str
    price: Decimal
    nick: str
    user_type: str
    finish_rate: float
    orders_30d: int
    disponible: Decimal
    min_fiat: Decimal
    max_fiat: Decimal
    metodos: str
    metodos_list: tuple[tuple[str, str], ...] = ()


# --------------------------------------------------------------------------
# Utilidades de precio
# --------------------------------------------------------------------------
def infer_tick(prices: list[Decimal]) -> Decimal:
    """Infiere el incremento mínimo de precio a partir de los decimales vistos."""
    dec = 2
    for p in prices:
        exp = p.as_tuple().exponent
        if exp < 0:
            dec = max(dec, -exp)
    return Decimal(1).scaleb(-min(dec, 8))


def fmt_price(p: Decimal, tick: Decimal) -> str:
    dec = max(0, -tick.as_tuple().exponent)
    return f"{p:,.{dec}f}"


def price_str(p: Decimal, tick: Decimal) -> str:
    dec = max(0, -tick.as_tuple().exponent)
    return format(p.quantize(tick), f".{dec}f")


# --------------------------------------------------------------------------
# API pública del mercado
# --------------------------------------------------------------------------
def _ad_from(adv: dict, m: dict) -> Ad | None:
    """Normaliza un anuncio (misma forma en la API pública y en la SAPI)."""
    try:
        rate = float(m.get("monthFinishRate") or 0)
        if rate <= 1:
            rate *= 100
        return Ad(
            adv_no=adv["advNo"],
            price=Decimal(adv["price"]),
            nick=m.get("nickName", "?"),
            user_type=m.get("userType", "user"),
            finish_rate=rate,
            orders_30d=int(m.get("monthOrderCount") or 0),
            disponible=Decimal(adv.get("surplusAmount") or "0"),
            min_fiat=Decimal(adv.get("minSingleTransAmount") or "0"),
            max_fiat=Decimal(adv.get("maxSingleTransAmount") or "0"),
            metodos=", ".join(
                t.get("tradeMethodName", t.get("identifier", "?"))
                for t in adv.get("tradeMethods") or []
            ),
            metodos_list=tuple(
                (t.get("identifier", ""), t.get("tradeMethodName", "?"))
                for t in adv.get("tradeMethods") or []
            ),
        )
    except Exception:
        return None


def fetch_market_public(session: requests.Session, args, side: str, page: int) -> list[Ad]:
    rows = min(max(args.rows, 1), 20)  # la API pública acepta máximo 20
    payload = {
        "page": page,
        "rows": rows,
        "payTypes": [p.strip() for p in args.pay.split(",") if p.strip()],
        "asset": args.asset,
        "fiat": args.fiat,
        "tradeType": TAKER_TRADE_TYPE[side],
        "merchantCheck": False,
    }
    if args.amount:
        payload["transAmount"] = float(Decimal(args.amount))
    if args.country:
        payload["countries"] = [args.country.upper()]
    publisher = getattr(args, "publisher", None) or ("merchant" if args.merchants else None)
    if publisher:
        payload["publisherType"] = publisher
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": PUBLIC_UA,
        "clienttype": "web",
    }
    r = session.post(PUBLIC_SEARCH_URL, json=payload, headers=headers, timeout=15)
    r.raise_for_status()
    body = r.json()
    if body.get("code") != "000000":
        raise RuntimeError(f"Binance P2P respondió {body.get('code')}: {body.get('message')}")
    ads = []
    for item in body.get("data") or []:
        ad = _ad_from(item.get("adv") or {}, item.get("advertiser") or {})
        if ad:
            ads.append(ad)
    return ads


def fetch_market_sapi(session: requests.Session, args, side: str, page: int) -> list[Ad]:
    """Búsqueda autenticada (SAPI Agent): la misma que ve tu cuenta en la web."""
    payload = {
        "fiat": args.fiat,
        "asset": args.asset,
        "tradeType": TAKER_TRADE_TYPE[side],
        "page": page,
        "rows": min(max(args.rows, 1), 20),
    }
    if args.pay:
        payload["payTypes"] = [p.strip() for p in args.pay.split(",") if p.strip()]
    if args.country:
        payload["countries"] = [args.country.upper()]
    if args.amount:
        payload["transAmount"] = float(Decimal(args.amount))
    publisher = getattr(args, "publisher", None) or ("merchant" if args.merchants else None)
    if publisher:
        payload["publisherType"] = publisher
    resp = sapi_request(session, args, "POST", "/sapi/v1/c2c/agent/ads/search", body=payload)
    data = resp.get("data") or []
    if isinstance(data, dict):
        data = data.get("list") or data.get("rows") or []
    ads = []
    for item in data:
        ad = _ad_from(item.get("adv") or {}, item.get("advertiser") or {})
        if ad:
            ads.append(ad)
    return ads


def fetch_market(session: requests.Session, args, side: str | None = None,
                 page: int = 1) -> list[Ad]:
    """Con claves usa la búsqueda autenticada (igual que la web); si no, la pública."""
    side = side or args.side
    if args.api_key and args.api_secret and not args.public:
        try:
            ads = fetch_market_sapi(session, args, side, page)
            args._fuente = "autenticada (tu cuenta)"
            return ads
        except Exception as e:
            if not args.json:
                print(f"  [!] búsqueda autenticada falló ({e}); uso la pública")
    args._fuente = "pública (anónima)"
    return fetch_market_public(session, args, side, page)


# --------------------------------------------------------------------------
# API privada (SAPI Agent) — firma HMAC SHA256
# --------------------------------------------------------------------------
def sapi_request(
    session: requests.Session,
    args,
    method: str,
    path: str,
    params: dict | None = None,
    body: dict | None = None,
) -> dict:
    """Petición firmada a /sapi/v1/c2c/agent/*. No se ordenan los parámetros:
    SAPI conserva el orden de inserción (ver authentication.md del skill)."""
    if not args.api_key or not args.api_secret:
        raise RuntimeError("Faltan BINANCE_API_KEY / BINANCE_API_SECRET para esta operación")

    query_params = dict(params or {})
    query_params["recvWindow"] = 60000
    query_params["timestamp"] = int(time.time() * 1000)
    query = urllib.parse.urlencode(query_params)
    signature = hmac.new(
        args.api_secret.encode(), query.encode(), hashlib.sha256
    ).hexdigest()

    headers = {"X-MBX-APIKEY": args.api_key, "User-Agent": SKILL_UA}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body)

    r = session.request(
        method, f"{SAPI_BASE}{path}?{query}&signature={signature}",
        headers=headers, data=data, timeout=15,
    )
    if r.status_code >= 400:
        try:
            err = r.json()
            detalle = err.get("msg") or err.get("message") or json.dumps(err, ensure_ascii=False)[:200]
            raise RuntimeError(f"HTTP {r.status_code} · code {err.get('code')} · {detalle}")
        except ValueError:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    resp = r.json()
    code = resp.get("code")
    if code not in (None, "000000") and not resp.get("success"):
        raise RuntimeError(f"SAPI error {code}: {resp.get('message')}")
    return resp


def list_my_ads(session: requests.Session, args) -> list[dict]:
    resp = sapi_request(
        session, args, "POST",
        "/sapi/v1/c2c/agent/ads/listWithPagination",
        body={"page": 1, "rows": 50},
    )
    data = resp.get("data")
    if isinstance(data, dict):
        data = data.get("list") or data.get("rows") or []
    return data or []


def own_ads_for_pair(session: requests.Session, args) -> list[dict]:
    """Tus anuncios del par/lado, en cualquier estado."""
    side_code = "SELL" if args.side == "sell" else "BUY"
    out = []
    for ad in list_my_ads(session, args):
        if (
            str(ad.get("fiatUnit", "")).upper() == args.fiat.upper()
            and str(ad.get("asset", "")).upper() == args.asset.upper()
            and str(ad.get("tradeType", "")).upper() == side_code
        ):
            out.append(ad)
    return out


def pick_own_adv_no(session: requests.Session, args) -> str | None:
    for ad in own_ads_for_pair(session, args):
        if ad.get("advStatus") == 1:
            return str(ad.get("advNo"))
    return None


def get_pay_methods(session: requests.Session, args) -> list[dict]:
    resp = sapi_request(
        session, args, "GET", "/sapi/v1/c2c/agent/ads/getPayMethodByUserId"
    )
    return resp.get("data") or []


def fetch_reference_price(session: requests.Session, args) -> Decimal | None:
    """Precio de referencia de Binance para el par (validación del objetivo)."""
    resp = sapi_request(
        session, args, "POST",
        "/sapi/v1/c2c/agent/ads/getReferencePrice",
        body={
            "assets": [args.asset],
            "fiatCurrency": args.fiat,
            "tradeType": TAKER_TRADE_TYPE[args.side],
        },
    )
    data = resp.get("data") or []
    if isinstance(data, dict):
        data = data.get("list") or [data]
    for item in data:
        if str(item.get("asset", "")).upper() == args.asset.upper():
            return Decimal(str(item.get("referencePrice")))
    return None


# --------------------------------------------------------------------------
# Cálculo del precio objetivo
# --------------------------------------------------------------------------
def compute_target(competitors: list[Ad], args, tick: Decimal) -> tuple[Decimal, Ad, list[str]]:
    """Devuelve (precio_objetivo, anuncio_de_referencia, notas)."""
    notas: list[str] = []

    # Guardia anti-outlier: si el #1 está muy por debajo/arriba del #2, se ignora.
    if args.outlier_pct > 0 and len(competitors) >= 2:
        p1, p2 = competitors[0].price, competitors[1].price
        gap = abs(p1 - p2) / p2 * 100
        if p2 > 0 and gap > args.outlier_pct:
            notas.append(
                f"#1 ({fmt_price(p1, tick)}) ignorado: {gap:.1f}% mejor que el #2 "
                f"(límite {args.outlier_pct}%)"
            )
            competitors = competitors[1:]

    rank = min(max(args.rank, 1), len(competitors))
    ref = competitors[rank - 1]
    target = ref.price - tick if args.side == "sell" else ref.price + tick
    target = target.quantize(tick)

    if args.side == "sell" and args.price_floor is not None:
        floor = Decimal(args.price_floor)
        if target < floor:
            notas.append(f"piso alcanzado: no se baja de {fmt_price(floor, tick)}")
            target = floor.quantize(tick)
    if args.side == "buy" and args.price_cap is not None:
        cap = Decimal(args.price_cap)
        if target > cap:
            notas.append(f"techo alcanzado: no se sube de {fmt_price(cap, tick)}")
            target = cap.quantize(tick)

    return target, ref, notas


# --------------------------------------------------------------------------
# Crear anuncio (SAPI Agent)
# --------------------------------------------------------------------------
def create_ad(session: requests.Session, args, target: Decimal, tick: Decimal) -> str:
    """Publica un anuncio nuevo al precio objetivo (o --price). Devuelve el advNo."""
    if not (args.init_amount and args.min_amount and args.max_amount):
        raise RuntimeError("--create requiere --init-amount, --min-amount y --max-amount")

    price = Decimal(args.price).quantize(tick) if args.price else target

    if args.side == "sell":
        pay_ids = [x.strip() for x in args.pay_id.split(",") if x.strip()]
        if not pay_ids:
            methods = get_pay_methods(session, args)
            if len(methods) == 1:
                pay_ids = [str(methods[0].get("payId"))]
            else:
                lineas = "\n".join(
                    f"    payId={m.get('payId')}  {m.get('tradeMethodName')}"
                    for m in methods
                ) or "    (no tienes métodos configurados)"
                raise RuntimeError(f"indica --pay-id. Tus métodos:\n{lineas}")
        trade_methods = [{"payId": int(p)} for p in pay_ids]
    else:
        ids = [x.strip() for x in args.identifier.split(",") if x.strip()]
        if not ids:
            raise RuntimeError("para anuncios de compra indica --identifier (ej. Banesco)")
        trade_methods = [{"identifier": i} for i in ids]

    body = {
        "classify": args.classify,
        "tradeType": 1 if args.side == "sell" else 0,
        "asset": args.asset,
        "fiatUnit": args.fiat,
        "priceType": 1,
        "price": price_str(price, tick),
        "initAmount": format(Decimal(args.init_amount), "f"),
        "maxSingleTransAmount": format(Decimal(args.max_amount), "f"),
        "minSingleTransAmount": format(Decimal(args.min_amount), "f"),
        "buyerKycLimit": args.kyc,
        "onlineNow": not args.offline,
        "tradeMethods": trade_methods,
    }
    if args.pay_time:
        body["payTimeLimit"] = args.pay_time
    if args.remarks:
        body["remarks"] = args.remarks
    if args.auto_reply:
        body["autoReplyMsg"] = args.auto_reply

    resp = sapi_request(session, args, "POST", "/sapi/v1/c2c/agent/ads/post", body=body)
    adv_no = str(resp.get("data"))
    print(
        f"  Anuncio creado: {adv_no} · precio {fmt_price(price, tick)} · "
        f"{args.init_amount} {args.asset} · límites {args.min_amount}–{args.max_amount} {args.fiat}"
        + (" · pausado (offline)" if args.offline else "")
    )
    return adv_no


# --------------------------------------------------------------------------
# Salida
# --------------------------------------------------------------------------
def print_market(args, top: list[Ad], tick: Decimal, target: Decimal, ref: Ad, notas: list[str]):
    lado = "venta (tú vendes)" if args.side == "sell" else "compra (tú compras)"
    print(f"  {args.asset}/{args.fiat} · {lado} · rivales: {len(top)}")
    for i, ad in enumerate(top[:5], 1):
        marca = " <-- referencia" if ad.adv_no == ref.adv_no else ""
        print(
            f"    #{i}  {fmt_price(ad.price, tick):>12}  "
            f"{ad.nick[:18]:<18} {ad.user_type:<8} "
            f"{ad.finish_rate:5.1f}%  {ad.orders_30d:>6} órdenes  "
            f"disp {ad.disponible:.2f}  {ad.metodos[:28]:<28}{marca}"
        )
    for n in notas:
        print(f"    [!] {n}")
    mejor = "menor" if args.side == "sell" else "mayor"
    print(f"  Precio objetivo: {fmt_price(target, tick)}  (un tick {mejor} que #{args.rank})")


def print_json(args, top, tick, target, ref, notas, accion=None, ref_price=None):
    out = {
        "ts": int(time.time()),
        "pair": f"{args.asset}/{args.fiat}",
        "side": args.side,
        "target_price": price_str(target, tick),
        "binance_reference_price": str(ref_price) if ref_price is not None else None,
        "reference": {
            "adv_no": ref.adv_no,
            "price": str(ref.price),
            "nick": ref.nick,
        },
        "top": [
            {"pos": i, "price": str(a.price), "nick": a.nick, "type": a.user_type}
            for i, a in enumerate(top[:10], 1)
        ],
        "notes": notas,
        "action": accion,
    }
    print(json.dumps(out, ensure_ascii=False))


# --------------------------------------------------------------------------
# Vista de mercado (igual que la web: pestañas Comprar / Vender)
# --------------------------------------------------------------------------
def fetch_side(session: requests.Session, args, side: str) -> list[Ad]:
    """Trae hasta --pages páginas de un lado, sin duplicados."""
    ads: list[Ad] = []
    vistos: set[str] = set()
    for page in range(1, max(args.pages, 1) + 1):
        lote = fetch_market(session, args, side=side, page=page)
        if not lote:
            break
        for ad in lote:
            if ad.adv_no not in vistos:
                vistos.add(ad.adv_no)
                ads.append(ad)
    return ads


def print_web_table(ads: list[Ad], args, titulo: str) -> None:
    print(f"\n{titulo}")
    if not ads:
        print("  (sin anuncios con estos filtros)")
        return
    print(f"  {'#':<4}{'Anunciante':<26}{'Precio':>13}  {'Disponible':>17}  "
          f"{'Límite ' + args.fiat:<22} Pago")
    for i, ad in enumerate(ads, 1):
        badge = "M" if ad.user_type == "merchant" else "U"
        nick = f"{ad.nick[:16]} [{badge}]{ad.orders_30d}/{ad.finish_rate:.0f}%"
        limite = f"{ad.min_fiat:,.0f}–{ad.max_fiat:,.0f}"
        print(f"  {i:<4}{nick:<26}{ad.price:>13,}"
              f"  {ad.disponible:>10.2f} {args.asset:<5} "
              f" {limite:<22} {ad.metodos}")


def run_market_view(session: requests.Session, args) -> None:
    comprar = vender = None
    if args.only != "vender":
        comprar = fetch_side(session, args, "sell")   # anuncios de venta: tú compras
        comprar.sort(key=lambda a: a.price)
    if args.only != "comprar":
        vender = fetch_side(session, args, "buy")     # anuncios de compra: tú vendes
        vender.sort(key=lambda a: a.price, reverse=True)

    filtros = []
    if args.country:
        filtros.append(f"país {args.country}")
    if args.amount:
        filtros.append(f"monto {args.amount} {args.fiat}")
    if args.pay:
        filtros.append(f"pago {args.pay}")
    fuente = getattr(args, "_fuente", "pública (anónima)")
    extra = f" · {' · '.join(filtros)}" if filtros else ""
    print(f"[{time.strftime('%H:%M:%S')}] mercado {args.asset}/{args.fiat}{extra} · fuente {fuente}")

    if comprar is not None:
        print_web_table(comprar, args,
                        f"COMPRAR {args.asset} · anuncios que VENDEN (precio más bajo primero)")
    if vender is not None:
        print_web_table(vender, args,
                        f"VENDER {args.asset} · anuncios que COMPRAN (precio más alto primero)")


# --------------------------------------------------------------------------
# Ejecución (actualizar mi anuncio)
# --------------------------------------------------------------------------
def sync_own_ad(session, args, adv_no: str, target: Decimal, tick: Decimal, state: dict) -> bool:
    """Compara el precio actual de mi anuncio y lo actualiza si hace falta.
    Devuelve True si actualizó."""
    resp = sapi_request(
        session, args, "POST",
        "/sapi/v1/c2c/agent/ads/getDetailByNo",
        params={"advNo": adv_no},
    )
    detail = resp.get("data") or {}
    current = Decimal(str(detail.get("price", "0")))
    print(f"  Mi anuncio {adv_no}: precio actual {fmt_price(current, tick)}")

    if current == target:
        print("  Sin cambios: ya estoy en el precio objetivo")
        return False

    now = time.time()
    if now - state.get("last_update", 0) < args.cooldown:
        falta = args.cooldown - (now - state.get("last_update", 0))
        print(f"  Cooldown activo ({falta:.0f}s): no actualizo todavía")
        return False

    detail["price"] = price_str(target, tick)
    detail["priceType"] = 1  # precio fijo
    sapi_request(session, args, "POST", "/sapi/v1/c2c/agent/ads/update", body=detail)
    state["last_update"] = now
    print(f"  Actualizado -> {fmt_price(target, tick)}")
    return True


# --------------------------------------------------------------------------
# Bucle principal
# --------------------------------------------------------------------------
def analyze_market(session: requests.Session, args, own_nos: set[str]):
    """Devuelve (top, tick, target, ref, notas) o None si no hay rivales."""
    ads = fetch_market(session, args)
    competitors = [a for a in ads if a.adv_no not in own_nos]
    if not competitors:
        return None
    competitors.sort(key=lambda a: a.price, reverse=(args.side == "buy"))
    top = competitors[: args.rows]
    tick = Decimal(args.tick) if args.tick else infer_tick([a.price for a in top])
    target, ref, notas = compute_target(competitors, args, tick)
    return top, tick, target, ref, notas


def check_reference(session: requests.Session, args, target: Decimal, tick: Decimal):
    """Consulta el precio de referencia de Binance. Devuelve (seguir, ref_price)."""
    if args.no_reference or not args.api_key or not args.api_secret:
        return True, None
    try:
        ref_price = fetch_reference_price(session, args)
    except Exception as e:
        if not args.json:
            print(f"  [!] precio de referencia no disponible: {e}")
        return True, None
    if ref_price is None:
        return True, None
    dev = (target - ref_price) / ref_price * 100
    if not args.json:
        print(f"  Referencia Binance: {fmt_price(ref_price, tick)} (objetivo a {dev:+.2f}%)")
    if args.max_deviation_pct > 0 and abs(dev) > args.max_deviation_pct:
        if not args.json:
            print(
                f"    [!] objetivo a {abs(dev):.2f}% de la referencia "
                f"(límite {args.max_deviation_pct}%)"
            )
        if args.block_on_deviation:
            if not args.json:
                print("    [!] actualización bloqueada por desviación")
            return False, ref_price
    return True, ref_price


def run_cycle(session: requests.Session, args, own_nos: set[str], state: dict) -> None:
    res = analyze_market(session, args, own_nos)
    if not res:
        print("  [!] No hay anuncios rivales (¿par/método sin mercado?)")
        return
    top, tick, target, ref, notas = res

    if not args.json:
        print_market(args, top, tick, target, ref, notas)

    seguir, ref_price = check_reference(session, args, target, tick)

    if args.execute:
        if not seguir:
            if args.json:
                print_json(args, top, tick, target, ref, notas, "blocked", ref_price)
            return
        adv_no = args.adv_no or state.get("adv_no")
        if not adv_no:
            adv_no = pick_own_adv_no(session, args)
            if not adv_no:
                print("  [!] No encontré un anuncio online tuyo para este par/lado")
                return
            state["adv_no"] = adv_no
            print(f"  Anuncio propio detectado: {adv_no}")
        update = sync_own_ad(session, args, adv_no, target, tick, state)
        if args.json:
            print_json(args, top, tick, target, ref, notas,
                       "update" if update else "none", ref_price)
    elif args.json:
        print_json(args, top, tick, target, ref, notas, "scan", ref_price)


def load_dotenv() -> None:
    """Carga BINANCE_API_KEY / BINANCE_API_SECRET desde p2p/.env si existe."""
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(ruta):
        return
    for line in open(ruta, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> int:
    load_dotenv()
    p = argparse.ArgumentParser(
        description="Vigila el P2P de Binance y mantiene tu anuncio en el top por precio."
    )
    p.add_argument("--fiat", required=True, help="moneda fiat, ej. VES, ARS, COP")
    p.add_argument("--asset", default="USDT")
    p.add_argument("--side", choices=["sell", "buy"], default="sell",
                   help="lado de TU anuncio: sell = vendes el cripto (default)")
    p.add_argument("--rank", type=int, default=1,
                   help="posición objetivo: se pone un tick mejor que ese puesto (default 1)")
    p.add_argument("--rows", type=int, default=20, help="anuncios a considerar (máx 20)")
    p.add_argument("--pay", default="", help="métodos de pago separados por coma (identificadores; ver --pay-list)")
    p.add_argument("--pay-list", action="store_true", help="listar identificadores de pago del par y salir")
    p.add_argument("--tick", default=None, help="incremento mínimo de precio; si no, se infiere")
    p.add_argument("--price-floor", default=None, help="precio mínimo si vendes")
    p.add_argument("--price-cap", default=None, help="precio máximo si compras")
    p.add_argument("--outlier-pct", type=float, default=3.0,
                   help="ignora el #1 si supera este %% de ventaja sobre el #2 (0 = desactivar)")
    p.add_argument("--watch", type=int, default=0, help="segundos entre ciclos; 0 = una pasada")
    p.add_argument("--execute", action="store_true", help="actualizar el anuncio de verdad")
    p.add_argument("--adv-no", default=None, help="nº de tu anuncio; si falta se autodetecta")
    p.add_argument("--api-key", default=os.environ.get("BINANCE_API_KEY"))
    p.add_argument("--api-secret", default=os.environ.get("BINANCE_API_SECRET"))
    p.add_argument("--cooldown", type=int, default=30, help="segundos mínimos entre updates")
    p.add_argument("--json", action="store_true", help="salida JSON por ciclo")
    p.add_argument("--market", action="store_true",
                   help="mostrar el mercado como la web (pestañas comprar/vender) y salir")
    p.add_argument("--public", action="store_true",
                   help="forzar la búsqueda pública anónima aunque haya claves (para comparar)")
    p.add_argument("--amount", default=None, help="monto fiat a operar (filtra anuncios como en la web)")
    p.add_argument("--pages", type=int, default=1, help="páginas de 20 anuncios por lado (--market)")
    p.add_argument("--merchants", action="store_true",
                   help="solo anuncios de comerciantes verificados (como el filtro de la web)")
    p.add_argument("--country", default=None,
                   help="filtro opcional por país ISO-2 (ej. CL); por defecto se omite como la web (filtra de más)")
    p.add_argument("--only", choices=["comprar", "vender"], default=None,
                   help="en --market, mostrar solo una pestaña")
    p.add_argument("--create", action="store_true",
                   help="crear un anuncio nuevo al precio competitivo (luego sale, o --watch para mantenerlo)")
    p.add_argument("--init-amount", default=None, help="cantidad total de cripto del anuncio (--create)")
    p.add_argument("--min-amount", default=None, help="mínimo fiat por orden (--create)")
    p.add_argument("--max-amount", default=None, help="máximo fiat por orden (--create)")
    p.add_argument("--price", default=None, help="precio fijo para --create (si no, el objetivo calculado)")
    p.add_argument("--pay-id", default="", help="payId de tu método de pago (anuncios de venta); varios por coma")
    p.add_argument("--identifier", default="", help="identificador de método (anuncios de compra); varios por coma")
    p.add_argument("--classify", default="mass", help="categoría del anuncio: mass/profession/block/cash")
    p.add_argument("--kyc", type=int, default=1, choices=[0, 1], help="exigir KYC al comprador (default 1)")
    p.add_argument("--pay-time", type=int, default=None, help="minutos límite de pago")
    p.add_argument("--remarks", default="", help="condiciones del anuncio (máx 1000)")
    p.add_argument("--auto-reply", default="", help="mensaje automático (máx 1000)")
    p.add_argument("--force", action="store_true", help="crear aunque ya exista un anuncio del mismo par/lado")
    p.add_argument("--offline", action="store_true", help="crear el anuncio pausado (no online)")
    p.add_argument("--list-pay-methods", action="store_true", help="mostrar tus métodos de pago (payId) y salir")
    p.add_argument("--set-status", choices=["online", "offline", "close"], default=None,
                   help="cambiar el estado de tu anuncio --adv-no (o del único que tengas) y salir")
    p.add_argument("--no-reference", action="store_true", help="no consultar el precio de referencia")
    p.add_argument("--max-deviation-pct", type=float, default=10.0,
                   help="avisa (o bloquea con --block-on-deviation) si el objetivo se aleja más de este %% de la referencia")
    p.add_argument("--block-on-deviation", action="store_true",
                   help="no actualizar el anuncio si supera --max-deviation-pct")
    args = p.parse_args()

    if args.country and args.country.lower() in ("none", "off", "global"):
        args.country = None

    if (args.execute or args.create or args.list_pay_methods or args.set_status) and (
        not args.api_key or not args.api_secret
    ):
        print("[!] Esta opción requiere BINANCE_API_KEY y BINANCE_API_SECRET")
        return 1
    if args.watch and args.watch < 5:
        args.watch = 5  # no martillar la API

    session = requests.Session()
    own_nos: set[str] = set()
    if args.adv_no:
        own_nos.add(args.adv_no)
    state: dict = {}

    # --- identificadores de métodos de pago (no requiere claves) ---
    if args.pay_list:
        for side, titulo in (
            ("sell", f"{args.asset}/{args.fiat} · anuncios que VENDEN (tú compras)"),
            ("buy", f"{args.asset}/{args.fiat} · anuncios que COMPRAN (tú vendes)"),
        ):
            ads = fetch_market(session, args, side=side)
            conteo: dict[tuple[str, str], int] = {}
            for ad in ads:
                for ident, nombre in ad.metodos_list:
                    conteo[(ident, nombre)] = conteo.get((ident, nombre), 0) + 1
            print(f"\n{titulo}:")
            for (ident, nombre), c in sorted(conteo.items()):
                print(f"  --pay {ident:<28} {nombre}  ({c} anuncios)")
        return 0

    # --- vista de mercado (no requiere claves) ---
    if args.market:
        try:
            while True:
                run_market_view(session, args)
                if not args.watch:
                    break
                time.sleep(args.watch)
        except KeyboardInterrupt:
            print("\nDetenido por el usuario.")
        return 0

    # --- utilidades fuera del bucle ---
    if args.list_pay_methods:
        try:
            methods = get_pay_methods(session, args)
        except Exception as e:
            print(f"[!] {e}")
            return 1
        print("Tus métodos de pago:")
        for m in methods:
            print(f"  payId={m.get('payId')}  {m.get('tradeMethodName')}  ({m.get('identifier')})")
        return 0

    if args.set_status:
        adv_no = args.adv_no
        if not adv_no:
            ads = own_ads_for_pair(session, args)
            if len(ads) == 1:
                adv_no = str(ads[0].get("advNo"))
            elif ads:
                print("[!] tenés varios anuncios; pasá --adv-no:")
                for a in ads:
                    print(f"    advNo={a.get('advNo')} estado={a.get('advStatus')} precio={a.get('price')}")
                return 1
        if not adv_no:
            print("[!] no encontré anuncios tuyos; pasá --adv-no")
            return 1
        estado = {"online": 1, "offline": 3, "close": 4}[args.set_status]
        resp = sapi_request(session, args, "POST", "/sapi/v1/c2c/agent/ads/updateStatus",
                            body={"advNos": [adv_no], "advStatus": estado})
        ok = bool(resp.get("success"))
        print(f"  anuncio {adv_no}: estado -> {args.set_status} · {'ok' if ok else resp}")
        return 0 if ok else 1

    if args.create:
        try:
            res = analyze_market(session, args, own_nos)
        except Exception as e:
            print(f"[!] error leyendo el mercado: {e}")
            return 1
        if not res:
            print("[!] No hay rivales para calcular el precio; usa --price")
            return 1
        top, tick, target, ref, notas = res
        if not args.json:
            print_market(args, top, tick, target, ref, notas)
        try:
            existing = own_ads_for_pair(session, args)
        except Exception as e:
            print(f"[!] error listando tus anuncios: {e}")
            return 1
        if existing and not args.force:
            print("[!] Ya tienes anuncio(s) para este par/lado; usa --force para crear igual:")
            for ad in existing:
                print(f"    advNo={ad.get('advNo')}  estado={ad.get('advStatus')}  precio={ad.get('price')}")
            return 1
        try:
            adv_no = create_ad(session, args, target, tick)
        except Exception as e:
            print(f"[!] no se pudo crear el anuncio: {e}")
            return 1
        own_nos.add(adv_no)
        state["adv_no"] = adv_no
        if not args.watch:
            return 0

    modo = "EJECUCIÓN REAL" if args.execute else "simulación (solo lectura)"
    print(f"p2p_bot · {args.asset}/{args.fiat} · lado {args.side} · {modo}")

    try:
        while True:
            try:
                if args.watch and not args.json:
                    print(f"[{time.strftime('%H:%M:%S')}]")
                run_cycle(session, args, own_nos, state)
            except KeyboardInterrupt:
                raise
            except Exception as e:
                print(f"  [!] error en el ciclo: {e}")
                if not args.watch:
                    return 1

            if not args.watch:
                break
            time.sleep(args.watch)
    except KeyboardInterrupt:
        print("\nDetenido por el usuario.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
