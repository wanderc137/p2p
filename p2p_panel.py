#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Panel web local para el P2P de Binance (estética tipo Binance P2P).

- Login con API key + secret (quedan en memoria; opción de guardarlas en .env).
- Lista tus órdenes P2P y tu anuncio.
- Mercado en vivo con precio objetivo = mejor rival ajustado por el % configurado.
- Bot con encendido/apagado, ciclo fijo (5 s) o aleatorio (3–30 s) y simulación.
- Si detecta una orden activa, el bot se pausa solo; lo reactivás vos al terminar.

Uso:
    python3 p2p_panel.py            # abre http://127.0.0.1:8765
"""

from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
import webbrowser
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from p2p_bot import (  # noqa: E402
    create_ad,
    fetch_market_public,
    fetch_market_sapi,
    fmt_price,
    infer_tick,
    load_dotenv,
    price_str,
    sapi_request,
)
from export_orders_csv import escribir_csv, escritorio  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("P2P_PORT", "8765"))
HTML_PATH = os.path.join(BASE_DIR, "p2p_panel.html")
ENV_PATH = os.path.join(BASE_DIR, ".env")

LOCK = threading.Lock()
SESSION = requests.Session()
CREDS = {"key": None, "secret": None}

STATE = {
    "logged": False,
    "bot": False,
    "dry": True,
    "rand": False,
    "pct": 5.0,
    "side": "sell",
    "asset": "USDT",
    "fiat": "CLP",
    "segment": "merchant",  # merchant | user | all (vista y estrategia del bot)
    "outlier_pct": 3.0,
    "floor": "",
    "pay_id": None,
    "pay_ident": "",
    "adv_no": None,
    "init_amount": "",
    "min_amount": "",
    "max_amount": "",
    "next_in": None,
    "target": None,
    "my_price": None,
    "market": [],
    "orders": [],
    "adv": None,
    "active_order": None,
    "categories": [],
    "pay_methods": [],
    "log": [],
    "error": None,
}

ESTADOS = {1: "No pagada", 2: "Pagada", 3: "Apelación", 4: "Completada", 6: "Cancelada", 7: "Sistema"}


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------
def log(msg: str, kind: str = "info") -> None:
    with LOCK:
        STATE["log"].append({"ts": time.strftime("%H:%M:%S"), "msg": str(msg), "kind": kind})
        del STATE["log"][:-120]


def ns(**kw):
    """Namespace con los parámetros que esperan las funciones de p2p_bot."""
    base = dict(
        api_key=CREDS["key"], api_secret=CREDS["secret"], json=False,
        asset=STATE["asset"], fiat=STATE["fiat"], side=STATE["side"],
        rows=20, pay=STATE["pay_ident"] or "", country=None, amount=None,
        merchants=False, publisher=(None if STATE["segment"] == "all" else STATE["segment"]),
        public=not CREDS["key"],
        init_amount=STATE["init_amount"] or None,
        min_amount=STATE["min_amount"] or None,
        max_amount=STATE["max_amount"] or None,
        price=None, pay_id=str(STATE["pay_id"] or ""),
        identifier=STATE["pay_ident"] or "", classify="mass", kyc=1,
        pay_time=None, remarks="", auto_reply="", offline=False,
        price_floor=STATE["floor"] or None, price_cap=None,
        outlier_pct=float(STATE["outlier_pct"]), rank=1, tick=None,
    )
    base.update(kw)
    return type("A", (), base)


def fmt_ts(v) -> str:
    try:
        v = float(v)
        if v > 1e12:
            v /= 1000
        return time.strftime("%d/%m %H:%M", time.localtime(v))
    except Exception:
        return str(v)


def map_order(o: dict) -> dict:
    return {
        "n": str(o.get("orderNumber", "")),
        "estado": ESTADOS.get(o.get("orderStatus"), str(o.get("orderStatus"))),
        "code": o.get("orderStatus"),
        "lado": o.get("tradeType"),
        "asset": o.get("asset"), "fiat": o.get("fiat"),
        "monto": o.get("amount"), "total": o.get("totalPrice"),
        "fecha": fmt_ts(o.get("createTime")),
        "nick": o.get("buyerNickname") or o.get("sellerNickname") or "",
    }


def map_ad(a) -> dict:
    return {
        "advNo": a.adv_no, "nick": a.nick, "precio": str(a.price),
        "tipo": a.user_type, "disponible": f"{a.disponible:.2f}",
        "limite": f"{a.min_fiat:.0f}–{a.max_fiat:.0f}",
        "metodos": a.metodos,
    }


# --------------------------------------------------------------------------
# Datos (con caché)
# --------------------------------------------------------------------------
MARKET_CACHE = {"ts": 0.0, "ads": []}
ORDERS_CACHE = {"ts": 0.0, "data": []}
MY_CACHE = {"ts": 0.0, "data": []}


def get_market(force: bool = False):
    with LOCK:
        bot_on = STATE["bot"]
    ttl = 3 if bot_on else 15
    now = time.time()
    if not force and MARKET_CACHE["ads"] and now - MARKET_CACHE["ts"] < ttl:
        return MARKET_CACHE["ads"]
    a = ns()
    ads = []
    for page in (1, 2):
        if CREDS["key"]:
            try:
                lote = fetch_market_sapi(SESSION, a, a.side, page)
            except Exception as e:
                log(f"búsqueda autenticada falló ({e}); uso la pública", "warn")
                lote = fetch_market_public(SESSION, a, a.side, page)
        else:
            lote = fetch_market_public(SESSION, a, a.side, page)
        ads += lote
        if len(lote) < 20:
            break
    vistos, unicos = set(), []
    for ad in ads:
        if ad.adv_no not in vistos:
            vistos.add(ad.adv_no)
            unicos.append(ad)
    unicos.sort(key=lambda x: x.price, reverse=(a.side == "buy"))
    MARKET_CACHE.update(ts=now, ads=unicos)
    return unicos


def get_orders(force: bool = False):
    if not CREDS["key"]:
        return []
    now = time.time()
    if not force and ORDERS_CACHE["data"] and now - ORDERS_CACHE["ts"] < 8:
        return ORDERS_CACHE["data"]
    resp = sapi_request(SESSION, ns(), "POST", "/sapi/v1/c2c/agent/orderMatch/listOrders",
                        body={"page": 1, "rows": 20})
    data = resp.get("data") or []
    if isinstance(data, dict):
        data = data.get("list") or data.get("rows") or []
    ORDERS_CACHE.update(ts=now, data=data)
    return data


def get_my_ads(force: bool = False):
    if not CREDS["key"]:
        return []
    now = time.time()
    if not force and MY_CACHE["data"] and now - MY_CACHE["ts"] < 10:
        return MY_CACHE["data"]
    resp = sapi_request(SESSION, ns(), "POST", "/sapi/v1/c2c/agent/ads/listWithPagination",
                        body={"page": 1, "rows": 50})
    data = resp.get("data") or []
    if isinstance(data, dict):
        data = data.get("list") or data.get("rows") or []
    MY_CACHE.update(ts=now, data=data)
    return data


def compute_target(ads):
    """(target, tick, nota) — el mejor rival ajustado por el % configurado."""
    with LOCK:
        pct = float(STATE["pct"])
        side = STATE["side"]
        adv_no = STATE["adv_no"]
        outlier = float(STATE["outlier_pct"])
        floor = STATE["floor"]
    rivales = [x for x in ads if x.adv_no != adv_no]
    if not rivales:
        return None, None, "sin rivales"
    notas = []
    best = rivales[0]
    if len(rivales) >= 2:
        gap = abs(best.price - rivales[1].price) / rivales[1].price * 100
        if gap > outlier:
            notas.append(f"#1 ignorado ({gap:.1f}% mejor que el #2)")
            best = rivales[1]
    tick = infer_tick([x.price for x in rivales[:10]])
    factor = Decimal(str(100 - pct)) / 100 if side == "sell" else Decimal(str(100 + pct)) / 100
    target = (best.price * factor).quantize(tick)
    if floor:
        fl = Decimal(str(floor)).quantize(tick)
        if side == "sell" and target < fl:
            notas.append(f"piso {fmt_price(fl, tick)}")
            target = fl
        if side == "buy" and target > fl:
            notas.append(f"techo {fmt_price(fl, tick)}")
            target = fl
    return target, tick, " · ".join(notas)


def refresh_view():
    """Actualiza el estado visible (órdenes, mercado, mi anuncio) sin operar."""
    if CREDS["key"]:
        try:
            orders = get_orders()
            activas = [o for o in orders if o.get("orderStatus") in (1, 2, 3)]
            with LOCK:
                STATE["orders"] = [map_order(o) for o in orders]
                STATE["active_order"] = map_order(activas[0]) if activas else None
        except Exception as e:
            with LOCK:
                STATE["error"] = f"órdenes: {e}"
        try:
            mios = get_my_ads()
            side_code = "SELL" if STATE["side"] == "sell" else "BUY"
            match = next(
                (ad for ad in mios
                 if str(ad.get("asset", "")).upper() == STATE["asset"].upper()
                 and str(ad.get("fiatUnit", "")).upper() == STATE["fiat"].upper()
                 and str(ad.get("tradeType", "")).upper() == side_code),
                None,
            )
            with LOCK:
                if match:
                    STATE["adv"] = {
                        "advNo": str(match.get("advNo")),
                        "estado": {1: "Online", 3: "Pausado", 4: "Cerrado"}.get(match.get("advStatus"), "?"),
                        "precio": str(match.get("price")),
                        "disponible": str(match.get("surplusAmount")),
                    }
                    if not STATE["adv_no"]:
                        STATE["adv_no"] = str(match.get("advNo"))
                else:
                    STATE["adv"] = None
        except Exception as e:
            with LOCK:
                STATE["error"] = f"anuncios: {e}"
    try:
        ads = get_market()
        target, tick, nota = compute_target(ads)
        with LOCK:
            STATE["market"] = [map_ad(a) for a in ads[:12]]
            if target is not None:
                STATE["target"] = price_str(target, tick)
            if nota:
                STATE["target_note"] = nota
    except Exception as e:
        with LOCK:
            STATE["error"] = f"mercado: {e}"


# --------------------------------------------------------------------------
# Bot
# --------------------------------------------------------------------------
def start_bot():
    if not CREDS["key"]:
        return {"error": "conectá las credenciales primero"}
    with LOCK:
        STATE["bot"] = True
        STATE["error"] = None
    log("bot encendido" + (" (simulación)" if STATE["dry"] else " (real)"), "ok")
    return {"ok": True}


def stop_bot(razon: str | None = None, kind: str = "warn"):
    with LOCK:
        estaba = STATE["bot"]
        STATE["bot"] = False
        STATE["next_in"] = None
    if estaba:
        log(f"bot apagado{': ' + razon if razon else ''}", kind)


def run_cycle():
    # 1) ¿hay orden activa? → pausar
    orders = get_orders(force=True)
    activas = [o for o in orders if o.get("orderStatus") in (1, 2, 3)]
    with LOCK:
        STATE["orders"] = [map_order(o) for o in orders]
        STATE["active_order"] = map_order(activas[0]) if activas else None
    if activas:
        o = activas[0]
        stop_bot(f"orden activa {o.get('orderNumber')} ({ESTADOS.get(o.get('orderStatus'), '?')})")
        return

    # 2) mercado y objetivo
    ads = get_market(force=True)
    target, tick, nota = compute_target(ads)
    with LOCK:
        STATE["market"] = [map_ad(a) for a in ads[:12]]
        STATE["target"] = price_str(target, tick) if target is not None else None
    if target is None:
        log(f"sin objetivo: {nota}", "warn")
        return

    # 3) mi anuncio
    with LOCK:
        adv_no = STATE["adv_no"]
    if not adv_no:
        mios = get_my_ads(force=True)
        side_code = "SELL" if STATE["side"] == "sell" else "BUY"
        match = next(
            (ad for ad in mios
             if str(ad.get("asset", "")).upper() == STATE["asset"].upper()
             and str(ad.get("fiatUnit", "")).upper() == STATE["fiat"].upper()
             and str(ad.get("tradeType", "")).upper() == side_code
             and ad.get("advStatus") in (1, 3)),
            None,
        )
        if not match:
            log("no tenés anuncio propio para este par; creá uno o poné el advNo", "warn")
            return
        adv_no = str(match.get("advNo"))
        with LOCK:
            STATE["adv_no"] = adv_no

    detail = sapi_request(SESSION, ns(), "POST", "/sapi/v1/c2c/agent/ads/getDetailByNo",
                          params={"advNo": adv_no}).get("data") or {}
    current = Decimal(str(detail.get("price", "0")))
    objetivo = price_str(target, tick)
    with LOCK:
        STATE["my_price"] = fmt_price(current, tick)
        estado = detail.get("advStatus")
        STATE["adv"] = {"advNo": adv_no,
                        "estado": {1: "Online", 3: "Pausado", 4: "Cerrado"}.get(estado, "?"),
                        "precio": fmt_price(current, tick),
                        "disponible": str(detail.get("surplusAmount", ""))}

    if current == target:
        log(f"precio ok: {fmt_price(current, tick)}" + (f" ({nota})" if nota else ""))
        return
    if STATE["dry"]:
        log(f"simulación: cambiaría {fmt_price(current, tick)} → {objetivo}" + (f" ({nota})" if nota else ""))
        return
    detail["price"] = objetivo
    detail["priceType"] = 1
    sapi_request(SESSION, ns(), "POST", "/sapi/v1/c2c/agent/ads/update", body=detail)
    with LOCK:
        STATE["my_price"] = objetivo
    log(f"precio actualizado: {fmt_price(current, tick)} → {objetivo}", "ok")


def bot_loop():
    while True:
        time.sleep(0.3)
        with LOCK:
            on = STATE["bot"]
        if not on:
            continue
        try:
            run_cycle()
        except Exception as e:
            msg = str(e)
            log(f"error en ciclo: {msg}", "err")
            with LOCK:
                STATE["error"] = msg
            if "not authorized" in msg or "-1002" in msg or "401" in msg:
                stop_bot("sin permiso de escritura en la API (requiere comerciante verificado)", "err")
        with LOCK:
            intervalo = random.uniform(3.0, 30.0) if STATE["rand"] else 5.0
            STATE["next_in"] = round(intervalo, 1)
        t0 = time.time()
        while time.time() - t0 < intervalo:
            with LOCK:
                if not STATE["bot"]:
                    break
            time.sleep(0.25)
        with LOCK:
            STATE["next_in"] = None


# --------------------------------------------------------------------------
# Acciones
# --------------------------------------------------------------------------
def save_env(key: str, secret: str) -> None:
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write(f"BINANCE_API_KEY={key}\nBINANCE_API_SECRET={secret}\n")
    os.chmod(ENV_PATH, 0o600)


def do_login(payload: dict) -> dict:
    key = (payload.get("key") or "").strip()
    secret = (payload.get("secret") or "").strip()
    if not key or not secret:
        return {"error": "faltan la API key o el secret"}
    with LOCK:
        CREDS["key"], CREDS["secret"] = key, secret
    try:
        resp = sapi_request(SESSION, ns(), "POST", "/sapi/v1/c2c/agent/ads/listWithPagination",
                            body={"page": 1, "rows": 50})
    except Exception as e:
        with LOCK:
            CREDS["key"] = CREDS["secret"] = None
        return {"error": f"credenciales rechazadas: {e}"}
    pm, cat = [], {}
    try:
        pm = sapi_request(SESSION, ns(), "GET", "/sapi/v1/c2c/agent/ads/getPayMethodByUserId").get("data") or []
    except Exception:
        pass
    try:
        cat = sapi_request(SESSION, ns(), "GET", "/sapi/v1/c2c/agent/ads/getAvailableAdsCategory").get("data") or {}
    except Exception:
        pass
    with LOCK:
        STATE["logged"] = True
        STATE["pay_methods"] = [{"payId": m.get("payId"), "name": m.get("tradeMethodName"),
                                 "ident": m.get("identifier")} for m in pm]
        STATE["categories"] = cat.get("advClassifies") or []
        if STATE["pay_methods"] and not STATE["pay_id"]:
            STATE["pay_id"] = STATE["pay_methods"][0]["payId"]
            STATE["pay_ident"] = STATE["pay_methods"][0]["ident"] or ""
    if payload.get("save"):
        save_env(key, secret)
    log(f"credenciales conectadas · métodos: {len(pm)} · categorías: {cat.get('advClassifies')}", "ok")
    return {"ok": True}


def do_logout() -> dict:
    stop_bot("cierre de sesión")
    with LOCK:
        CREDS["key"] = CREDS["secret"] = None
        STATE["logged"] = False
        STATE["pay_methods"] = []
        STATE["categories"] = []
        STATE["adv"] = None
        STATE["adv_no"] = None
    log("sesión cerrada", "warn")
    return {"ok": True}


def do_config(payload: dict) -> dict:
    campos = ("pct", "rand", "dry", "side", "asset", "fiat", "floor",
              "pay_id", "pay_ident", "init_amount", "min_amount", "max_amount", "adv_no")
    with LOCK:
        for c in campos:
            if c in payload:
                STATE[c] = payload[c]
        seg = payload.get("segment")
        if seg is None and "merchants" in payload:  # compatibilidad
            seg = "merchant" if payload["merchants"] else "all"
        if seg in ("merchant", "user", "all"):
            STATE["segment"] = seg
        STATE["pct"] = max(0.0, min(50.0, float(STATE["pct"] or 0)))
        STATE["error"] = None
        if any(k in payload for k in ("segment", "merchants", "side", "fiat", "asset",
                                      "pay_id", "pay_ident")):
            MARKET_CACHE["ts"] = 0.0
            MARKET_CACHE["ads"] = []
    return {"ok": True}


def do_create(payload: dict) -> dict:
    if not CREDS["key"]:
        return {"error": "conectá las credenciales primero"}
    ads = get_market(force=True)
    target, tick, nota = compute_target(ads)
    if target is None:
        return {"error": f"no puedo calcular precio: {nota}"}
    try:
        a = ns(
            init_amount=str(payload.get("init_amount") or STATE["init_amount"] or ""),
            min_amount=str(payload.get("min_amount") or STATE["min_amount"] or ""),
            max_amount=str(payload.get("max_amount") or STATE["max_amount"] or ""),
            price=str(payload.get("price") or "") or None,
            offline=bool(payload.get("offline")),
        )
        adv_no = create_ad(SESSION, a, target, tick)
    except Exception as e:
        return {"error": f"no se pudo crear: {e}"}
    with LOCK:
        STATE["adv_no"] = adv_no
    log(f"anuncio creado: {adv_no}", "ok")
    return {"ok": True, "adv_no": adv_no}


def do_adstatus(payload: dict) -> dict:
    adv_no = str(payload.get("advNo") or STATE["adv_no"] or "")
    accion = payload.get("action")
    if not adv_no or accion not in ("online", "offline", "close"):
        return {"error": "faltan advNo o acción válida"}
    code = {"online": 1, "offline": 3, "close": 4}[accion]
    resp = sapi_request(SESSION, ns(), "POST", "/sapi/v1/c2c/agent/ads/updateStatus",
                        body={"advNos": [adv_no], "advStatus": code})
    if not resp.get("success"):
        return {"error": f"status: {resp}"}
    log(f"anuncio {adv_no}: {accion}", "ok")
    return {"ok": True}


def do_export_month() -> dict:
    """Exporta a CSV en el Escritorio las órdenes del mes en curso."""
    if not CREDS["key"]:
        return {"error": "conectá las credenciales primero"}
    from datetime import datetime
    ahora = datetime.now()
    inicio = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    inicio_ms = int(inicio.timestamp() * 1000)
    ordenes, vistos, page = [], set(), 1
    while page <= 100:
        resp = sapi_request(SESSION, ns(), "POST", "/sapi/v1/c2c/agent/orderMatch/listOrders",
                            body={"page": page, "rows": 20, "startDate": inicio_ms})
        data = resp.get("data") or []
        if isinstance(data, dict):
            data = data.get("list") or data.get("rows") or []
        if not data:
            break
        nuevas = 0
        for o in data:
            n = str(o.get("orderNumber", ""))
            if n and n not in vistos and int(o.get("createTime") or 0) >= inicio_ms:
                vistos.add(n)
                ordenes.append(o)
                nuevas += 1
        fechas = [int(o.get("createTime") or 0) for o in data]
        if len(data) < 20 or nuevas == 0 or (fechas and min(fechas) < inicio_ms):
            break
        page += 1
        time.sleep(0.2)
    ordenes.sort(key=lambda o: int(o.get("createTime") or 0), reverse=True)
    destino = os.path.join(escritorio(), f"historial_p2p_mes_{ahora:%Y-%m}.csv")
    escribir_csv(ordenes, destino)
    log(f"CSV del mes: {len(ordenes)} órdenes → {destino}", "ok")
    return {"ok": True, "path": destino, "count": len(ordenes)}


# --------------------------------------------------------------------------
# Estado para la web
# --------------------------------------------------------------------------
def build_state() -> dict:
    with LOCK:
        bot_on = STATE["bot"]
    if not bot_on:
        refresh_view()
    with LOCK:
        return {
            "logged": STATE["logged"],
            "bot": STATE["bot"],
            "dry": STATE["dry"],
            "rand": STATE["rand"],
            "pct": STATE["pct"],
            "side": STATE["side"],
            "asset": STATE["asset"],
            "fiat": STATE["fiat"],
            "segment": STATE["segment"],
            "floor": STATE["floor"],
            "pay_id": STATE["pay_id"],
            "pay_ident": STATE["pay_ident"],
            "adv_no": STATE["adv_no"],
            "init_amount": STATE["init_amount"],
            "min_amount": STATE["min_amount"],
            "max_amount": STATE["max_amount"],
            "next_in": STATE["next_in"],
            "target": STATE["target"],
            "target_note": STATE.get("target_note"),
            "my_price": STATE["my_price"],
            "market": STATE["market"],
            "orders": STATE["orders"],
            "adv": STATE["adv"],
            "active_order": STATE["active_order"],
            "categories": STATE["categories"],
            "pay_methods": STATE["pay_methods"],
            "log": STATE["log"][-60:],
            "error": STATE["error"],
        }


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, obj=None, ctype="application/json", raw: bytes | None = None):
        data = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path in ("/", "/index.html"):
            try:
                with open(HTML_PATH, encoding="utf-8") as f:
                    self._send(200, raw=f.read().encode(), ctype="text/html; charset=utf-8")
            except FileNotFoundError:
                self._send(404, {"error": "falta p2p_panel.html"})
        elif self.path == "/api/state":
            self._send(200, build_state())
        elif self.path == "/api/creds":
            self._send(200, {
                "key": CREDS["key"] or os.environ.get("BINANCE_API_KEY", ""),
                "secret": CREDS["secret"] or os.environ.get("BINANCE_API_SECRET", ""),
            })
        else:
            self._send(404, {"error": "no encontrado"})

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            payload = {}
        try:
            ruta = self.path.split("?")[0]
            if ruta == "/api/login":
                res = do_login(payload)
            elif ruta == "/api/logout":
                res = do_logout()
            elif ruta == "/api/config":
                res = do_config(payload)
            elif ruta == "/api/bot":
                res = start_bot() if payload.get("on") else (stop_bot("manual") or {"ok": True})
            elif ruta == "/api/create":
                res = do_create(payload)
            elif ruta == "/api/adstatus":
                res = do_adstatus(payload)
            elif ruta == "/api/export_month":
                res = do_export_month()
            elif ruta == "/api/refresh":
                refresh_view()
                res = {"ok": True}
            else:
                res = {"error": "ruta desconocida"}
        except Exception as e:
            res = {"error": str(e)}
        self._send(200, res)

    def log_message(self, *args):
        pass


def abrir_navegador(url: str) -> None:
    """Abre el navegador silenciando la salida del lanzador (Gtk, gio, etc.)."""
    import shutil
    import subprocess
    for cmd in (["xdg-open", url], ["gio", "open", url]):
        if shutil.which(cmd[0]):
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return
            except Exception:
                pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> int:
    no_open = "--no-open" in sys.argv
    load_dotenv()
    if os.environ.get("BINANCE_API_KEY") and os.environ.get("BINANCE_API_SECRET"):
        def auto():
            try:
                r = do_login({"key": os.environ["BINANCE_API_KEY"],
                              "secret": os.environ["BINANCE_API_SECRET"]})
                if r.get("error"):
                    log(f"auto-login: {r['error']}", "warn")
            except Exception as e:
                log(f"auto-login falló: {e}", "warn")
        threading.Thread(target=auto, daemon=True).start()

    threading.Thread(target=bot_loop, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print(f"P2P Auto Panel → {url}   (Ctrl+C para cerrar)")
    if not no_open:
        abrir_navegador(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrando panel...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
