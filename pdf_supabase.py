"""
PDF予想（pdf_predict_generic の cands.csv）から、アプリの一覧（pre_exhibition_picks・manshu_chance_picks）に書く行を作る。
本番の朝の予想（pre_picks.run_picks / save_manshu）と同じ選び方・同じ列。モデル名の先頭に "pdf-" を付けて区別する。
書き込みはこの環境から Supabase の SQL で行う（このファイルは SQL を作るだけ）。

  python pdf_supabase.py cands.csv 20261201 [HH:MM] > insert.sql   （HH:MM より前に締切のレースは選ばない）
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import pandas as pd

PICK_COUNT = 10
MANSHU_COUNT = 10


def _tk(js):
    """買い目（金額のある点だけ・確率は4桁）。SQL を短くするため。"""
    return [{**t, "prob": round(float(t["prob"]), 4)} for t in json.loads(js) if int(t.get("stake", 0)) > 0]


def _rows(c, date, after=None, pick_count=PICK_COUNT, manshu_count=MANSHU_COUNT):
    iso = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    if after:
        c = c[c["deadline"].astype(str) > after]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    picks = c.sort_values(["hit_probability", "deadline"], ascending=[False, True]).head(pick_count)
    pre = [{"race_key": r.race_key, "race_date": iso, "jcd": str(r.jcd).zfill(2), "venue": r.venue,
            "race_no": int(r.race_no), "deadline": str(r.deadline), "pick_rank": i,
            "model_version": r.model_version, "hit_probability": round(float(r.hit_probability), 6),
            "favorite_lane": int(r.favorite_lane), "favorite_name": r.favorite_name,
            "favorite_prob": round(float(r.favorite_prob), 6), "p_first": [round(x, 5) for x in json.loads(r.p_first_list)],
            "tickets": _tk(r.tickets_json), "picked_at": now}
           for i, r in enumerate(picks.itertuples(), start=1)]
    ms = c[c["manshu_prob"].notna()].sort_values(["manshu_prob", "deadline"], ascending=[False, True]).head(manshu_count)
    man = []
    for i, r in enumerate(ms.itertuples(), start=1):
        pf = json.loads(r.p_first_list)
        ranked = sorted(range(1, 7), key=lambda ln: (-pf[ln - 1], ln))
        man.append({"race_key": r.race_key, "race_date": iso, "jcd": str(r.jcd).zfill(2), "venue": r.venue,
                    "race_no": int(r.race_no), "deadline": str(r.deadline), "pick_rank": i,
                    "manshu_prob": round(float(r.manshu_prob), 4), "manshu_model_version": r.manshu_model_version,
                    "model_version": r.model_version, "favorite_lane": int(r.favorite_lane),
                    "favorite_prob": round(float(r.favorite_prob), 6), "p_first": pf,
                    "tickets": _tk(r.tickets_json), "longshot_tickets": json.loads(r.longshot_json)[:10],
                    # tri_probs（120通りの確率）はオッズから買い目を作るときだけ使う。オッズが無いので書かない
                    "head_axis_lane": ranked[1], "head_axis_prob": round(pf[ranked[1] - 1], 6),
                    "aim_error": "PDF予想のためオッズなし（頭2艇だけ）", "picked_at": now})
    return pre, man


def sql(cands_csv, date, after=None):
    c = pd.read_csv(cands_csv, dtype={"jcd": str})
    pre, man = _rows(c, date, after)
    iso = f"{date[:4]}-{date[4:6]}-{date[6:]}"

    def q(rows):
        return json.dumps(rows, ensure_ascii=False).replace("'", "''")

    return "\n".join([
        # 本番の予想（pdf- 以外）が入っている日は上書きしない
        f"delete from pre_exhibition_picks where race_date = '{iso}' and model_version like 'pdf-%';",
        f"delete from manshu_chance_picks where race_date = '{iso}' and model_version like 'pdf-%';",
        f"insert into pre_exhibition_picks select * from jsonb_populate_recordset(null::pre_exhibition_picks, '{q(pre)}'::jsonb)"
        f" where not exists (select 1 from pre_exhibition_picks where race_date = '{iso}' and model_version not like 'pdf-%');",
        f"insert into manshu_chance_picks select * from jsonb_populate_recordset(null::manshu_chance_picks, '{q(man)}'::jsonb)"
        f" where not exists (select 1 from manshu_chance_picks where race_date = '{iso}' and model_version not like 'pdf-%');",
    ])


if __name__ == "__main__":
    print(sql(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None))
