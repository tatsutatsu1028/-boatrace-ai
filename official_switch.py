"""
公式サイト（boatrace.jp・www1.mbrace.or.jp）へのアクセスのスイッチ。

2026-11-18 から公式サイトがこのアプリの取得を断っている（Access Denied）ため、既定では一切アクセスしない。
公式サイトを読む関数は、通信の直前に check(url) を呼ぶ。止めている間は通信せずに OfficialAccessOff を出す
（requests の接続エラーの一種なので、呼び出し側は今までの「取れなかったとき」と同じ扱いになる）。

再開するときは、環境変数（Streamlit の Secrets でも可）BOATRACE_OFFICIAL_ACCESS を "on" にする。
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

import requests

OFFICIAL_HOSTS = ("boatrace.jp", "mbrace.or.jp")


class OfficialAccessOff(requests.exceptions.ConnectionError):
    """公式サイトへのアクセスを止めている（通信はしていない）。"""


def enabled():
    v = os.environ.get("BOATRACE_OFFICIAL_ACCESS", "")
    if not v:
        try:
            import streamlit as st

            v = str(st.secrets.get("BOATRACE_OFFICIAL_ACCESS", "") or "")
        except Exception:  # noqa: BLE001
            v = ""
    return v.strip().lower() == "on"


def is_official(url):
    host = (urlparse(str(url)).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in OFFICIAL_HOSTS)


def check(url):
    if is_official(url) and not enabled():
        print("[OFFICIAL_OFF] 公式サイトへのアクセスを止めているので取得しません", flush=True)
        raise OfficialAccessOff("公式サイトへのアクセスを止めています")
