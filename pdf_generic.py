"""
会場ごとに作りの違う出走表PDFから、「何Rの何号艇が誰か（登録番号）」と締切時刻だけを読み取る（共通の読み方）。

どの会場のPDFにも載っている登録番号を手がかりにする:
  1) 手元の過去データにある登録番号（4桁）の語の位置を集める
  2) 同じ列（x がほぼ同じ）で縦に並ぶ番号を、行の間隔で区切り、ちょうど6人のまとまりを1レースとみなす
     （上から1号艇〜6号艇。表紙の選手一覧などの長い並びは6人ではないので捨てる）
  3) まとまりのすぐ上にある締切時刻（HH:MM）を拾い、締切の早い順にレース番号を付ける
選手の成績は PDF からは読まず、手元の過去データの最新の値を使う（pdf_predict_generic.py）。
"""
from __future__ import annotations

import re
import statistics
import unicodedata

TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")

VENUES = {
    "01": "桐生", "02": "戸田", "03": "江戸川", "04": "平和島", "05": "多摩川", "06": "浜名湖",
    "07": "蒲郡", "08": "常滑", "09": "津", "10": "三国", "11": "びわこ", "12": "住之江",
    "13": "尼崎", "14": "鳴門", "15": "丸亀", "16": "児島", "17": "宮島", "18": "徳山",
    "19": "下関", "20": "若松", "21": "芦屋", "22": "福岡", "23": "唐津", "24": "大村",
}


def _pdf_titles(paths):
    """PDFの文書タイトル（Shift_JIS のまま入っていることがあるので読める形にする）。"""
    out = []
    for p in paths:
        if not str(p).lower().endswith(".pdf"):
            continue
        try:
            import pdfplumber

            with pdfplumber.open(p) as pdf:
                t = (pdf.metadata or {}).get("Title") or ""
        except Exception:  # noqa: BLE001
            continue
        if isinstance(t, bytes):
            t = t.decode("cp932", "replace")
        m = re.fullmatch(r"<([0-9A-Fa-f]+)>", str(t).strip())
        if m:
            try:
                t = bytes.fromhex(m.group(1)).decode("cp932", "replace")
            except ValueError:
                pass
        out.append(_z2h(t))
    return out


_DAY_HEAD = {"初日": 1, "2日": 2, "3日": 3, "4日": 4, "5日": 5, "6日": 6, "7日": 7}
_CIRCLED = set("①②③④⑤⑥")


def _day_from_results(path):
    """何日目かを1ページ目から読む。
    1) 今節成績の見出しの行より上に「4日目」のように書いてあればそれ（戸田など）
    2) 今節成績の欄（初日〜7日）で、着順（①〜⑥）が入っているいちばん右の日の次（住之江など）
    読めなければ None。"""
    from collections import Counter

    try:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            ws = pdf.pages[0].extract_words()
    except Exception:  # noqa: BLE001
        return None

    def key(w):
        return _z2h(w["text"]).removesuffix("目")

    cand = [w for w in ws if key(w) in _DAY_HEAD]
    if not cand:
        return None
    row = Counter(round(w["top"] / 4) for w in cand).most_common(1)[0][0] * 4  # 今節成績の見出しの行
    above = [w for w in cand if w["top"] < row - 12 and _z2h(w["text"]).endswith("日目")]
    if above:
        return _DAY_HEAD[key(min(above, key=lambda w: w["top"]))]
    heads = sorted(((w["x0"] + w["x1"]) / 2, _DAY_HEAD[key(w)]) for w in cand if abs(w["top"] - row) <= 6)
    if len(heads) < 3:
        return None
    pitch = (heads[-1][0] - heads[0][0]) / max(1, heads[-1][1] - heads[0][1])
    last = 0
    for w in ws:
        if w["top"] <= row + 5 or not any(ch in _CIRCLED for ch in w["text"]):
            continue
        x = (w["x0"] + w["x1"]) / 2
        if heads[0][0] - pitch / 2 <= x <= heads[-1][0] + pitch / 2:
            last = max(last, min(heads, key=lambda h: abs(h[0] - x))[1])
    return min(last + 1, 7)


def detect_meet(paths, names=(), today=None):
    """出走表のファイル名・PDFの文書タイトルから {"date": YYYYMMDD, "day_no": n} を読む（読めた分だけ）。
    日付は今日の前日〜2日後のものだけ使う（古い・関係のない数字を拾わないため）。"""
    import datetime as _dt

    today = today or (_dt.datetime.utcnow() + _dt.timedelta(hours=9)).date()
    texts = [_z2h(n) for n in names if n] + _pdf_titles(paths)
    out = {}
    body = ""
    for p in paths:
        if str(p).lower().endswith(".pdf"):
            try:
                import subprocess

                body += subprocess.run(["pdftotext", "-l", "1", str(p), "-"], capture_output=True, text=True,
                                       timeout=60).stdout
            except Exception:  # noqa: BLE001
                pass
    for m in re.finditer(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", _z2h(body).replace(" ", "")):
        try:
            d = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if -1 <= (d - today).days <= 2:
            out["date"] = d.strftime("%Y%m%d")
            break
    for t in texts:
        for m in re.finditer(r"(20\d{2})[-/._年]?(\d{2})[-/._月]?(\d{2})", t):
            try:
                d = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
            if -1 <= (d - today).days <= 2 and "date" not in out:
                out["date"] = d.strftime("%Y%m%d")
        m = re.search(r"第(\d)日|(\d)日目", t)
        if m and "day_no" not in out:
            out["day_no"] = int(m.group(1) or m.group(2))
        if "最終日" in t and "final_day" not in out:
            out["final_day"] = True
    if "day_no" not in out:
        for p in paths:
            if str(p).lower().endswith(".pdf") and (d := _day_from_results(p)):
                out["day_no"] = d
                break
    t = "".join(texts)
    for pat, g in ((r"SG|グランプリ|クラシック|オールスター|グランドチャンピオン|オーシャンカップ|メモリアル|ダービー|チャレンジカップ", "SG"),
                   (r"PG1|G1|GI(?!I)|クイーンズクライマックス|レディースチャンピオン|ヤングダービー|マスターズチャンピオン|周年記念|地区選手権", "G1"),
                   (r"G2|GII(?!I)|モーターボート大賞|秩父宮妃", "G2"), (r"G3|GIII|オールレディース|企業杯", "G3")):
        if re.search(pat, t):
            out["grade"] = g
            break
    return out


ROMAJI = {"01": "kiryu", "02": "toda", "03": "edogawa", "04": "heiwajima", "05": "tamagawa", "06": "hamanako",
          "07": "gamagori", "08": "tokoname", "09": "tsu", "10": "mikuni", "11": "biwako", "12": "suminoe",
          "13": "amagasaki", "14": "naruto", "15": "marugame", "16": "kojima", "17": "miyajima", "18": "tokuyama",
          "19": "shimonoseki", "20": "wakamatsu", "21": "ashiya", "22": "fukuoka", "23": "karatsu", "24": "omura"}
# 選手の支部・出身地や名字にも出てくる会場名（全体の数では決めない）
_AMBIGUOUS = {"22", "09", "02", "20", "24", "01", "10", "21"}


def _pick_top(counter, need=1):
    c = counter.most_common(2)
    if not c or c[0][1] < need or (len(c) > 1 and c[0][1] < 2 * c[1][1]):
        return None
    return c[0][0]


def detect_venue(paths, names=()):
    """出走表から会場を当てる。戻り値 (jcd, 会場名) か None。
    1) 「住之江締切予定」「ボートレース住之江」「住之江競艇」のように会場として書かれた会場名
    2) ファイル名・PDFの題名・本文のローマ字（suminoe など）
    3) 本文全体でいちばん多い会場名（支部・名字と紛らわしい会場は除く。2番目の倍以上のときだけ）"""
    import subprocess
    from collections import Counter

    text = ""
    for p in paths:
        if str(p).lower().endswith(".pdf"):
            try:
                text += subprocess.run(["pdftotext", "-l", "2", str(p), "-"], capture_output=True, text=True,
                                       timeout=60).stdout
            except Exception:  # noqa: BLE001
                pass
    t = _z2h(text).replace(" ", "").replace("\u3000", "")
    head = r"(?:ボートレース|BOATRACE|BOAT RACE|BOATRACE|競艇場|ボートピア)"
    tail = r"(?=締切|勝率|コース|艇番|2連|3連|競艇|ボート|競走場|一般戦|周年|市長|町長|大賞|杯)"
    found = Counter({j: n for j, v in VENUES.items()
                     if (n := len(re.findall(re.escape(v) + tail, t)) + len(re.findall(head + re.escape(v), t)))})
    j = _pick_top(found)
    if not j:
        latin = (" ".join(str(n) for n in names) + " " + " ".join(_pdf_titles(paths)) + " " + text).lower()
        j = _pick_top(Counter({k: n for k, r in ROMAJI.items() if len(r) > 3
                           and (n := len(re.findall(r"(?<![a-z])" + r, latin)))}))
    if not j:
        j = _pick_top(Counter({k: n for k, v in VENUES.items() if k not in _AMBIGUOUS and (n := t.count(v))}), need=3)
    return (j, VENUES[j]) if j else None


def _z2h(s):
    return unicodedata.normalize("NFKC", str(s))


def _label_left(ws, w, width=160):
    """時刻のすぐ左（同じ行）にある見出しの文字（「締切予定」「スタート展示予定」など）。"""
    return "".join(_z2h(v["text"]) for v in sorted(ws, key=lambda v: v["x0"])
                   if abs(v["top"] - w["top"]) < 4 and w["x0"] - width < v["x0"] < w["x0"])


def _times(ws):
    """締切時刻の候補。「スタート展示予定」「展示」など締切ではない見出しの付いた時刻は使わない。"""
    out = []
    for w in ws:
        t = _z2h(w["text"]).replace("：", ":")
        m = TIME_RE.match(t)
        if m and 7 <= int(m.group(1)) <= 21:
            label = _label_left(ws, w)
            if "展示" in label and "締切" not in label:
                continue
            out.append((w, f"{int(m.group(1)):02d}:{m.group(2)}"))
    return out


def ocr_words(pdf_path, page_no, dpi=300):
    """文字の入っていない（画像だけ・文字化けの）ページを画像にして OCR し、語の位置を pt 単位で返す。"""
    import subprocess
    import tempfile
    from pathlib import Path

    import pytesseract
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        base = Path(td) / "p"
        subprocess.run(["pdftoppm", "-r", str(dpi), "-png", "-f", str(page_no + 1), "-l", str(page_no + 1),
                        str(pdf_path), str(base)], check=True, capture_output=True)
        img = sorted(Path(td).glob("p*.png"))[0]
        d = pytesseract.image_to_data(Image.open(img), lang="jpn", config="--psm 11",
                                      output_type=pytesseract.Output.DICT)
    k = 72.0 / dpi
    return [{"text": t.strip(), "x0": d["left"][i] * k, "top": d["top"][i] * k}
            for i, t in enumerate(d["text"]) if t and t.strip()]


IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".heic")


def image_words(path, scale=2):
    """出走表の写真・スクショを OCR し、語の位置を返す（元の画像の画素単位）。
    スマホのスクショは文字が小さいので、拡大してから読む。"""
    import pytesseract
    from PIL import Image, ImageOps

    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
    d = pytesseract.image_to_data(im, lang="jpn", config="--psm 11", output_type=pytesseract.Output.DICT)
    return [{"text": t.strip(), "x0": d["left"][i] / scale, "top": d["top"][i] / scale}
            for i, t in enumerate(d["text"]) if t and t.strip()]


def _num_tokens(ws, top, x, pitch):  # noqa: D401
    """1艇の行（登録番号の行の上下約半行）で、登録番号より右にある整数と 10〜100 の小数。"""
    band = [w for w in ws if top - 0.45 * pitch <= w["top"] <= top + 0.6 * pitch and w["x0"] > x + 10]
    ints, decs = [], []
    for w in band:
        t = _z2h(w["text"]).strip()
        if re.fullmatch(r"\d{1,2}", t) and 1 <= int(t) <= 99:
            ints.append((w["x0"], int(t)))
        elif re.fullmatch(r"\d{1,2}\.\d{1,2}", t) and 10 <= float(t) < 100:
            decs.append((w["x0"], float(t)))
    return ints, decs


def _column(rows, hist, exclude=None, tol=0.6):  # exclude: 使わない列 (番号の位置, 2連率の位置)
    """過去の値とほぼ一致する（差 tol 以内）(番号, 2連率) の組から、番号と2連率の列の位置（登録番号からの右への距離）を決める。
    ページの中ではどの艇も同じ列にあるので、一致した組の位置の最頻値を使う。見つからなければ None。"""
    from collections import Counter

    votes = Counter()
    for r in rows:
        for dxi, n in r["ints"]:
            if n not in hist or (exclude is not None and abs(dxi - exclude[0]) < 6):
                continue
            for dxd, v in r["decs"]:
                if exclude is not None and abs(dxd - exclude[1]) < 6:
                    continue
                if 0 < dxd - dxi < 60 and abs(hist[n] - v) <= tol:
                    votes[(round(dxi / 4), round(dxd / 4))] += 1
    if not votes:
        return None
    (ci, cd), n = votes.most_common(1)[0]
    return (ci * 4, cd * 4) if n >= 3 else None


def _pick(tokens, at, tol=6):
    near = [(abs(dx - at), val) for dx, val in tokens if abs(dx - at) <= tol]
    return min(near)[1] if near else None


def fill_equipment(blocks, motor_hist, boat_hist):
    """ページ内の各レースの各艇に、モーター・ボートの番号と2連率を入れる（列が決まらなければ空）。"""
    rows = [r for b in blocks for r in b.get("rows", [])]
    mc = _column(rows, motor_hist)
    bc = _column(rows, boat_hist, exclude=mc)
    if mc and bc and bc[0] < mc[0]:  # ボートの欄はモーターの右（どの会場の出走表も同じ）
        bc = None
    for b in blocks:
        b["motors"], b["boats"] = [], []
        for r in b.get("rows", []):
            for col, key in ((mc, "motors"), (bc, "boats")):
                if col is None:
                    b[key].append(None)
                    continue
                n = _pick(r["ints"], col[0])
                v = _pick(r["decs"], col[1])
                b[key].append([n, v] if n is not None else None)
        b.pop("rows", None)


def page_blocks(page, known_ids, ws=None):
    if ws is None:
        ws = page.extract_words(extra_attrs=["size"])  # 文字の大きさが違う語をくっつけない
    # 手元に無い登録番号（新人など）も拾い、あとで「6人中4人以上が既知」のまとまりだけ使う
    ids = [w for w in ws if re.fullmatch(r"\d{4}", w["text"]) and 2000 < int(w["text"]) < 6000]
    times = _times(ws)
    # 列ごと（x0 が 12pt 以内）にまとめる
    cols = []
    for w in sorted(ids, key=lambda w: w["x0"]):
        for c in cols:
            if abs(c[0]["x0"] - w["x0"]) < 12:
                c.append(w)
                break
        else:
            cols.append([w])
    blocks = []
    for c in cols:
        c = sorted(c, key=lambda w: w["top"])
        if len(c) < 6:
            continue
        gaps = [b["top"] - a["top"] for a, b in zip(c, c[1:])]
        pitch = statistics.median(gaps)
        runs, cur = [], [c[0]]
        for g, w in zip(gaps, c[1:]):
            if g < 1.6 * pitch and g > 0.5 * pitch:
                cur.append(w)
            else:
                runs.append(cur)
                cur = [w]
        runs.append(cur)
        # 表の下の別の一覧などで7〜8個つながったときは、先頭の6人だけを1レースとして扱う
        runs = [r[:6] for r in runs if 6 <= len(r) <= 8]
        for r in runs:
            if sum(w["text"] in known_ids for w in r) < 4:
                continue
            top, x = r[0]["top"], r[0]["x0"]
            # まとまりの上（1.5行〜6行ぶん上まで）で、横に近い締切時刻
            cand = [(top - w["top"], abs(w["x0"] - x), t) for w, t in times
                    if 0 < top - w["top"] < pitch * 6 and abs(w["x0"] - x) < 360]
            if not cand:
                continue
            cand.sort(key=lambda c: (c[0] // pitch, c[1], c[0]))
            rows = []
            for w in r:
                ints, decs = _num_tokens(ws, w["top"], w["x0"], pitch)
                rows.append({"ints": [(xi - w["x0"], n) for xi, n in ints],
                             "decs": [(xd - w["x0"], v) for xd, v in decs]})
            blocks.append({"deadline": cand[0][2], "ids": [w["text"] for w in r], "top": top, "x": x,
                           "rows": rows})
    return blocks


def read_venue(paths, known_ids, ocr=True, log=print, motor_hist=None, boat_hist=None):
    """1会場の出走表PDF（複数可）→ [{"race_no", "deadline", "ids"}]（締切順に1R〜）。
    文字として読めない（画像だけ・文字化けの）ページは OCR で読む。"""
    import pdfplumber

    blocks = []
    for p in paths:
        if str(p).lower().endswith(IMAGE_EXT):
            got = page_blocks(None, known_ids, ws=image_words(p))
            if log:
                log(f"[PDF] 写真を OCR で読んだ: {p} {len(got)}レース")
            fill_equipment(got, motor_hist or {}, boat_hist or {})
            blocks += got
            continue
        with pdfplumber.open(p) as pdf:
            for i, page in enumerate(pdf.pages):
                got = page_blocks(page, known_ids)
                if not got and ocr:
                    got = page_blocks(page, known_ids, ws=ocr_words(p, i))
                    if got and log:
                        log(f"[PDF] OCR で読んだ: {p} {i + 1}ページ {len(got)}レース")
                fill_equipment(got, motor_hist or {}, boat_hist or {})
                blocks += got
    seen, uniq = set(), []
    for b in sorted(blocks, key=lambda b: b["deadline"]):
        key = (b["deadline"], tuple(b["ids"]))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(b)
    races = number_races([{"deadline": b["deadline"], "ids": b["ids"], "motors": b.get("motors"),
                           "boats": b.get("boats")} for b in uniq])
    return check_equipment(races)


def equipment_hist(b_hist, jcd):
    """手元の番組表から、その会場の (モーター番号→2連率, ボート番号→2連率)（最新の値）。"""
    import pandas as pd

    x = b_hist[b_hist["jcd"].astype(str).str.zfill(2) == str(jcd).zfill(2)].sort_values("race_date")
    out = []
    for no, v in (("motor_no", "motor_2ren"), ("boat_no", "boat_2ren")):
        y = x.drop_duplicates(no, keep="last")
        y = y[pd.to_numeric(y[v], errors="coerce").notna() & y[no].astype(str).str.strip().ne("")]
        out.append({int(float(n)): float(val) for n, val in zip(y[no], y[v])})
    return out[0], out[1]


def check_equipment(races, min_pairs=5, min_rate=0.9):
    """同じ日に2回走る選手は同じモーター・ボートに乗る。読んだ番号がそろわない会場は、読み違いとみなして空にする。"""
    for key in ("motors", "boats"):
        seen, agree, total = {}, 0, 0
        for r in races:
            for rid, eq in zip(r["ids"], r.get(key) or [None] * 6):
                n = eq[0] if eq else None
                if rid in seen and (n is not None or seen[rid] is not None):
                    total += 1
                    agree += seen[rid] == n
                seen[rid] = n
        ok = total >= min_pairs and agree / total >= min_rate
        if not ok:
            for r in races:
                r[key] = [None] * len(r["ids"])
    return races


def _mins(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def number_races(races):
    """締切順のレースにレース番号を付ける。読めなかったレースがあっても番号がずれないよう、
    締切の間隔が普段（中央値）の約2倍以上あいたところは、その分だけ番号を飛ばす。"""
    if not races:
        return []
    ts = [_mins(r["deadline"]) for r in races]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    med = statistics.median(gaps) if gaps else 30
    # 一部のレースしか読めず、読めたレースが1つおきなどのとき（間隔の中央値が普段の約30分より長い）は、
    # 普段の間隔に直してから番号を飛ばす
    if med > 40:
        med = med / round(med / 28)
    no = 1
    out = [{**races[0], "race_no": 1}]
    for g, r in zip(gaps, races[1:]):
        no += max(1, round(g / med)) if med > 0 else 1
        out.append({**r, "race_no": no})
    return out
