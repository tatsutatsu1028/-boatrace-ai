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


def _sha(paths):
    import hashlib

    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(Path(p).read_bytes())
    return h.hexdigest()


def run(date, out_dir, log=print, prev_dir=None, meta=None):
    """prev_dir: 前に読んだ結果（夜の回）。PDFの中身が同じ会場は、読み取り（OCR）をやり直さずに使う。
    meta: {jcd: {"grade", "day_no", "final_day"}}（開催画面のスクショから。PDFの文字より優先）"""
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
        if meta and jcd not in meta:  # 開催画面に無い会場（前の日の残りのPDFなど）は使わない
            log(f"{jcd} {f['venue']}: 開催画面に無いので使わない")
            continue
        mh, bh = pdf_generic.equipment_hist(b, jcd)
        sha = _sha(f["pdfs"])
        prev = Path(prev_dir) / f"races_{jcd}.json" if prev_dir else None
        prev_sha = Path(prev_dir) / f"races_{jcd}.sha" if prev_dir else None
        if prev and prev.exists() and prev_sha.exists() and prev_sha.read_text().strip() == sha:
            races = json.loads(prev.read_text(encoding="utf-8"))
            log(f"{jcd} {f['venue']}: PDFが前の回と同じなので読み取りを使い回す")
        else:
            races = pdf_generic.read_venue(f["pdfs"], known, log=log, motor_hist=mh, boat_hist=bh)
        (out / f"races_{jcd}.sha").write_text(sha)
        log(f"{jcd} {f['venue']}: モーター {'読めた' if any(m for r in races for m in (r.get('motors') or [])) else '空'}"
            f"・ボート {'読めた' if any(m for r in races for m in (r.get('boats') or [])) else '空'}")
        (out / f"races_{jcd}.json").write_text(json.dumps(races, ensure_ascii=False), encoding="utf-8")
        log(f"{jcd} {f['venue']}: {len(races)}レース読めた")
        if len(races) < 6:
            # 読めたレースが少ないと、締切の間隔からレース番号を正しく付けられない（間違った番号で通知しないよう使わない）
            if races:
                log(f"{jcd} {f['venue']}: 読めたのが {len(races)}レースだけなので使わない（レース番号が決められない）")
            continue
        m = (meta or {}).get(jcd, {})
        venues.append({"jcd": jcd, "venue": f["venue"], "grade": m.get("grade", f.get("grade", "一般")),
                       "day_no": m.get("day_no", f.get("day_no", 1)),
                       "final_day": bool(m.get("final_day", f.get("final_day"))),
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
    lines += ["", "## 万舟チャンス（頭本命・締切順）", "",
              "| 締切 | レース | 万舟の確率 | 頭本命（1着の確率） | 外した本命 |", "|---|---|---|---|---|"]
    for r in c.sort_values("manshu_prob", ascending=False).head(10).sort_values("deadline").itertuples():
        pf = dict(x.split(":") for x in str(r.p_first).split())
        fav = str(int(r.favorite_lane))  # 1着確率が同じくらいの艇があっても、予想の本命と同じ艇を出す
        # 頭本命（1着確率が2番目の艇）だけ。通知（notify_due_races）と同じ
        heads = " / ".join(f"{h} {n}（{float(pf[h]):.0%}）"
                           for h, n in list(zip(str(r.heads).split(), str(r.head_names).split()))[:1])
        lines.append(f"| {r.deadline} | {r.venue}{r.race_no}R | {r.manshu_prob:.0%} | {heads} | "
                     f"{fav}（{float(pf[fav]):.0%}） |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    # python pdf_night.py DATE OUT_DIR [PREV_DIR] [META_JSON]
    run(sys.argv[1], sys.argv[2], prev_dir=sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] != "-" else None,
        meta=json.loads(Path(sys.argv[4]).read_text(encoding="utf-8")) if len(sys.argv) > 4 else None)
