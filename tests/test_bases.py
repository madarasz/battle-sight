"""Priority 3: bases. Circle fit of known diameters, with and without an
empty-board reference. Synthetic boards from tests/conftest.py."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from battlesight import circles
from battlesight.app import main
from battlesight.config import BoardConfig
from battlesight.pipeline import BASES_MARGIN_MM, Pipeline, analyze, bases_image

from .conftest import Base, make_config, mild_perspective, render_board

from battlesight.pipeline import BasesSearch  # noqa: E402

CENTER_TOL_MM = 0.5  # synthetic images: exact rims, so much tighter than the 2 mm done test


def top_down(cfg: BoardConfig, **kw) -> np.ndarray:
    """Synthetic board drawn straight at the bases scale and border, so
    find_circles can run on it without the corners and rectify stages."""
    p, m, border = cfg.bases_px_per_mm, BASES_MARGIN_MM, 80.0
    img, _ = render_board(cfg, px_per_mm=p, border_mm=border, **kw)
    k = int(round((border - m) * p))  # crop the table border down to the bases margin
    w, h = (int(round((v + 2 * m) * p)) for v in (cfg.width_mm, cfg.height_mm))
    return img[k : k + h, k : k + w]


def params(cfg: BoardConfig) -> circles.CircleParams:
    return circles.CircleParams.from_config(cfg, BASES_MARGIN_MM)


def match(found, base: Base, tol: float = CENTER_TOL_MM):
    """The found circle nearest to `base`, when it is within tol mm."""
    if not found:
        return None
    c = min(found, key=lambda c: np.linalg.norm(c.center_mm - base.center_mm))
    return c if np.linalg.norm(c.center_mm - base.center_mm) <= tol else None


@pytest.fixture
def cfg() -> BoardConfig:
    return make_config(width_mm=400.0, height_mm=300.0)


@pytest.mark.parametrize("d", [25.0, 28.0, 32.0, 40.0, 50.0])
def test_each_size_found_with_center_and_class(cfg, d):
    base = Base((150.3, 120.7), d)
    found = circles.find_circles(top_down(cfg, bases=(base,)), params(cfg))
    assert len(found) == 1
    c = found[0]
    assert np.linalg.norm(c.center_mm - base.center_mm) < CENTER_TOL_MM
    assert c.diameter_mm == d
    assert abs(c.fit_diameter_mm - d) < 1.0
    assert c.coverage > 0.9


def test_neighbour_sizes_told_apart(cfg):
    bases = (Base((80, 80), 25), Base((150, 80), 28), Base((220, 80), 32))
    found = circles.find_circles(top_down(cfg, bases=bases), params(cfg))
    assert len(found) == 3
    for b in bases:
        c = match(found, b)
        assert c is not None and c.diameter_mm == b.diameter_mm


def test_model_over_part_of_the_rim(cfg):
    """A model hides 40 % of the rim (144 deg). The visible rim is enough."""
    base = Base((200, 150), 32, model_deg=30, model_span_deg=144)
    found = circles.find_circles(top_down(cfg, bases=(base,)), params(cfg))
    c = match(found, base)
    assert c is not None and c.diameter_mm == 32
    assert 0.5 <= c.coverage < 0.7


def test_rim_mostly_hidden_not_reported(cfg):
    """Less visible rim than `bases.min_coverage`: no guess."""
    base = Base((200, 150), 32, model_deg=0, model_span_deg=220)
    assert circles.find_circles(top_down(cfg, bases=(base,)), params(cfg)) == []


def test_touching_bases_both_found(cfg):
    bases = (Base((150, 150), 40), Base((190, 150), 40), Base((170, 184.7), 40))
    found = circles.find_circles(top_down(cfg, bases=bases), params(cfg))
    assert len(found) == 3
    assert all(match(found, b) is not None for b in bases)


def test_base_against_a_wall(cfg):
    """A wall touches the base. The wall is no base, the base is still found."""
    base = Base((200, 150), 40)
    walls = (((222.0, 60.0), (230.0, 240.0)), ((40.0, 40.0), (360.0, 46.0)))
    found = circles.find_circles(top_down(cfg, bases=(base,), walls=walls), params(cfg))
    assert len(found) == 1 and match(found, base) is not None


def test_light_tokens_and_other_sizes_rejected(cfg):
    """A light 40 mm token (no dark rim) and a dark 60 mm disc (no base size)."""
    discs = (((100.0, 100.0), 40.0, 200), ((260.0, 160.0), 60.0, 15))
    assert circles.find_circles(top_down(cfg, discs=discs), params(cfg)) == []


def test_printed_grid_gives_no_bases(cfg):
    from .conftest import tomb_world_grid

    g = tomb_world_grid()
    assert circles.find_circles(top_down(g, print_grid=True), params(g)) == []


def test_reference_removes_static_circles(cfg):
    """A dark 40 mm print on the board looks like a base in one frame. The
    empty-board reference has it too, so reference mode ignores it."""
    static = (((100.0, 100.0), 40.0, 15),)
    walls = (((40.0, 200.0), (360.0, 206.0)),)
    base = Base((250, 120), 32, model_deg=200, model_span_deg=90)
    ref = top_down(cfg, discs=static, walls=walls)
    img = top_down(cfg, discs=static, walls=walls, bases=(base,))

    single = circles.find_circles(img, params(cfg))
    assert len(single) == 2

    fg = circles.foreground_mask(img, ref, cfg.bases_diff_threshold)
    found = circles.find_circles(img, params(cfg), foreground=fg)
    assert len(found) == 1 and match(found, base) is not None


def test_foreground_mask_ignores_noise(cfg):
    ref = top_down(cfg)
    rng = np.random.default_rng(1)
    noisy = np.clip(ref.astype(np.int16) + rng.normal(0, 4, ref.shape), 0, 255).astype(np.uint8)
    assert circles.foreground_mask(noisy, ref).mean() < 0.001


def test_region_limits_centres(cfg):
    base = Base((200, 150), 32)
    img = top_down(cfg, bases=(base,))
    region = np.zeros(img.shape[:2], bool)
    region[:, : img.shape[1] // 4] = True  # left quarter only, base not in it
    assert circles.find_circles(img, params(cfg), region=region) == []


# --- pipeline stage -------------------------------------------------------------


def camera_view(cfg: BoardConfig, **kw):
    """Board in a camera-like view: 2 px per mm, mild perspective."""
    img, mm2px = render_board(cfg, **kw)
    h, w = img.shape[:2]
    Hp = mild_perspective(w, h)
    img, mm2px = render_board(cfg, H=Hp, **kw)
    return img, mm2px


def test_bases_stage_single_frame(cfg):
    bases = (Base((120.0, 100.0), 32, model_deg=90, model_span_deg=100), Base((280.0, 200.0), 40))
    img, mm2px = camera_view(cfg, bases=bases)
    r = analyze(img, cfg)
    assert r.ok, r.summary()
    d = r.stages["bases"].data
    assert d["mode"] == "single_frame" and d["changed_fraction"] is None
    assert len(d["bases"]) == 2
    for b in bases:
        got = min(d["bases"], key=lambda g: np.linalg.norm(np.subtract(g["center_mm"], b.center_mm)))
        assert np.linalg.norm(np.subtract(got["center_mm"], b.center_mm)) < 1.0
        assert got["diameter_mm"] == b.diameter_mm
        assert np.linalg.norm(np.subtract(got["center_px"], mm2px(b.center_mm))) < 2.0
    assert "2 bases" in r.stages["bases"].message
    json.dumps(r.to_dict())


def test_bases_stage_with_reference(cfg):
    static = (((100.0, 220.0), 40.0, 15),)
    base = Base((250.0, 120.0), 28)
    empty, _ = camera_view(cfg, discs=static)
    img, _ = camera_view(cfg, discs=static, bases=(base,))
    pipe = Pipeline(cfg, reference=empty)
    assert pipe.has_reference
    r = pipe.analyze(img)
    d = r.stages["bases"].data
    assert d["mode"] == "reference" and 0 < d["changed_fraction"] < 0.05
    assert [b["diameter_mm"] for b in d["bases"]] == [28.0]
    pipe.clear_reference()
    assert len(pipe.analyze(img).stages["bases"].data["bases"]) == 2


def test_bad_reference_rejected(cfg):
    with pytest.raises(ValueError, match="reference"):
        Pipeline(cfg, reference=np.full((300, 300, 3), 160, np.uint8))


def test_bases_stage_no_bases_is_ok(cfg):
    img, _ = camera_view(cfg)
    r = analyze(img, cfg)
    assert r.ok and r.stages["bases"].data["bases"] == []


def test_bases_image_scale(cfg):
    img, _ = render_board(cfg)
    r = analyze(img, cfg, until="rectify")
    b = bases_image(img, r.scratch["view"], cfg)
    p = cfg.bases_px_per_mm
    assert b.shape[:2] == (round((cfg.height_mm + 2 * BASES_MARGIN_MM) * p), round((cfg.width_mm + 2 * BASES_MARGIN_MM) * p))


def test_cli_image_reference(tmp_path, capsys):
    toml = tmp_path / "board.toml"
    toml.write_text('[board]\nwidth_mm = 400.0\nheight_mm = 300.0\n[tags]\nids = [0, 1, 2, 3]\nsize_mm = 40.0\nmargin_mm = 5.0\n')
    cfg = BoardConfig.load(toml)
    static = (((100.0, 220.0), 40.0, 15),)
    empty, _ = camera_view(cfg, discs=static)
    img, _ = camera_view(cfg, discs=static, bases=(Base((250.0, 120.0), 28),))
    cv2.imwrite(str(tmp_path / "empty.png"), empty)
    cv2.imwrite(str(tmp_path / "game.png"), img)
    out = tmp_path / "out"
    args = ["image-pipeline", str(tmp_path / "game.png"), "--config", str(toml), "--json", "-", "-q", "--out", str(out)]
    assert main(args + ["--reference", str(tmp_path / "empty.png")]) == 0
    report = json.loads(capsys.readouterr().out)
    d = report["images"][0]["stages"]["bases"]["data"]
    assert d["mode"] == "reference" and len(d["bases"]) == 1
    assert report["reference"] == str(tmp_path / "empty.png")
    assert (out / "game.bases.jpg").is_file()

    assert main(args) == 0  # no reference: the static print is found too
    assert len(json.loads(capsys.readouterr().out)["images"][0]["stages"]["bases"]["data"]["bases"]) == 2

    assert main(args + ["--reference", str(tmp_path / "missing.png")]) == 2
    cv2.imwrite(str(tmp_path / "blank.png"), np.full((300, 300, 3), 160, np.uint8))
    assert main(args + ["--reference", str(tmp_path / "blank.png")]) == 2


def test_config_bases_table(tmp_path: Path):
    p = tmp_path / "b.toml"
    head = "[board]\nwidth_mm=1\nheight_mm=1\n[tags]\nids=[0,1,2,3]\nsize_mm=40\n"
    p.write_text(head + "[bases]\ndiameters_mm=[50, 25]\nmin_coverage=0.4\n")
    cfg = BoardConfig.load(p)
    assert cfg.bases_diameters_mm == (25.0, 50.0) and cfg.bases_min_coverage == 0.4
    p.write_text(head + "[bases]\ndiameters_mm=[]\n")
    with pytest.raises(ValueError):
        BoardConfig.load(p)


def test_search_area_keeps_bases_inside_only():
    cfg = make_config()
    a, b = (150.0, 150.0), (420.0, 500.0)
    img, mm2px = render_board(cfg, px_per_mm=2.0, bases=(Base(a, 40.0), Base(b, 40.0)))
    x0, y0 = (mm2px((a[0] - 60, a[1] - 60))).astype(int)
    x1, y1 = (mm2px((a[0] + 60, a[1] + 60))).astype(int)
    r = Pipeline(cfg, "bases").analyze(img, search=BasesSearch(area_px=(int(x0), int(y0), int(x1), int(y1))))
    assert r.ok and len(r.scratch["bases"]) == 1
    assert np.linalg.norm(r.scratch["bases"][0].center_mm - a) < CENTER_TOL_MM


def test_relaxed_search_finds_a_mostly_hidden_rim():
    cfg = make_config()
    c = (300.0, 300.0)
    img, _ = render_board(cfg, px_per_mm=2.0, bases=(Base(c, 40.0, model_deg=0.0, model_span_deg=225.0),))
    pipe = Pipeline(cfg, "bases")
    assert not pipe.analyze(img, search=BasesSearch(diameters_mm=(40.0,))).scratch["bases"]
    found = pipe.analyze(img, search=BasesSearch(diameters_mm=(40.0,), relaxed=True)).scratch["bases"]
    assert 1 <= len(found) <= cfg.bases_relaxed_max_found
    assert min(np.linalg.norm(f.center_mm - c) for f in found) < 2.0


def test_default_search_does_not_use_relaxed_values():
    cfg = make_config()
    img, _ = render_board(cfg, px_per_mm=2.0, bases=(Base((300.0, 300.0), 40.0),))
    plain = Pipeline(cfg, "bases").analyze(img)
    assert len(plain.scratch["bases"]) == 1 and plain.scratch["bases_search"] is None


# --- known base sizes (roster) ------------------------------------------------


def test_roster_drops_sizes_that_no_team_has():
    cfg = make_config()
    a, b = Base((200.0, 200.0), 40.0), Base((450.0, 400.0), 50.0)
    img, _ = render_board(cfg, px_per_mm=2.0, bases=(a, b))
    assert len(Pipeline(cfg, "bases").analyze(img).scratch["bases"]) == 2
    r = Pipeline(cfg, "bases", roster=(32.0, 40.0)).analyze(img)
    found = r.scratch["bases"]
    assert [c.diameter_mm for c in found] == [40.0] and match(found, a, 1.0) is not None
    assert r.stages["bases"].data["diameters_mm"] == [32.0, 40.0]


def test_roster_tells_its_sizes_apart():
    cfg = make_config()
    bases = (Base((200.0, 200.0), 32.0), Base((450.0, 400.0), 40.0))
    img, _ = render_board(cfg, px_per_mm=2.0, bases=bases)
    found = Pipeline(cfg, "bases", roster=(32.0, 40.0)).analyze(img).scratch["bases"]
    assert len(found) == 2
    for b in bases:
        c = match(found, b, 1.0)
        assert c is not None and c.diameter_mm == b.diameter_mm


def test_roster_with_reference_finds_a_half_hidden_rim():
    """Rim visible on 45 % of the circle: under min_coverage (0.5), over
    reference_min_coverage (0.4). Only the known sizes plus the reference
    may use the lower limit."""
    cfg = make_config()
    base = Base((300.0, 300.0), 40.0, model_deg=0.0, model_span_deg=198.0)
    img, _ = render_board(cfg, px_per_mm=2.0, bases=(base,))
    empty, _ = render_board(cfg, px_per_mm=2.0)
    assert not Pipeline(cfg, "bases", reference=empty).analyze(img).scratch["bases"]  # sizes not known
    assert not Pipeline(cfg, "bases", roster=(32.0, 40.0)).analyze(img).scratch["bases"]  # no reference
    found = Pipeline(cfg, "bases", reference=empty, roster=(32.0, 40.0)).analyze(img).scratch["bases"]
    assert len(found) == 1 and match(found, base, 2.0) is not None and found[0].diameter_mm == 40.0


def test_set_roster_none_gives_all_sizes_again():
    cfg = make_config()
    img, _ = render_board(cfg, px_per_mm=2.0, bases=(Base((300.0, 300.0), 50.0),))
    pipe = Pipeline(cfg, "bases", roster=(32.0,))
    assert not pipe.analyze(img).scratch["bases"]
    pipe.set_roster(None)
    assert len(pipe.analyze(img).scratch["bases"]) == 1


# --- tokens ("Locate token") -----------------------------------------------------


@pytest.mark.parametrize("gray", [220, 110, 20], ids=["light", "a_bit_lighter", "dark"])
def test_token_found_near_the_click_with_any_face(gray):
    """A 20 mm token with a face lighter or darker than the board (70) on a printed grid."""
    from battlesight.pipeline import find_token_near

    from .conftest import tomb_world_grid

    g = tomb_world_grid()
    img = top_down(g, print_grid=True, discs=(((200.0, 300.0), 20.0, gray),))
    for at in ((200.0, 300.0), (207.0, 294.0), (191.0, 305.0)):
        c = find_token_near(img, g, at)
        assert c is not None and np.linalg.norm(c.center_mm - (200.0, 300.0)) < CENTER_TOL_MM and c.diameter_mm == 20.0
    assert find_token_near(img, g, (200.0, 330.0)) is None  # the click is more than tokens.search_mm away
    assert find_token_near(img, g, (120.0, 120.0)) is None  # empty printed board


def test_token_with_a_thin_dark_ring_around_a_light_face():
    """The step from the white face to the ring is stronger than the outline: the fit keeps the outline."""
    from battlesight.pipeline import find_token_near

    from .conftest import tomb_world_grid

    g = tomb_world_grid()
    img = top_down(g, print_grid=True, discs=(((200.0, 300.0), 20.0, 20), ((200.0, 300.0), 17.0, 240)))
    c = find_token_near(img, g, (204.0, 302.0))
    assert c is not None and np.linalg.norm(c.center_mm - (200.0, 300.0)) < CENTER_TOL_MM


def test_token_search_skips_other_sizes_and_known_circles():
    from battlesight.pipeline import find_token_near

    from .conftest import tomb_world_grid

    g = tomb_world_grid()
    img = top_down(g, discs=(((200.0, 300.0), 40.0, 200), ((400.0, 300.0), 20.0, 200)), bases=(Base((300.0, 300.0), 32.0),))
    assert find_token_near(img, g, (200.0, 300.0)) is None  # a 40 mm marker is no token
    assert find_token_near(img, g, (300.0, 300.0)) is None  # a base
    assert find_token_near(img, g, (400.0, 300.0)) is not None
    assert find_token_near(img, g, (400.0, 300.0), others=[((400.0, 300.0), 20.0)]) is None  # known already


def test_token_reference_first_searches_the_changed_area():
    """A static printed disc of token size is on the empty board too: with the
    reference the new token near it wins; without a token the search falls back."""
    from battlesight.pipeline import find_token_near

    from .conftest import tomb_world_grid

    g = tomb_world_grid()
    printed = ((200.0, 300.0), 20.0, 200)
    empty = top_down(g, discs=(printed,))
    game = top_down(g, discs=(printed, ((216.0, 300.0), 20.0, 150)))
    c = find_token_near(game, g, (208.0, 300.0), reference=empty)
    assert c is not None and np.linalg.norm(c.center_mm - (216.0, 300.0)) < CENTER_TOL_MM
    assert find_token_near(game, g, (208.0, 300.0)) is not None  # without the reference: one of the two
    assert find_token_near(empty, g, (200.0, 300.0), reference=empty) is not None  # nothing changed: the search without the reference


def test_config_tokens_table(tmp_path: Path):
    src = Path("data/settings.toml").read_text()
    cfg = BoardConfig.load()
    assert cfg.tokens_diameter_mm == 20.0 and cfg.tokens_search_mm > 0 and "[tokens]" in src
    bad = tmp_path / "s.toml"
    bad.write_text(src.replace("[tokens]\n", "[tokens]\nsize_mm = 3\n"))
    with pytest.raises(ValueError, match="tokens"):
        BoardConfig.load(bad)


def test_longest_arc_wraps_around_the_circle():
    ray = np.zeros(circles.N_RAYS, bool)
    assert circles._longest_arc(ray) == 0.0 and circles._longest_arc(~ray) == 1.0
    ray[:10] = ray[-20:] = True  # one arc across ray 0
    ray[50:52] = True
    assert circles._longest_arc(ray) == 30 / circles.N_RAYS
    ray[:] = False
    ray[::2] = True  # every second ray: board print, no long arc
    assert circles._longest_arc(ray) == 1 / circles.N_RAYS


# --- reference fixes: tolerance, alignment, light, stale check --------------------


def _shift(img: np.ndarray, dx_px: float, dy_px: float) -> np.ndarray:
    m = np.float32([[1, 0, dx_px], [0, 1, dy_px]])
    return cv2.warpAffine(img, m, (img.shape[1], img.shape[0]), borderMode=cv2.BORDER_REPLICATE)


def _busy_reference(cfg):
    walls = (((40.0, 200.0), (360.0, 206.0)), ((200.0, 20.0), (206.0, 180.0)))
    return top_down(cfg, discs=(((100.0, 100.0), 40.0, 15),), walls=walls, print_grid=True)


def test_foreground_tolerance_ignores_a_small_shift(cfg):
    ref = _busy_reference(cfg)
    img = _shift(ref, 3, 0)  # 0.75 mm off
    assert circles.foreground_mask(img, ref).mean() > 0.002
    assert circles.foreground_mask(img, ref, tolerance_px=4).mean() < 0.0005


def test_align_reference_finds_the_move(cfg):
    ref = _busy_reference(cfg)
    p = cfg.bases_px_per_mm
    img = _shift(ref, 1.5 * p, -1.0 * p)
    out, al = circles.align_reference(img, ref, p, 8.0)
    assert al.ok and abs(al.dx_mm - 1.5) < 0.2 and abs(al.dy_mm + 1.0) < 0.2
    assert circles.foreground_mask(img, out).mean() < circles.foreground_mask(img, ref).mean() / 5
    same, far = circles.align_reference(img, ref, p, 1.0)  # a move over the limit is not used
    assert not far.ok and same is ref


def test_normalize_light_takes_the_light_of_the_frame(cfg):
    ref = _busy_reference(cfg)
    base = Base((300.0, 100.0), 32)
    img = cv2.convertScaleAbs(top_down(cfg, discs=(((100.0, 100.0), 40.0, 15),), walls=(((40.0, 200.0), (360.0, 206.0)), ((200.0, 20.0), (206.0, 180.0))), print_grid=True, bases=(base,)), alpha=1.0, beta=30)
    assert circles.foreground_mask(img, ref).mean() > 0.5
    out, dl = circles.normalize_light(img, ref, cfg.bases_px_per_mm, 100.0)
    assert dl > 15
    fg = circles.foreground_mask(img, out)
    assert fg.mean() < 0.02
    found = circles.find_circles(img, params(cfg), foreground=fg)
    assert match(found, base) is not None  # the operative still counts as changed


def test_bases_stage_aligns_and_falls_back(cfg):
    static = (((100.0, 220.0), 40.0, 15),)
    base = Base((250.0, 120.0), 28)
    empty, _ = camera_view(cfg, discs=static)
    img, _ = camera_view(cfg, discs=static, bases=(base,))
    pipe = Pipeline(cfg, reference=empty)
    pipe.cache["bases_reference"] = _shift(pipe.cache["bases_reference"], 6, 4)  # rectified with old tag places
    d = pipe.analyze(img).stages["bases"].data
    assert d["mode"] == "reference" and d["reference"]["align"]["ok"] and not d["reference"]["fallback"]
    assert [b["diameter_mm"] for b in d["bases"]] == [28.0]

    pipe.set_reference_options(align=False, light=False)
    pipe.cache["bases_reference"] = cv2.convertScaleAbs(pipe.cache["bases_reference"], alpha=1.0, beta=60)  # other light
    r = pipe.analyze(img)
    d = r.stages["bases"].data
    assert d["reference"]["fallback"] and d["mode"] == "single_frame" and r.scratch["reference_used"] is None
    assert any(s.startswith("changed area") for s in d["reference"]["stale"]) and "reference stale" in r.stages["bases"].message


def test_stale_reasons(cfg):
    from battlesight.pipeline import ReferenceInfo, board_light, stale_reasons

    img, _ = camera_view(cfg)
    view = Pipeline(cfg, "rectify").analyze(img).scratch["view"]
    light = board_light(img, view, cfg)
    info = ReferenceInfo((img.shape[1], img.shape[0]), np.asarray(view.camera_mm, float), light)
    assert stale_reasons(info, img, view, cfg) == [] and stale_reasons(None, img, view, cfg) == []
    moved = ReferenceInfo(info.size, info.camera_mm + (0.0, cfg.bases_stale_move_mm + 5.0, 0.0), light)
    assert any(s.startswith("camera moved") for s in stale_reasons(moved, img, view, cfg))
    other = ReferenceInfo((info.size[0] * 2, info.size[1] * 2), info.camera_mm, light + 3 * cfg.bases_stale_light)
    reasons = stale_reasons(other, img, view, cfg)
    assert any(s.startswith("camera size") for s in reasons) and any(s.startswith("light changed") for s in reasons)
