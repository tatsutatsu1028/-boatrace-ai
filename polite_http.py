"""
公式サイトへ負荷をかけないための共通HTTP取得。

- リクエストの開始間隔を、全スレッド合計で MIN_INTERVAL 秒以上あける
  （既定 3.4秒 = 毎秒0.3リクエスト以下。1.5秒以上の条件も満たす）
- 応答待ちの間に次のリクエストを始められるよう、数本までの並列は許すが、
  開始間隔の制限は全体で共有するので、並列数を増やしても速度は上がらない
- 公式サイトのメンテナンス時間（毎日 4:00〜4:30 JST）は待機する
"""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

import official_switch

JST = timezone(timedelta(hours=9))
UA = {
    "User-Agent": "Mozilla/5.0 (compatible; BoatraceAIMobile/2.5; personal-analysis-tool; history-collector)"
}

# 毎秒0.3リクエスト以下 → 開始間隔 1/0.3 = 3.33秒。余裕をみて3.4秒。
# 環境変数で変えられるが、0.3リクエスト/秒を超える値（3.34秒未満）は受け付けない。
MAX_RATE = 0.3
MIN_INTERVAL = float(os.environ.get("POLITE_MIN_INTERVAL", "3.4"))
assert MIN_INTERVAL >= 1 / MAX_RATE and MIN_INTERVAL >= 1.5, "取得間隔の下限（3.34秒）を下回っています"

_lock = threading.Lock()
_last_start = None
_count = 0


def request_count():
    return _count


def now_jst():
    return datetime.now(JST)


def in_maintenance(t=None):
    t = t or now_jst()
    return t.hour == 4 and t.minute < 32   # 4:00〜4:30 + 余裕2分


def _wait_turn():
    """前のリクエストの「実際の開始」から MIN_INTERVAL 経つまで待ってから返す。

    待機はロックの中で順番に行い、次の基準は実際に出発した時刻にする。
    こうするとスレッドの起床が遅れても次との間隔が縮まず、並列数に関係なく
    開始間隔は必ず MIN_INTERVAL 以上になる（= 毎秒 MAX_RATE 以下）。
    """
    global _last_start, _count
    while in_maintenance():
        time.sleep(30)
    with _lock:
        if _last_start is not None:
            while True:
                wait = _last_start + MIN_INTERVAL - time.monotonic()
                if wait <= 0:
                    break
                time.sleep(wait)
        _last_start = time.monotonic()
        _count += 1


def get(url, timeout=30, binary=False):
    """1回だけ取得する（再試行は呼び出し側で判断）。"""
    official_switch.check(url)
    _wait_turn()
    r = requests.get(url, headers=UA, timeout=timeout)
    if not binary:
        r.encoding = "utf-8"   # boatrace.jp はUTF-8固定（判定処理は遅いので省く）
    return r


def post(url, data, timeout=30, referer=None):
    """1回だけ POST する（get と同じ間隔の制限。ページ自身が POST で読み込むものだけに使う）。"""
    official_switch.check(url)
    _wait_turn()
    headers = dict(UA)
    if referer:
        headers["Referer"] = referer
    return requests.post(url, data=data, headers=headers, timeout=timeout)


def deadline_from_stop_at(stop_at, max_hours_ahead=10):
    """'03:50' のようなJST時刻 → time.time() 基準の締切。

    起動が遅れて停止時刻を過ぎてから始まった場合、翌日の同時刻まで
    走り続けないよう、max_hours_ahead より先になる場合は「もう過ぎた」扱い
    （= 今すぐ終了）にする。
    """
    import time as _time
    if not stop_at:
        return None
    hh, mm = map(int, stop_at.split(":"))
    now = now_jst()
    stop = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if stop <= now:
        stop += timedelta(days=1)
    ahead = (stop - now).total_seconds()
    if ahead > max_hours_ahead * 3600:
        return _time.time()
    return _time.time() + ahead
