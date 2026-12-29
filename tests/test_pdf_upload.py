"""出走表のアップロードから予想（pdf_upload_predict）の、手で打ったレースの読み方とレース番号の付け方。"""
import pdf_generic
import pdf_upload_predict as u


def test_parse_extra_forms():
    got = u.parse_extra("11 22:20 4335 4610 4379 4520 4277 4072\n１２Ｒ　２２：４５　5010 4894 4515 4666 5223 4201\n"
                        "だめな行\n3 9:05 4335 4610 4379 4520 4277")
    assert got == [{"race_no": 11, "deadline": "22:20", "ids": ["4335", "4610", "4379", "4520", "4277", "4072"]},
                   {"race_no": 12, "deadline": "22:45", "ids": ["5010", "4894", "4515", "4666", "5223", "4201"]}]


def test_merge_prefers_manual():
    read = [{"race_no": 1, "deadline": "10:00", "ids": list("abcdef")},
            {"race_no": 2, "deadline": "10:30", "ids": list("ghijkl")}]
    got = u.merge_races(read, [{"race_no": 2, "deadline": "10:31", "ids": list("mnopqr")},
                               {"race_no": 5, "deadline": "12:00", "ids": list("stuvwx")}])
    assert [r["race_no"] for r in got] == [1, 2, 5]
    assert got[1]["deadline"] == "10:31" and got[1]["manual"]
    assert u.warnings_for(got)[0].startswith("読めたのが 3 レース")
    assert "3R・4R" in u.warnings_for(got)[1]


def test_number_races_every_other():
    # 1つおきにしか読めなかった（間隔が約55分）ときも、番号を2ずつ飛ばす
    races = [{"deadline": d, "ids": []} for d in ("18:08", "19:03", "19:56", "20:59")]
    assert [r["race_no"] for r in pdf_generic.number_races(races)] == [1, 3, 5, 7]
    full = [{"deadline": d, "ids": []} for d in ("17:41", "18:08", "18:34", "19:03", "20:25")]
    assert [r["race_no"] for r in pdf_generic.number_races(full)] == [1, 2, 3, 4, 7]


def test_exhibition_time_is_not_deadline():
    # 「スタート展示予定 11:40」は締切ではない（1Rの締切は「締切予定 12:02」）
    ws = [{"text": "スタート展示予定", "x0": 72, "top": 145}, {"text": "11:40", "x0": 148, "top": 143},
          {"text": "住之江締切予定", "x0": 72, "top": 154}, {"text": "12:02", "x0": 148, "top": 154}]
    assert [t for _, t in pdf_generic._times(ws)] == ["12:02"]


def test_detect_meet_from_file_name():
    import datetime

    got = pdf_generic.detect_meet([], ["202612290402(クイーンズクライマックス)第4日.pdf"], today=datetime.date(2026, 12, 29))
    assert got == {"date": "20261229", "day_no": 4, "grade": "G1"}
    # 古い日付は使わない
    assert "date" not in pdf_generic.detect_meet([], ["20261101.pdf"], today=datetime.date(2026, 12, 29))
