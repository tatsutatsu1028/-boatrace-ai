"""
「🌅 朝の予想」タブ: 会場サイトで見た出走表（PDF・写真）をアップロードすると、朝の予想を出す。

  1) 日付・会場・グレード・何日目を選び、出走表のPDF（または写真）を選ぶ。読めないレースは手で打てる
  2) 「予想する」で GitHub Actions に頼む（pdf_request_create → pdf_predict.yml → pdf_upload_predict.py）。
     ふだん2〜4分。5秒おきに状態だけを確かめる
  3) 読めたレース（選手）と全レースの予想を表示する。レース番号や選手が違っていたら表で直して「直して予想し直す」
  4) 「一覧に登録」で厳選・万舟チャンスの一覧に書く（pdf_request_register）。締切7分前の Discord 通知が届く

公式サイトにはアクセスしない。オッズは使わない（買い目はモデルの確率だけ）。
"""
from __future__ import annotations

import base64
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import sb_rpc

JST = ZoneInfo("Asia/Tokyo")
KEY = "pdf_upload"
WAIT_SECONDS = 600
GRADES = ["一般", "G3", "G2", "G1", "SG"]
MAX_MB = 18


def _rpc(name, payload, timeout=30):
    return sb_rpc.rpc(name, payload, timeout=timeout)


@st.cache_data(ttl=60, show_spinner=False)
def load_today(date8):
    """その日に予想した会場ごとの、いちばん新しい朝の予想（pdf_request_today）。"""
    return _rpc("pdf_request_today", {"p_race_date": date8}) or []


def _open_saved(row):
    """保存してある予想を開く（アップロードし直さなくても、その日のうちは見られる）。"""
    res = row.get("result") or {}
    meta = {"date": str(res.get("race_date") or ""), "jcd": row["jcd"], "venue": row["venue"], "grade": row["grade"],
            "day_no": int(row["day_no"] or 1), "final_day": bool(row["final_day"])}
    st.session_state[KEY] = {"id": str(row["id"]), "meta": meta, "started": time.time(), "result": res,
                             "registered": row.get("register_status") if row.get("registered_at") else None}


def _saved_bar(date8):
    """今日予想した会場のボタン。押すとその会場の予想を開く。"""
    try:
        rows = load_today(date8)
    except Exception as e:  # noqa: BLE001
        print("[PDF_UPLOAD] today error:", type(e).__name__, flush=True)
        return
    if not rows:
        return
    p = st.session_state.get(KEY) or {}
    st.caption("📂 今日予想した会場（押すと開きます）")
    cols = st.columns(min(len(rows) + 1, 4))
    for i, row in enumerate(rows):
        cur = p.get("id") == str(row["id"])
        if cols[i % 4].button(row["venue"], key=f"pdf_open_{row['id']}", type="primary" if cur else "secondary",
                              use_container_width=True):
            row = dict(row)
            row["result"] = {**(row.get("result") or {}), "race_date": (row.get("result") or {}).get("race_date") or date8}
            _open_saved(row)
            st.rerun()
    if cols[len(rows) % 4].button("＋ 新しい出走表", key="pdf_new", use_container_width=True):
        st.session_state.pop(KEY, None)
        st.rerun()


def _create(meta, files=None, extra=None, races=None):
    rid = _rpc("pdf_request_create", {
        "p_race_date": meta["date"], "p_jcd": meta["jcd"], "p_venue": meta["venue"], "p_grade": meta["grade"],
        "p_day_no": int(meta["day_no"]), "p_final_day": bool(meta["final_day"]),
        "p_files": files, "p_extra": extra, "p_races": races,
    }, timeout=60)
    if not rid:
        raise RuntimeError("依頼を記録できませんでした")
    st.session_state[KEY] = {"id": str(rid), "meta": meta, "started": time.time(), "result": None}


def _manual_help():
    st.caption("読めないレースは1行に1レースで「レース番号 締切 1号艇〜6号艇の登録番号」と打てます。"
               "例: `11 22:20 4335 4610 4379 4520 4277 4072`（同じレース番号は手で打った方を使います）")


def _form(venues):
    today = datetime.now(JST).date()
    with st.form("pdf_upload_form"):
        ups = st.file_uploader("出走表（PDF・写真。複数可）", type=["pdf", "png", "jpg", "jpeg"],
                               accept_multiple_files=True)
        st.caption("日付・会場・グレード・何日目は出走表から自動で読みます。")
        with st.expander("手で打つとき・自動で読めなかったとき"):
            c1, c2 = st.columns(2)
            days = ["auto", today, today + timedelta(days=1)]
            d = c1.selectbox("日付", days, format_func=lambda x: "出走表から自動" if x == "auto" else x.strftime("%m/%d"))
            codes = ["00"] + list(venues.keys())
            jcd = c2.selectbox("会場", codes, format_func=lambda c: "出走表から自動" if c == "00" else f"{c} {venues[c]}")
            c3, c4, c5 = st.columns(3)
            grade = c3.selectbox("グレード", ["自動"] + GRADES,
                                 help="「自動」のときは何日目・最終日も出走表から読みます")
            day_no = c4.number_input("何日目", min_value=1, max_value=7, value=1)
            final_day = c5.checkbox("最終日")
            extra = st.text_area("手で打つレース（任意）", height=90)
            _manual_help()
        go = st.form_submit_button("予想する", type="primary", use_container_width=True)
    if not go:
        return
    import pdf_upload_predict

    lines = pdf_upload_predict.parse_extra(extra)
    if extra.strip() and not lines:
        st.error("手で打ったレースを読めませんでした。「11 22:20 4335 4610 4379 4520 4277 4072」の形で打ってください。")
        return
    files = [{"name": u.name, "b64": base64.b64encode(u.getvalue()).decode()} for u in (ups or [])]
    if not files and not lines:
        st.error("出走表のファイルを選ぶか、レースを手で打ってください。")
        return
    if sum(len(f["b64"]) for f in files) > MAX_MB * 1024 * 1024 * 4 / 3:
        st.error(f"ファイルが大きすぎます（合わせて {MAX_MB}MB まで）。出走表のページだけにしてください。")
        return
    if not files and (d == "auto" or jcd == "00" or grade == "自動"):
        st.error("手で打つときは、日付・会場・グレードを選んでください。")
        return
    # 自動のところは 00000000・00・「自動」で送り、Actions が出走表から読んで直す
    meta = {"date": "00000000" if d == "auto" else d.strftime("%Y%m%d"), "jcd": jcd, "venue": venues.get(jcd, ""),
            "grade": grade, "day_no": int(day_no), "final_day": bool(final_day)}
    try:
        _create(meta, files=files or None, extra=lines or None)
    except Exception as e:  # noqa: BLE001
        st.error(f"依頼できませんでした（{type(e).__name__}）")
        return
    st.rerun()


@st.fragment(run_every=5)
def _wait():
    p = st.session_state.get(KEY)
    if not p or p.get("result") is not None or p.get("error"):
        return
    elapsed = time.time() - p["started"]
    try:
        rows = _rpc("pdf_request_status", {"p_id": p["id"]})
        row = rows[0] if rows else {}
    except Exception as e:  # noqa: BLE001
        row = {}
        print("[PDF_UPLOAD] status error:", type(e).__name__, flush=True)
    state = row.get("status") or "queued"
    if state == "done":
        p["result"] = row.get("result") or {}
        load_today.clear()
        st.rerun()
    if state == "error" or elapsed > WAIT_SECONDS:
        p["error"] = row.get("error") or f"{WAIT_SECONDS // 60}分待っても終わりませんでした"
        st.rerun()
    label = "Actions の起動を待っています" if state == "queued" else "出走表を読んで予想しています"
    with st.status(f"AI解析中…（{label}・{elapsed:.0f}秒）", expanded=True):
        st.write("⏳ ふだん2〜4分かかります（写真は文字を読むので長め）。終わると自動で表示します。")


def _pct(v):
    try:
        return f"{float(v):.0%}"
    except (TypeError, ValueError):
        return ""


def _result(p, venues, is_admin=True):
    res, meta = p["result"], p["meta"]
    # 出走表から読んだ日付・会場・グレード・何日目（自動のとき・直したとき）
    got = {"date": res.get("race_date"), "jcd": res.get("jcd"), "venue": res.get("venue"), "grade": res.get("grade"),
           "day_no": res.get("day_no"), "final_day": res.get("final_day")}
    meta = {**meta, **{k: v for k, v in got.items() if v not in (None, "")}}
    p["meta"] = meta
    title = f"{meta['date'][4:6]}/{meta['date'][6:]} {meta['venue']}（{meta['grade']}・{meta['day_no']}日目）"
    st.markdown(f"#### {title}")
    for w in res.get("warnings") or []:
        st.warning(w)
    races = res.get("races") or []
    cands = res.get("cands") or []
    if cands:
        pre_top = {r["race_no"] for r in sorted(cands, key=lambda r: -r["hit_probability"])[:3]}
        man_top = {r["race_no"] for r in sorted(cands, key=lambda r: -(r.get("manshu_prob") or 0))[:3]}
        for c in cands:
            pf = dict(x.split(":") for x in str(c.get("p_first") or "").split())
            head = str(c.get("heads") or "").split()[:1]
            hn = str(c.get("head_names") or "").split()[:1]
            marks = ("★" if c["race_no"] in pre_top else "") + ("💥" if c["race_no"] in man_top else "")
            head_txt = f"{head[0]} {hn[0] if hn else ''}（{_pct(pf.get(head[0]))}）" if head else "-"
            st.markdown(
                f"**{c['race_no']}R {c['deadline']}** {marks}  \n"
                f"本命 **{c['favorite_lane']} {c['favorite_name']}**（{_pct(c['favorite_prob'])}）"
                f"・当たる {_pct(c['hit_probability'])}  \n"
                f"買い目 {' '.join(str(c['tickets']).split()[:5])}  \n"
                f"万舟 {_pct(c.get('manshu_prob'))}・頭本命 {head_txt}")
        st.caption("★ 当たる確率の上位3レース・💥 万舟の確率の上位3レース。買い目は先頭5点"
                   f"（オッズは使っていません）。選手の成績は {str(res.get('state_as_of') or '')[:10]} までのデータ。")

    if races:
        with st.expander("読めたレース（違っていたら直して予想し直す）", expanded=not cands):
            df = pd.DataFrame([{"R": r["race_no"], "締切": r["deadline"],
                                **{f"{i + 1}号艇": r["ids"][i] if i < len(r["ids"]) else "" for i in range(6)},
                                "選手": "・".join(n or "?" for n in r.get("names") or []),
                                "手入力": "✍" if r.get("manual") else ""} for r in races])
            ed = st.data_editor(df, hide_index=True, use_container_width=True, num_rows="dynamic",
                                disabled=["選手", "手入力"], key=f"pdf_edit_{p['id']}")
            if st.button("直して予想し直す", key=f"pdf_redo_{p['id']}"):
                import pdf_upload_predict

                text = "\n".join(f"{r['R']} {r['締切']} " + " ".join(str(r[f'{i}号艇']) for i in range(1, 7))
                                 for r in ed.to_dict("records") if pd.notna(r.get("R")))
                fixed = pdf_upload_predict.parse_extra(text)
                if not fixed:
                    st.error("表を読めませんでした（レース番号・締切 HH:MM・登録番号4桁×6）。")
                else:
                    try:
                        _create(meta, races=fixed)
                        st.rerun()
                    except Exception as e:  # noqa: BLE001
                        st.error(f"依頼できませんでした（{type(e).__name__}）")

    if cands and is_admin:
        st.markdown("##### 🔔 一覧に登録（締切7分前の通知）")
        st.caption("厳選（当たる確率の上位）と万舟チャンス（万舟の確率の上位）に書きます。ほかの会場の分と合わせて"
                   "その日の上位10レースまでです。締切を過ぎたレースは書きません。登録し直すとこの会場の分を入れ替えます。")
        done = p.get("registered")
        if st.button("一覧に登録する", key=f"pdf_reg_{p['id']}", disabled=bool(done), type="primary"):
            try:
                p["registered"] = _rpc("pdf_request_register", {"p_id": p["id"]})
                load_today.clear()
                for mod in ("picks_list_view",):
                    try:
                        m = __import__(mod)
                        for f in ("load_lists",):
                            if hasattr(m, f):
                                getattr(m, f).clear()
                    except Exception:  # noqa: BLE001
                        pass
                st.rerun()
            except Exception as e:  # noqa: BLE001
                st.error(f"登録できませんでした（{type(e).__name__}）")
        if done:
            st.success(str(done))


def render(venues=None, is_admin=True):
    venues = venues or sb_rpc.VENUES
    st.subheader("🌅 朝の予想（出走表から）")
    st.caption("会場サイトの出走表（PDF・写真）をアップロードすると、朝の予想（展示前モデル）を出します。"
               "公式サイトにはアクセスしません。")
    _saved_bar(datetime.now(JST).strftime("%Y%m%d"))
    p = st.session_state.get(KEY)
    if p and p.get("error"):
        st.error(f"予想できませんでした: {p['error']}")
    if p and p.get("result") is not None:
        _result(p, venues, is_admin)
        return
    if p and not p.get("error"):
        _wait()
        return
    _form(venues)
