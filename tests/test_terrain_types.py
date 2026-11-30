"""Terrain types: settings with a type file over it, and the change of type in the live app."""

from __future__ import annotations

import numpy as np
import pytest

from battlesight import terrain as ter
from battlesight.app import main
from battlesight.config import DEFAULT_CONFIG, DEFAULT_TERRAIN_ROOT, BoardConfig, default_terrain, remember_terrain, terrain_types
from battlesight.live import TypeSwitch

from .conftest import make_config, render_board
from .test_live import make_session, settled

SQUAD_GAMES = DEFAULT_TERRAIN_ROOT / "gallowdark" / "maps" / "squad-games-1.toml"
WTC_ITD_1 = DEFAULT_TERRAIN_ROOT / "wtc-itd" / "maps" / "wtc-itd-1.toml"


def test_each_type_of_the_repo_loads():
    assert terrain_types() == {"gallowdark": "Gallowdark", "tomb-world": "Tomb World", "wtc-itd": "WTC ITD"}
    for type_id, name in terrain_types().items():
        cfg = BoardConfig.load(DEFAULT_CONFIG, type_id)
        assert (cfg.type_id, cfg.name, cfg.terrain_objective_mm) == (type_id, name, 40.0)


def write_types(tmp_path, extra=""):
    (tmp_path / "settings.toml").write_text('default_terrain = "one"\n[tags]\nids = [0, 1, 2, 3]\nsize_mm = 40.0\n[bases]\nmin_contrast = 12.0\n')
    for type_id, width in (("one", 600), ("two", 500)):
        (tmp_path / type_id).mkdir()
        (tmp_path / type_id / "terrain.toml").write_text(f'[board]\nname = "{type_id}"\nwidth_mm = {width}\nheight_mm = 400\n' + (extra if type_id == "two" else ""))
    return tmp_path / "settings.toml"


def test_type_file_is_laid_over_the_settings(tmp_path):
    settings = write_types(tmp_path, "[bases]\nmin_contrast = 7.0\n")
    one, two = BoardConfig.load(settings, terrain_root=tmp_path), BoardConfig.load(settings, "two", tmp_path)
    assert (one.type_id, one.width_mm, one.bases_min_contrast) == ("one", 600.0, 12.0)
    assert (two.type_id, two.width_mm, two.bases_min_contrast) == ("two", 500.0, 7.0)


def test_the_last_choice_is_the_default_type(tmp_path):
    settings = write_types(tmp_path)
    remember_terrain(settings, "two")
    assert default_terrain(settings, tmp_path) == "two"
    remember_terrain(settings, "gone")
    assert default_terrain(settings, tmp_path) == "one"


@pytest.mark.parametrize("extra, message", [("[bases]\nmin_contrats = 7.0\n", "unknown keys min_contrats"), ("[basis]\nx = 1\n", "unknown table"), ("[terrain]\nwall_keys = { A = true }\n", "wall_keys")])
def test_a_spelling_error_is_reported(tmp_path, extra, message):
    settings = write_types(tmp_path, extra)
    with pytest.raises(ValueError, match=message):
        BoardConfig.load(settings, "two", tmp_path)


def test_gallowdark_map_has_the_sizes_of_the_type():
    cfg = BoardConfig.load(DEFAULT_CONFIG, "gallowdark")
    tmap = ter.load_map(SQUAD_GAMES, cfg)
    shapes = ter.shapes(tmap, cfg)

    def sizes(kind):
        return {tuple(sorted((round(float(w), 1), round(float(h), 1)))) for w, h in (s.points.max(axis=0) - s.points.min(axis=0) for s in shapes if s.kind == kind)}

    assert sizes("pillar") == {(25.0, 25.0)} and sizes("wall_end") == {(12.5, 25.0)}
    assert sizes("hatchway") == sizes("breach") == {(5.0, 31.0)}
    assert [w.key for w in tmap.walls if w.opening == "breach"] == ["C1"]
    with pytest.raises(ter.MapError, match="wall label"):
        ter.load_map(SQUAD_GAMES, BoardConfig.load(DEFAULT_CONFIG, "tomb-world"))  # no C walls there


def test_map_command_takes_the_type_from_the_folder(tmp_path):
    assert main(["map", str(SQUAD_GAMES), "--out", str(tmp_path)]) == 0
    assert (tmp_path / "squad-games-1.png").exists()


def test_map_command_with_a_missing_settings_file_gives_exit_2(tmp_path):
    assert main(["map", str(SQUAD_GAMES), "--config", str(tmp_path / "none.toml")]) == 2


def two_type_session(tmp_path):
    """A session with the types "One" and "Two" (a smaller board), and what it remembered."""
    cfgs = {"one": make_config(name="One", type_id="one"), "two": make_config(name="Two", type_id="two", width_mm=500.0)}
    for type_id, cfg in cfgs.items():
        maps = tmp_path / "terrain" / type_id / "maps"
        maps.mkdir(parents=True)
        (maps / "a.toml").write_text(f'schema = 1\nname = "Map of {type_id}"\nterrain = "{cfg.name}"\n')
    kept: list[str] = []
    switch = TypeSwitch(cfgs.__getitem__, lambda type_id: tmp_path / "ref" / type_id / "empty.png", kept.append)
    frame, _ = render_board(cfgs["one"])
    return make_session(tmp_path, cfgs["one"], frame, switch=switch), frame, kept


def test_a_change_of_type_loads_its_config(tmp_path):
    session, frame, kept = two_type_session(tmp_path)
    settled(session, frame)
    session.dispatch("map.layout", name="Map of one")
    session.wounds["x"] = 1
    session.dispatch("map.terrain_type", name="Two")
    state = session.state()
    assert (state["terrain_type"], state["map_layout"], state["map_layouts"]) == ("Two", None, ["Map of two"])
    assert session.cfg.width_mm == session.pipe.cfg.width_mm == session.win.cfg.width_mm == 500.0
    assert session.reference_path == tmp_path / "ref" / "two" / "empty.png" and kept == ["two"]
    assert session.wounds == {"x": 1}
    assert session.step(frame).image is not None


def test_a_change_of_type_that_loses_positions_needs_a_second_choice(tmp_path):
    session, _, _ = two_type_session(tmp_path)
    session.positions["team/op#1"] = (1.0, 2.0)
    session._set_terrain_type("Two")
    assert session.cfg.name == "One" and session.state()["terrain_pending"] == "Two"
    session._set_terrain_type("Two")
    assert session.cfg.name == "Two" and session.positions == {} and session.state()["terrain_pending"] is None


def test_a_change_of_type_that_loses_named_bases_needs_a_second_choice(tmp_path):
    session, _, _ = two_type_session(tmp_path)
    session.last_positions["team/op"] = ((1.0, 2.0), 32.0)  # a named base, no copies
    session._set_terrain_type("Two")
    assert session.cfg.name == "One" and session.state()["terrain_pending"] == "Two"
    session._set_terrain_type("Two")
    assert session.cfg.name == "Two" and session.last_positions == {}


def test_a_saved_state_brings_its_terrain_type(tmp_path):
    session, _, _ = two_type_session(tmp_path)
    session.dispatch("map.terrain_type", name="Two")
    session.dispatch("map.layout", name="Map of two")
    session.dispatch("state.save")
    folder = next(p for p in (tmp_path / "saves").iterdir() if not p.name.startswith("autosave"))
    session.dispatch("map.terrain_type", name="One")
    assert session.load_state(folder)
    assert (session.cfg.name, session.state()["map_layout"]) == ("Two", "Map of two")


# --- WTC ITD: heavy standalone terrain, stubs, pillar splits, top pipes ------------------


def wtc_cfg():
    return BoardConfig.load(DEFAULT_CONFIG, "wtc-itd")


def wtc_parse(text: str):
    import tomllib

    return ter.parse_map(tomllib.loads('schema = 1\nname = "T"\nterrain = "WTC ITD"\n' + text), wtc_cfg())


def box(shape):
    return np.round(np.r_[shape.points.min(axis=0), shape.points.max(axis=0)], 3)


def test_wtc_itd_map_loads_with_its_items():
    cfg = wtc_cfg()
    tmap = ter.load_map(WTC_ITD_1, cfg)
    assert (len(tmap.walls), len(tmap.pillars), len(tmap.objectives), len(tmap.heavy), len(tmap.light)) == (15, 23, 3, 2, 2)
    assert {w.opening for w in tmap.walls} == {"none", "hatchway"}
    assert [(s.key, s.heavy) for s in tmap.stubs] == [("C2", False), ("pipe", False)]
    assert len(tmap.splits) == 16 and {line for _, line in tmap.splits} == {"/", "\\"}
    kinds = {s.kind for s in ter.shapes(tmap, cfg)}
    assert {"heavy", "heavy_key", "light_stub", "pillar_split"} <= kinds


def test_stub_starts_at_the_pillar_face_with_its_own_thickness():
    cfg = wtc_cfg()
    x, y = cfg.grid_lines_mm()[0][3], cfg.grid_lines_mm()[1][3]
    shapes = ter.shapes(wtc_parse('pillars = [[3, 3]]\n[[stub]]\nkey = "C4"\nat = [3, 3]\ndir = "up"\n[[stub]]\nkey = "C2"\nat = [3, 3]\ndir = "right"\n'), cfg)
    heavy, light = [s for s in shapes if s.kind == "stub"], [s for s in shapes if s.kind == "light_stub"]
    assert np.allclose(box(heavy[0]), [x - 6.0, y - 12.5 - 39.0, x + 6.0, y - 12.5])  # C4: 39 x 12 mm
    assert np.allclose(box(light[0]), [x + 12.5, y - 5.0, x + 12.5 + 32.0, y + 5.0])  # C2: 32 x 10 mm
    assert [s.name for s in shapes if s.kind == "wall_key"] == ["C4", "C2"]


def test_heavy_terrain_is_a_box_of_its_size():
    cfg = wtc_cfg()
    x, y = cfg.grid_lines_mm()[0][3], cfg.grid_lines_mm()[1][2]
    shapes = ter.shapes(wtc_parse('[[heavy]]\nkey = "C1"\nat = [3, 2]\nlong = "y"\n'), cfg)
    assert np.allclose(box(shapes[0]), [x - 17.5, y - 37.0, x + 17.5, y + 37.0]) and shapes[0].kind == "heavy"
    assert [(s.kind, s.name) for s in shapes[1:]] == [("heavy_key", "C1")]


def test_pillar_split_and_top_pipe_lines():
    cfg = wtc_cfg()
    xs, ys = cfg.grid_lines_mm()
    tmap = wtc_parse("pillars = [[1, 1], [2, 1]]\nsplit_slash = [[1, 1]]\nsplit_backslash = [[2, 1]]\n[[top_pipe]]\nfrom = [1, 1]\nto = [2, 1]\n")
    shapes = ter.shapes(tmap, cfg)
    slash, back = [s.points for s in shapes if s.kind == "pillar_split"]
    assert np.allclose(slash, [[xs[1] - 12.5, ys[1] + 12.5], [xs[1] + 12.5, ys[1] - 12.5]])  # "/": bottom left to top right
    assert np.allclose(back, [[xs[2] - 12.5, ys[1] - 12.5], [xs[2] + 12.5, ys[1] + 12.5]])
    assert np.allclose([s.points for s in shapes if s.kind == "top_pipe"][0], [[xs[1], ys[1]], [xs[2], ys[1]]])


@pytest.mark.parametrize(
    "text, message",
    [
        ('[[heavy]]\nkey = "C9"\nat = [3, 3]', "heavy terrain label"),
        ('[[heavy]]\nkey = "C1"\nat = [0, 3]', "over the board edge"),
        ('pillars = [[3, 3]]\n[[stub]]\nkey = "C9"\nat = [3, 3]\ndir = "up"', "stub label"),
        ('pillars = [[3, 3]]\n[[stub]]\nkey = "C2"\nat = [3, 3]\ndir = "north"', "dir must be"),
        ('[[stub]]\nkey = "C2"\nat = [3, 3]\ndir = "up"', "starts at a pillar"),
        ('pillars = [[3, 3], [4, 3]]\n[[wall]]\nkey = "B1"\nfrom = [3, 3]\nto = [4, 3]\n[[stub]]\nkey = "C2"\nat = [3, 3]\ndir = "right"', "wall B1 goes right"),
        ('pillars = [[3, 3]]\n[[stub]]\nkey = "C2"\nat = [3, 3]\ndir = "up"\n[[stub]]\nkey = "C3"\nat = [3, 3]\ndir = "up"', "two stubs"),
        ('pillars = [[0, 3]]\n[[stub]]\nkey = "pipe"\nat = [0, 3]\ndir = "left"', "over the board edge"),
        ("split_slash = [[3, 3]]", "no pillar"),
        ("pillars = [[3, 3]]\nsplit_slash = [[3, 3]]\nsplit_backslash = [[3, 3]]", "has a split already"),
        ("pillars = [[3, 3], [4, 4]]\n[[top_pipe]]\nfrom = [3, 3]\nto = [4, 4]", "horizontal or vertical"),
        ("pillars = [[3, 3]]\n[[top_pipe]]\nfrom = [3, 3]\nto = [4, 3]", "no pillar at"),
    ],
)
def test_wtc_itd_errors(text, message):
    with pytest.raises(ter.MapError, match=message):
        wtc_parse(text + "\n")


def test_stubs_and_heavy_terrain_block_a_move_and_a_shot_but_not_a_measurement():
    from battlesight import walls

    cfg = wtc_cfg()
    tmap = wtc_parse('pillars = [[3, 3]]\n[[stub]]\nkey = "C4"\nat = [3, 3]\ndir = "up"\n[[stub]]\nkey = "C2"\nat = [3, 3]\ndir = "right"\n[[heavy]]\nkey = "C1"\nat = [5, 2]\n')
    shapes = ter.shapes(tmap, cfg)
    measure, move, shot = (len(walls.obstacles(shapes, also=k)) for k in ((), walls.BLOCK_KINDS, walls.HEAVY_KINDS))
    assert (measure, move, shot) == (1, 4, 3)  # the pillar; + 2 stubs and C1; + the heavy stub and C1


def test_wtc_itd_session_gives_heavy_rects_and_cover_outlines(tmp_path):
    cfg = wtc_cfg()
    frame, _ = render_board(cfg)
    session = make_session(tmp_path, cfg, frame, terrain_root=DEFAULT_TERRAIN_ROOT)
    session.dispatch("map.layout", name="WTC ITD 1")
    assert session.map_layout == "WTC ITD 1"
    from battlesight import walls

    assert len(session._heavy_rects()) == len(walls.obstacles(session._shapes_now())) + 2  # the two C1
    assert len(session._cover_outlines()) == 2 + 2  # two L1, then C2 and the pipe
