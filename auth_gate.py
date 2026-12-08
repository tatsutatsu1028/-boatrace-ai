"""
ログイン（PIN）。もとの app_core.py のログインの処理をそのまま切り出したもの（Cookie で24時間覚える）。

  role, name = auth_gate.login_gate()   # 管理者は role == "admin"
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
from datetime import datetime, timedelta

import extra_streamlit_components as stx
import streamlit as st

AUTH_COOKIE_NAME = "boat_ai_auth_v2"
AUTH_TTL_SECONDS = 24 * 60 * 60


def _secret_text(name):
    try:
        return str(st.secrets.get(name, "") or "").strip()
    except Exception:
        return ""


def _staff_accounts():
    """Secrets の STAFF_<ID>_PIN を自動収集する。"""
    accounts = {}

    try:
        items = dict(st.secrets).items()
    except Exception:
        items = []

    for key, value in items:
        m = re.fullmatch(r"STAFF_([A-Za-z0-9_]+)_PIN", str(key))
        if not m:
            continue

        pin = str(value or "").strip()
        if not pin:
            continue

        staff_id = m.group(1)
        accounts[staff_id] = {
            "pin": pin,
            "collector_name": f"{staff_id}さん",
        }

    return accounts


def _auth_secret():
    explicit = _secret_text("AUTH_COOKIE_SECRET")
    if explicit:
        return explicit.encode("utf-8")

    staff_part = "|".join(
        sorted(
            f"{staff_id}:{info['pin']}"
            for staff_id, info in _staff_accounts().items()
        )
    )
    fallback = _secret_text("ADMIN_PIN") + "|" + staff_part
    return hashlib.sha256(fallback.encode("utf-8")).digest()


def _encode_field(value):
    return base64.urlsafe_b64encode(
        str(value).encode("utf-8")
    ).decode("ascii")


def _decode_field(value):
    return base64.urlsafe_b64decode(
        str(value).encode("ascii")
    ).decode("utf-8")


def _sign_auth(role, collector_name, expires_at):
    collector_enc = _encode_field(collector_name)
    payload = f"{role}|{collector_enc}|{int(expires_at)}"
    sig = hmac.new(
        _auth_secret(),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    raw = f"{payload}|{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _verify_auth(token):
    if not token:
        return None

    try:
        raw = base64.urlsafe_b64decode(
            str(token).encode("ascii")
        ).decode("utf-8")

        role, collector_enc, expires_s, sig = raw.split("|", 3)

        if role not in {"admin", "staff"}:
            return None

        expires_at = int(expires_s)
        if expires_at <= int(time.time()):
            return None

        payload = f"{role}|{collector_enc}|{expires_at}"
        expected = hmac.new(
            _auth_secret(),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(sig, expected):
            return None

        collector_name = _decode_field(collector_enc)

        if role == "admin":
            collector_name = "owner"
        else:
            valid_names = {
                info["collector_name"]
                for info in _staff_accounts().values()
            }
            if collector_name not in valid_names:
                return None

        return {
            "role": role,
            "collector_name": collector_name,
        }
    except Exception:
        return None


def _get_cookie_manager():
    if "_cookie_manager" not in st.session_state:
        st.session_state["_cookie_manager"] = stx.CookieManager(
            key="boat_ai_cookie_manager"
        )
    return st.session_state["_cookie_manager"]


def login_gate():
    """ログインしていなければ PIN の画面を出して止める。戻り値は (role, collector_name)。"""
    admin_pin = _secret_text("ADMIN_PIN")
    staff_accounts = _staff_accounts()

    if not admin_pin:
        st.error(
            "ログイン設定が未完了です。Streamlit Secrets に "
            "ADMIN_PIN を登録してください。"
        )
        st.stop()

    if not staff_accounts:
        st.warning(
            "スタッフPINが未登録です。"
            "STAFF_A_PIN のような形式でSecretsに追加できます。"
        )

    cookie_manager = _get_cookie_manager()

    if not st.session_state.get("_cookie_bootstrap_done"):
        st.session_state["_cookie_bootstrap_done"] = True
        with st.spinner("ログイン状態を確認しています…"):
            time.sleep(1.5)

    if st.session_state.get("auth_role") not in {"admin", "staff"}:
        cookies = cookie_manager.get_all(key="boat_ai_auth_read")
        token = (cookies or {}).get(AUTH_COOKIE_NAME)
        restored = _verify_auth(token)

        if restored:
            st.session_state["auth_role"] = restored["role"]
            st.session_state["collector_name"] = restored["collector_name"]

    if st.session_state.get("auth_role") not in {"admin", "staff"}:
        st.subheader("🔐 ログイン")
        pin = st.text_input("PIN", type="password", key="login_pin")

        if st.button("ログイン", key="login_button"):
            role = None
            collector_name = None

            if hmac.compare_digest(pin, admin_pin):
                role = "admin"
                collector_name = "owner"
            else:
                for info in staff_accounts.values():
                    if hmac.compare_digest(pin, info["pin"]):
                        role = "staff"
                        collector_name = info["collector_name"]
                        break

            if role is None:
                st.error("PINが違います。")
                st.stop()

            expires_ts = int(time.time()) + AUTH_TTL_SECONDS
            token = _sign_auth(role, collector_name, expires_ts)

            cookie_manager.set(
                AUTH_COOKIE_NAME,
                token,
                key=f"boat_ai_auth_set_{int(time.time() * 1000)}",
                path="/",
                expires_at=datetime.now() + timedelta(hours=24),
                max_age=AUTH_TTL_SECONDS,
                secure=True,
                same_site="strict",
            )

            st.session_state["auth_role"] = role
            st.session_state["collector_name"] = collector_name
            # ログイン直後は会場を未選択にする。
            # 以前の既定値「01 桐生」を自動選択しない。
            st.session_state["selected_jcd"] = None
            st.session_state.pop("login_pin", None)

            with st.spinner("ログイン情報を保存しています…"):
                time.sleep(0.8)

            st.rerun()

        st.stop()

    role = st.session_state.get("auth_role")
    collector = st.session_state.get(
        "collector_name",
        "owner" if role == "admin" else "スタッフ",
    )


    st.caption(
        f"👤 {collector} / "
        f"{'管理者' if role == 'admin' else '収集スタッフ'}"
    )

    if st.button("ログアウト", key="logout_button"):
        try:
            cookie_manager.delete(
                AUTH_COOKIE_NAME,
                key=f"boat_ai_auth_delete_{int(time.time() * 1000)}",
            )
            time.sleep(0.5)
        except Exception:
            pass

        for _key in (
            "auth_role",
            "collector_name",
            "login_pin",
            "_cookie_bootstrap_done",
            "selected_jcd",
        ):
            st.session_state.pop(_key, None)

        st.rerun()

    return role, collector
