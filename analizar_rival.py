#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Analiza el comportamiento de un anunciante rival del P2P de Binance.

Uso:
    python3 analizar_rival.py [nick] [segundos] [intervalo_segundos]
    (default: edwiniporre 240 3)

- Muestrea el mercado USDT/CLP (lado compra) cada X segundos.
- Registra posición (general y entre personas), precio, disponible, límites,
  métodos y estadísticas del anunciante (órdenes 30d, finalización, actividad).
- Exporta CSV al Escritorio y muestra un resumen en pantalla.
"""

from __future__ import annotations

import csv
import os
import sys
import time
from datetime import datetime

import requests

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from export_orders_csv import escritorio  # noqa: E402

URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
HEADERS = {"Content-Type": "application/json", "clienttype": "web"}


def mercado(page: int = 1) -> list[dict]:
    p = {"page": page, "rows": 20, "payTypes": [], "asset": "USDT", "fiat": "CLP",
         "tradeType": "BUY", "merchantCheck": False}
    r = requests.post(URL, json=p, headers=HEADERS, timeout=15).json()
    if r.get("code") != "000000":
        raise RuntimeError(f"{r.get('code')} {r.get('message')}")
    return r.get("data") or []


def perfil(user_no: str) -> dict:
    """Perfil del anunciante vía API oficial (requiere claves en .env)."""
    try:
        from p2p_bot import load_dotenv, sapi_request
        load_dotenv()
        key = os.environ.get("BINANCE_API_KEY")
        sec = os.environ.get("BINANCE_API_SECRET")
        if not key or not sec:
            return {}
        args = type("A", (), {"api_key": key, "api_secret": sec})()
        resp = sapi_request(requests.Session(), args, "GET",
                            "/sapi/v1/c2c/agent/merchant/getAdDetails",
                            params={"merchantNo": user_no})
        return (resp.get("data") or {}).get("merchant") or {}
    except Exception as e:
        print(f"  [!] perfil no disponible: {e}")
        return {}


def main() -> int:
    nick = (sys.argv[1] if len(sys.argv) > 1 else "edwiniporre").lower()
    duracion = int(sys.argv[2]) if len(sys.argv) > 2 else 240
    intervalo = float(sys.argv[3]) if len(sys.argv) > 3 else 3.0

    filas: list[dict] = []
    cambios: list[tuple] = []
    precios: list[tuple] = []
    user_no = ""
    prof: dict = {}
    t0 = time.time()
    n = 0
    print(f"Muestreando '{nick}' · {duracion}s cada {intervalo}s · USDT/CLP (compra)")
    while time.time() - t0 < duracion:
        try:
            data, vistos_pg = [], set()
            for pg in (1, 2, 3):
                lote = mercado(pg)
                for x in lote:
                    aid = x.get("adv", {}).get("advNo")
                    if aid not in vistos_pg:
                        vistos_pg.add(aid)
                        data.append(x)
                if len(lote) < 20:
                    break
        except Exception as e:
            print(f"  [!] error de red: {e}")
            time.sleep(intervalo)
            continue
        usuarios, objetivo = [], []
        for i, x in enumerate(data):
            m = x.get("advertiser", {})
            if str(m.get("userType")) == "user":
                usuarios.append(x)
            if nick in str(m.get("nickName", "")).lower():
                objetivo.append((i, x))
        if objetivo:
            i, x = objetivo[0]
            a, m = x["adv"], x["advertiser"]
            rank_u = next((j + 1 for j, y in enumerate(usuarios) if y is x), "")
            user_no = m.get("userNo", user_no)
            if user_no and not prof:
                prof = perfil(user_no)
            precio = float(a.get("price", 0))
            filas.append({
                "fecha_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "rank_general": i + 1,
                "rank_personas": rank_u,
                "anuncios_escaneados": len(data),
                "precio": a.get("price"),
                "disponible_usdt": a.get("surplusAmount"),
                "limite_min_clp": a.get("minSingleTransAmount"),
                "limite_max_clp": a.get("maxSingleTransAmount"),
                "metodos": ", ".join(t.get("tradeMethodName", "") for t in a.get("tradeMethods") or []),
                "ads_del_nick": len(objetivo),
                "ordenes_30d": m.get("monthOrderCount"),
                "finalizacion_30d": m.get("monthFinishRate"),
                "positivos": m.get("positiveRate"),
                "activo_hace_seg": m.get("activeTimeInSecond"),
                "user_grade": m.get("userGrade"),
                "user_no": m.get("userNo"),
                "ordenes_total": prof.get("orderCount"),
                "registro_dias": prof.get("registerDays"),
                "primera_orden_dias": prof.get("firstOrderDays"),
                "completadas_30d": prof.get("completedOrderNumOfLatest30day"),
                "entrega_prom_30d_s": prof.get("avgReleaseTimeOfLatest30day"),
                "pago_prom_30d_s": prof.get("avgPayTimeOfLatest30day"),
            })
            if precios and precio != precios[-1][1]:
                cambios.append((datetime.now().strftime("%H:%M:%S"), precios[-1][1], precio,
                                round(time.time() - precios[-1][0], 1)))
            precios.append((time.time(), precio))
            n += 1
            cambio = len(filas) >= 2 and filas[-1]["precio"] != filas[-2]["precio"]
            if n == 1 or cambio or n % 10 == 0:
                print(f"  [{n:>3}] rank {i + 1:>2} · {a.get('price'):>8} · "
                      f"disp {a.get('surplusAmount')} · 30d {m.get('monthOrderCount')} órdenes · "
                      f"activo hace {m.get('activeTimeInSecond')}s")
        else:
            print("  (no aparece en la página 1)")
        time.sleep(intervalo)

    if not filas:
        print("sin datos del nick; nada que exportar")
        return 1

    destino = os.path.join(escritorio(), f"analisis_{nick}_{datetime.now():%Y-%m-%d}.csv")
    with open(destino, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(filas)

    # anuncios publicados por ese nick (páginas 1-3)
    print("\nAnuncios del nick en el libro (páginas 1-3):")
    vistos = set()
    for page in (1, 2, 3):
        for x in mercado(page):
            a, m = x["adv"], x["advertiser"]
            if nick in str(m.get("nickName", "")).lower() and a.get("advNo") not in vistos:
                vistos.add(a.get("advNo"))
                print(f"   advNo {a.get('advNo')} · {a.get('price')} · disp {a.get('surplusAmount')} · "
                      f"lim {float(a.get('minSingleTransAmount')):,.0f}-{float(a.get('maxSingleTransAmount')):,.0f} CLP · "
                      f"{', '.join(t.get('tradeMethodName', '') for t in a.get('tradeMethods') or [])}")

    # resumen
    ranks = [int(r["rank_general"]) for r in filas if r["rank_general"]]
    print("\n=== RESUMEN ===")
    print(f"muestras: {len(filas)} · userNo: {user_no}")
    if prof:
        print(f"perfil: {prof.get('orderCount')} órdenes totales · registrado hace {prof.get('registerDays')} días · "
              f"{prof.get('completedOrderNumOfLatest30day')} completadas en 30d · "
              f"entrega ~{prof.get('avgReleaseTimeOfLatest30day')}s · pago ~{prof.get('avgPayTimeOfLatest30day')}s")
    print(f"rank general: min {min(ranks)} / max {max(ranks)} · rank 1: "
          f"{sum(1 for x in ranks if x == 1)}/{len(ranks)} muestras")
    print(f"cambios de precio en la ventana: {len(cambios)}")
    for c in cambios:
        print(f"   {c[0]}  {c[1]} → {c[2]}  (≈{c[3]}s desde la muestra anterior)")
    act = [r["activo_hace_seg"] for r in filas if r["activo_hace_seg"] is not None]
    if act:
        act_s = sorted(act)
        print(f"'activo hace': min {act_s[0]}s · mediana {act_s[len(act_s) // 2]}s · max {act_s[-1]}s · "
              f"veces <60s: {sum(1 for x in act if x < 60)}/{len(act)}")
    o30 = [r["ordenes_30d"] for r in filas if r["ordenes_30d"] is not None]
    if o30:
        print(f"órdenes 30d: {o30[0]} → {o30[-1]} (delta {o30[-1] - o30[0]})")
    print(f"\nCSV: {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
