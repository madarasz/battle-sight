"""Configuration: `data/settings.toml` (general values) with the file of one
terrain type, `data/terrain/<type>/terrain.toml`, laid over it."""

from __future__ import annotations

import dataclasses
import tomllib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "data" / "settings.toml"
DEFAULT_TERRAIN_ROOT = Path(__file__).resolve().parents[2] / "data" / "terrain"
TERRAIN_FILE = "terrain.toml"
LAST_TERRAIN_FILE = "last-terrain"  # next to the settings file: the type of the last choice

CORNER_NAMES = ("top-left", "top-right", "bottom-right", "bottom-left")

# Unit vectors that point from each board corner into the board (x right, y down).
_INWARD = np.array([[1, 1], [-1, 1], [-1, -1], [1, -1]], dtype=np.float64)


@dataclass(frozen=True)
class BoardConfig:
    name: str
    width_mm: float
    height_mm: float
    tag_ids: tuple[int, int, int, int]
    tag_size_mm: float
    tag_margin_mm: float
    drift_tolerance_mm: float
    lost_after_frames: int
    settle_frames: int
    type_id: str = ""  # folder of the terrain type; "" for a settings file that holds all values
    # Play surface height above the table (the tag cards lie on the table).
    thickness_mm: float = 0.0
    # Grid: lines start `grid_margin_mm` in from each edge. With `grid_sections`
    # (nx, ny) the space inside the margin splits into equal sections (Tomb
    # World 7 x 6). Without it, lines repeat every `grid_pitch_mm` (Volkus 1 in).
    grid_margin_mm: float = 0.0
    grid_sections: tuple[int, int] | None = None
    grid_pitch_mm: float = 25.4
    grid_printed: bool = False  # the grid is printed on the board: rectify checks its lines
    # Rectified top-down image.
    rectify_px_per_mm: float = 2.0
    rectify_margin_mm: float = 50.0
    max_reproj_mm: float = 2.5  # rectify fails when the tag corner fit is worse
    # Bases: known diameters at the base bottom, found by a circle fit in a
    # top-down image at `bases_px_per_mm` (see circles.py for the other values).
    bases_diameters_mm: tuple[float, ...] = (25.0, 28.0, 32.0, 40.0, 50.0)
    bases_px_per_mm: float = 4.0
    bases_diameter_tol_mm: float = 3.0
    bases_min_coverage: float = 0.5
    bases_min_contrast: float = 12.0
    bases_rim_ratio: float = 0.75
    bases_diff_threshold: float = 25.0
    bases_min_foreground: float = 0.25
    bases_reference_min_coverage: float = 0.4  # min_coverage with a reference and known team sizes
    bases_align_reference: bool = True  # move the reference onto the frame (live switch)
    bases_normalize_light: bool = True  # give the reference the light of the frame (live switch)
    bases_align_max_mm: float = 8.0  # a larger alignment move is not trusted
    bases_align_tolerance_mm: float = 1.0  # with alignment: a colour within this distance of the reference counts as the same
    bases_light_window_mm: float = 100.0  # window of the local light match
    bases_stale_move_mm: float = 10.0  # camera move since the reference that marks it stale
    bases_stale_light: float = 8.0  # board lightness change (Lab L) that marks it stale
    bases_stale_changed: float = 0.15  # changed part of the board: stale, the bases search runs without the reference
    # Second search of the enroll mode, when the normal search finds no base.
    bases_relaxed_min_coverage: float = 0.3
    bases_relaxed_min_contrast: float = 6.0
    bases_relaxed_rim_ratio: float = 0.9
    bases_relaxed_max_found: int = 5
    # Tokens ("Locate token", live app): round, one size, found near a click,
    # a light or a dark face (`circles.CircleParams.any_polarity`).
    tokens_diameter_mm: float = 20.0
    tokens_search_mm: float = 15.0  # the token centre must lie this near to the click
    tokens_min_coverage: float = 0.5  # part of the token edge that must be visible (a token is flat: little is hidden)
    tokens_min_contrast: float = 12.0  # brightness step (Lab L) from the token edge to the board
    tokens_min_arc: float = 0.3  # longest unbroken part of the token edge (0..1); board print gives short pieces only
    # Operative identity (ident.py): crop around each base, DINOv2 embedding,
    # nearest operatives in the enrolled gallery.
    ident_model: str = "facebook/dinov2-small"
    ident_crop_pad_mm: float = 25.0
    ident_input_px: int = 224
    ident_rotations: int = 8
    ident_top_k: int = 3
    ident_min_score: float = 0.5
    ident_min_margin: float = 0.03
    ident_mask: bool = False
    ident_mask_threshold: float = 25.0
    ident_mask_min_base: float = 0.25
    ident_mask_max_fraction: float = 0.6
    ident_reuse_move_mm: float = 2.0  # "Identify all": a base that moved less than this may keep its last scores
    ident_reuse_crop_diff: float = 0.03  # ... when its crop changed less than this (0..1); 0 = every base is read again
    # Copies of one operative type (live app): pairing of copies to bases by last position.
    copies_swap_margin_mm: float = 25.0  # a swap that costs less than this, with a different state, makes both names unsure
    copies_new_cost_mm: float = 150.0  # pairing cost of a copy without a known position
    # Models of one operative type (counts_as variants, live app).
    models_switch_margin: float = 0.05  # the auto model changes only when the new model's score is this much higher
    # Terrain footprints on the board (terrain.py, map files of the terrain type).
    terrain_wall_keys: tuple[tuple[str, int], ...] = (("A", 2), ("B", 1))  # wall key letter, length in grid sections
    terrain_wall_mm: float = 4.0  # wall thickness
    terrain_pillar_mm: float = 13.0  # pillar square side
    terrain_wall_end_mm: float = 6.5  # half pillar: pillar side across the wall, this along it
    terrain_hatchway_width_mm: float = 31.0  # along the wall
    terrain_hatchway_depth_mm: float = 10.0  # across the wall
    terrain_breach_long_mm: float = 31.0  # breach point width on a 2-grid wall (A1)
    terrain_breach_short_mm: float = 31.0  # breach point width on a 1-grid wall (B2)
    terrain_objective_mm: float = 40.0  # objective marker diameter
    terrain_objective_range_mm: float = 25.4  # dashed circle this far from the marker edge
    terrain_breach_walls: tuple[str, ...] = ("A1", "B2")  # walls with a breach point; the other walls have hatchways
    terrain_no_middle_pillar: tuple[str, ...] = ("A2",)  # A walls with no pillar at the middle
    terrain_teleporter_mm: float = 60.0  # teleporter pad diameter
    # Light terrain on the board (live app): search for each piece around its place on the layout card.
    light_margin_mm: float = 20.0  # the footprint of a piece is in its rectangle on the layout card, plus this on each side
    light_min_score: float = 0.47  # a piece with an outline score under this is not found (`lightfit.locate`)
    light_min_margin: float = 0.05  # "Locate terrain": the best piece must be this much above the next one
    # Light terrain on the layout cards: (key, long side, short side, corner cut), all mm.
    # The footprint of the card symbol; the real pieces have more detailed outlines.
    terrain_light_mm: tuple[tuple[str, float, float, float], ...] = ()
    # Heavy standalone terrain on the layout cards (WTC ITD C1): as light_mm. It blocks
    # movement and makes a target obscured; a measurement goes through it.
    terrain_heavy_mm: tuple[tuple[str, float, float, float], ...] = ()
    # Stubs: wall parts out of a pillar face: (key, length from the pillar face, thickness) in mm.
    # They block movement; a measurement goes through them.
    terrain_stub_mm: tuple[tuple[str, float, float], ...] = ()
    terrain_heavy_stubs: tuple[str, ...] = ()  # stubs that are heavy (cover and obscured); the others are light (cover only)

    @classmethod
    def load(cls, path: str | Path = DEFAULT_CONFIG, terrain: str | None = None, terrain_root: str | Path = DEFAULT_TERRAIN_ROOT) -> BoardConfig:
        """The settings file `path` with the file of terrain type `terrain`
        laid over it, key by key in each table. Without `terrain`, a file with a
        [board] table holds all values; else the last chosen type is used."""
        raw = _read_toml(path)
        type_id = ""
        if terrain is not None or "board" not in raw:
            type_id = terrain or default_terrain(path, terrain_root)
            file = Path(terrain_root) / type_id / TERRAIN_FILE
            if not file.is_file():
                raise ValueError(f"unknown terrain type {type_id!r}: no {file}")
            for name, value in _read_toml(file).items():
                raw[name] = {**raw.get(name, {}), **value} if isinstance(value, dict) else value
        raw.pop("default_terrain", None)
        _check_keys(raw, cls)
        board, tags, drift = raw["board"], raw["tags"], raw.get("drift", {})
        grid, rect, bases = raw.get("grid", {}), raw.get("rectify", {}), raw.get("bases", {})
        ident, terrain, copies = raw.get("ident", {}), raw.get("terrain", {}), raw.get("copies", {})
        light, models, tokens = raw.get("light", {}), raw.get("models", {}), raw.get("tokens", {})
        terrain = {**raw.get("markers", {}), **terrain}
        d = {f.name: f.default for f in dataclasses.fields(cls)}  # a key that the file leaves out gets the default above
        sections = grid.get("sections")
        if sections is not None and (len(sections) != 2 or min(sections) < 1):
            raise ValueError("grid.sections must hold two positive counts [nx, ny]")
        diameters = tuple(float(v) for v in bases.get("diameters_mm", d["bases_diameters_mm"]))
        if not diameters or min(diameters) <= 0:
            raise ValueError("bases.diameters_mm must hold positive diameters")
        ids = tuple(int(i) for i in tags["ids"])
        if len(ids) != 4 or len(set(ids)) != 4:
            raise ValueError("tags.ids must hold four distinct tag ids")

        def table(prefix: str, raw_table: dict, skip: tuple[str, ...] = ()) -> dict:
            """Fields `<prefix>_<key>` from the TOML table, with the type of the default."""
            out = {}
            for name, default in d.items():
                key = name[len(prefix) + 1 :]
                if name.startswith(prefix + "_") and name not in skip:
                    out[name] = type(default)(raw_table.get(key, default))
            return out

        return cls(
            name=str(board.get("name", "board")),
            width_mm=float(board["width_mm"]),
            height_mm=float(board["height_mm"]),
            tag_ids=ids,  # type: ignore[arg-type]
            tag_size_mm=float(tags["size_mm"]),
            tag_margin_mm=float(tags.get("margin_mm", 0.0)),
            drift_tolerance_mm=float(drift.get("tolerance_mm", 2.0)),
            lost_after_frames=int(drift.get("lost_after_frames", 3)),
            settle_frames=int(drift.get("settle_frames", 10)),
            thickness_mm=float(board.get("thickness_mm", d["thickness_mm"])),
            grid_margin_mm=float(grid.get("margin_mm", d["grid_margin_mm"])),
            grid_sections=None if sections is None else (int(sections[0]), int(sections[1])),
            grid_pitch_mm=float(grid.get("pitch_mm", d["grid_pitch_mm"])),
            grid_printed=bool(grid.get("printed", d["grid_printed"])),
            max_reproj_mm=float(rect.get("max_reproj_mm", d["max_reproj_mm"])),
            bases_diameters_mm=tuple(sorted(diameters)),
            **table("rectify", rect),
            **table("bases", bases, skip=("bases_diameters_mm",)),
            **table("tokens", tokens),
            **table("ident", ident),
            **table("copies", copies),
            **table("models", models),
            **table("light", light),
            **table("terrain", terrain, skip=("terrain_light_mm", "terrain_wall_keys", "terrain_heavy_mm", "terrain_stub_mm")),
            type_id=type_id,
            terrain_wall_keys=_wall_keys(terrain.get("wall_keys"), d["terrain_wall_keys"]),
            terrain_light_mm=_light_sizes(terrain.get("light_mm"), d["terrain_light_mm"]),
            terrain_heavy_mm=_light_sizes(terrain.get("heavy_mm"), d["terrain_heavy_mm"], "heavy_mm"),
            terrain_stub_mm=_stub_lengths(terrain.get("stub_mm"), d["terrain_stub_mm"]),
        )

    def light_size(self, key: str) -> tuple[float, float, float] | None:
        """(long, short, corner cut) in mm of light terrain `key`, or None."""
        for k, long, short, cut in self.terrain_light_mm:
            if k == key:
                return long, short, cut
        return None

    def heavy_size(self, key: str) -> tuple[float, float, float] | None:
        """(long, short, corner cut) in mm of heavy standalone terrain `key`, or None."""
        for k, long, short, cut in self.terrain_heavy_mm:
            if k == key:
                return long, short, cut
        return None

    def stub_size(self, key: str) -> tuple[float, float] | None:
        """(length from the pillar face, thickness) in mm of stub `key`, or None."""
        for k, length, thickness in self.terrain_stub_mm:
            if k == key:
                return length, thickness
        return None

    def corner_index(self, tag_id: int) -> int | None:
        """Board corner index (0..3) that this tag marks, or None."""
        try:
            return self.tag_ids.index(tag_id)
        except ValueError:
            return None

    def board_corners_mm(self) -> np.ndarray:
        """Board corners in board coordinates, shape (4, 2), order TL, TR, BR, BL."""
        w, h = self.width_mm, self.height_mm
        return np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float64)

    def tag_corners_mm(self) -> dict[int, np.ndarray]:
        """Black-square corners of every tag in board coordinates.

        Each card lies outside the board, diagonal to its corner: the card's
        inner corner touches the board corner, and the tag sits one margin
        further out. Returns {tag_id: (4, 2) array} with the tag's own corner
        order TL, TR, BR, BL, as the tag lies upright next to the board.
        """
        out: dict[int, np.ndarray] = {}
        m, s = self.tag_margin_mm, self.tag_size_mm
        for k, (tag_id, corner) in enumerate(zip(self.tag_ids, self.board_corners_mm())):
            inward = _INWARD[k]
            near = corner - inward * m
            far = corner - inward * (m + s)
            x0, x1 = sorted((near[0], far[0]))
            y0, y1 = sorted((near[1], far[1]))
            out[tag_id] = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)
        return out

    def grid_lines_mm(self) -> tuple[np.ndarray, np.ndarray]:
        """Grid line positions: (x of the vertical lines, y of the horizontal lines).

        With sections, the lines include both margin lines. With a pitch, they
        start at the margin and repeat up to the far margin.
        """
        m = self.grid_margin_mm
        out = []
        for i, size in enumerate((self.width_mm, self.height_mm)):
            if self.grid_sections is not None:
                out.append(np.linspace(m, size - m, self.grid_sections[i] + 1))
            else:
                out.append(np.arange(m, size - m + 1e-6, self.grid_pitch_mm))
        return out[0], out[1]


def _light_sizes(raw, default, name: str = "light_mm"):
    """`[terrain] light_mm = { C1 = [long, short, corner cut], C2 = [long, short], ... }` (also heavy_mm)."""
    if raw is None:
        return default
    if not isinstance(raw, dict):
        raise ValueError(f"terrain.{name} must be a table: {{ C1 = [long, short, corner], ... }}")
    out = []
    for key, v in raw.items():
        if not isinstance(v, list) or len(v) not in (2, 3) or not all(isinstance(x, int | float) and x >= 0 for x in v):
            raise ValueError(f"terrain.{name}.{key} must be [long, short] or [long, short, corner cut] in mm")
        long, short, cut = float(v[0]), float(v[1]), float(v[2]) if len(v) == 3 else 0.0
        if short <= 0 or long < short or 2 * cut >= short:
            raise ValueError(f"terrain.{name}.{key}: long >= short > 0 and corner cut < short / 2")
        out.append((str(key), long, short, cut))
    return tuple(out)


def _stub_lengths(raw, default):
    """`[terrain] stub_mm = { C2 = [32.0, 10.0], ... }`: length from the pillar face, thickness."""
    if raw is None:
        return default
    ok = isinstance(raw, dict) and all(
        isinstance(v, list) and len(v) == 2 and all(isinstance(x, int | float) and not isinstance(x, bool) and x > 0 for x in v) for v in raw.values()
    )
    if not ok:
        raise ValueError("terrain.stub_mm must map a key to [length, thickness] in mm: { C2 = [32.0, 10.0], ... }")
    return tuple((str(k), float(v[0]), float(v[1])) for k, v in raw.items())


def _read_toml(path: str | Path) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


# Tables whose keys are not the fields `<table>_<key>`.
_TABLE_KEYS = {
    "board": {"name", "width_mm", "height_mm", "thickness_mm"},
    "tags": {"ids", "size_mm", "margin_mm", "guide_mm"},
    "drift": {"tolerance_mm", "lost_after_frames", "settle_frames"},
    "grid": {"margin_mm", "sections", "pitch_mm", "printed"},
    "markers": {"objective_mm", "objective_range_mm"},
}


def _check_keys(raw: dict, cls) -> None:
    """An unknown table or key is an error: a spelling error does not pass in silence."""
    if "camera" in raw:
        raise ValueError("[camera] moved from the board config to data/camera.toml (focal_35mm, lens calibration)")
    names = [f.name for f in dataclasses.fields(cls)]
    tables = dict(_TABLE_KEYS)
    for prefix in ("rectify", "bases", "tokens", "ident", "copies", "models", "light", "terrain"):
        tables[prefix] = {n[len(prefix) + 1 :] for n in names if n.startswith(prefix + "_")}
    tables["rectify"] |= {"max_reproj_mm"}
    for table, values in raw.items():
        if table not in tables or not isinstance(values, dict):
            raise ValueError(f"unknown table or key {table!r}")
        unknown = sorted(set(values) - tables[table])
        if unknown:
            raise ValueError(f"[{table}]: unknown keys {', '.join(unknown)}")


def _wall_keys(raw, default):
    """`[terrain] wall_keys = { A = 2, B = 1 }`."""
    if raw is None:
        return default
    ok = isinstance(raw, dict) and all(len(k) == 1 and "A" <= k <= "Z" and type(v) is int and v in (1, 2) for k, v in raw.items())
    if not ok:
        raise ValueError("terrain.wall_keys must map a capital letter to 1 or 2 grid sections")
    return tuple((str(k), int(v)) for k, v in raw.items())


def terrain_types(root: str | Path = DEFAULT_TERRAIN_ROOT) -> dict[str, str]:
    """Folder -> name of each terrain type with a readable `terrain.toml`."""
    out = {}
    for file in sorted(Path(root).glob(f"*/{TERRAIN_FILE}")):
        try:
            out[file.parent.name] = str(_read_toml(file)["board"]["name"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def default_terrain(settings: str | Path = DEFAULT_CONFIG, root: str | Path = DEFAULT_TERRAIN_ROOT) -> str:
    """The type of the last choice, else `default_terrain` of the settings file."""
    try:
        last = Path(settings).with_name(LAST_TERRAIN_FILE).read_text().strip()
    except OSError:
        last = ""
    if last and (Path(root) / last / TERRAIN_FILE).is_file():
        return last
    name = _read_toml(settings).get("default_terrain")
    if not name:
        raise ValueError(f"{settings}: no [board] and no default_terrain")
    return str(name)


def remember_terrain(settings: str | Path, type_id: str) -> None:
    """Keep the chosen terrain type for the next start."""
    Path(settings).with_name(LAST_TERRAIN_FILE).write_text(type_id + "\n")
