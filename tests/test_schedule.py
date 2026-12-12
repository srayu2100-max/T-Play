import datetime as dt

from tplay import schedule as sc

MON = dt.date(2026, 12, 7)          # a Monday


def at(day_offset, hhmm):
    h, m = map(int, hhmm.split(":"))
    return dt.datetime.combine(MON + dt.timedelta(days=day_offset), dt.time(h, m))


def item(id, start, end, days=(0, 1, 2, 3, 4), kind="playlist", source="Night drive", date="", volume=None):
    return {"id": id, "kind": kind, "source": source, "name": source, "days": list(days), "date": date,
            "start": start, "end": end, "volume": volume, "shuffle": False}


WEEK = [item(1, "07:00", "10:00", source="Morning focus"),
        item(2, "10:00", "17:00", kind="stream", source="https://h.test/lobby"),
        item(3, "17:00", "21:00", source="Night drive"),
        item(4, "18:00", "00:00", days=(5,), source="Saturday night")]
HOURS = {"0": ["07:00", "23:00"], "1": ["07:00", "23:00"], "2": ["07:00", "23:00"], "3": ["07:00", "23:00"],
         "4": ["07:00", "00:00"], "5": ["08:00", "01:00"], "6": None}


def test_what_plays_when():
    assert sc.active_item(at(0, "06:59"), WEEK) is None
    assert sc.active_item(at(0, "07:00"), WEEK)["source"] == "Morning focus"
    assert sc.active_item(at(0, "14:28"), WEEK)["kind"] == "stream"
    assert sc.active_item(at(0, "20:59"), WEEK)["source"] == "Night drive"
    assert sc.active_item(at(0, "21:00"), WEEK) is None
    assert sc.active_item(at(5, "09:00"), WEEK) is None            # Saturday: only the evening item
    assert sc.active_item(at(5, "23:59"), WEEK)["source"] == "Saturday night"
    assert sc.active_item(at(6, "00:00"), WEEK) is None             # "00:00" end = midnight


def test_runs_past_midnight():
    late = [item(1, "22:00", "02:00", days=(4,), source="Friday late")]
    assert sc.active_item(at(4, "23:30"), late)["source"] == "Friday late"
    assert sc.active_item(at(5, "01:59"), late)["source"] == "Friday late"   # Saturday early morning
    assert sc.active_item(at(5, "02:00"), late) is None


def test_overlap_last_added_wins_and_one_off_beats_weekly():
    items = WEEK + [item(9, "12:00", "13:00", source="Lunch")]
    assert sc.active_item(at(0, "12:30"), items)["source"] == "Lunch"
    xmas = item(5, "11:00", "15:00", days=(), date=(MON + dt.timedelta(days=1)).isoformat(), source="Christmas")
    items.append(xmas)
    assert sc.active_item(at(1, "12:30"), items)["source"] == "Christmas"   # one-off wins over newer weekly
    assert sc.active_item(at(0, "12:30"), items)["source"] == "Lunch"       # not on other days
    assert [i["source"] for i in sc.overlaps(item(10, "16:00", "18:00", days=(0,)), WEEK)] == [
        "https://h.test/lobby", "Night drive"]


def test_operating_hours():
    assert sc.is_open(at(0, "07:00"), HOURS) and not sc.is_open(at(0, "23:00"), HOURS)
    assert sc.is_open(at(4, "23:59"), HOURS) and not sc.is_open(at(5, "00:30"), HOURS)   # Friday closes at midnight
    assert sc.is_open(at(6, "00:30"), HOURS)                       # Saturday's hours run to 01:00 on Sunday
    assert not sc.is_open(at(6, "12:00"), HOURS)                   # closed all Sunday
    late = [item(1, "20:00", "23:59", days=(0,))]
    assert sc.active_item(at(0, "22:30"), late, HOURS) is not None
    assert sc.active_item(at(0, "23:30"), late, HOURS) is None     # closed: silent


def test_next_change():
    assert sc.next_change(at(0, "14:28"), WEEK) == at(0, "17:00")
    assert sc.next_change(at(0, "21:30"), WEEK) == at(1, "07:00")
    assert sc.next_change(at(0, "20:00"), [item(1, "20:00", "23:59", days=(0,))], HOURS) == at(0, "23:00")


def test_cleaning_bad_items_and_hours():
    assert sc.clean_item({"kind": "playlist", "source": "x", "start": "25:00", "end": "10:00", "days": [0]}) is None
    assert sc.clean_item({"kind": "video", "source": "x", "start": "07:00", "end": "10:00", "days": [0]}) is None
    assert sc.clean_item(item(1, "07:00", "08:00", days=())) is None          # no day and no date
    assert sc.clean_item(item(1, "07:00", "08:00", volume=300))["volume"] is None
    assert sc.clean_hours({"0": None, "1": ["x", "y"]})["0"] is None and sc.clean_hours({})["3"] == ["07:00", "23:00"]


def test_texts():
    assert sc.days_text(range(7)) == "Every day" and sc.days_text([0, 1, 2, 3, 4]) == "Weekdays"
    assert sc.days_text([5, 6]) == "Weekend" and sc.days_text([0, 1, 2]) == "Mon–Wed"
    assert sc.days_text([0, 3]) == "Mon, Thu" and sc.end_text("00:00") == "24:00"
    assert [i["source"] for i in sc.items_on(0, WEEK)] == ["Morning focus", "https://h.test/lobby", "Night drive"]


def test_announcements_are_due_on_time():
    import datetime as dt
    from tplay import schedule as sc
    items = [{"id": 1, "name": "Happy hour", "source": "/x.mp3", "days": [0], "times": ["17:00", "11:00", "25:00"]},
             {"id": 2, "name": "bad", "source": "", "days": [0], "times": ["10:00"]},
             {"id": 3, "name": "Gala", "source": "/g.mp3", "days": [], "date": "2026-12-08", "times": ["00:00"]}]
    assert [a["id"] for a in sc.clean_announcements(items)] == [1, 3]
    assert sc.clean_announcements(items)[0]["times"] == ["11:00", "17:00"]
    monday = dt.datetime(2026, 12, 7, 16, 59, 55)
    assert [a["name"] for a in sc.due_announcements(monday, monday + dt.timedelta(seconds=10), items)] == ["Happy hour"]
    assert sc.due_announcements(monday + dt.timedelta(seconds=10), monday + dt.timedelta(seconds=20), items) == []
    midnight = dt.datetime(2026, 12, 7, 23, 59, 58)
    assert [a["name"] for a in sc.due_announcements(midnight, midnight + dt.timedelta(seconds=5), items)] == ["Gala"]


def test_a_new_item_starts_in_the_free_time_of_the_day():
    items = [{"id": 1, "kind": "playlist", "source": "Morning", "days": [0], "date": "", "start": "07:00", "end": "11:00"},
             {"id": 2, "kind": "playlist", "source": "Lounge", "days": [0], "date": "", "start": "11:00", "end": "18:00"}]
    hours = {str(d): ["07:00", "23:00"] for d in range(7)}
    assert sc.free_slot(0, items, hours) == ("18:00", "22:00")       # after the last line, up to 4 hours
    assert sc.free_slot(1, items, hours) == ("07:00", "11:00")       # an empty day: from opening time
    full = items + [{"id": 3, "kind": "playlist", "source": "Night", "days": [0], "date": "", "start": "18:00", "end": "23:00"}]
    assert sc.free_slot(0, full, hours) == ("17:00", "21:00")        # nothing free


def test_a_line_outside_the_opening_hours_says_what_really_plays():
    hours = {str(d): ["07:00", "23:00"] for d in range(7)}
    hours["6"] = None
    note = sc.hours_note({"start": "06:00", "end": "11:00", "days": [5, 6], "date": ""}, hours)
    assert "open 07:00-23:00 on Sat: it plays 07:00-11:00 only" in note and "closed on Sun" in note
    assert sc.hours_note({"start": "08:00", "end": "11:00", "days": [0], "date": ""}, hours) == ""
    assert sc.hours_note({"start": "06:00", "end": "11:00", "days": [0], "date": ""}, None) == ""


import pytest


@pytest.mark.parametrize("days", [None, 5, "0,1", [7, -1], {"a": 1}, [True]])
@pytest.mark.parametrize("ident", ["abc", None, 1.5, [1], float("inf")])
@pytest.mark.parametrize("date", ["", "2026-12-24", 5, None])
def test_clean_item_never_raises(days, ident, date):
    odd = {"id": ident, "kind": "playlist", "source": "x", "days": days, "date": date, "start": "09:00", "end": "10:00"}
    result = sc.clean_item(odd)
    assert result is None or isinstance(result, dict)
    if date == "2026-12-24" and result:
        assert result["days"] == [] or all(0 <= d <= 6 for d in result["days"])
    sc.clean_items([odd, None, 5, "x", {"start": 900}])


@pytest.mark.parametrize("start", [None, 900, ["09:00"], "9", "09:00"])
@pytest.mark.parametrize("times", [None, "09:00", [900], ["09:00", None, 5], {"a": 1}])
@pytest.mark.parametrize("days", [None, 5, "0,1", [1]])
def test_clean_announcement_never_raises(start, times, days):
    odd = {"id": "abc", "source": "x.mp3", "days": days, "date": "", "times": times, "start": start}
    result = sc.clean_announcement(odd)
    assert result is None or isinstance(result, dict)


def test_a_one_off_event_with_null_days_is_kept():
    result = sc.clean_item({"id": 3, "kind": "playlist", "source": "x", "days": None, "date": "2026-12-24",
                            "start": "09:00", "end": "10:00"})
    assert result["days"] == [] and result["date"] == "2026-12-24"
    assert sc.active_item(dt.datetime(2026, 12, 24, 9, 30), [result])["source"] == "x"


def test_minutes_rejects_bad_times():
    for good, value in (("07:30", 450), ("7:30", 450), ("00:00", 0), ("23:59", 1439), ("24:00", 1440)):
        assert sc.minutes(good) == value
    for bad in ("07:75", "7:5", "24:01", "25:00", "07:60", "-1:30", "07:30:00", "", "abc", None, 730, "07:3"):
        assert sc.minutes(bad) is None
    assert sc.clean_item({"kind": "playlist", "source": "x", "days": [0], "start": "07:75", "end": "09:00"}) is None
