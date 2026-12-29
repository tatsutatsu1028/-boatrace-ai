"""アプリから Supabase の関数（RPC）と表を読む（Secrets の supabase.url / supabase.key）。公式サイトには行かない。"""
from __future__ import annotations

import requests
import streamlit as st

from pdf_generic import VENUES  # noqa: E402,F401  会場コード→会場名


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
