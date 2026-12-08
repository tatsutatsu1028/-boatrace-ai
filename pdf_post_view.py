"""
「🔁 展示後の予想」タブ: 朝に出走表から読んだレースを選び、直前情報（展示タイム・チルト・進入・ST など）を
手で入れる（または直前情報のスクショを送る）と、展示後モデルで予想し直す（pdf_post_request_create →
pdf_predict.yml → pdf_upload_predict.run_post → pdf_post.predict_post）。公式サイトにはアクセスしない。
"""
from __future__ import annotations

import base64
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import sb_rpc

JST = ZoneInfo("Asia/Tokyo")
KEY = "pdf_post"
WAIT_SECONDS = 420


@st.cache_data(ttl=60, show_spinner=False)
def load_races(date8):
    return sb_rpc.rpc("pdf_request_races", {"p_race_date": date8})


def _pct(v):
    try:
        return f"{float(v):.0%}"
    except (TypeError, ValueError):
        return "-"


def _blank_rows(names):
    return pd.DataFrame([{"艇": ln, "選手": names[ln - 1] if ln - 1 < len(names) else "", "展示タイム": None,
                          "チルト": None, "進入": ln, "ST": "", "部品交換": False, "新プロペラ": False}
                         for ln in range(1, 7)])


def _rows_payload(df):
    out = []
    for r in df.to_dict("records"):
        out.append({"lane": int(r["艇"]), "time": r.get("展示タイム"), "tilt": r.get("チルト"),
                    "course": r.get("進入"), "st": str(r.get("ST") or ""),
                    "parts": bool(r.get("部品交換")), "propeller": bool(r.get("新プロペラ"))})
    return [{k: (None if isinstance(v, float) and pd.isna(v) else v) for k, v in r.items()} for r in out]


@st.fragment(run_every=5)
def _wait():
    p = st.session_state.get(KEY)
    if not p or p.get("result") is not None or p.get("error"):
        return
    elapsed = time.time() - p["started"]
    try:
        rows = sb_rpc.rpc("pdf_request_status", {"p_id": p["id"]})
        row = rows[0] if rows else {}
    except Exception:  # noqa: BLE001
        row = {}
    state = row.get("status") or "queued"
    if state == "done":
        p["result"] = (row.get("result") or {}).get("post") or {}
        st.rerun()
    if state == "error" or elapsed > WAIT_SECONDS:
        p["error"] = row.get("error") or f"{WAIT_SECONDS // 60}分待っても終わりませんでした"
        st.rerun()
    with st.status(f"展示後の予想を計算中…（{elapsed:.0f}秒）", expanded=True):
        st.write("⏳ ふだん1〜2分です。終わると自動で表示します。")


def _show(res):
    st.markdown(f"#### {res['race_no']}R（締切 {res['deadline']}）展示後の予想")
    pf = res.get("p_first") or []
    names = res.get("names") or []
    fav = res["favorite_lane"]
    st.markdown(f"本命 **{fav} {res['favorite_name']}**（{_pct(res['favorite_prob'])}）・当たる {_pct(res['hit_probability'])}")
    main = [t for t in res.get("tickets") or [] if int(t.get("stake", 0)) > 0]
    st.markdown("買い目 " + " ".join(t["combo"] for t in main[:8]))
    heads = res.get("heads") or []
    if heads:
        h = int(heads[0])
        st.markdown(f"万舟 {_pct(res.get('manshu_prob'))}・頭本命 {h} {names[h - 1] if h - 1 < len(names) else ''}"
                    f"（{_pct(pf[h - 1] if h - 1 < len(pf) else None)}）")
    st.caption("1着の確率: " + "・".join(f"{i + 1} {_pct(v)}" for i, v in enumerate(pf)))
    if res.get("ocr"):
        st.info("スクショから展示タイム・チルトを読みました（下の表の値）。違っていたら直して予想し直してください。")
    if res.get("missing"):
        st.caption("空のまま予想した値: " + "・".join(res["missing"][:12]))


def render(is_admin=True):
    st.subheader("🔁 展示後の予想")
    st.caption("朝に出走表から予想したレースに、直前情報（展示タイム・チルト・進入・ST）を入れて予想し直します。"
               "公式サイトにはアクセスしません。")
    date8 = datetime.now(JST).strftime("%Y%m%d")
    try:
        venues = load_races(date8)
    except Exception as e:  # noqa: BLE001
        st.error(f"今日の朝の予想を読めませんでした（{type(e).__name__}）")
        return
    if not venues:
        st.info("今日の朝の予想がまだありません。先に「🌅 朝の予想」で出走表を送ってください。")
        return
    label = {v["jcd"]: f"{v['venue']}" for v in venues}
    c1, c2 = st.columns(2)
    jcd = c1.selectbox("会場", list(label), format_func=label.get, key="post_jcd")
    v = next(x for x in venues if x["jcd"] == jcd)
    races = sorted(v.get("races") or [], key=lambda r: int(r["race_no"]))
    now = datetime.now(JST).strftime("%H:%M")
    upcoming = [r for r in races if str(r["deadline"]) >= now] or races
    rno = c2.selectbox("レース", [int(r["race_no"]) for r in races],
                       index=[int(r["race_no"]) for r in races].index(int(upcoming[0]["race_no"])),
                       format_func=lambda n: f"{n}R " + next(str(r["deadline"]) for r in races if int(r["race_no"]) == n),
                       key="post_rno")
    race = next(r for r in races if int(r["race_no"]) == rno)
    names = race.get("names") or []
    ctx = f"{date8}_{jcd}_{rno}"

    p = st.session_state.get(KEY)
    if p and p.get("ctx") != ctx:
        p = None
    if p and p.get("error"):
        st.error(f"予想できませんでした: {p['error']}")
    if p and p.get("result") is None and not p.get("error"):
        _wait()
        return
    if p and p.get("result"):
        _show(p["result"])

    pre = next((c for c in v.get("cands") or [] if int(c["race_no"]) == rno), None)
    if pre and not (p and p.get("result")):
        st.caption(f"朝の予想: 本命 {pre['favorite_lane']} {pre['favorite_name']}（{_pct(pre['favorite_prob'])}）・"
                   f"当たる {_pct(pre['hit_probability'])}")

    prev = (p or {}).get("result") or {}
    df = _blank_rows(names)
    for r in prev.get("rows") or []:
        i = int(r["lane"]) - 1
        for col, k in (("展示タイム", "time"), ("チルト", "tilt"), ("進入", "course"), ("ST", "st"),
                       ("部品交換", "parts"), ("新プロペラ", "propeller")):
            if r.get(k) not in (None, ""):
                df.at[i, col] = r[k]
    with st.form(f"post_form_{ctx}"):
        st.caption("展示タイムは 6.78、STは .12（フライングは F.03）、進入はスタート展示のコース（1〜6）。"
                   "分からない欄は空のままで大丈夫です。")
        ed = st.data_editor(
            df, hide_index=True, use_container_width=True, key=f"post_edit_{ctx}",
            disabled=["艇", "選手"],
            column_config={
                "展示タイム": st.column_config.NumberColumn(min_value=6.0, max_value=7.6, step=0.01, format="%.2f"),
                "チルト": st.column_config.NumberColumn(min_value=-0.5, max_value=3.0, step=0.5, format="%.1f"),
                "進入": st.column_config.NumberColumn(min_value=1, max_value=6, step=1),
                "ST": st.column_config.TextColumn(help=".12 / F.03"),
            })
        c3, c4 = st.columns(2)
        wind = c3.number_input("風速（m）", min_value=0, max_value=20, value=int(prev.get("wind_speed") or 0))
        wave = c4.number_input("波高（cm）", min_value=0, max_value=50, value=int(prev.get("wave_cm") or 0))
        shot = st.file_uploader("直前情報のスクショ（任意。展示タイム・チルトを読みます）", type=["png", "jpg", "jpeg"])
        go = st.form_submit_button("展示後の予想をする", type="primary", use_container_width=True)
    if not go:
        return
    files = [{"name": shot.name, "b64": base64.b64encode(shot.getvalue()).decode()}] if shot else None
    try:
        rid = sb_rpc.rpc("pdf_post_request_create", {
            "p_race_date": date8, "p_jcd": jcd, "p_venue": v["venue"], "p_grade": v.get("grade") or "一般",
            "p_day_no": int(v.get("day_no") or 1), "p_final_day": bool(v.get("final_day")),
            "p_race": {"race_no": rno, "deadline": race["deadline"], "ids": race["ids"]},
            "p_exhibition": {"rows": _rows_payload(ed), "wind_speed": wind, "wave_cm": wave},
            "p_files": files,
        }, timeout=60)
    except Exception as e:  # noqa: BLE001
        st.error(f"依頼できませんでした（{type(e).__name__}）")
        return
    st.session_state[KEY] = {"id": str(rid), "ctx": ctx, "started": time.time(), "result": None}
    st.rerun()
