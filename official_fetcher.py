from __future__ import annotations

import re
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
import unicodedata
import numpy as np
import pandas as pd
import requests

import official_switch
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from current_meet_fetcher import fetch_current_meet
from course_stats_fetcher import fetch_course_stats_for_race, fetch_venue_course_profile
BASE = "https://www.boatrace.jp/owpc/pc/race"
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
UA = {
    "User-Agent": "Mozilla/5.0 (compatible; BoatraceAIMobile/2.5; personal-analysis-tool)"
}

VENUES = {
    "01":"桐生","02":"戸田","03":"江戸川","04":"平和島","05":"多摩川","06":"浜名湖",
    "07":"蒲郡","08":"常滑","09":"津","10":"三国","11":"びわこ","12":"住之江",
    "13":"尼崎","14":"鳴門","15":"丸亀","16":"児島","17":"宮島","18":"徳山",
    "19":"下関","20":"若松","21":"芦屋","22":"福岡","23":"唐津","24":"大村"
}

PREFS = (
    "北海道|青森|岩手|宮城|秋田|山形|福島|茨城|栃木|群馬|埼玉|千葉|東京|"
    "神奈川|新潟|富山|石川|福井|山梨|長野|岐阜|静岡|愛知|三重|滋賀|京都|"
    "大阪|兵庫|奈良|和歌山|鳥取|島根|岡山|広島|山口|徳島|香川|愛媛|高知|"
    "福岡|佐賀|長崎|熊本|大分|宮崎|鹿児島|沖縄"
)

def _get(path, date_yyyymmdd, jcd, rno):
    url = f"{BASE}/{path}?hd={date_yyyymmdd}&jcd={str(jcd).zfill(2)}&rno={int(rno)}"
    official_switch.check(url)
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    r.encoding = r.apparent_encoding or "utf-8"
    return r.text, url

def _norm(x):
    s = "" if x is None else str(x)
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"\s+", " ", s).strip()

def _num(x):
    m = re.search(r"-?\d+(?:\.\d+)?", _norm(x).replace(",", ""))
    return float(m.group(0)) if m else np.nan

def _nums(x):
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", _norm(x).replace(",", ""))]

def _lane(x):
    s = _norm(x)
    return int(s) if re.fullmatch(r"[1-6]", s) else None

def _cell_text(cell):
    return _norm(cell.get_text(" ", strip=True))

def _expand_table(table):
    grid = []
    pending = {}
    for tr in table.find_all("tr"):
        row = []
        col = 0

        def consume():
            nonlocal col
            while col in pending:
                remain, text = pending[col]
                row.append(text)
                if remain <= 1:
                    del pending[col]
                else:
                    pending[col] = [remain - 1, text]
                col += 1

        consume()
        for cell in tr.find_all(["th", "td"], recursive=False):
            consume()
            text = _cell_text(cell)
            try:
                rowspan = max(1, int(cell.get("rowspan", 1)))
            except Exception:
                rowspan = 1
            try:
                colspan = max(1, int(cell.get("colspan", 1)))
            except Exception:
                colspan = 1

            for _ in range(colspan):
                row.append(text)
                if rowspan > 1:
                    pending[col] = [rowspan - 1, text]
                col += 1
        consume()
        grid.append(row)

    width = max((len(r) for r in grid), default=0)
    return [r + [""] * (width - len(r)) for r in grid]

def _find_table(soup, words):
    best = None
    best_score = -1
    for t in soup.find_all("table"):
        blob = _norm(t.get_text(" ", strip=True))
        score = sum(1 for w in words if w in blob)
        if score > best_score:
            best = t
            best_score = score
    return best if best_score > 0 else None

def _racer_name(text):
    s = _norm(text)
    s = re.sub(r"^\d{4}\s*/\s*[AB][12]\s*", "", s)
    s = re.split(rf"\s+(?:{PREFS})\s*/", s, maxsplit=1)[0]
    s = re.split(r"\d+歳", s, maxsplit=1)[0]
    m = re.search(r"([一-龥々ぁ-んァ-ヶー]+(?:\s+[一-龥々ぁ-んァ-ヶー]+)*)", s)
    return _norm(m.group(1)) if m else ""
    
def _racer_id(text):
    s = _norm(text)
    m = re.search(r"^\s*(\d{4})\s*/\s*[AB][12]", s)
    return m.group(1) if m else ""

def _racer_class(text):
    s = _norm(text)
    m = re.search(r"\d{4}\s*/\s*([AB][12])", s)
    return m.group(1) if m else ""

def _looks_like_racer(cell):
    s = _norm(cell)
    return bool(re.search(r"\d{4}\s*/\s*[AB][12]", s)) or (
        bool(re.search(r"[一-龥々ぁ-んァ-ヶー]{2,}", s)) and ("歳" in s or "kg" in s)
    )

def _main_race_rows(table):
    rows = {}
    for row in _expand_table(table):
        if not row:
            continue
        ln = _lane(row[0])
        if ln is None:
            continue
        if not any(_looks_like_racer(c) for c in row[:12]):
            continue
        rows.setdefault(ln, row)
    return rows

def _parse_racelist_row(ln, row):
    rec = {"lane": ln}
    racer_i = next((i for i, c in enumerate(row) if _looks_like_racer(c)), None)
    if racer_i is None:
        return rec

    rec["racer_id"] = _racer_id(row[racer_i])
    rec["racer_name"] = _racer_name(row[racer_i])
    rec["racer_class"] = _racer_class(row[racer_i])

    def at(offset):
        i = racer_i + offset
        return row[i] if 0 <= i < len(row) else ""

    flst = _nums(at(1))
    decimals = [x for x in flst if 0 <= x < 1]
    if decimals:
        rec["avg_st"] = decimals[-1]

    # 平均STと同じセルに「F数 L数 平均ST」が並ぶ（例: "F1 L0 0.15"）。
    # 予想にはまだ使わず、後日の検証用に保存だけする。
    fl_text = _norm(at(1))
    m_f = re.search(r"F\s*(\d+)", fl_text)
    m_l = re.search(r"L\s*(\d+)", fl_text)
    if m_f:
        rec["f_count"] = int(m_f.group(1))
    if m_l:
        rec["l_count"] = int(m_l.group(1))

    nationwide = _nums(at(2))
    if nationwide and 0 <= nationwide[0] <= 10:
        rec["racer_win_rate"] = nationwide[0]

    local = _nums(at(3))
    if local and 0 <= local[0] <= 10:
        rec["local_win_rate"] = local[0]

    motor = _nums(at(4))
    if len(motor) >= 2 and 0 <= motor[1] <= 100:
        rec["motor_2ren"] = motor[1]

    boat = _nums(at(5))
    if len(boat) >= 2 and 0 <= boat[1] <= 100:
        rec["boat_2ren"] = boat[1]

    return rec
def fetch_racelist(date_yyyymmdd, jcd, rno):
    html, url = _get("racelist", date_yyyymmdd, jcd, rno)
    soup = BeautifulSoup(html, "lxml")
    table = _find_table(soup, ["ボートレーサー", "全国", "当地", "モーター", "ボート"])

    out_rows = []
    if table is not None:
        rows = _main_race_rows(table)
        for ln in range(1, 7):
            out_rows.append(_parse_racelist_row(ln, rows.get(ln, [])))
    else:
        out_rows = [{"lane": i} for i in range(1, 7)]

    out = pd.DataFrame(out_rows)
    out["source_racelist"] = url
    return out.sort_values("lane").reset_index(drop=True)

def _before_rows(table):
    rows = {}
    for row in _expand_table(table):
        if not row:
            continue
        ln = _lane(row[0])
        if ln is None:
            continue
        joined = " ".join(row[:12])
        if "kg" not in joined and not re.search(r"\b[67]\.\d{2}\b", joined):
            continue
        rows.setdefault(ln, row)
    return rows

def _parts_col_index(table):
    """直前情報の表ヘッダから「部品交換」列の位置を探す（見つからなければNone）。"""
    for row in _expand_table(table):
        if _lane(row[0] if row else "") is not None:
            break
        for i, c in enumerate(row):
            if _norm(c).replace(" ", "") == "部品交換":
                return i
    return None

def _parse_parts_exchange(text):
    """部品交換セルの文字列を正規化する。部品名らしくなければNone。"""
    s = _norm(text)
    if not s:
        return ""
    # 前走成績などの別の列を誤って読んだ場合（数字・"R"だけ等）は捨てる。
    if not re.search(r"[一-龥々ァ-ヶー]", s):
        return None
    return s

def _parse_before_row(ln, row, parts_col=None):
    rec = {"lane": ln}
    if not row:
        return rec

    name_i = None
    for i, c in enumerate(row[:10]):
        s = _norm(c)
        if re.search(r"[一-龥々ぁ-んァ-ヶー]{2,}", s) and "kg" not in s and "展示" not in s:
            if not re.fullmatch(r"[枠写真体重チルト]+", s):
                name_i = i
                break

    if name_i is not None:
        rec["racer_name_beforeinfo"] = _norm(row[name_i])

        for c in row[name_i+1:name_i+5]:
            s = _norm(c)
            if "kg" in s and "weight" not in rec:
                v = _num(s)
                if pd.notna(v):
                    rec["weight"] = v

        for c in row[name_i+1:name_i+6]:
            vals = _nums(c)
            if vals:
                v = vals[0]
                if 6.0 <= v <= 8.5 and "exhibition_time" not in rec:
                    rec["exhibition_time"] = v

        tilt_i = None
        if "exhibition_time" in rec:
            for i in range(name_i + 1, min(name_i + 7, len(row))):
                c = row[i]
                vals = _nums(c)
                if vals:
                    v = vals[0]
                    if -0.5 <= v <= 3.0 and "kg" not in _norm(c):
                        if abs(v * 2 - round(v * 2)) < 1e-9:
                            rec["tilt"] = v
                            tilt_i = i
                            break

        # 部品交換（チルト→プロペラ→部品交換の順に並ぶ）。
        # 展示前は空欄なので、展示タイムが出ている行だけ記録する。
        # 予想にはまだ使わず、後日の検証用に保存だけする。
        if "exhibition_time" in rec:
            i = parts_col
            if i is None and tilt_i is not None:
                i = tilt_i + 2
            if i is not None and 0 <= i < len(row):
                parts = _parse_parts_exchange(row[i])
                if parts is not None:
                    rec["parts_exchange"] = parts
                    rec["parts_exchanged"] = int(bool(parts))

    return rec

def _parse_start_exhibition(soup):
    result = {}
    page = _norm(soup.get_text(" ", strip=True))
    if "スタート展示" not in page:
        return result
    tail = page.split("スタート展示", 1)[1]
    tail = tail.split("水面気象情報", 1)[0]

    pat = re.compile(r"(?<!\d)([1-6])\s+(?:Image\s+)?(F)?\s*\.?\s*(\d{1,2})(?!\d)")
    for lane_s, fmark, digits in pat.findall(tail):
        v = float("0." + digits.zfill(2))
        result[int(lane_s)] = -v if fmark else v
    return result

def _weather(text):
    def grab(p):
        m = re.search(p, text)
        return float(m.group(1)) if m else np.nan
    return {
        "temperature": grab(r"気温\s*([0-9.]+)"),
        "wind_speed": grab(r"風速\s*([0-9.]+)"),
        "water_temperature": grab(r"水温\s*([0-9.]+)"),
        "wave_height": grab(r"波高\s*([0-9.]+)")
    }

def fetch_beforeinfo(date_yyyymmdd, jcd, rno):
    html, url = _get("beforeinfo", date_yyyymmdd, jcd, rno)
    soup = BeautifulSoup(html, "lxml")
    table = _find_table(soup, ["ボートレーサー", "体重", "展示", "タイム", "チルト"])

    records = {}
    if table is not None:
        before_rows = _before_rows(table)
        parts_col = _parts_col_index(table)
        for ln, row in before_rows.items():
            records[ln] = _parse_before_row(ln, row, parts_col=parts_col)
        ex_count = sum(1 for r in records.values() if "exhibition_time" in r)
        if ex_count < 6:
            # 展示タイムが0/6になる原因を切り分けるための診断ログ。
            # name_parsedが0なら選手名列(name_i)の検出自体に失敗しており、
            # weight/exhibition_timeもまとめて取れていないはず。
            # name_parsedは取れているのにexhibition_timeだけ0なら、
            # 展示タイムの列位置・値域（name_i+1〜+5列、6.0〜8.5）が
            # 公式サイト側のテーブル構成とずれている可能性が高い。
            name_count = sum(1 for r in records.values() if "racer_name_beforeinfo" in r)
            weight_count = sum(1 for r in records.values() if "weight" in r)
            print(
                f"[BEFOREINFO_DEBUG] {date_yyyymmdd}_{jcd}_{rno} "
                f"rows_matched={len(before_rows)} name_parsed={name_count}/6 "
                f"weight_parsed={weight_count}/6 exhibition_time_parsed={ex_count}/6"
            )
            sample_ln = next(iter(before_rows), None)
            if sample_ln is not None:
                print(
                    f"[BEFOREINFO_DEBUG_ROW] lane={sample_ln} "
                    f"cells={before_rows[sample_ln][:14]!r}"
                )
    else:
        print(f"[BEFOREINFO_DEBUG] {date_yyyymmdd}_{jcd}_{rno} table_not_found")

    stmap = _parse_start_exhibition(soup)
    page_text = _norm(soup.get_text(" ", strip=True))
    wx = _weather(page_text)

    rows = []
    for ln in range(1, 7):
        rec = records.get(ln, {"lane": ln})
        rec["exhibition_st"] = stmap.get(ln, np.nan)
        rows.append(rec)

    out = pd.DataFrame(rows)
    for k, v in wx.items():
        out[k] = v
    out["source_beforeinfo"] = url
    return out.sort_values("lane").reset_index(drop=True)
def fetch_odds3t(date_yyyymmdd, jcd, rno):
    """
    BOAT RACE公式3連単オッズを復元する。

    公式PC版は、1着艇1〜6の6ブロックが横並びで、
    各ブロックは [2着艇, 3着艇, オッズ] の3列。
    2着艇は rowspan=4 で表示されるため、_expand_table() で展開して読む。
    """
    html, url = _get("odds3t", date_yyyymmdd, jcd, rno)
    return parse_odds3t(html, url)


def parse_odds3t(html, url=None, min_count=100):
    """3連単オッズのページ（HTML）→ DataFrame(combo, odds)。読めた組が min_count 未満なら空
    （attrs["read"] に読めた組の数を残す。発売直後の、票が入っていない組がある時間の判定に使う）。"""
    soup = BeautifulSoup(html, "lxml")

    best = None
    best_score = -1

    for table in soup.find_all("table"):
        grid = _expand_table(table)
        if not grid:
            continue

        valid = 0

        for row in grid:
            if len(row) < 18:
                continue

            for g in range(6):
                base = g * 3
                first = g + 1

                second = _lane(row[base]) if base < len(row) else None
                third = _lane(row[base + 1]) if base + 1 < len(row) else None
                odd = _num(row[base + 2]) if base + 2 < len(row) else np.nan

                if (
                    second is not None
                    and third is not None
                    and len({first, second, third}) == 3
                    and pd.notna(odd)
                    and odd >= 1
                ):
                    valid += 1

        if valid > best_score:
            best_score = valid
            best = grid

    seen = {}

    if best is not None:
        for row in best:
            if len(row) < 18:
                continue

            for g in range(6):
                first = g + 1
                base = g * 3

                second = _lane(row[base])
                third = _lane(row[base + 1])
                odd = _num(row[base + 2])

                if second is None or third is None or pd.isna(odd):
                    continue

                if len({first, second, third}) != 3:
                    continue

                if odd < 1:
                    continue

                seen[f"{first}-{second}-{third}"] = float(odd)

    if len(seen) < min_count:
        page_text = _norm(soup.get_text(" ", strip=True))
        pat = re.compile(
            r"(?<!\d)([1-6])\s+([1-6])\s+([1-6])\s+(\d+(?:\.\d+)?)(?!\d)"
        )

        for a, b, c, odd_s in pat.findall(page_text):
            if len({a, b, c}) != 3:
                continue

            odd = float(odd_s)

            if odd >= 1:
                seen.setdefault(f"{a}-{b}-{c}", odd)

    out = pd.DataFrame(
        [{"combo": combo, "odds": odd} for combo, odd in seen.items()]
    )

    if len(out):
        def combo_key(s):
            a, b, c = map(int, s.split("-"))
            return a * 100 + b * 10 + c

        out["_key"] = out["combo"].map(combo_key)
        out = (
            out.sort_values("_key")
            .drop(columns="_key")
            .reset_index(drop=True)
        )

    read = len(out)
    if len(out) < min_count:
        out = pd.DataFrame(columns=["combo", "odds"])

    out.attrs["source"] = url
    out.attrs["read"] = read
    out.attrs["count"] = len(out)

    return out


def fetch_race_result(date_yyyymmdd, jcd, rno, with_finish_order=False):
    """
    BOAT RACE公式の結果ページから、1～3着と3連単払戻（100円あたり）を取得する。

    Phase 2 result fix:
    公式結果ページでは会場・タイミングによって着順表のHTML構造が微妙に異なる
    ことがあるため、まず払戻表の「3連単 組番」を確定結果として取得する。
    3連単の組番自体が 1着-2着-3着 を表すので、そこから着順を復元する。

    着順表も読めた場合だけ整合性チェックを行い、着順表が読めないことだけを
    理由に自動保存を止めない。
    """
    html, url = _get("raceresult", date_yyyymmdd, jcd, rno)
    soup = BeautifulSoup(html, "lxml")

    # -------------------------------------------------
    # 1) 払戻表から3連単の組番・払戻を先に取得する
    # -------------------------------------------------
    trifecta_combo = None
    trifecta_payout = None

    for table in soup.find_all("table"):
        grid = _expand_table(table)

        for row in grid:
            if not row:
                continue

            cells = [_norm(v) for v in row]
            if not any("3連単" in c for c in cells):
                continue

            combo_index = None

            for i, c in enumerate(cells):
                # ハイフンの前後に空白があっても許容。
                m = re.fullmatch(
                    r"\s*([1-6])\s*[-－]\s*([1-6])\s*[-－]\s*([1-6])\s*",
                    c,
                )
                if m:
                    trifecta_combo = "-".join(m.groups())
                    combo_index = i
                    break

            if trifecta_combo is None:
                # table展開の都合で組番が複数セルに分かれた場合への保険。
                joined = " ".join(cells)
                m = re.search(
                    r"([1-6])\s*[-－]\s*([1-6])\s*[-－]\s*([1-6])",
                    joined,
                )
                if m:
                    trifecta_combo = "-".join(m.groups())

            if trifecta_combo is None:
                continue

            # 組番より右側を優先し、¥1,230 / ￥1,230 / 1,230円 等を読む。
            payout_candidates = (
                cells[combo_index + 1:]
                if combo_index is not None
                else cells
            )

            for value in payout_candidates:
                cleaned = (
                    value.replace("¥", "")
                    .replace("￥", "")
                    .replace("円", "")
                    .replace(",", "")
                    .replace(" ", "")
                    .strip()
                )
                if re.fullmatch(r"\d+", cleaned):
                    amount = int(cleaned)
                    # 人気順位などの小さな整数を誤って払戻にしないため、
                    # 3連単払戻として成立する100円以上を採用。
                    if amount >= 100:
                        trifecta_payout = amount
                        break

            if trifecta_payout is not None:
                break

        if trifecta_combo is not None and trifecta_payout is not None:
            break

    if trifecta_combo is None or trifecta_payout is None:
        raise ValueError(
            "公式結果から3連単の組番または払戻金を取得できませんでした。"
        )

    combo_parts = trifecta_combo.split("-")
    if len(combo_parts) != 3:
        raise ValueError("公式結果の3連単組番を正しく解析できませんでした。")

    first, second, third = [int(v) for v in combo_parts]
    combo = f"{first}-{second}-{third}"

    # -------------------------------------------------
    # 1.5) 決まり手を取得
    # -------------------------------------------------
    # 公式結果ページの「決まり手」欄から取得する。
    # 表構造は会場・時期で多少変わるため、ページ本文からラベル近傍を読む。
    # 表記ゆれ（捲り/まくり、捲り差し/まくり差し）は標準化する。
    kimarite = None
    page_text = _norm(soup.get_text(" ", strip=True))
    km = re.search(
        r"決まり手\s*(逃げ|差し|まくり差し|捲り差し|まくり|捲り|抜き|恵まれ)",
        page_text,
    )
    if km:
        kimarite = km.group(1)
        kimarite = (
            kimarite
            .replace("捲り差し", "まくり差し")
            .replace("捲り", "まくり")
        )

    # -------------------------------------------------
    # 2) 着順表は補助チェックとして読む
    # -------------------------------------------------
    finishes = {}

    for table in soup.find_all("table"):
        grid = _expand_table(table)
        if not grid:
            continue

        blob = " ".join(" ".join(r) for r in grid[:4])
        if "着" not in blob or "枠" not in blob:
            continue

        # ヘッダーが何行あるかは固定しない。
        for row in grid:
            if len(row) < 2:
                continue

            rank_txt = _norm(row[0])
            lane_txt = _norm(row[1])

            rank_m = re.fullmatch(r"\s*([1-6])\s*", rank_txt)
            lane_m = re.fullmatch(r"\s*([1-6])\s*", lane_txt)

            if rank_m and lane_m:
                finishes[int(rank_m.group(1))] = int(lane_m.group(1))

        if all(k in finishes for k in (1, 2, 3)):
            break

    # 着順表が3着まで読めた場合だけ、3連単組番と照合する。
    if all(k in finishes for k in (1, 2, 3)):
        finish_combo = f"{finishes[1]}-{finishes[2]}-{finishes[3]}"
        if finish_combo != combo:
            raise ValueError(
                f"着順表({finish_combo})と3連単払戻表({combo})が一致しません。"
            )

    out = {
        "first": first,
        "second": second,
        "third": third,
        "trifecta": combo,
        "trifecta_payout_per_100": int(trifecta_payout),
        "kimarite": kimarite,
        "source_url": url,
    }
    if with_finish_order:
        # 過去データ収集用: 着順表の1〜6着 {着順: 艇番}。
        # フライング・失格・欠場などで着順が付かない艇は含まれない。
        # 既存の呼び出し元の戻り値を変えないよう、指定時だけ付ける。
        out["finish_order"] = dict(sorted(finishes.items()))
    return out


def _parse_venue_result_list_html(html, date_yyyymmdd, jcd, source_url=""):
    """結果一覧HTMLから確定済み3連単と100円払戻だけを抽出する。"""
    code = str(jcd).zfill(2)
    soup = BeautifulSoup(html, "lxml")
    table = _find_table(soup, ["3連勝単式", "払戻金", "2連勝単式"])
    rows = []

    if table is None:
        return pd.DataFrame(
            columns=[
                "race_date", "jcd", "venue", "race_no",
                "trifecta", "payout_per_100", "remarks", "source_url",
            ]
        )

    for row in _expand_table(table):
        cells = [_norm(value) for value in row]
        race_index = next(
            (
                i for i, value in enumerate(cells)
                if re.fullmatch(r"(?:[1-9]|1[0-2])R", value)
            ),
            None,
        )
        if race_index is None:
            continue

        combo_index = None
        combo = None
        for i, value in enumerate(cells[race_index + 1:], start=race_index + 1):
            match = re.fullmatch(
                r"\s*([1-6])\s*[-－]\s*([1-6])\s*[-－]\s*([1-6])\s*",
                value,
            )
            if match:
                combo = "-".join(match.groups())
                combo_index = i
                break

        if combo is None or combo_index is None:
            continue

        payout = None
        payout_index = None
        for i, value in enumerate(cells[combo_index + 1:], start=combo_index + 1):
            cleaned = (
                value.replace("¥", "")
                .replace("￥", "")
                .replace("円", "")
                .replace(",", "")
                .replace(" ", "")
                .strip()
            )
            if re.fullmatch(r"\d+", cleaned) and int(cleaned) >= 100:
                payout = int(cleaned)
                payout_index = i
                break

        if payout is None:
            continue

        # 3連単払戻より後ろには2連単と備考が続く。備考として意味のある
        # 非数値テキストだけを残す。
        remarks = []
        for value in cells[(payout_index or combo_index) + 1:]:
            if not value or value in remarks:
                continue
            if re.fullmatch(r"[1-6]\s*[-－]\s*[1-6]", value):
                continue
            cleaned = value.replace("¥", "").replace("￥", "").replace(",", "")
            if re.fullmatch(r"\s*\d+\s*円?\s*", cleaned):
                continue
            remarks.append(value)

        rows.append(
            {
                "race_date": str(date_yyyymmdd),
                "jcd": code,
                "venue": VENUES.get(code, code),
                "race_no": int(cells[race_index][:-1]),
                "trifecta": combo,
                "payout_per_100": int(payout),
                "remarks": " / ".join(remarks),
                "source_url": source_url,
            }
        )

    return pd.DataFrame(rows).sort_values("race_no").reset_index(drop=True)


def fetch_venue_result_list(date_yyyymmdd, jcd):
    """BOAT RACE公式の結果一覧から会場1日分の3連単払戻を取得する。"""
    code = str(jcd).zfill(2)
    url = (
        f"{BASE}/resultlist?hd={str(date_yyyymmdd)}&jcd={code}"
    )
    response = None
    last_error = None
    for attempt in range(2):
        try:
            official_switch.check(url)
            response = requests.get(url, headers=UA, timeout=15)
            response.raise_for_status()
            break
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_error = exc
            if attempt == 0:
                time.sleep(1)
    if response is None:
        raise last_error or RuntimeError("公式結果一覧を取得できませんでした。")
    response.encoding = response.apparent_encoding or "utf-8"
    return _parse_venue_result_list_html(
        response.text,
        date_yyyymmdd=str(date_yyyymmdd),
        jcd=code,
        source_url=url,
    )


def fetch_official_race(date_yyyymmdd, jcd, rno):
    """
    公式データ高速取得版。

    racelist・今節成績・直前情報・場特性を先に並列取得し、
    racelist完了後すぐに選手コース適性を追加取得する。
    取得項目・失敗時フォールバック・最終DataFrame構造は従来どおり。
    """
    _t_total = time.perf_counter()

    print(
        "[FETCH_TIME] START",
        "date=", date_yyyymmdd,
        "jcd=", jcd,
        "rno=", rno,
        flush=True,
    )

    def _timed(label, func, *args):
        t0 = time.perf_counter()
        result = func(*args)
        print(
            f"[FETCH_TIME] {label}: "
            f"{time.perf_counter() - t0:.2f}s",
            flush=True,
        )
        return result

    # racelist待ちの間にも、依存しない今節・直前情報・場特性を同時取得する。
    started = time.perf_counter()

    with ThreadPoolExecutor(max_workers=5) as executor:
        racelist_future = executor.submit(
            _timed,
            "racelist",
            fetch_racelist,
            date_yyyymmdd,
            jcd,
            rno,
        )
        meet_future = executor.submit(
            _timed,
            "current_meet",
            fetch_current_meet,
            date_yyyymmdd,
            jcd,
            rno,
        )
        before_future = executor.submit(
            _timed,
            "beforeinfo",
            fetch_beforeinfo,
            date_yyyymmdd,
            jcd,
            rno,
        )
        venue_future = executor.submit(
            _timed,
            "venue_course_profile",
            fetch_venue_course_profile,
            jcd,
        )

        # racer_id / racer_name が必要なので、コース適性だけracelist後に開始。
        try:
            base = racelist_future.result()
        except Exception as e:
            raise RuntimeError(
                f"racelist取得失敗: {type(e).__name__}: {e}"
            ) from e

        course_future = executor.submit(
            _timed,
            "course_stats",
            fetch_course_stats_for_race,
            base.copy(),
        )

        # 今節成績
        try:
            meet = meet_future.result()
            base = base.merge(
                meet,
                on="lane",
                how="left",
            )

            print(
                "[CURRENT_MEET]",
                base[
                    [
                        "lane",
                        "current_meet_avg_finish",
                        "current_meet_avg_finish_adjusted",
                        "current_meet_top2_rate",
                        "current_meet_avg_st",
                        "current_meet_races",
                    ]
                ].to_dict("records"),
                flush=True,
            )
        except Exception as e:
            print(
                "[CURRENT_MEET ERROR]",
                type(e).__name__,
                str(e),
                flush=True,
            )
            base["current_meet_avg_finish"] = np.nan
            base["current_meet_avg_finish_adjusted"] = np.nan
            base["current_meet_top2_rate"] = np.nan
            base["current_meet_avg_st"] = np.nan
            base["current_meet_races"] = 0

        # コース適性
        try:
            course_stats = course_future.result()
            base = base.merge(
                course_stats,
                on="lane",
                how="left",
            )

            print(
                "[COURSE_STATS]",
                base[
                    [
                        "lane",
                        "racer_id",
                        "course_top3_rate",
                        "course_avg_st",
                        "course_start_rank",
                    ]
                ].to_dict("records"),
                flush=True,
            )
        except Exception as e:
            print(
                "[COURSE_STATS ERROR]",
                type(e).__name__,
                str(e),
                flush=True,
            )
            base["course_top3_rate"] = np.nan
            base["course_avg_st"] = np.nan
            base["course_start_rank"] = np.nan

        # beforeinfo は主要データなので、失敗時は従来どおり全体エラー。
        try:
            before = before_future.result()
        except Exception as e:
            raise RuntimeError(
                f"beforeinfo取得失敗: {type(e).__name__}: {e}"
            ) from e

        # オリジナル展示は参考表示のみ。自動取得は行わない。
        original_exhibition = pd.DataFrame({
            "lane": range(1, 7),
            "original_straight": [None] * 6,
            "original_turn": [None] * 6,
            "original_lap": [None] * 6,
            "original_exhibition_source": [""] * 6,
            "original_exhibition_url": [""] * 6,
        })

        # 場全体のコース特性は失敗しても続行。
        try:
            venue_course_profile = venue_future.result()
            venue_course_profile = venue_course_profile.rename(
                columns={"course": "lane"}
            )
            print(
                "[OFFICIAL_FETCHER] venue course profile done:",
                "rows=", len(venue_course_profile),
                flush=True,
            )
        except Exception as e:
            print(
                "[OFFICIAL_FETCHER] venue course profile ERROR:",
                type(e).__name__,
                str(e),
                flush=True,
            )
            venue_course_profile = pd.DataFrame({
                "lane": range(1, 7),
                "venue_course_1st": [np.nan] * 6,
                "venue_course_2nd": [np.nan] * 6,
                "venue_course_3rd": [np.nan] * 6,
                "venue_course_4th": [np.nan] * 6,
                "venue_course_5th": [np.nan] * 6,
                "venue_course_6th": [np.nan] * 6,
                "venue_kimarite_nige": [np.nan] * 6,
                "venue_kimarite_makuri": [np.nan] * 6,
                "venue_kimarite_sashi": [np.nan] * 6,
                "venue_kimarite_makuri_sashi": [np.nan] * 6,
                "venue_kimarite_nuki": [np.nan] * 6,
                "venue_kimarite_megumare": [np.nan] * 6,
            })

    print(
        f"[FETCH_TIME] parallel_block: "
        f"{time.perf_counter() - started:.2f}s",
        flush=True,
    )

    try:
        out = base.merge(
            before.drop(
                columns=["source_beforeinfo"],
                errors="ignore",
            ),
            on="lane",
            how="outer",
            suffixes=("", "_before"),
        )

        out = out.merge(
            original_exhibition,
            on="lane",
            how="left",
        )

        out = out.merge(
            venue_course_profile,
            on="lane",
            how="left",
        )

        if "racer_name_beforeinfo" in out.columns:
            if "racer_name" not in out.columns:
                out["racer_name"] = out["racer_name_beforeinfo"]
            else:
                miss = (
                    out["racer_name"].isna()
                    | (
                        out["racer_name"]
                        .astype(str)
                        .str.strip()
                        == ""
                    )
                )
                out.loc[miss, "racer_name"] = out.loc[
                    miss,
                    "racer_name_beforeinfo",
                ]

        out["venue"] = VENUES[str(jcd).zfill(2)]
        out["race_no"] = int(rno)
        out["date"] = pd.to_datetime(
            date_yyyymmdd
        ).strftime("%Y-%m-%d")

        out["source_beforeinfo"] = (
            before["source_beforeinfo"].iloc[0]
            if len(before)
            else ""
        )

        print(
            f"[FETCH_TIME] TOTAL: "
            f"{time.perf_counter() - _t_total:.2f}s",
            flush=True,
        )

        return (
            out.sort_values("lane")
            .reset_index(drop=True)
        )

    except Exception as e:
        raise RuntimeError(
            f"統合処理失敗: {type(e).__name__}: {e}"
        ) from e
