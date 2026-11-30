"""
指定した日の出走表PDFを、会場サイトから探して保存する（公式サイト boatrace.jp には行かない）。

- 会場ごとに「出走表PDFの一覧ページ」を1回読み、その日の日付が入った出走表PDFのリンクだけを保存する
- 1ファイル1回だけ取る。失敗しても取り直さない。取得の間は 1.5 秒あける
- 宮島はサイトポリシー（私的使用を超える利用の制限）の確認待ちのため使わない
- 江戸川・戸田・蒲郡などは一覧ページの場所が分かっていないので、まだ探さない

  python pdf_fetch_day.py 20261201 OUT_DIR
保存したファイルと、PDFの文字から読めた節の日目・グレードを OUT_DIR/fetched.json に書く。
"""
from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, urljoin, unquote

UA = {"User-Agent": "Mozilla/5.0 (compatible; BoatraceAIMobile/3.2; personal-analysis-tool)"}
WAIT = 1.5

# jcd: (会場名, 一覧ページ)
SITES = {
    "01": ("桐生", "https://www.kiryu-kyotei.com/modules/pdf/?page=index_syussoupdf"),
    "05": ("多摩川", "https://www.boatrace-tamagawa.com/modules/raceinfo/?page=index_pdf"),
    "06": ("浜名湖", "https://www.boatrace-hamanako.jp/modules/raceinfo/?page=index_pdf"),
    "08": ("常滑", "https://www.boatrace-tokoname.jp/sp/index.php?page=raceinfo-pdf"),
    "10": ("三国", "https://www.boatrace-mikuni.jp/modules/raceinfo/?page=index_pdf"),
    "11": ("びわこ", "https://www.boatrace-biwako.jp/modules/raceinfo/?page=index_pdf"),
    "12": ("住之江", "https://www.boatrace-suminoe.jp/s_pdf/s_pdf.htm"),
    "13": ("尼崎", "https://www.boatrace-amagasaki.jp/modules/raceinfo/?page=index_pdf"),
    "14": ("鳴門", "https://www.n14.jp/modules/raceinfo/?page=index_pdf"),
    "15": ("丸亀", "https://www.marugameboat.jp/s_pdf/{date}.htm"),
    "18": ("徳山", "https://www.boatrace-tokuyama.jp/modules/raceinfo/?page=index_pdf"),
    "19": ("下関", "https://www.boatrace-shimonoseki.jp/modules/raceinfo/?page=index_pdf"),
    "20": ("若松", "https://www.wmb.jp/modules/raceinfo/?page=index_pdf"),
    "21": ("芦屋", "https://www.boatrace-ashiya.com/modules/raceinfo/?page=index_pdf"),
    "23": ("唐津", "https://www.boatrace-karatsu.jp/modules/raceinfo/?page=index_pdf"),
    "24": ("大村", "https://omurakyotei.jp/shusou_pdf.php"),
}
CARD_PATH = re.compile(r"syussou|bangumihyo|syussou_pdf", re.I)
SKIP = re.compile(r"yosou|z_yosou|zyosou|boatrace\.jp", re.I)


def date_keys(date):
    """リンクに出てくる日付の書き方（20261201 / 261201 / 1201 / 桐生の「１２／０１」）。"""
    y, m, d = date[:4], date[4:6], date[6:]
    zen = "".join(chr(ord(c) + 0xFEE0) if c.isdigit() else ("／" if c == "/" else c) for c in f"{m}/{d}")
    return [date, date[2:], f"_{m}{d}.", zen]


def find_links(html, base, date):
    keys = date_keys(date)
    out = []
    for raw in re.findall(r"""href=["']([^"']+\.pdf[^"']*)["']""", html, re.I):
        u = unquote(raw)
        if SKIP.search(u) or not CARD_PATH.search(u):
            continue
        if any(k in u for k in keys):
            full = urljoin(base, raw)
            if full not in out:
                out.append(full)
    return out


def meet_info(pdf_path):
    """PDFの文字から「何日目」「最終日」「グレード」を読む（読めなければ空）。"""
    import subprocess

    try:
        t = subprocess.run(["pdftotext", "-l", "2", str(pdf_path), "-"], capture_output=True, text=True,
                           timeout=60).stdout
    except Exception:  # noqa: BLE001
        return {}
    t = unicodedata.normalize("NFKC", t).replace(" ", "")
    info = {}
    if "最終日" in t:
        info["final_day"] = True
    m = re.search(r"第(\d)日|(\d)日目", t)
    if m:
        info["day_no"] = int(m.group(1) or m.group(2))
    elif "初日" in t:
        info["day_no"] = 1
    for g in ("SG", "G1", "GI", "G2", "GII", "G3", "GIII"):
        if g in t:
            info["grade"] = {"GI": "G1", "GII": "G2", "GIII": "G3"}.get(g, g)
            break
    return info


def fetch_day(date, out_dir, sites=None, log=print):
    import requests

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {}
    for jcd, (venue, page) in (sites or SITES).items():
        url = page.format(date=date)
        try:
            r = requests.get(url, headers=UA, timeout=30)
            html = r.content.decode(r.apparent_encoding or "utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            log(f"{jcd} {venue}: 一覧ページを読めない {type(e).__name__}")
            time.sleep(WAIT)
            continue
        time.sleep(WAIT)
        links = find_links(html, url, date) if r.status_code == 200 else []
        if not links:
            log(f"{jcd} {venue}: {date} の出走表PDFなし（{r.status_code}）")
            continue
        files = []
        for i, u in enumerate(links, start=1):
            try:
                pr = requests.get(quote(u, safe=":/?=&%._-~"), headers=UA, timeout=90)
                if pr.status_code == 200 and pr.content[:4] == b"%PDF":
                    f = out / f"{jcd}_{date}_v{i}.pdf"
                    f.write_bytes(pr.content)
                    files.append(str(f))
                else:
                    log(f"{jcd} {venue}: 取れない {pr.status_code} {u}")
            except Exception as e:  # noqa: BLE001
                log(f"{jcd} {venue}: 取れない {type(e).__name__} {u}")
            time.sleep(WAIT)
        info = {}
        for f in files:
            info.update({k: v for k, v in meet_info(f).items() if k not in info})
        result[jcd] = {"venue": venue, "pdfs": files, **info}
        log(f"{jcd} {venue}: {len(files)}ファイル {info}")
    (out / "fetched.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


if __name__ == "__main__":
    fetch_day(sys.argv[1], sys.argv[2])
