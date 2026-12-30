"""
アプリでアップロードした出走表（PDF・写真）と手で打ったレースから、朝の予想（展示前モデル）を出す。

  python pdf_upload_predict.py --request-id <pdf_requests.id>       （pdf_predict.yml から）
  python pdf_upload_predict.py --local DATE JCD VENUE FILE...        （手元で確かめるとき。Supabase に書かない）

流れ: pdf_requests の行を読む → ファイルを一時フォルダに書く → pdf_generic で「何Rの何号艇が誰か・締切」を読む
→ 手で打ったレース（extra）で足す・直す → pdf_predict_generic で全レースを予想 → 結果を result に書く。
読み終わったファイルは消す（files を null に）。公式サイトにはアクセスしない。

ログは誰でも見られるので、依頼の id・件数・時間だけを出す（会場・選手・確率は出さない）。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")

TABLE = "pdf_requests"


# ---------------------------------------------------------------
# Supabase（service_role で REST）
# ---------------------------------------------------------------
def _sb():
    url = os.environ["SUPABASE_URL"].strip().rstrip("/")
    key = os.environ["SUPABASE_KEY"].strip()
    return url, {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def fetch(rid):
    import requests

    url, h = _sb()
    r = requests.get(f"{url}/rest/v1/{TABLE}?id=eq.{rid}&select=*", headers=h, timeout=60)
    r.raise_for_status()
    rows = r.json()
    if not rows:
        raise SystemExit("依頼が見つかりません")
    return rows[0]


def patch(rid, body):
    import requests

    url, h = _sb()
    r = requests.patch(f"{url}/rest/v1/{TABLE}?id=eq.{rid}", headers={**h, "Prefer": "return=minimal"},
                       data=json.dumps(body, ensure_ascii=False, default=str).encode(), timeout=60)
    r.raise_for_status()


# ---------------------------------------------------------------
# 読み取り
# ---------------------------------------------------------------
_TIME = re.compile(r"^(\d{1,2})[:：](\d{2})$")


def parse_extra(text):
    """手で打ったレース「11 22:20 4335 4610 4379 4520 4277 4072」（1行1レース。R・全角も可）→ [{race_no, deadline, ids}]。"""
    import unicodedata

    out = []
    for line in str(text or "").splitlines():
        t = unicodedata.normalize("NFKC", line).replace("R", " ").replace("r", " ").replace(",", " ").split()
        if len(t) < 8:
            continue
        m = _TIME.match(t[1])
        if not (t[0].isdigit() and m and all(re.fullmatch(r"\d{4}", x) for x in t[2:8])):
            continue
        out.append({"race_no": int(t[0]), "deadline": f"{int(m.group(1)):02d}:{m.group(2)}", "ids": t[2:8]})
    return out


def merge_races(read, extra):
    """読めたレースに、手で打ったレースを足す（同じレース番号は手で打った方を使う）。"""
    by = {int(r["race_no"]): r for r in read}
    for e in extra or []:
        by[int(e["race_no"])] = {"race_no": int(e["race_no"]), "deadline": e["deadline"], "ids": list(e["ids"]),
                                 "motors": None, "boats": None, "manual": True}
    return [by[k] for k in sorted(by)]


def read_files(paths, jcd, b_hist, log=print):
    import pdf_generic

    known = set(b_hist["racer_id"])
    mh, bh = pdf_generic.equipment_hist(b_hist, jcd)
    return pdf_generic.read_venue(paths, known, log=log, motor_hist=mh, boat_hist=bh) if paths else []


def warnings_for(races):
    """レース番号を確かめてほしいとき（読めたレースが少ない・番号が飛んでいる）の注意。"""
    out = []
    nos = [int(r["race_no"]) for r in races]
    if not races:
        return ["レースを1つも読めませんでした。PDFをアップロードするか、レースを手で打ってください。"]
    if len(races) < 6:
        out.append(f"読めたのが {len(races)} レースだけです。レース番号が合っているか確かめてください。")
    missing = sorted(set(range(1, max(nos) + 1)) - set(nos))
    if missing:
        out.append("読めなかったレース: " + "・".join(f"{n}R" for n in missing))
    return out


# ---------------------------------------------------------------
# 予想
# ---------------------------------------------------------------
def load_history():
    import history_store as store

    b_hist = store.read_kind("b_programs", "20260101")
    b_hist["racer_id"] = b_hist["racer_id"].astype(str).str.replace(r"\.0$", "", regex=True).str.strip()
    b_hist["jcd"] = b_hist["jcd"].astype(str).str.zfill(2)
    b_hist["race_date"] = b_hist["race_date"].astype(str)
    return b_hist


class NeedsInput(ValueError):
    """使う人に選び直してもらうときのエラー（Actions の失敗にはしない＝失敗メールを送らない）。"""


def run(req, files, log=print):
    """req: pdf_requests の行（files を除く）。files: ローカルのパス。戻り値は result（JSON にできる dict）。"""
    import pandas as pd

    import pdf_generic
    import pdf_predict_generic
    import pdf_supabase

    t0 = time.time()
    req = dict(req)
    note = []
    # 日付・何日目が「自動」（00000000・0）のときは、出走表のファイル名・PDFの文書タイトルから読む
    meet = pdf_generic.detect_meet(files, req.get("file_names") or []) if files else {}
    if str(req.get("race_date")) in ("", "00000000"):
        req["race_date"] = meet.get("date") or (pd.Timestamp.now(tz="Asia/Tokyo").strftime("%Y%m%d"))
        if not meet.get("date"):
            note.append("出走表から日付を読めなかったので、今日のレースとして予想しました。")
    if req.get("grade") in (None, "", "自動"):
        # グレード・何日目・最終日も「自動」: 出走表の題名と今節成績の欄から読む（読めなければ一般・1日目）
        req["grade"] = meet.get("grade") or "一般"
        req["day_no"] = meet.get("day_no") or 1
        req["final_day"] = bool(meet.get("final_day"))
        if files and not meet.get("day_no"):
            note.append("出走表から何日目かを読めなかったので、1日目として予想しました。")
    date, jcd = str(req["race_date"]), str(req["jcd"]).zfill(2)
    det = pdf_generic.detect_venue(files, req.get("file_names") or []) if files else None
    if det and det[0] != jcd:
        # 選んだ会場と出走表の会場が違うとき（選び忘れなど）は、出走表の会場で予想する
        if jcd != "00":
            note.append(f"出走表は{det[1]}のものだったので、会場を{req.get('venue') or '選んだ会場'}から{det[1]}に直しました。")
        jcd, req["jcd"], req["venue"] = det[0], det[0], det[1]
    elif jcd == "00":
        raise NeedsInput("出走表から会場を読めませんでした。「手で打つとき・自動で読めなかったとき」を開いて"
                         "会場を選び、もう一度「予想する」を押してください。")
    b_hist = load_history()
    names = (b_hist.sort_values("race_date").drop_duplicates("racer_id", keep="last")
             .set_index("racer_id")["racer_name"].astype(str).to_dict())
    if req.get("races"):
        races = merge_races([], req["races"])
        for r in races:
            r.pop("manual", None)
    else:
        races = merge_races(read_files(files, jcd, b_hist, log=log), req.get("extra") or [])
    t_read = time.time() - t0
    log(f"[PDF_UPLOAD] 読み取り {len(races)}レース {t_read:.0f}秒")
    out = {"races": [{"race_no": int(r["race_no"]), "deadline": r["deadline"], "ids": r["ids"],
                      "names": [names.get(i, "") for i in r["ids"]],
                      "manual": bool(r.get("manual")),
                      "motor": any(r.get("motors") or []), "boat": any(r.get("boats") or [])} for r in races],
           "warnings": note + warnings_for(races), "cands": [], "pre_rows": [], "man_rows": [],
           "jcd": jcd, "venue": req["venue"], "race_date": date, "grade": req["grade"],
           "day_no": int(req["day_no"]), "final_day": bool(req.get("final_day"))}
    races = [r for r in races if len(r["ids"]) == 6]
    if not races:
        return out
    with tempfile.TemporaryDirectory() as td:
        rj = Path(td) / f"races_{jcd}.json"
        rj.write_text(json.dumps(races, ensure_ascii=False), encoding="utf-8")
        cfg = {"date": date, "venues": [{"jcd": jcd, "venue": req["venue"], "grade": req.get("grade") or "一般",
                                         "day_no": int(req.get("day_no") or 1),
                                         "final_day": bool(req.get("final_day")), "pdfs": [],
                                         "races_json": str(rj)}]}
        cands, _ = pdf_predict_generic.predict_day(cfg)
    log(f"[PDF_UPLOAD] 予想 {len(cands)}レース {time.time() - t0:.0f}秒")
    pre, man = pdf_supabase._rows(cands, date, pick_count=len(cands), manshu_count=len(cands))
    cols = ["race_no", "deadline", "favorite_lane", "favorite_name", "favorite_prob", "hit_probability",
            "tickets", "manshu_prob", "heads", "head_names", "p_first"]
    c = cands.sort_values("race_no")[cols].copy()
    c["deadline"] = c["deadline"].astype(str)
    out["cands"] = json.loads(c.to_json(orient="records", force_ascii=False))
    out["pre_rows"], out["man_rows"] = pre, man
    out["model_version"] = str(cands["model_version"].iloc[0]) if len(cands) else ""
    try:
        import ml_live

        out["state_as_of"] = str(ml_live.load_state().get("as_of"))
    except Exception:  # noqa: BLE001
        pass
    out["seconds"] = round(time.time() - t0)
    return json.loads(json.dumps(out, ensure_ascii=False, default=lambda v: None if pd.isna(v) else str(v)))


def run_post(req, files):
    """展示後の予想: 依頼の races（1レース）と exhibition（直前情報）。スクショがあれば空いている欄を埋める。"""
    import pandas as pd

    import pdf_generic
    import pdf_post

    t0 = time.time()
    race = (req.get("races") or [None])[0]
    if not race or len(race.get("ids") or []) != 6:
        raise ValueError("レース（6人の登録番号）がありません")
    exh = dict(req.get("exhibition") or {})
    rows = exh.get("rows") or []
    ocr = {}
    for f in files:
        if str(f).lower().endswith(pdf_generic.IMAGE_EXT):
            ocr = pdf_post.ocr_exhibition(pdf_generic.image_words(f)) or ocr
    if ocr:
        rows = pdf_post.merge_ocr(rows, ocr)
    exh["rows"] = rows
    out = pdf_post.predict_post(req, race, exh)
    out["rows"] = rows
    out["ocr"] = bool(ocr)
    out["seconds"] = round(time.time() - t0)
    print(f"[PDF_UPLOAD] 展示後 {out['seconds']}秒 スクショ {'読めた' if ocr else 'なし/読めない'}", flush=True)
    return json.loads(json.dumps({"post": out}, ensure_ascii=False,
                                 default=lambda v: None if pd.isna(v) else str(v)))


def _suffix(name):
    ext = Path(str(name)).suffix.lower()
    return ext if ext in (".pdf", ".png", ".jpg", ".jpeg", ".webp") else ".pdf"


def main_request(rid):
    req = fetch(rid)
    if req["status"] not in ("queued", "running"):
        print("[PDF_UPLOAD] すでに終わった依頼です", flush=True)
        return
    patch(rid, {"status": "running", "started_at": "now()"})
    try:
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for i, f in enumerate(req.get("files") or [], start=1):
                p = Path(td) / f"upload_{i}{_suffix(f.get('name'))}"
                p.write_bytes(base64.b64decode(f["b64"]))
                paths.append(str(p))
            print(f"[PDF_UPLOAD] {rid} ファイル {len(paths)}", flush=True)
            req["file_names"] = [str(f.get("name") or "") for f in req.get("files") or []]
            if req.get("exhibition"):
                result = run_post({k: v for k, v in req.items() if k != "files"}, paths)
            else:
                # ログに会場や選手を出さないよう、読み取りのログは件数だけにする
                result = run({k: v for k, v in req.items() if k != "files"}, paths,
                             log=lambda m: print("[PDF_UPLOAD]", re.sub(r"/\S+", "", str(m))[:80], flush=True))
        done = {"status": "done", "finished_at": "now()", "result": result, "files": None}
        # 出走表から読んだ会場・日付・何日目に直したとき（一覧への登録もこの値で）
        for k in ("jcd", "venue", "race_date", "grade", "day_no", "final_day"):
            if k in result and result[k] != req.get(k):
                done[k] = result[k]
        patch(rid, done)
        print(f"[PDF_UPLOAD] {rid} 完了", flush=True)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        patch(rid, {"status": "error", "finished_at": "now()", "files": None,
                    "error": str(e) if isinstance(e, ValueError) else f"予想できませんでした（{type(e).__name__}）"})
        if not isinstance(e, NeedsInput):
            raise


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--request-id")
    ap.add_argument("--local", nargs="+")
    a = ap.parse_args()
    if a.request_id:
        if not re.fullmatch(r"[0-9a-f-]{36}", a.request_id):
            raise SystemExit("bad request id")
        main_request(a.request_id)
    elif a.local:
        d, j, v, *fs = a.local
        extra = parse_extra(sys.stdin.read()) if not sys.stdin.isatty() else []
        res = run({"race_date": d, "jcd": j, "venue": v, "grade": "一般", "day_no": 1, "extra": extra}, fs)
        print(json.dumps({k: res[k] for k in ("races", "warnings")}, ensure_ascii=False, indent=1))
        for c in res["cands"]:
            print(c["race_no"], c["deadline"], c["favorite_lane"], c["favorite_name"],
                  f"{c['hit_probability']:.0%}", f"{c['manshu_prob']:.0%}", c["tickets"][:40])
        print(len(res["pre_rows"]), len(res["man_rows"]), res.get("seconds"))
