"""アプリから Supabase の関数（RPC）と表を読む（Secrets の supabase.url / supabase.key）。公式サイトには行かない。"""
from __future__ import annotations

import requests
import streamlit as st

VENUES = {
    "01": "桐生", "02": "戸田", "03": "江戸川", "04": "平和島", "05": "多摩川", "06": "浜名湖",
    "07": "蒲郡", "08": "常滑", "09": "津", "10": "三国", "11": "びわこ", "12": "住之江",
    "13": "尼崎", "14": "鳴門", "15": "丸亀", "16": "児島", "17": "宮島", "18": "徳山",
    "19": "下関", "20": "若松", "21": "芦屋", "22": "福岡", "23": "唐津", "24": "大村",
}


def _config():
    try:
        cfg = st.secrets.get("supabase", {})
        return str(cfg.get("url", "") or "").strip().rstrip("/"), str(cfg.get("key", "") or "").strip()
    except Exception:  # noqa: BLE001
        return "", ""


def _headers():
    url, key = _config()
    if not url or not key:
        raise RuntimeError("Supabase の設定がありません")
    return url, {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def rpc(name, payload, timeout=30):
    url, h = _headers()
    r = requests.post(f"{url}/rest/v1/rpc/{name}", headers=h, json=payload, timeout=timeout)
    r.raise_for_status()
    return r.json()


def select(path, timeout=15):
    url, h = _headers()
    r = requests.get(f"{url}/rest/v1/{path}", headers=h, timeout=timeout)
    r.raise_for_status()
    return r.json() or []
