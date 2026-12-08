"""
「📋 今日の一覧」タブ: 一覧に登録した厳選・万舟チャンス（pre_exhibition_picks・manshu_chance_picks）を締切順に出す。
Supabase を読むだけ（公式サイトにはアクセスしない）。締切7分前の Discord 通知はこの一覧のレースに届く。
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

import sb_rpc

JST = ZoneInfo("Asia/Tokyo")


def _pct(v):
    try:
        return f"{float(v):.0%}"
    except (TypeError, ValueError):
        return "-"


@st.cache_data(ttl=60, show_spinner=False)
def load_lists(date_iso):
    pre = sb_rpc.select(f"pre_exhibition_picks?race_date=eq.{date_iso}&select=venue,race_no,deadline,pick_rank,"
                        "hit_probability,favorite_lane,favorite_name,favorite_prob,tickets&order=deadline.asc")
    man = sb_rpc.select(f"manshu_chance_picks?race_date=eq.{date_iso}&select=venue,race_no,deadline,pick_rank,"
                        "manshu_prob,head_axis_lane,head_axis_prob,favorite_lane&order=deadline.asc")
    return pre, man


def render():
    st.subheader("📋 今日の一覧")
    d = datetime.now(JST)
    if st.button("読み直す", key="list_reload"):
        load_lists.clear()
    try:
        pre, man = load_lists(d.strftime("%Y-%m-%d"))
    except Exception as e:  # noqa: BLE001
        st.error(f"一覧を読めませんでした（{type(e).__name__}）")
        return
    now = d.strftime("%H:%M")
    st.markdown("#### 🌅 厳選")
    if not pre:
        st.caption("まだありません（「🌅 朝の予想」で「一覧に登録する」を押すと入ります）。")
    for r in pre:
        done = "✅ " if str(r.get("deadline") or "") < now else ""
        main = [t["combo"] for t in (r.get("tickets") or []) if int(t.get("stake", 0)) > 0][:5]
        st.markdown(f"{done}**{r['deadline']} {r['venue']}{r['race_no']}R**  \n"
                    f"本命 {r['favorite_lane']} {r.get('favorite_name') or ''}（{_pct(r.get('favorite_prob'))}）"
                    f"・当たる {_pct(r.get('hit_probability'))}  \n買い目 {' '.join(main)}")
    st.markdown("#### 💥 万舟チャンス")
    if not man:
        st.caption("まだありません。")
    for r in man:
        done = "✅ " if str(r.get("deadline") or "") < now else ""
        st.markdown(f"{done}**{r['deadline']} {r['venue']}{r['race_no']}R** 万舟 {_pct(r.get('manshu_prob'))}  \n"
                    f"頭本命 {r.get('head_axis_lane')}（{_pct(r.get('head_axis_prob'))}）・本命 {r.get('favorite_lane')}")
    st.caption("締切を過ぎたレースには ✅ が付きます。結果（当たり外れ）は公式サイトを使わないので自動では入りません。")
