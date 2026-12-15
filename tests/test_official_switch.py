"""公式サイトへのアクセスを止めている間は、通信せずに接続エラーとして扱う（official_switch）。"""
import pytest
import requests

import official_switch


def test_blocks_official_by_default(monkeypatch):
    monkeypatch.delenv("BOATRACE_OFFICIAL_ACCESS", raising=False)
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("通信した")))
    import official_fetcher
    import today_schedule_fetcher

    with pytest.raises(requests.exceptions.ConnectionError):
        official_switch.check("https://www.boatrace.jp/owpc/pc/race/index")
    with pytest.raises(official_switch.OfficialAccessOff):
        official_fetcher._get("racelist", "20261208", "19", 1)
    with pytest.raises(official_switch.OfficialAccessOff):
        today_schedule_fetcher._get("20261208")
    official_switch.check("https://www.boatrace-shimonoseki.jp/x.pdf")  # 会場サイトは止めない


def test_on_allows(monkeypatch):
    monkeypatch.setenv("BOATRACE_OFFICIAL_ACCESS", "on")
    official_switch.check("https://www1.mbrace.or.jp/od2/K/dindex.html")
