"""
前の日の夜に、次の日の出走表PDFを会場サイトから保存し、読み取り（必要なら OCR）、朝の予想・厳選・万舟の頭を出す。

  BOATRACE_DATA_DIR=../-boatrace-ai-data python pdf_night.py 20261201 OUT_DIR

OUT_DIR に保存するもの:
  fetched.json（保存したPDF）・races_JJ.json（会場ごとの読み取り結果）・venues.json・cands.csv（全レースの予想）
  picks.md（厳選10・万舟チャンスの頭10の表）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd


def run(date, out_dir, log=print):
    import history_store as store
    import pdf_fetch_day
    import pdf_generic
    import pdf_predict_generic

    out = Path(out_dir)
    fetched = pdf_fetch_day.fetch_day(date, out, log=log)
    b = store.read_kind("b_programs", "20260501")
    known = set(b["racer_id"].astype(str).str.replace(r"\.0$", "", regex=True))
    venues = []
    for jcd, f in fetched.items():
        if not f["pdfs"]:
            continue
        mh, bh = pdf_generic.equipment_hist(b, jcd)
        races = pdf_generic.read_venue(f["pdfs"], known, log=log, motor_hist=mh, boat_hist=bh)
        log(f"{jcd} {f['venue']}: モーター {'読めた' if any(m for r in races for m in (r.get('motors') or [])) else '空'}"
            f"・ボート {'読めた' if any(m for r in races for m in (r.get('boats') or [])) else '空'}")
        (out / f"races_{jcd}.json").write_text(json.dumps(races, ensure_ascii=False), encoding="utf-8")
        log(f"{jcd} {f['venue']}: {len(races)}レース読めた")
        if not races:
            continue
        venues.append({"jcd": jcd, "venue": f["venue"], "grade": f.get("grade", "一般"),
                       "day_no": f.get("day_no", 1), "final_day": bool(f.get("final_day")),
                       "pdfs": f["pdfs"], "races_json": str(out / f"races_{jcd}.json")})
    cfg = {"date": date, "venues": venues}
    (out / "venues.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    cands, _ = pdf_predict_generic.predict_day(cfg)
    cands.to_csv(out / "cands.csv", index=False)
    (out / "picks.md").write_text(picks_markdown(cands, date), encoding="utf-8")
    return cands


def picks_markdown(c, date):
    lines = [f"# {date[4:6]}/{date[6:]} のPDF予想（{c['venue'].nunique()}会場・{len(c)}レース）", "",
             "## 厳選10（当たりやすさの上位・締切順）", "",
             "| 締切 | レース | 本命 | 1着の確率 | 当たりやすさ | 本線（先頭5点） |", "|---|---|---|---|---|---|"]
    for r in c.sort_values("hit_probability", ascending=False).head(10).sort_values("deadline").itertuples():
        lines.append(f"| {r.deadline} | {r.venue}{r.race_no}R | {r.favorite_lane} {r.favorite_name} | "
                     f"{r.favorite_prob:.0%} | {r.hit_probability:.0%} | {' '.join(str(r.tickets).split()[:5])} |")
    lines += ["", "## 万舟チャンス（頭だけ・締切順）", "",
              "| 締切 | レース | 万舟の確率 | 頭1 / 頭2（1着の確率） | 外した本命 |", "|---|---|---|---|---|"]
    for r in c.sort_values("manshu_prob", ascending=False).head(10).sort_values("deadline").itertuples():
        pf = dict(x.split(":") for x in str(r.p_first).split())
        fav = max(pf, key=lambda k: float(pf[k]))
        heads = " / ".join(f"{h} {n}（{float(pf[h]):.0%}）"
                           for h, n in zip(str(r.heads).split(), str(r.head_names).split()))
        lines.append(f"| {r.deadline} | {r.venue}{r.race_no}R | {r.manshu_prob:.0%} | {heads} | "
                     f"{fav}（{float(pf[fav]):.0%}） |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2])
