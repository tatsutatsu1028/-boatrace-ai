"""
展示後の予想（公式サイトを使わない版）。

朝に出走表（PDF・写真）から読んだレース（6人の登録番号・締切）に、利用者が入れた直前情報
（展示タイム・チルト・展示の進入コース・展示のST・部品交換・新プロペラ・風速・波高）を足して、
本番と同じ展示後モデル（models/latest.json の版）で予想する。直前情報のスクショを送ったときは、
文字を読んで（OCR）空いている欄を埋める（読めた値は画面に出すので、違っていたら直して予想し直す）。

  pdf_upload_predict.py が依頼の exhibition を見てここを呼ぶ。

モデルが使う直前情報のうち、ここで入らないもの（気温・水温・天気・風向き・安定板・体重の調整）は空のまま
（モデルは欠けた値として扱う）。今節成績は朝の予想と同じく、手元の成績（前の日まで）から作る。
"""
from __future__ import annotations

import json
import re
import unicodedata
from contextlib import contextmanager

import numpy as np
import pandas as pd

ROW_KEYS = ("time", "tilt", "course", "st", "parts", "propeller")


# ---------------------------------------------------------------
# 入力（手入力・スクショ）
# ---------------------------------------------------------------
def parse_st(v):
    """展示のST: ".12" "0.12" "12" → 0.12、"F.03" "F3" → -0.03（フライング）、"L"・空 → None。"""
    s = unicodedata.normalize("NFKC", str(v or "")).strip().upper().replace(" ", "")
    if not s or s.startswith("L"):
        return None
    f = s.startswith("F")
    s = s.lstrip("F")
    m = re.fullmatch(r"0?\.(\d{1,2})", s)
    if m:
        x = int(m.group(1).ljust(2, "0")) / 100
    elif re.fullmatch(r"\d{1,2}", s):
        x = int(s) / 100
    else:
        return None
    return -x if f else x


def _num(v, lo, hi):
    try:
        x = float(unicodedata.normalize("NFKC", str(v)).strip())
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None


def clean_rows(rows):
    """画面の表（1〜6号艇）→ モデルに入れる値。範囲外・読めない値は空にする。"""
    out = {}
    for r in rows or []:
        try:
            lane = int(r.get("lane"))
        except (TypeError, ValueError):
            continue
        if not 1 <= lane <= 6:
            continue
        course = _num(r.get("course"), 1, 6)
        out[lane] = {
            "exhibition_time": _num(r.get("time"), 6.0, 7.6),
            "tilt": _num(r.get("tilt"), -0.5, 3.0),
            "exhibition_course": int(course) if course else None,
            "exhibition_st": parse_st(r.get("st")),
            "parts_exchanged": 1 if r.get("parts") else 0,
            "propeller_new": 1 if r.get("propeller") else 0,
        }
    return out


def ocr_exhibition(words):
    """直前情報のスクショの語（pdf_generic.image_words）から、上から順に6艇の展示タイムとチルトを拾う。
    展示タイム（6.xx）が6つそろったときだけ使う。チルトは同じ行の -0.5〜3.0 の小数1桁。
    スタート展示（進入・ST）は並びが会場・画面で違うので読まない（手で入れる）。"""
    toks = []
    for w in words:
        t = unicodedata.normalize("NFKC", w["text"]).strip()
        toks.append((w["top"], w["x0"], t))
    times = sorted([(y, x, float(t)) for y, x, t in toks if re.fullmatch(r"[67]\.\d{2}", t)
                    and 6.3 <= float(t) <= 7.3])
    if len(times) < 6:
        return {}
    # いちばん多く縦に並んでいる列（x がそろう）を展示タイムの列とみなす
    best = []
    for _, x0, _ in times:
        col = [t for t in times if abs(t[1] - x0) < 15]
        if len(col) > len(best):
            best = col
    if len(best) < 6:
        return {}
    best = sorted(best)[:6]
    pitch = np.median(np.diff([b[0] for b in best])) if len(best) > 1 else 20
    out = {}
    for lane, (y, _, v) in enumerate(best, start=1):
        tilt = [float(t) for yy, _, t in toks if abs(yy - y) < pitch * 0.45
                and re.fullmatch(r"-?\d\.\d", t) and -0.5 <= float(t) <= 3.0 and float(t) * 2 == int(float(t) * 2)]
        out[lane] = {"time": v, "tilt": tilt[0] if tilt else None}
    return out


def merge_ocr(rows, ocr):
    """手入力の表の空いている欄だけ、スクショから読んだ値で埋める。"""
    by = {int(r["lane"]): dict(r) for r in rows or [] if str(r.get("lane", "")).isdigit()}
    for lane in range(1, 7):
        r = by.setdefault(lane, {"lane": lane})
        for k, v in (ocr.get(lane) or {}).items():
            if v is not None and r.get(k) in (None, "", float("nan")):
                r[k] = v
                r.setdefault("ocr", []).append(k)
    return [by[k] for k in sorted(by)]


# ---------------------------------------------------------------
# 予想
# ---------------------------------------------------------------
@contextmanager
def _keep_exhibition():
    """ml_pre.live_pre_table は展示前なので直前情報の列を空にする。展示後はその処理だけを外して同じ表を作る。"""
    import ml_pre

    orig = ml_pre._blank
    ml_pre._blank = lambda base: base.copy()
    try:
        yield
    finally:
        ml_pre._blank = orig


def predict_post(req, race, exh, log=print):
    """req: 依頼（日付・会場・グレードなど）。race: {race_no, deadline, ids}。exh: {"rows": [...], "wind_speed", "wave_cm"}。"""
    import history_store as store
    import manshu
    import ml_live
    import ml_model as mm
    import ml_pre
    from auto_random_fix import _runtime_settings
    from pdf_predict_generic import build_inputs
    from pre_picks import build_tickets
    import tempfile
    from pathlib import Path

    date, jcd = str(req["race_date"]), str(req["jcd"]).zfill(2)
    b_hist = store.read_kind("b_programs", "20260101")
    pages_hist = store.read_kind("pages", "20260101")
    for d in (b_hist, pages_hist):
        d["racer_id"] = d["racer_id"].astype(str).str.replace(r"\.0$", "", regex=True).str.strip()
        d["jcd"] = d["jcd"].astype(str).str.zfill(2)
        d["race_date"] = d["race_date"].astype(str)
    k = store.read_kind("k_results", "20240927")
    k["racer_id"] = k["racer_id"].astype(str).str.replace(r"\.0$", "", regex=True).str.strip()
    with tempfile.TemporaryDirectory() as td:
        rj = Path(td) / "race.json"
        rj.write_text(json.dumps([race], ensure_ascii=False), encoding="utf-8")
        venue = {"jcd": jcd, "venue": req["venue"], "grade": req.get("grade") or "一般",
                 "day_no": int(req.get("day_no") or 1), "final_day": bool(req.get("final_day")),
                 "pdfs": [], "races_json": str(rj)}
        programs, racelists, _ = build_inputs(date, [venue], b_hist, pages_hist, k)

    rows = clean_rows(exh.get("rows"))
    rl = racelists.copy()
    for c in ("exhibition_time", "tilt", "exhibition_course", "exhibition_st", "parts_exchanged", "propeller_new"):
        rl[c] = rl["lane"].astype(int).map(lambda ln, c=c: (rows.get(ln) or {}).get(c))
        rl[c] = pd.to_numeric(rl[c], errors="coerce")
    rl["wind_speed"] = _num(exh.get("wind_speed"), 0, 20)
    rl["wave_cm"] = _num(exh.get("wave_cm"), 0, 50)
    for c in ("wind_speed", "wave_cm"):
        rl[c] = pd.to_numeric(rl[c], errors="coerce")

    start = (pd.Timestamp(date) - pd.Timedelta(days=12)).strftime("%Y%m%d")
    recent = k[k["race_date"].astype(str) >= start].copy()
    recent["race_key"] = recent["race_key"].astype(str)
    recent["lane"] = pd.to_numeric(recent["lane"], errors="coerce").astype("Int64")
    state = ml_live.load_state()
    with _keep_exhibition():
        feats = ml_pre.live_pre_table(programs, rl, state, recent)
    if len(feats) != 6:
        raise ValueError("6艇そろわないので予想できません")
    version = ml_live.selected_model({"prediction_model": "ml"})
    model = ml_live.load_model(version)
    names = dict(zip(programs["lane"].astype(int), programs["racer_name"].astype(str)))
    final = mm.to_final(model, feats.reset_index(drop=True))
    final["racer_name"] = final["lane"].astype(int).map(names)
    risk = feats[["lane", "motor_2ren", "boat_2ren", "meet_top2"]].rename(
        columns={"meet_top2": "current_meet_top2_rate"}).reset_index(drop=True)
    risk["lane"] = risk["lane"].astype(int)
    risk["exhibition_time"] = risk["lane"].map(lambda ln: (rows.get(ln) or {}).get("exhibition_time"))
    tickets, hp = build_tickets(final, risk, _runtime_settings({}))
    p1 = final.set_index("lane")["p_first"].astype(float)
    fav = int(p1.idxmax())
    probs, longs, mversion = manshu.predict_with_chain("post", model, feats)
    rk = str(feats["race_key"].iloc[0])
    heads = manshu.head2_lanes(None, first={ln: float(p1.get(ln, 0.0)) for ln in range(1, 7)})
    used = {ln: {k2: v for k2, v in (rows.get(ln) or {}).items()} for ln in range(1, 7)}
    return {
        "race_no": int(race["race_no"]), "deadline": race["deadline"], "model_version": f"pdf-{version}",
        "names": [names.get(ln, "") for ln in range(1, 7)],
        "p_first": [round(float(p1.get(ln, 0.0)), 4) for ln in range(1, 7)],
        "favorite_lane": fav, "favorite_name": names.get(fav, ""), "favorite_prob": round(float(p1.max()), 4),
        "hit_probability": round(float(hp), 4),
        "tickets": [{"combo": t["combo"], "group": t["group"], "prob": round(float(t["prob"]), 4),
                     "stake": int(t["stake"])} for t in tickets.to_dict("records")],
        "manshu_prob": round(float(probs.get(rk, np.nan)), 4), "manshu_model_version": f"pdf-{mversion}",
        "longshot": longs.get(rk, [])[:10], "heads": [int(h) for h in heads],
        "used": used, "wind_speed": rl["wind_speed"].iloc[0] if rl["wind_speed"].notna().any() else None,
        "wave_cm": rl["wave_cm"].iloc[0] if rl["wave_cm"].notna().any() else None,
        "missing": [f"{ln}号艇の{lbl}" for ln in range(1, 7)
                    for key, lbl in (("exhibition_time", "展示タイム"), ("exhibition_st", "展示ST"))
                    if (rows.get(ln) or {}).get(key) is None],
    }
