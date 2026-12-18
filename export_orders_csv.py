#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Exporta el historial P2P de los últimos N días a CSV en el Escritorio.

Uso:
    python3 export_orders_csv.py          # últimos 90 días
    python3 export_orders_csv.py 30       # últimos 30 días

Lee las claves de p2p/.env (o de las variables de entorno).
"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import requests  # noqa: E402

from p2p_bot import load_dotenv, sapi_request  # noqa: E402

ESTADOS = {1: "No pagada", 2: "Pagada", 3: "Apelación", 4: "Completada",
           6: "Cancelada", 7: "Cancelada por sistema"}


def escritorio() -> str:
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5)
        ruta = out.stdout.strip()
        if ruta and os.path.isdir(ruta):
            return ruta
    except Exception:
        pass
    for cand in (os.path.expanduser("~/Escritorio"), os.path.expanduser("~/Desktop")):
        if os.path.isdir(cand):
            return cand
    return os.path.expanduser("~")


def limpio(valor: str) -> str:
    return valor.rstrip("0").rstrip(".") if "." in valor else valor


def escribir_csv(ordenes: list[dict], destino: str) -> None:
    """Escribe las órdenes en CSV (separador ';', UTF-8 con BOM para Excel)."""
    with open(destino, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Nro orden", "Fecha", "Estado", "Tipo", "Activo", "Cantidad",
                    "Precio unitario", "Total", "Moneda", "Comprador", "Vendedor"])
        for o in ordenes:
            try:
                cant = Decimal(str(o.get("amount") or 0))
                total = Decimal(str(o.get("totalPrice") or 0))
                precio = (total / cant) if cant else Decimal(0)
            except (InvalidOperation, ZeroDivisionError):
                cant = total = precio = Decimal(0)
            w.writerow([
                o.get("orderNumber", ""),
                datetime.fromtimestamp(int(o.get("createTime") or 0) / 1000).strftime("%Y-%m-%d %H:%M"),
                ESTADOS.get(o.get("orderStatus"), o.get("orderStatus")),
                "Compra" if str(o.get("tradeType")).upper() == "BUY" else "Venta",
                o.get("asset", ""),
                limpio(f"{cant:.8f}"),
                limpio(f"{precio:.4f}"),
                limpio(f"{total:.8f}"),
                o.get("fiat", ""),
                o.get("buyerNickname", ""),
                o.get("sellerNickname", ""),
            ])


def main() -> int:
    dias = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 90
    load_dotenv()
    key = os.environ.get("BINANCE_API_KEY")
    secret = os.environ.get("BINANCE_API_SECRET")
    if not key or not secret:
        print("[!] faltan BINANCE_API_KEY / BINANCE_API_SECRET (p2p/.env)")
        return 1

    args = type("A", (), {"api_key": key, "api_secret": secret})()
    session = requests.Session()

    ahora = datetime.now()
    corte = ahora - timedelta(days=dias)
    corte_ms = int(corte.timestamp() * 1000)

    ordenes: list[dict] = []
    vistas: set[str] = set()
    page = 1
    while page <= 100:
        resp = sapi_request(session, args, "POST", "/sapi/v1/c2c/agent/orderMatch/listOrders",
                            body={"page": page, "rows": 20, "startDate": corte_ms})
        data = resp.get("data") or []
        if isinstance(data, dict):
            data = data.get("list") or data.get("rows") or []
        if not data:
            break
        nuevas = 0
        for o in data:
            n = str(o.get("orderNumber", ""))
            if n and n not in vistas:
                vistas.add(n)
                ordenes.append(o)
                nuevas += 1
        fechas = [int(o.get("createTime") or 0) for o in data]
        if (fechas and min(fechas) < corte_ms) or len(data) < 20 or nuevas == 0:
            break
        page += 1
        time.sleep(0.25)

    ordenes = [o for o in ordenes if int(o.get("createTime") or 0) >= corte_ms]
    ordenes.sort(key=lambda o: int(o.get("createTime") or 0), reverse=True)

    destino = os.path.join(escritorio(), f"historial_p2p_{dias}dias_{ahora:%Y-%m-%d}.csv")
    escribir_csv(ordenes, destino)

    print(f"OK · {len(ordenes)} órdenes de los últimos {dias} días (desde {corte:%d/%m/%Y})")
    print(f"Archivo: {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
