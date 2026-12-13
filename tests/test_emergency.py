"""Emergency announcement: the core (checks, state, sounds, player hold, output player). No window, no network."""

import os
import wave

import pytest

from tplay import emergency as em


def alert(**changes):
    value = {"v": 1, "id": "ea_8f3k2m9q4x7c1v5b", "kind": "fire", "title": "FIRE – EVACUATE NOW",
             "text": "Leave the building by the nearest exit. Do not use the lifts.", "text2": "", "test": False,
             "at": "2026-12-14T09:02:11Z", "by": "Somchai K. (Security)", "origin": "web",
             "business": "Riverside Grand", "players": ["j3k9abc", "lb72xyz"], "seq": 17}
    value.update(changes)
    return value


# ---- what arrives is checked -------------------------------------------------------------------------------------------

def test_the_alert_of_the_design_is_accepted_as_it_is():
    clean = em.clean_alert(alert())
    assert clean["id"] == "ea_8f3k2m9q4x7c1v5b" and clean["kind"] == "fire" and clean["seq"] == 17
    assert clean["players"] == ["j3k9abc", "lb72xyz"] and clean["at"] == "2026-12-14T09:02:11Z"
    with_zone = em.clean_alert(alert(source_zone={"zone_id": "abc123def456", "port": 47812, "computer": "FRONTDESK-PC"}))
    assert with_zone["source_zone"]["port"] == 47812
    assert em.clean_alert(alert(at="2026-12-14T09:02:11.123Z"))["at"] == "2026-12-14T09:02:11Z"      # what JavaScript writes


@pytest.mark.parametrize("change", [
    {"id": "bad"}, {"id": "ea_short"}, {"id": "ea_" + "x" * 40}, {"id": None}, {"id": "ea_8f3k2m9q4x7c1v5b\n"},
    {"kind": "nuclear"}, {"kind": "all_clear"}, {"kind": None},
    {"title": "T" * 61}, {"text": "x" * 281}, {"text2": "y" * 281}, {"by": "b" * 81}, {"text": 5},
    {"test": "yes"}, {"v": 2}, {"at": "yesterday"}, {"players": "all"}, {"players": ["a b"]},
    {"seq": -1}, {"seq": True}, {"source_zone": {"zone_id": "x", "port": 80}},
])
def test_a_bad_alert_is_refused(change):
    with pytest.raises(ValueError):
        em.clean_alert(alert(**change))


def test_text_is_one_line_without_control_characters_and_defaults_are_filled():
    clean = em.clean_alert(alert(title="  Fire\n\texit \x07now‮ ", text="line one\r\nline two", text2=""))
    assert clean["title"] == "Fire exit now" and clean["text"] == "line one line two"
    blank = em.clean_alert(alert(title="", text=""))
    assert blank["title"] == "FIRE – EVACUATE NOW" and "nearest exit" in blank["text"]
    custom = em.clean_alert(alert(kind="custom", title="", text=""))
    assert custom["title"] == "ATTENTION"
    assert em.clean_alert(alert(origin="something new"))["origin"] == "web"          # a label never hides an alert
    assert em.clean_alert({k: v for k, v in alert().items() if k not in ("players", "seq")})["players"] == []


def test_an_all_clear_is_checked_too():
    clear = em.clean_clear({"v": 1, "ids": ["ea_8f3k2m9q4x7c1v5b"], "at": "2026-12-14T09:40:00Z", "by": "Anna (Duty manager)",
                            "text": "All clear. You may return to the building.", "false_alarm": False, "test": False})
    assert clear["ids"] == ["ea_8f3k2m9q4x7c1v5b"] and not clear["false_alarm"]
    for bad in ({"ids": []}, {"ids": ["nope"]}, {"ids": "ea_8f3k2m9q4x7c1v5b"}, {"ids": ["ea_8f3k2m9q4x7c1v5b"], "false_alarm": 1},
                {"ids": ["ea_8f3k2m9q4x7c1v5b"] * 51}, {"ids": ["ea_8f3k2m9q4x7c1v5b"], "text": "x" * 281}, "x"):
        with pytest.raises(ValueError):
            em.clean_clear(bad)
    assert em.clean_clear({"ids": ["ea_8f3k2m9q4x7c1v5b"]})["text"] == em.ALL_CLEAR["default_text"]


def test_every_colour_has_enough_contrast_with_white_text():
    for kind, data in list(em.KINDS.items()) + [("all_clear", em.ALL_CLEAR)]:
        assert em.contrast(em.TEXT_COLOUR, data["colour"]) >= 7.0, kind
    assert em.contrast("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert len({d["icon"] for d in em.KINDS.values()}) == 4                  # colour is never the only signal


# ---- the state -----------------------------------------------------------------------------------------------------------

class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def state_at(tmp_path, clock=None):
    return em.EmergencyState(str(tmp_path / "emergency"), clock=clock or Clock())


def test_priorities_and_the_newest_wins(tmp_path):
    state = state_at(tmp_path)
    assert state.current() is None and state.active() == []
    assert state.start(alert(id="ea_weather00001", kind="weather"), "talio")
    assert state.start(alert(id="ea_custom0000001", kind="custom"), "lan")
    assert state.current()["kind"] == "weather"                              # weather 2 > custom 1
    assert state.start(alert(id="ea_shelter000001", kind="shelter"), "talio")
    assert state.start(alert(id="ea_fire00000001", kind="fire"), "local")
    assert [a["kind"] for a in state.active()] == ["fire", "shelter", "weather", "custom"]
    assert state.start(alert(id="ea_fire00000002", kind="fire", title="FIRE 2"), "lan")
    assert state.current()["id"] == "ea_fire00000002"                        # same priority: the newest


def test_a_test_is_refused_while_a_real_alert_is_active_and_a_real_one_ends_tests(tmp_path):
    state = state_at(tmp_path)
    assert state.start(alert(id="ea_drill0000001", kind="fire", test=True), "local")
    assert state.start(alert(id="ea_drill0000002", kind="weather", test=True), "local")
    assert state.current()["id"] == "ea_drill0000002"                        # tests are all 0: the newest shows
    assert state.start(alert(id="ea_real00000001", kind="custom"), "talio")
    assert [a["id"] for a in state.active()] == ["ea_real00000001"]          # the drills ended
    assert sorted(a["id"] for a in state.replaced) == ["ea_drill0000001", "ea_drill0000002"]
    assert state.remembered("ea_drill0000001")
    assert not state.start(alert(id="ea_drill0000003", test=True), "local") and state.last_reason == "test"
    assert not state.start(alert(id="ea_drill0000001", test=True), "local")  # and the ended drill never comes back


def test_a_test_is_the_lowest_priority(tmp_path):
    state = state_at(tmp_path)
    state.start(alert(id="ea_drill0000001", kind="fire", test=True), "local")
    assert em.priority(state.current()) == 0 and em.priority(alert(kind="custom")) == 1


def test_an_ended_or_cleared_alert_is_remembered_for_24_hours_and_never_restarts(tmp_path):
    clock = Clock()
    state = state_at(tmp_path, clock)
    state.start(alert(), "talio")
    assert not state.start(alert(), "talio") and state.last_reason == "known"
    cleared = state.clear(["ea_8f3k2m9q4x7c1v5b", "ea_neverseen0001"], {"by": "Anna"})
    assert [a["id"] for a in cleared] == ["ea_8f3k2m9q4x7c1v5b"] and state.active() == []
    assert not state.start(alert(), "talio") and state.last_reason == "ended"
    assert not state.start(alert(id="ea_neverseen0001"), "lan")              # cleared before it arrived: stays out
    clock.now += 24 * 3600 + 5
    assert not state.remembered("ea_8f3k2m9q4x7c1v5b")
    state.start(alert(id="ea_other0000001"), "local")
    state.end_here("ea_other0000001")
    assert state.ended_here() == ["ea_other0000001"] and state.remembered("ea_other0000001")


def test_the_state_survives_a_restart_and_old_lan_alerts_are_dropped(tmp_path):
    clock = Clock()
    log = []
    first = em.EmergencyState(str(tmp_path / "e"), clock=clock)
    first.set_player("j3k9abc")
    first.start(alert(), "talio")
    first.start(alert(id="ea_lan000000001", kind="shelter", players=[]), "lan")
    first.start(alert(id="ea_gone00000001", kind="weather"), "talio")
    first.clear(["ea_gone00000001"])
    again = em.EmergencyState(str(tmp_path / "e"), clock=clock, log=log.append)
    assert {a["id"] for a in again.active()} == {"ea_8f3k2m9q4x7c1v5b", "ea_lan000000001"}
    assert again.player == "j3k9abc" and again.remembered("ea_gone00000001")
    assert {a["source"] for a in again.active()} == {"talio", "lan"}
    clock.now += 25 * 3600
    later = em.EmergencyState(str(tmp_path / "e"), clock=clock, log=log.append)
    assert [a["id"] for a in later.active()] == ["ea_8f3k2m9q4x7c1v5b"]     # Talio's stays until Talio says otherwise
    assert any("more than 24 hours" in line for line in log)


def test_a_damaged_state_file_does_not_stop_anything(tmp_path):
    folder = tmp_path / "e"
    folder.mkdir()
    (folder / "state.json").write_text("{not json")
    assert em.EmergencyState(str(folder)).active() == []
    (folder / "state.json").write_text('{"active": [{"alert": {"id": "x"}, "since_ts": 1, "source": "lan"}, 5]}')
    assert em.EmergencyState(str(folder)).active() == []


@pytest.mark.skipif(os.name == "nt", reason="file modes on Linux and macOS")
def test_the_state_file_is_private(tmp_path):
    state = state_at(tmp_path)
    state.start(alert(), "talio")
    assert os.stat(state.path).st_mode & 0o077 == 0


def test_status_alerts_have_the_shape_of_the_design(tmp_path):
    state = state_at(tmp_path)
    state.start(alert(), "talio")
    state.set_state("ea_8f3k2m9q4x7c1v5b", "playing")
    item = state.status_alerts({"ok": 2, "failed": ["HDMI 2: device lost"]}, screens=2)[0]
    assert item["state"] == "playing" and item["outputs_ok"] == 2 and item["screens"] == 2
    assert item["outputs_failed"] == ["HDMI 2: device lost"] and item["source"] == "talio"
    assert {"id", "kind", "test", "since"} <= set(item)


def test_zones_on_one_computer_share_their_alerts_in_files(tmp_path):
    clock = Clock()
    base = str(tmp_path)
    a = dict(em.clean_alert(alert(id="ea_aaaaaaaa0001", kind="weather")), since="2026-12-14T09:00:00Z", source="talio")
    b = dict(em.clean_alert(alert(id="ea_bbbbbbbb0001", kind="fire")), since="2026-12-14T09:01:00Z", source="lan")
    em.write_active(base, "Lobby", [a], clock)
    em.write_active(base, "Spa", [b, dict(a)], clock)
    assert [x["id"] for x in em.read_active(base, clock)] == ["ea_bbbbbbbb0001", "ea_aaaaaaaa0001"]
    clock.now += em.ACTIVE_STALE_S + 1                                      # a zone that stopped renewing its file
    assert em.read_active(base, clock) == []
    em.write_active(base, "Spa", [], clock)
    assert not os.path.exists(em.active_file(base, "Spa"))
    assert em.claim_relay(base, "ea_aaaaaaaa0001") and not em.claim_relay(base, "ea_aaaaaaaa0001")


# ---- sounds --------------------------------------------------------------------------------------------------------------

def test_the_chimes_are_valid_wav_files_of_the_planned_length(tmp_path):
    chime = em.make_tone(str(tmp_path / "chime.wav"), "fire")
    with wave.open(chime) as f:
        assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (1, 2, 44100)
        assert f.getnframes() / 44100 == pytest.approx(2.8, abs=0.01)           # 0.4 + 0.4 + 2.0 s
        data = f.readframes(f.getnframes())
    import struct
    samples = struct.unpack("<%dh" % (len(data) // 2), data)
    assert max(samples) <= 16400 and max(samples) > 16000                       # -6 dBFS
    assert samples[0] == 0 and abs(samples[int(44100 * 0.8) + 100]) == 0         # starts and ends quietly, 2 s of silence
    clear = em.make_tone(str(tmp_path / "clear.wav"), "all_clear")
    with wave.open(clear) as f:
        assert f.getnframes() / 44100 == pytest.approx(0.8, abs=0.01)


def test_a_recording_is_used_only_when_it_is_valid_and_inside_the_folder(tmp_path):
    folder = tmp_path / "emergency"
    path, how = em.sound_for("fire", str(tmp_path))
    assert how == "tone" and path.endswith(".wav") and os.path.isfile(path)
    wav = em.make_tone(str(tmp_path / "x.wav"), "fire")
    with open(wav, "rb") as f:
        data = f.read()
    name = em.store_sound(data, str(folder), "fire", "wav", "local")
    assert name.startswith("fire-local-") and name.endswith(".wav")
    assert em.sound_for("fire", str(tmp_path), {"fire": name}) == (str(folder / name), "ready")
    assert em.sound_state("fire", str(tmp_path), {"fire": name}) == "ready"
    assert em.sound_state("fire", str(tmp_path), {}, busy=("fire",)) == "downloading"
    assert em.sound_state("weather", str(tmp_path), {}) == "tone"
    assert em.sound_state("weather", str(tmp_path), {}, errors={"weather": "not an audio file"}).startswith("error")
    (folder / "fake.mp3").write_bytes(b"this is text, not audio" * 10)
    assert em.sound_for("fire", str(tmp_path), {"fire": "fake.mp3"})[1] == "tone"       # not usable: the chime stays
    assert em.sound_state("fire", str(tmp_path), {"fire": "fake.mp3"}).startswith("error")
    assert em.sound_for("fire", str(tmp_path), {"fire": "../x.wav"})[1] == "tone"       # no way out of the folder
    with pytest.raises(ValueError):
        em.store_sound(b"plain text" * 20, str(folder), "fire", "mp3")
    with pytest.raises(ValueError):
        em.store_sound(b"ID3" + b"\0" * 100, str(folder), "nope", "mp3")


def test_the_magic_bytes_must_fit_the_extension():
    ok = em.sound_magic_ok
    assert ok(b"ID3\x04" + b"\0" * 12, "mp3") and ok(b"\xff\xfb\x90\x00" + b"\0" * 12, "mp3")
    assert ok(b"RIFF\0\0\0\0WAVEfmt ", "wav") and not ok(b"RIFF\0\0\0\0AVI LIST", "wav")
    assert ok(b"OggS" + b"\0" * 12, "ogg") and ok(b"OggS" + b"\0" * 12, "opus")
    assert ok(b"fLaC" + b"\0" * 12, "flac") and ok(b"\0\0\0\x20ftypM4A " + b"\0" * 4, "m4a")
    assert not ok(b"fLaC" + b"\0" * 12, "mp3") and not ok(b"MZ" + b"\0" * 14, "mp3") and not ok(b"x" * 16, "exe")


def test_a_recording_can_be_copied_in_from_anywhere_on_this_computer(tmp_path):
    source = em.make_tone(str(tmp_path / "usb" / "siren.wav"), "fire")
    name = em.import_sound(source, str(tmp_path / "zone"), "shelter")
    assert os.path.isfile(tmp_path / "zone" / "emergency" / name) and name.startswith("shelter-local-")
    (tmp_path / "notes.txt").write_text("hi")
    with pytest.raises(ValueError):
        em.import_sound(str(tmp_path / "notes.txt"), str(tmp_path / "zone"), "fire")
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not audio at all" * 20)
    with pytest.raises(ValueError):
        em.import_sound(str(bad), str(tmp_path / "zone"), "fire")


def test_emergency_file_ok_allows_only_audio_files_inside_the_folder(tmp_path):
    from tplay.sources import emergency_file_ok
    folder = tmp_path / "emergency"
    folder.mkdir()
    good = folder / "fire-1.wav"
    good.write_bytes(b"x")
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"x")
    (folder / "doc.txt").write_text("x")
    assert emergency_file_ok(str(good), str(folder))
    assert not emergency_file_ok(str(outside), str(folder))
    assert not emergency_file_ok(str(folder / "doc.txt"), str(folder))
    assert not emergency_file_ok(str(folder / "missing.wav"), str(folder))
    assert not emergency_file_ok(str(folder / ".." / "outside.wav"), str(folder))
    assert not emergency_file_ok("http://example.com/a.wav", str(folder))
    assert not emergency_file_ok("\\\\host\\share\\a.wav", str(folder))
    assert not emergency_file_ok("", str(folder)) and not emergency_file_ok(str(good), "")
    sub = folder / "sub"
    sub.mkdir()
    (sub / "a.wav").write_bytes(b"x")
    assert not emergency_file_ok(str(sub / "a.wav"), str(folder))              # only the folder itself
    if os.name != "nt":
        link = folder / "link.wav"
        link.symlink_to(outside)
        assert not emergency_file_ok(str(link), str(folder))                   # no link out of the folder


def test_a_link_for_a_sound_goes_through_the_source_policy(tmp_path):
    from tplay.sources import SourcePolicy
    policy = SourcePolicy()
    for bad in ("file:///etc/passwd", "ftp://example.com/a.mp3", "http://127.0.0.1/a.mp3", "http://localhost/a.mp3",
                "https://192.168.1.5/a.mp3", "//host/share/a.mp3", "https://example.com/a.exe", "rtp://239.1.1.1:5000/a.mp3"):
        with pytest.raises(ValueError):
            em.fetch_sound(bad, str(tmp_path / "e"), "fire", policy)


# ---- the player hold and the output player ---------------------------------------------------------------------------

def test_the_hold_makes_play_resume_and_announce_return_false_on_the_fake_player():
    from test_ui import FakePlayer
    player = FakePlayer()
    assert player.play("a.mp3")
    player.set_emergency_hold(True)
    assert not player.is_playing() and not player.play("b.mp3") and not player.announce("x.mp3") and not player.resume()
    player.set_emergency_hold(False)
    assert player.play("b.mp3")                       # nothing started by itself, but it may be started now


def test_the_hold_on_the_real_player_without_a_media_engine(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setattr("tplay.player.QtMultimedia", None)
    from tplay.player import Player
    player = Player()
    assert not player.available
    player.set_emergency_hold(True)
    assert player.emergency_held() and not player.play("a.mp3") and not player.announce("a.mp3") and not player.resume()
    player.set_emergency_hold(False)
    assert not player.emergency_held()


def test_the_hold_on_the_real_player_stops_everything(qapp_for_player, tmp_path):
    from tplay.player import Player
    player = Player()
    if not player.available:
        pytest.skip("no media engine")
    player.set_emergency_hold(True)
    assert not player.play(str(tmp_path / "a.wav")) and not player.announce(str(tmp_path / "a.wav"))
    assert not player.is_playing() and not player.announcing() and player._duck == 1.0
    assert not player._fade_timer.isActive() and not player._announce_timer.isActive()
    player.set_emergency_hold(False)
    assert not player.is_playing()                    # taking the hold off starts nothing


@pytest.fixture(scope="module")
def qapp_for_player():
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FakeDeck:
    made = []

    def __init__(self, device, name):
        self.device, self.name, self.error, self.started, self.stopped = device, name, "", None, False
        FakeDeck.made.append(self)

    def start(self, path, volume, loop, gap_ms):
        self.started = (path, volume, loop, gap_ms)
        if "HDMI" in self.name:
            self.error = "device lost"

    def stop(self):
        self.stopped = True


def emergency_folder(tmp_path):
    folder = tmp_path / "emergency"
    return str(folder), em.make_tone(str(folder / "chime.wav"), "fire")


def test_the_output_player_plays_on_every_distinct_output_and_reports_a_failing_one(tmp_path):
    from tplay.player import EmergencyPlayer
    FakeDeck.made = []
    folder, chime = emergency_folder(tmp_path)
    outputs = [("a1", "Speakers", None), ("b2", "HDMI 2", None), ("a1", "Speakers again", None), ("c3", "Dummy Output", None),
               ("d4", "USB headset", None)]
    player = EmergencyPlayer("all", folder=folder, lister=lambda: outputs, deck_factory=FakeDeck)
    assert player.play_loop(chime, 85, gap_ms=1000)
    assert sorted(d.name for d in FakeDeck.made) == ["HDMI 2", "Speakers", "USB headset"]       # no duplicate, no dummy
    assert all(d.started == (chime, 85, True, 1000) for d in FakeDeck.made)
    report = player.report()
    assert report["ok"] == 2 and report["failed"] == ["HDMI 2: device lost"]
    player.stop()
    assert all(d.stopped for d in FakeDeck.made) and player.report()["ok"] == 0


def test_the_output_player_can_be_limited_and_falls_back_to_the_default_output(tmp_path):
    from tplay.player import EmergencyPlayer
    FakeDeck.made = []
    folder, chime = emergency_folder(tmp_path)
    outputs = [("a1", "Speakers", None), ("b2", "HDMI 2", None)]
    only = EmergencyPlayer(["b2"], folder=folder, lister=lambda: outputs, deck_factory=FakeDeck)
    only.play_once(chime, 70)
    assert [d.name for d in FakeDeck.made] == ["HDMI 2"] and FakeDeck.made[0].started[2] is False
    FakeDeck.made = []
    zone = EmergencyPlayer("zone", ids=("zz",), folder=folder, lister=lambda: outputs, deck_factory=FakeDeck)
    zone.play_once(chime, 70)                                           # that output is not there: the default one plays
    assert [d.name for d in FakeDeck.made] == ["default output"]
    FakeDeck.made = []
    empty = EmergencyPlayer("all", folder=folder, lister=lambda: [], deck_factory=FakeDeck)
    empty.play_once(chime, 70)
    assert [d.name for d in FakeDeck.made] == ["default output"]


def test_a_new_output_joins_in_during_an_emergency(tmp_path):
    from tplay.player import EmergencyPlayer
    FakeDeck.made = []
    folder, chime = emergency_folder(tmp_path)
    outputs = [("a1", "Speakers", None)]
    player = EmergencyPlayer("all", folder=folder, lister=lambda: outputs, deck_factory=FakeDeck)
    player.outputs_changed()                                          # nothing plays: nothing starts
    assert FakeDeck.made == []
    player.play_loop(chime, 85)
    outputs.append(("e5", "Bluetooth speaker", None))
    player.outputs_changed()
    assert sorted(d.name for d in FakeDeck.made) == ["Bluetooth speaker", "Speakers"]


def test_the_output_player_plays_only_files_of_the_emergency_folder(tmp_path):
    from tplay.player import EmergencyPlayer
    FakeDeck.made = []
    folder, chime = emergency_folder(tmp_path)
    outside = em.make_tone(str(tmp_path / "outside.wav"), "fire")
    player = EmergencyPlayer("all", folder=folder, lister=lambda: [("a1", "Speakers", None)], deck_factory=FakeDeck)
    assert not player.play_loop(outside, 85) and FakeDeck.made == []
    assert "not a file in the emergency folder" in player.report()["failed"][0]
    assert not EmergencyPlayer("all", folder="", lister=lambda: [], deck_factory=FakeDeck).play_once(chime, 50)
    failing = EmergencyPlayer("all", folder=folder, lister=lambda: [("a1", "Speakers", None)],
                              deck_factory=lambda device, name: (_ for _ in ()).throw(RuntimeError("no device")))
    assert failing.play_once(chime, 50) and failing.report() == {"ok": 0, "failed": ["Speakers: no device"]}


def test_the_new_settings_have_safe_defaults_and_secrets_are_not_exported():
    from tplay.settings import DEFAULTS, NEVER_IMPORTED, NOT_EXPORTED, Settings
    assert DEFAULTS["emergency_on"] is True and DEFAULTS["emergency_volume"] == 85
    assert DEFAULTS["emergency_outputs"] == "all" and DEFAULTS["emergency_hold_ms"] == 2000
    assert DEFAULTS["emergency_udp_port"] == 47801 and DEFAULTS["emergency_send_pin"] == "auto"
    for key in ("emergency_pin", "emergency_inputs", "emergency_trigger_keys"):
        assert key in NOT_EXPORTED and key in NEVER_IMPORTED
    assert "emergency_on" in NEVER_IMPORTED
