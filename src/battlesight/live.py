"""Game core of the live app. No window, no camera, no GUI toolkit.

A front end reads frames from the camera and gives each one to
`LiveSession.step`. It shows the returned image and state, and it sends the
user's commands with `LiveSession.dispatch`.

The contract between the core and a front end (docs/specs/ui.md, section 8):

- `ACTIONS` lists all things that the user can do.
- `LiveSession.state()` is a JSON-safe dict with all that the user can see.

The image holds the board overlays only. Status text, messages and the name
menu belong to the front end.
"""

from __future__ import annotations

import math
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

import cv2
import numpy as np

from . import ident as idt
from . import lightfit
from . import measure
from . import moves
from . import score as sc
from . import shoot
from . import state as savestate
from . import terrain as ter
from . import walls
from .calib import DriftMonitor, DriftReport, DriftStatus, TagDetector, board_corners_px, lens_for_frame
from .camera import CameraSettings
from .config import DEFAULT_TERRAIN_ROOT, BoardConfig, terrain_types
from .circles import Circle
from .colors import MEASURE_COLOR, MINIMAP_BACK_COLOR, MINIMAP_BOARD_COLOR, MOVE_MELEE_COLOR, NAME_SURE_COLOR, NO_TEAM_COLOR, POINTER_CROSS_COLOR, POINTER_CROSS_EDGE_COLOR, RANGE_ZONE_COLOR, SELECTED_COLOR, STATUS_ERROR_COLOR, STATUS_HINT_COLOR, STATUS_OK_COLOR, TEAM_COLORS, TOKEN_COLOR
from .overlay import draw_base_discs, draw_bases, draw_board_corners, draw_circle_mm, draw_dashed_circle_mm, draw_dead_marks, draw_dashed_outline_mm, draw_grid, draw_health_bars, draw_idents, draw_melee_sign, draw_objective_arrows, draw_move_mm, draw_move_trail_mm, draw_outline_mm, draw_path_mm, draw_range_mm, draw_rim_line, draw_tags, draw_targeting_mm, draw_terrain, fit_to_width, frame_scale, style_scale
from .pipeline import BASES_MARGIN_MM, Pipeline, base_crops, bases_config, bases_image, find_base_near, find_token_near, stale_reasons, used_reference
from .rectify import fit_view, mm_to_rect, rect_transform, warp_board

MAX_RING_IN = 12  # longest ring and measured distance, in inches
SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "data" / "snapshots"
DEFAULT_REFERENCE = SNAPSHOT_DIR / "empty_board.png"


def default_reference(type_id: str) -> Path:
    """The empty-board photo of a terrain type ("" = a config that holds all values)."""
    return SNAPSHOT_DIR / type_id / "empty_board.png" if type_id else DEFAULT_REFERENCE


@dataclass(frozen=True)
class TypeSwitch:
    """What a change of the terrain type needs from the run."""

    load: Callable[[str], BoardConfig]  # type folder -> its config
    reference: Callable[[str], Path | str | None]  # type folder -> empty-board file; None: no load, no save
    remember: Callable[[str], None] = lambda type_id: None  # keep the choice for the next start
SAVES_DIR = Path(__file__).resolve().parents[2] / "data" / "saves"  # saved game states; the auto-save folders are here too
NO_AUTOSAVE = frozenset({"board.hover", "state.save"})  # every other action that reaches `dispatch` saves the state
DISPLAY_WIDTH = 1600  # image width in the windows; the windows can be resized
ZOOM_STYLE_POWER = 0.5  # line and text size on the screen at zoom z = z ** this times the size at 100% (0 = same size, 1 = grows with the image)
PREVIEW_PAD_MM = 16.0  # board around the base in the crop of the selected base
AIM_DIAMETER_MM = 40.0  # "Locate operative": board under the pointer as if a base of this size was there
OPENING_KINDS = ("hatchway", "breach")
OPENING_HIT_MM = 8.0  # a click this near to a hatchway or a breach point selects it
TEAM_SLOTS = 2  # one team list each side of the board
OPENING_NEAR_IN = 2  # bases this near a selected hatchway or breach point get a yellow rim


# --- helpers shared with the other live commands --------------------------------


class Notice:
    """Last message of a live window. `say` prints it (errors to stderr) and
    keeps it on the screen for `seconds`, so the user sees it without the
    Terminal. `clock` is for tests."""

    def __init__(self, seconds: float = 6.0, clock: Callable[[], float] = time.monotonic):
        self.seconds = seconds
        self.clock = clock
        self.text: str | None = None
        self.color = STATUS_HINT_COLOR
        self.level = "hint"
        self.until = 0.0

    def say(self, text: str, color=STATUS_HINT_COLOR, error: bool = False) -> None:
        print(text, file=sys.stderr if error else sys.stdout)
        self.text, self.color, self.until = text, color, self.clock() + self.seconds
        self.level = "error" if error else "done" if color == STATUS_OK_COLOR else "hint"

    def error(self, text: str) -> None:
        self.say(text, STATUS_ERROR_COLOR, error=True)

    def ok(self, text: str) -> None:
        self.say(text, STATUS_OK_COLOR)

    def current(self) -> tuple[str, tuple[int, int, int]] | None:
        if self.text is None or self.clock() > self.until:
            return None
        return self.text, self.color


class FpsMeter:
    """Smoothed frame rate of a live loop. `fps` is None before the second tick."""

    def __init__(self) -> None:
        self.fps: float | None = None
        self.last: float | None = None

    def reset(self) -> None:
        """The camera is down: the next tick starts a new measurement."""
        self.fps = self.last = None

    def tick(self, now: float) -> None:
        if self.last is not None and now > self.last:
            rate = 1.0 / (now - self.last)
            self.fps = rate if self.fps is None else 0.9 * self.fps + 0.1 * rate
        self.last = now


class BoardTracker:
    """Board fit of live frames, shared by the live app and the enroll window.
    Finds the corner tags of each frame and follows them with a
    `DriftMonitor`. A still board uses the saved position, so the view does
    not jitter. The view also stays when a player covers one or two cards
    (`DriftReport.held`). No window calls."""

    def __init__(self, cfg: BoardConfig, camera: CameraSettings, frame_size: tuple[int, int] | None = None):
        self.cfg = cfg
        self.camera = camera
        self.detector = TagDetector(cfg)
        self.monitor = DriftMonitor(cfg)
        self._lens_size = frame_size
        self.lens = None if frame_size is None else lens_for_frame(camera, frame_size)
        self.obs: dict = {}
        self.report: DriftReport | None = None
        self.view = None  # rectify.BoardView of the last frame, None without a board fit

    def update(self, frame: np.ndarray) -> DriftReport:
        """Find the tags of `frame` and fit the board view. Returns the drift report."""
        size = (frame.shape[1], frame.shape[0])
        if self.lens is None or self._lens_size != size:
            self.lens, self._lens_size = lens_for_frame(self.camera, size), size
        self.obs = self.detector.detect(frame)
        self.report = report = self.monitor.update(self.obs)
        tags = self.monitor.reference if report.ok or report.held else self.obs
        self.view = None
        if tags and all(i in tags for i in self.cfg.tag_ids):
            try:
                self.view = fit_view(self.cfg, tags, self.lens)
            except ValueError as exc:
                print(f"rectify: {exc}", file=sys.stderr)
        return report


@dataclass(frozen=True)
class ZoomView:
    """What a front end shows of the image when it zooms in. `region` =
    (x0, y0, x1, y1) in fractions of the whole image, `width` = the width of
    that region on the screen, in pixels."""

    zoom: float
    region: tuple[float, float, float, float]
    width: int


@dataclass(frozen=True)
class OutTransform:
    """Source pixels -> output pixels of a zoomed render: `k` output pixels per
    source pixel, the output starts at source pixel `origin`. `style` is the
    line and text scale: on the screen, `ZOOM_STYLE_POWER` makes them
    grow slower than the image."""

    k: float
    origin: tuple[float, float]
    size: tuple[int, int]
    style: float

    def matrix(self) -> np.ndarray:
        k, (x, y) = self.k, self.origin
        return np.array([[k, 0.0, -k * x], [0.0, k, -k * y], [0.0, 0.0, 1.0]])

    def apply(self, pts: np.ndarray) -> np.ndarray:
        return (np.asarray(pts, float).reshape(-1, 2) - self.origin) * self.k

    def crop(self, img: np.ndarray) -> np.ndarray:
        """The region of a source image, scaled to the output size."""
        return cv2.warpAffine(img, self.matrix()[:2], self.size, flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0))


class BoardWindow:
    """Shows a snapshot top-down (rectified) or as the camera frame, and maps
    window clicks to board mm. `fit_to_width` scales the image down.

    Window pixels are pixels of the whole image after `fit` (`scale` window
    pixels per source pixel). A zoomed view (`zoom`) returns only a region of
    the image, drawn at the screen scale; `region` says where it is, in window
    pixels, so window pixels stay the same at all zooms."""

    def __init__(self, cfg: BoardConfig, display_width: int):
        self.cfg = cfg
        self.display_width = display_width
        self.top_down = True
        self.scale = 1.0
        self.view = None  # rectify.BoardView of the snapshot
        self.zoom: ZoomView | None = None
        self.region: tuple[tuple[float, float], tuple[float, float, float, float]] | None = None  # (whole size, region x y w h) of the last zoomed render, window px

    def out_transform(self, src_w: int, src_h: int) -> OutTransform | None:
        """The transform of a zoomed render of a `src_w` x `src_h` source image,
        or None at 100%. Sets `scale` and `region`."""
        self.scale = min(1.0, self.display_width / src_w)
        z = self.zoom
        if z is None or z.zoom <= 1.0 or z.width < 1:
            self.region = None
            return None
        x0, y0 = max(0.0, z.region[0]) * src_w, max(0.0, z.region[1]) * src_h
        x1, y1 = min(1.0, z.region[2]) * src_w, min(1.0, z.region[3]) * src_h
        if x1 - x0 < 1 or y1 - y0 < 1:
            self.region = None
            return None
        k = z.width / (x1 - x0)
        size = (int(z.width), max(1, int(round((y1 - y0) * k))))
        s = self.scale
        self.region = ((src_w * s, src_h * s), (x0 * s, y0 * s, (x1 - x0) * s, (y1 - y0) * s))
        # Lines and text grow slower than the image: at zoom z they are z ** ZOOM_STYLE_POWER times their size at 100%.
        return OutTransform(k, (x0, y0), size, frame_scale(src_w) * k / z.zoom * z.zoom**ZOOM_STYLE_POWER)

    def base_image(self, frame, result) -> np.ndarray:
        self.view = result.scratch.get("view")
        img = result.scratch.get("rectified") if self.top_down else None
        return (img if img is not None else frame).copy()

    def to_px(self, pts_mm):
        if self.top_down:
            return mm_to_rect(self.cfg, pts_mm)
        return self.view.mm_to_px(np.asarray(pts_mm, float).reshape(-1, 2))

    def to_mm(self, x: float, y: float) -> np.ndarray | None:
        px = np.array([[x / self.scale, y / self.scale]])
        if self.top_down:
            return (px / self.cfg.rectify_px_per_mm - self.cfg.rectify_margin_mm)[0]
        if self.view is None:
            return None
        return self.view.px_to_mm(px)[0]

    def fit(self, img: np.ndarray) -> np.ndarray:
        out = fit_to_width(img, self.display_width)
        self.scale = out.shape[1] / img.shape[1]
        return out


def failed_stage(result) -> str:
    """Short text of the first failed stage of a snapshot."""
    for name, r in result.stages.items():
        if not r.ok and not r.skipped:
            return f"{name} failed: {r.message}"
    return result.summary()


def load_gallery(teams: Sequence[str], root, cfg: BoardConfig, log=sys.stdout, quiet: bool = False) -> idt.Gallery | None:
    """Gallery of the teams, or None (with a message) on an error."""
    try:
        gallery = idt.Gallery.for_teams(teams, cfg, root)
    except (ValueError, OSError) as exc:
        print(f"error: gallery: {exc}", file=sys.stderr)
        return None
    if not quiet:
        print(f"gallery {', '.join(sorted(gallery.team_dirs))}: {len(gallery.operatives)} operatives, {len(gallery)} photos, model {gallery.embedder.name}", file=log)
        for label, n in gallery.counts().items():
            if n == 0:
                print(f"  {label}: no photos yet (battlesight enroll)", file=log)
    return gallery


def load_reference(pipe: Pipeline, path: Path) -> np.ndarray | None:
    """Set the reference from the file `path`. Returns its image, or None when there is none."""
    if path.is_file():
        ref = cv2.imread(str(path), cv2.IMREAD_COLOR)
        try:
            pipe.set_reference(ref)
            print(f"empty-board reference: {path}")
            return ref
        except ValueError as exc:
            print(f"{path}: {exc}. Push e on the empty board to take a new one.", file=sys.stderr)
    return None


# --- the contract: actions ------------------------------------------------------


def _always(_state: dict) -> bool:
    return True


def _has_selection(state: dict) -> bool:
    return state["selected"] is not None


def _has_any_selection(state: dict) -> bool:
    return state["selected"] is not None or state["selected_opening"] is not None or state["selected_operative"] is not None or state["selected_light"] is not None or state["selected_token"] is not None


def _can_ring(state: dict) -> bool:
    """A ring needs a selected base or a selected token."""
    return state["selected"] is not None or state["selected_token"] is not None


def _light_located(state: dict) -> bool:
    return state["selected_light"] is not None and state["selected_light"]["located"]


def _can_locate_selected_light(state: dict) -> bool:
    """"Identify terrain here": a selected card symbol and a piece file to search."""
    return state["selected_light"] is not None and not state["selected_light"]["located"] and not state["busy"] and bool(state["light_files"])


def _in_snapshot(state: dict) -> bool:
    return state["mode"] == "snapshot"


def shown_view(state: dict) -> str:
    """What the video shows: "live", "snapshot" or "minimap". The minimap
    covers the live video and the snapshot."""
    return "minimap" if state["minimap"] else state["mode"]


def _can_name(state: dict) -> bool:
    """The actions that name operatives need the identification model."""
    return not state["busy"] and state["model_ready"]


def _can_add(state: dict) -> bool:
    """A missed base can be added at any time: without a snapshot, the
    action takes one with no bases. Its name needs the identification model."""
    return _can_name(state) and not state["adding"]


def _can_locate_light(state: dict) -> bool:
    """With a piece file of the terrain type, also without a layout."""
    return not state["busy"] and not state["locating_light"] and bool(state["light_files"])


def _can_locate_token(state: dict) -> bool:
    """Also in the live video and without a reference."""
    return not state["busy"] and not state["locating_token"]


def _can_accept_selected(state: dict) -> bool:
    """The selected base has a name that is not confirmed yet."""
    i = state["selected"]
    bases = state["bases"]
    return i is not None and 0 <= i < len(bases) and bases[i]["label"] is not None and not bases[i]["confirmed"]


def _has_wounds(state: dict) -> bool:
    """The selected base has a name with maximum wounds."""
    w = state["selected_wounds"]
    return w is not None and w["max"] is not None


@dataclass(frozen=True)
class Action:
    """One thing that the user can do. `enabled` and `checked` only tell a
    front end how to show the control: `dispatch` does not read them, so a key
    on a control that is off still gives its message. `control = False` keeps
    the action off the panels (key and menu only). `args` names the values
    that `dispatch` needs. An action with `shell = True` belongs to the front
    end (help, quit), and the core has no handler for it."""

    id: str
    label: str
    key: str | None = None
    enabled: Callable[[dict], bool] = _always
    checked: Callable[[dict], bool] | None = None
    args: tuple[str, ...] = ()
    shell: bool = False
    control: bool = True  # False: key and menu only, no button in a panel
    radio: bool = False  # one of a set of radio buttons: `checked` is true for one of the set


# One text for each long action: the front end shows it with the progress bar (state key `progress`).
TASK_TEXT = {
    "snapshot.name": "Identifying operatives",
    "snapshot.bases": "Finding bases",
    "base.add": "Locating operative",
    "light.locate": "Identifying terrain",
    "light.locate_at": "Locating terrain",
    "token.locate": "Locating token",
}
PRELOAD_TEXT = "Loading models"

ACTIONS: tuple[Action, ...] = (
    Action("snapshot.name", "Identify all operatives", "space", enabled=_can_name),
    Action("snapshot.bases", "Find bases only", "b", enabled=lambda s: not s["busy"], control=False),
    Action("snapshot.back", "Go back to Live", "Esc", control=False),
    Action("view.top_down", "Adjust perspective", "v", checked=lambda s: s["top_down"]),
    Action("view.grid", "Grid", "g", checked=lambda s: s["grid"]),
    Action("view.terrain", "Layout", checked=lambda s: s["terrain"], enabled=lambda s: s["map_layout"] is not None),
    Action("view.zones", "Drop zones", checked=lambda s: s["zones"], enabled=lambda s: s["map_layout"] is not None),
    Action("view.keys", "Terrain keys", checked=lambda s: s["keys"], enabled=lambda s: s["map_layout"] is not None),
    Action("view.light", "Light terrain", checked=lambda s: s["light_shown"], enabled=lambda s: s["map_layout"] is not None or bool(s["light"])),
    Action("view.live", "Live", checked=lambda s: shown_view(s) == "live", radio=True),
    Action("view.snapshot", "Snapshot", checked=lambda s: shown_view(s) == "snapshot", enabled=lambda s: s["snapshot_ok"] is not None or s["resolution"] is not None, radio=True),
    Action("view.minimap", "Minimap", checked=lambda s: shown_view(s) == "minimap", enabled=lambda s: s["map_layout"] is not None, radio=True),
    Action("view.marks", "Control marks", checked=lambda s: s["marks"], enabled=lambda s: any(b["label"] is not None for b in s["bases"])),
    Action("measure.walls", "Measure around walls", "w", checked=lambda s: s["around_walls"], enabled=lambda s: s["map_layout"] is not None),
    Action("map.terrain_type", "Terrain type", args=("name",)),
    Action("map.layout", "Layout", args=("name",)),
    Action("team.set", "Team", args=("slot", "name")),
    Action("reference.take", "Take empty-board reference", "e"),
    Action("reference.clear", "Clear reference", "c", enabled=lambda s: s["reference_set"]),
    Action("reference.align", "Align reference", checked=lambda s: s["reference_align"]),
    Action("reference.light", "Match light", checked=lambda s: s["reference_light"]),
    Action("measure.move", "Measure movement", "m", checked=lambda s: s["movement"]),
    Action("measure.avoid_melee", "Avoid control range", checked=lambda s: s["avoid_melee"], enabled=lambda s: s["movement"]),
    Action("measure.shoot", "Shoot at", checked=lambda s: s["shooting"], enabled=_has_selection),
    Action("measure.unlock", "Unlock", enabled=lambda s: s["shot_locked"] or s["move_locked"], control=False),
    Action("board.click", "Click the board", args=("x", "y"), enabled=_in_snapshot),
    Action("board.hover", "Point at the board", args=("x", "y")),
    Action("board.select", "Right click the board", args=("x", "y"), enabled=_in_snapshot),
    Action("base.choose", "Set name", args=("label", "index"), enabled=_has_selection),
    Action("base.model_auto", "Auto model", args=("index",), enabled=_has_selection),
    Action("base.select", "Select operative", args=("index",)),
    Action("operative.select", "Select operative of a team", args=("label",)),
    Action("roster.add", "Add operative", args=("slot", "label")),
    Action("roster.remove", "Remove operative", args=("slot",)),
    Action("base.deselect", "Clear selection", enabled=_has_any_selection),
    Action("base.accept", "Accept ID", enabled=_can_accept_selected),
    Action("base.remove", "Remove ID", enabled=_has_selection),
    Action("base.add", "Locate operative", enabled=_can_add),
    Action("token.locate", "Locate token", enabled=_can_locate_token),
    Action("token.remove", "Remove token", enabled=lambda s: s["selected_token"] is not None),
    *(Action(f"ring.{n}", f"Ring {n} in", str(n) if n < 10 else None, enabled=_can_ring, checked=partial(lambda n, s: s["ring_in"] == n, n)) for n in range(1, MAX_RING_IN + 1)),
    Action("ring.clear", "Clear ring", "0", enabled=lambda s: s["ring_in"] is not None),
    Action("wounds.minus", "Wound -1", "-", enabled=_has_wounds),
    Action("wounds.plus", "Wound +1", "+", enabled=_has_wounds),
    Action("wounds.set", "Set wounds", args=("value",), enabled=_has_wounds),
    Action("score.skull", "Score skull", args=("slot", "category", "tp", "skull")),
    Action("score.tac_op", "Tac Op", args=("slot", "name")),
    Action("score.primary", "Primary", args=("slot", "value")),
    Action("score.cp", "Command points", args=("slot", "delta")),
    Action("game.turn", "Turning point", args=("delta",)),
    Action("game.crit_op", "Crit Op", args=("name",)),
    Action("opening.toggle", "Open / close", "o", enabled=lambda s: s["selected_opening"] is not None),
    Action("light.locate", "Identify all terrain", enabled=lambda s: s["light_can_locate"]),
    Action("light.locate_at", "Locate terrain", enabled=_can_locate_light),
    Action("light.remove", "Remove ID", enabled=_light_located),
    Action("light.locate_here", "Identify terrain here", enabled=_can_locate_selected_light),
    Action("names.accept", "Accept all", "a", enabled=lambda s: s["unconfirmed"] > 0),
    Action("names.reject", "Reject all", enabled=lambda s: any(not b["confirmed"] for b in s["bases"])),
    Action("names.undo", "Undo last gallery photo", "u", enabled=lambda s: s["can_undo"]),
    Action("frame.save", "Save screenshot", "s"),
    Action("state.save", "Save state", "k"),
    Action("view.layout", "Front end layout", args=("name",)),
    Action("app.layout", "Next layout", "l", shell=True),
    Action("app.help", "Keys", "h", shell=True),
    Action("app.quit", "Quit", "q", shell=True),
)


# --- the core -------------------------------------------------------------------


@dataclass
class LiveFrame:
    """Result of one `LiveSession.step`. `image` is None until the first camera
    frame. `scale` is window pixels per source pixel (`BoardWindow`). `crop` is the board around
    the selected base, the selected token or the selected identified light terrain piece, or None.
    `aim_crop` is the board under the pointer (the shooter's side of "Shoot at"), or None."""

    image: np.ndarray | None
    state: dict[str, Any]
    scale: float
    crop: np.ndarray | None = None
    aim_crop: np.ndarray | None = None
    region: tuple[tuple[float, float], tuple[float, float, float, float]] | None = None  # zoomed: (whole size, region x y w h) in window px; None = `image` is the whole image


def _num(value) -> float | None:
    """JSON-safe number: None for a missing or infinite value."""
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), 4)


class LiveSession:
    """State and logic of the live app. All calls come from one thread."""

    def __init__(
        self,
        cfg: BoardConfig,
        camera: CameraSettings,
        frame_size: tuple[int, int],
        teams: Sequence[str] | None = None,
        gallery_root=idt.DEFAULT_GALLERY_ROOT,
        reference_path: Path | str | None = DEFAULT_REFERENCE,
        snapshot_dir: Path = SNAPSHOT_DIR,
        display_width: int = DISPLAY_WIDTH,
        clock: Callable[[], float] = time.monotonic,
        terrain_root: Path | str = DEFAULT_TERRAIN_ROOT,
        switch: TypeSwitch | None = None,  # None: a type change keeps the config
        saves_dir: Path | str | None = None,
        autosave: bool = True,
        record_photos: bool = True,
    ):
        self.camera_settings, self.frame_size = camera, frame_size
        self.switch = switch
        self._build_for(cfg)
        self.reference_path = None if reference_path is None else Path(reference_path)  # None: no load, no save
        self.snapshot_dir = Path(snapshot_dir)
        self.reference_frame: np.ndarray | None = None  # the empty-board photo of the reference; a saved state keeps it
        if self.reference_path is not None:
            self.reference_frame = load_reference(self.pipe, self.reference_path)
        self.saves_dir = Path(SAVES_DIR if saves_dir is None else saves_dir)
        self.autosave_enabled = autosave
        self.autosave_path = self.saves_dir / time.strftime("autosave-%Y%m%d-%H%M%S")  # new at each start, written all run; the folder appears at the first save
        self._save_cache: dict[str, Any] = {}
        self._save_problem: str | None = None
        self.ui_layout: str | None = None  # name of the front end layout; the front end sets it, a saved state keeps it
        self.win = BoardWindow(cfg, display_width)
        self.clock = clock
        self.notice = Notice(clock=clock)
        self.teams = list(teams) if teams else None
        self.gallery_root = gallery_root
        self.record_photos = record_photos  # False (`--image-source`): a name fix adds no gallery photo
        self.team_choices = idt.list_teams(gallery_root)
        slots = list(self.teams or [])[:TEAM_SLOTS]
        self.team_slots: list[str | None] = slots + [None] * (TEAM_SLOTS - len(slots))
        self._team_ops: dict[str, list[idt.Operative]] = {}  # operatives of each team, read once
        self._team_infos: dict[str, idt.TeamInfo] = {}  # team values of each team file, read once
        # Team list of each side: labels (copy labels for an operative with `max` > 1)
        # in list order; None = one copy of each operative of the team file.
        self.in_play: list[list[str] | None] = [None] * TEAM_SLOTS
        # Last known board centre (mm) of each copy of an operative with `max` > 1:
        # identification tells the copies apart by it.
        self.positions: dict[str, np.ndarray] = {}
        # Board centre and diameter (mm) of each named base of the last closed
        # identification, and the old place of each base that moved since then
        # (`moved_from`): a dashed circle and an arrow until its name is confirmed.
        self.last_positions: dict[str, tuple[np.ndarray, float]] = {}
        self.moved_from: dict[str, tuple[np.ndarray, float]] = {}
        # Model (counts_as variant) of each live label of a type with variants: the
        # type label of the original or of a variant. Looks only, no game value.
        self.models: dict[str, str] = {}
        self.model_locked: set[str] = set()  # live labels whose model the user chose: no auto read
        self.gallery: idt.Gallery | None = None
        self._update_roster()
        self.gallery_tried = False

        self.top_down = True
        self.grid = True
        self.terrain = True  # terrain overlay on, when a map layout is chosen
        self.zones = False  # drop zones of the layout off
        self.keys = False  # wall keys (A1, B2, ...) off
        self.light_shown = True  # light terrain (card symbols, found outlines) on
        self.marks = False  # melee signs and objective arrows of named operatives
        self.minimap = False  # a drawn board (layout, grid, bases) in place of the camera; needs a layout
        self.around_walls = False  # measure around walls, not through them; on at each layout load
        self.movement = False  # the ring is the area that the selected base can move to
        self.avoid_melee = False  # the movement keeps 1 in away from the enemy bases
        self.shooting = False  # "Shoot at": targeting lines from the pointer to the selected base
        self.shot_locked = False  # a left click locks the shot: the pointer position stays until "Unlock"
        self.move_locked = False  # the same for the movement measurement (ring + movement on)
        self._shot: tuple[Any, shoot.Shot | None, int | None] | None = None  # key, last shot, shooter base
        self.hover_mm: np.ndarray | None = None  # board position of the mouse pointer
        self._move_field: tuple[Any, moves.MoveField, list[np.ndarray]] | None = None  # key, field, outline
        self._move_route: tuple[Any, Any] | None = None  # key, route to the pointer
        self._navigator: tuple[Any, walls.Navigator] | None = None  # for the layout and its open openings
        self._wall_path: tuple[Any, Any] | None = None  # last path around walls, with its key
        self._wall_range: tuple[Any, Any] | None = None  # last range area, with its key
        self._ring_bases: tuple[Any, tuple[list[int], list[int]]] | None = None  # bases and tokens in the ring distance, with its key
        self.terrain_root = Path(terrain_root)
        self.types: dict[str, str] = {}  # terrain type folder -> name
        self._pending_type: str | None = None  # a type change that waits for a second choice
        self.terrain_map: ter.TerrainMap | None = None
        self.pieces: dict[str, ter.Piece] = {}
        self.light_poses: dict[int, tuple[tuple[float, float], float]] = {}  # light item -> (centre mm, angle) found on the board
        self.loose_light: list[tuple[str, tuple[float, float], float]] = []  # (key, centre mm, angle): pieces found by "Locate terrain" that are no item of the layout
        self.selected_light: int | None = None  # index in the light shapes: the items of `terrain_map.light`, then `loose_light`
        self.locating_light = False  # "Locate terrain": the next click on the board is on a light terrain piece
        self._light_version = 0  # goes up when a light terrain outline changes
        self._locate_image: np.ndarray | None = None  # "Locate terrain" and "Locate token": the top-down image at its start (pointer crop, search)
        self._crop_cache: tuple[tuple | None, np.ndarray | None] = (None, None)  # (selection key, crop) of `_board_crop`
        self.tokens: list[tuple[float, float]] = []  # centres (mm) of the tokens that "Locate token" found; they stay until "Remove token"
        self.selected_token: int | None = None  # index in `tokens`
        self.locating_token = False  # "Locate token": the next click on the board is on a token
        self.maps: list[ter.MapEntry] = []
        self.terrain_type: str | None = None
        self.map_layout: str | None = None
        self.terrain_shapes: list[ter.Shape] = []
        self.openings: list[ter.Shape] = []  # hatchways and breach points of the layout
        self.selected_opening: int | None = None  # index in `openings`
        self.opened: set[int] = set()  # indexes of the open openings; a layout starts with all closed
        self._read_maps()
        self.busy = False
        self.camera_up = True
        self.on_busy: Callable[[LiveFrame], None] | None = None  # called before a long action
        self.on_progress: Callable[[dict[str, Any]], None] | None = None  # called at each step of a long action, with the `progress` state
        self._task_progress: dict[str, Any] | None = None  # the long action that runs (`_task`): text, done, total
        self._preload: dict[str, Any] | None = None  # progress of `start_preload` while it runs: done, total, error
        self._preload_thread: threading.Thread | None = None

        self.frame: np.ndarray | None = None
        self.obs: dict = {}
        self.report: DriftReport | None = None
        self.view = None  # rectify.BoardView of the last frame
        self.last_status = None
        # Why the empty-board reference does not fit the camera any more
        # (`pipeline.stale_reasons` of the newest frame, and the fallback of the
        # last snapshot). Empty: it fits, or there is none.
        self.reference_stale: list[str] = []
        self._stale_frames = 0  # frames in a row whose stale check differs from `reference_stale`
        self.image: np.ndarray | None = None
        self.image_region = None  # `BoardWindow.region` of `image`
        self._xf: OutTransform | None = None  # source px -> output px of the render in progress
        self.detect_ms: float | None = None  # tag detection and board fit of the last frame
        self.meter = FpsMeter()

        self.result = None  # FrameResult of the last snapshot, or None
        self.frozen = False  # True: the snapshot is on the screen, False: the live video
        self.snap: np.ndarray | None = None  # camera frame of the snapshot
        self.session: idt.LabelSession | None = None
        self.selected: int | None = None  # index of the selected base
        self.selected_operative: str | None = None  # label chosen in a team list that has no base in the snapshot
        self.target: int | None = None  # index of the second base of a distance
        self.target_token: int | None = None  # index in `tokens` of the second point of a distance (in place of `target`)
        self.ring_in: int | None = None  # ring on the selected base, in inches
        self._paused_measure: tuple[int | None, int | None, int | None, bool] | None = None  # (ring_in, target, target_token, movement) while "Shoot at" is on
        self.adding = False  # "Locate operative": the next click on the board is the centre of a missed base
        self.new_base: int | None = None  # base that "Locate operative" made and the user did not name yet
        self.right_click: str | None = None  # what the last right click did: "name" (select for names) or "measure"
        self.shown: tuple | None = None  # rendered snapshot and its `BoardWindow.region`
        self.dirty = True
        # Game state. Current wounds of each operative label that is not at its
        # maximum; the names of a new snapshot keep them.
        self.wounds: dict[str, int] = {}
        # Score of each side of the board (not of a team): it stays when the team changes.
        self.scores = [sc.Score() for _ in range(TEAM_SLOTS)]
        self.turn = sc.TURNS[0]  # turning point of the game, shared by both sides
        self.crit_op: str | None = None  # Crit Op of the game, shared by both sides

        self._handlers: dict[str, Callable[..., None]] = {
            "snapshot.name": lambda: self._snapshot(name=True),
            "snapshot.bases": lambda: self._snapshot(name=False),
            "snapshot.back": self._back,
            "view.top_down": self._toggle_view,
            "view.grid": self._toggle_grid,
            "view.terrain": self._toggle_terrain,
            "view.zones": self._toggle_zones,
            "view.keys": self._toggle_keys,
            "view.light": self._toggle_light,
            "view.live": self._show_live,
            "view.snapshot": self._show_snapshot,
            "view.minimap": self._show_minimap,
            "view.marks": self._toggle_marks,
            "measure.walls": self._toggle_around_walls,
            "measure.move": self._toggle_movement,
            "measure.avoid_melee": self._toggle_avoid_melee,
            "measure.shoot": self._toggle_shooting,
            "measure.unlock": self._unlock,
            "board.hover": self._hover,
            "map.terrain_type": self._set_terrain_type,
            "map.layout": self._set_map_layout,
            "team.set": self._set_team,
            "reference.take": self._take_reference,
            "reference.clear": self._clear_reference,
            "reference.align": self._toggle_reference_align,
            "reference.light": self._toggle_reference_light,
            "board.click": self._click,
            "board.select": self._select_for_names,
            "base.choose": self._choose,
            "base.model_auto": self._model_auto,
            "base.select": self._select_index,
            "operative.select": self._select_operative,
            "roster.add": self._roster_add,
            "roster.remove": self._roster_remove,
            "base.deselect": self._deselect,
            "base.accept": self._accept_selected,
            "base.remove": self._remove_base,
            "base.add": self._start_adding,
            "token.locate": self._start_locating_token,
            "token.remove": self._remove_token,
            **{f"ring.{n}": partial(self._set_ring, n) for n in range(1, MAX_RING_IN + 1)},
            "ring.clear": partial(self._set_ring, None),
            "wounds.minus": partial(self._add_wounds, -1),
            "wounds.plus": partial(self._add_wounds, 1),
            "wounds.set": self._set_wounds,
            "score.skull": self._score_skull,
            "score.tac_op": self._score_tac_op,
            "score.primary": self._score_primary,
            "score.cp": self._score_cp,
            "game.turn": self._game_turn,
            "game.crit_op": self._game_crit_op,
            "opening.toggle": self._toggle_opening,
            "light.locate": self._locate_light,
            "light.locate_at": self._start_locating_light,
            "light.remove": self._remove_light,
            "light.locate_here": self._locate_selected_light,
            "names.accept": self._accept_all,
            "names.reject": self._reject_all,
            "names.undo": self._undo,
            "frame.save": self._save_frame,
            "state.save": self._save_state,
            "view.layout": self._set_ui_layout,
        }

    # --- model preload ----------------------------------------------------------

    def start_preload(self) -> None:
        """Load the identification model on a thread of its own, so that the
        first "Identify all operatives" does not wait for it. The state key
        `progress` shows the load steps. The actions that need the model are
        off until the end (`model_ready`). A model that is loaded already
        (also "color-hist") starts no thread."""
        params = idt.IdentParams.from_config(self.cfg)
        embedder = idt.make_embedder(params.model)
        if embedder.loaded or self._preload_thread is not None:
            return
        self._preload = {"done": 0, "total": 1, "error": None}

        def progress(done: int, total: int, _text: str) -> None:
            self._preload = {"done": done, "total": total, "error": None}  # one assignment: the worker thread reads it

        def run() -> None:
            started = time.perf_counter()
            try:
                embedder.load(params.input_px, progress)
            except Exception as exc:  # the first identification tries again
                traceback.print_exc()
                self._preload = {"done": 0, "total": 1, "error": str(exc)}
                return
            print(f"model {params.model} loaded in {time.perf_counter() - started:.1f} s")
            self._preload = None

        self._preload_thread = threading.Thread(target=run, name="model-preload", daemon=True)
        self._preload_thread.start()

    def _model_ready(self) -> bool:
        preload = self._preload
        return preload is None or preload["error"] is not None

    def _progress_state(self) -> dict[str, Any] | None:
        """The long action that runs (`_task`), else the model load while it
        runs: one text for the whole task, steps done and all steps."""
        if self._task_progress is not None:
            return dict(self._task_progress)
        preload = self._preload
        if preload is None or preload["error"] is not None:
            return None
        return {"text": PRELOAD_TEXT, "done": preload["done"], "total": preload["total"]}

    @contextmanager
    def _task(self, text: str) -> Iterator[Callable[[int, int], None]]:
        """A long action: `busy` while it runs, and `progress` with `text`.
        The front end gets a frame at the start (`on_busy`) and the progress
        at each step (`on_progress`). Yields `step(done, total)`."""
        self.busy = True
        self._task_progress = {"text": text, "done": 0, "total": 1}

        def step(done: int, total: int) -> None:
            self._task_progress = {"text": text, "done": min(done, total), "total": max(total, 1)}
            if self.on_progress is not None:
                self.on_progress(dict(self._task_progress))

        try:
            if self.on_busy is not None:
                self.on_busy(self.current())
            yield step
        finally:
            self.busy = False
            self._task_progress = None

    def _check_preload(self) -> None:
        """A failed preload becomes a notice once (on the thread of the session)."""
        preload = self._preload
        if preload is not None and preload["error"] is not None:
            self._preload = None
            self.notice.error(f"model not loaded: {preload['error']}")

    def _need_model(self) -> bool:
        if self._model_ready():
            return True
        self.notice.say("the identification model is loading: wait for the end")
        return False

    # --- frames -----------------------------------------------------------------

    def step(self, frame: np.ndarray | None) -> LiveFrame:
        """Process one camera frame. None = the camera is down."""
        self._check_preload()
        self.camera_up = frame is not None
        if frame is None:
            self.meter.reset()
            if self._minimap_on():  # the minimap needs no camera
                self.image = self._render_minimap()
                self.image_region = self.win.region
            return self.current()
        self.frame = frame
        started = self.clock()
        self.meter.tick(started)
        report = self.board.update(frame)
        self.detect_ms = (self.clock() - started) * 1000.0
        self.obs, self.report, self.view, self.lens = self.board.obs, report, self.board.view, self.board.lens
        if report.relocked:
            self.notice.ok("board moved: new position saved")
        if report.status is not self.last_status:
            print(report.summary())
            self.last_status = report.status
        self._check_reference(frame)
        if self._minimap_on():
            self.image = self._render_minimap()
            self.image_region = self.win.region
        elif self.frozen:
            self.image, self.image_region = self._snapshot_image()
        else:
            self.image = self._render_live()
            self.image_region = self.win.region
        return self.current()

    def current(self) -> LiveFrame:
        """The last image with the state of now."""
        state = self.state()
        aim = self._aim_crop() if self.shooting else None
        return LiveFrame(self.image, state, self.win.scale, self._selected_crop(), aim, self.image_region)

    def _selected_crop(self) -> np.ndarray | None:
        """While "Locate operative", "Locate terrain" or "Locate token" waits for a click: the
        board under the pointer (`_aim_crop`). Else the selected base with `PREVIEW_PAD_MM` of board around it, cut
        from the centre of its gallery crop (`ident.store_crop`). Else the
        selected identified light terrain piece (`_light_crop`) or the selected token (`_token_crop`)."""
        if self.adding:
            return self._aim_crop()
        if self.locating_light:
            return self._aim_crop(self._locate_image, self._piece_span_mm())
        if self.locating_token:
            return self._aim_crop(self._locate_image)
        if self.selected_light is not None:
            return self._light_crop()
        if self.selected_token is not None:
            return self._token_crop()
        s, i = self.session, self.selected
        if s is None or i is None or i >= len(s.crops):
            return None
        crop, diameter = s.crops[i], float(s.diameters_mm[i])
        side = crop.shape[0]
        px_per_mm = side / (diameter + 2 * idt.STORE_PAD_MM)
        keep = min(side, int(round((diameter + 2 * PREVIEW_PAD_MM) * px_per_mm)))
        start = (side - keep) // 2
        return np.ascontiguousarray(crop[start : start + keep, start : start + keep])  # a QImage needs one block

    def _light_crop(self) -> np.ndarray | None:
        """The board image around the selected identified light terrain
        piece: its outline bounding box (`_board_crop`)."""
        k, outlines = self.selected_light, self._light_outlines()
        if k is None or k >= len(outlines) or not self._light_state()[k]["located"]:
            return None
        lo, hi = outlines[k].min(axis=0), outlines[k].max(axis=0)
        return self._board_crop(("light", k, self._light_version), lo, hi)

    def _token_crop(self) -> np.ndarray | None:
        """The board image around the selected token (`_board_crop`)."""
        k = self.selected_token
        if k is None or k >= len(self.tokens):
            return None
        center, r = np.asarray(self.tokens[k], float), 0.5 * self.cfg.tokens_diameter_mm
        return self._board_crop(("token", k, tuple(self.tokens[k])), center - r, center + r)

    def _board_crop(self, key: tuple, lo: np.ndarray, hi: np.ndarray) -> np.ndarray | None:
        """The board image around the box `lo`..`hi` (mm), square, with
        `PREVIEW_PAD_MM` each side. From the snapshot while it is on the
        screen, else from the frame at the time of the selection (one board
        warp per selection: `key` names the selection)."""
        key = (*key, self.frozen, id(self.result))
        if self._crop_cache[0] != key:
            image, crop = self._top_down_image(), None
            if image is not None:
                side = int(round((float(np.max(hi - lo)) + 2 * PREVIEW_PAD_MM) * self.cfg.bases_px_per_mm))
                cx, cy = mm_to_rect(bases_config(self.cfg), ((lo + hi) / 2)[None])[0]
                crop = np.ascontiguousarray(cv2.getRectSubPix(image, (side, side), (float(cx), float(cy))))
            self._crop_cache = (key, crop)
        return self._crop_cache[1]

    def _piece_span_mm(self) -> float:
        """"Locate terrain": the pointer crop holds the largest piece file
        outline around the pointer."""
        return max((2.0 * float(np.linalg.norm(p.outline, axis=1).max()) for p in self.pieces.values()), default=AIM_DIAMETER_MM)

    def _aim_crop(self, img: np.ndarray | None = None, span_mm: float = AIM_DIAMETER_MM) -> np.ndarray | None:
        """The board around the pointer, `span_mm` plus `PREVIEW_PAD_MM`
        each side (the size of the crop of a selected base of that size),
        with a cross at the pointer. `img`: a top-down bases image, else the
        snapshot one. None when the pointer is off the board image."""
        if img is None:
            img = None if self.result is None else self.result.scratch.get("bases_image")
        at = self.hover_mm
        if img is None or at is None:
            return None
        ppm = self.cfg.bases_px_per_mm
        cx, cy = mm_to_rect(bases_config(self.cfg), np.asarray(at, float)[None])[0]
        h, w = img.shape[:2]
        if not (0 <= cx < w and 0 <= cy < h):
            return None
        side = int(round((span_mm + 2 * PREVIEW_PAD_MM) * ppm))
        crop = cv2.getRectSubPix(img, (side, side), (float(cx), float(cy)))
        c, arm = side // 2, max(4, side // 12)
        for color, width in ((POINTER_CROSS_EDGE_COLOR, 3), (POINTER_CROSS_COLOR, 1)):
            cv2.line(crop, (c - arm, c), (c + arm, c), color, width)
            cv2.line(crop, (c, c - arm), (c, c + arm), color, width)
        return np.ascontiguousarray(crop)

    def set_display_width(self, width: int) -> None:
        """Largest width of the returned image. A front end sets it to the width on the screen."""
        self.win.display_width = width
        self.dirty = True

    def set_display_view(self, zoom: ZoomView | None) -> None:
        """The zoomed view of the front end, or None at 100%. A zoomed render
        returns only the visible region, drawn at the screen scale, so the lines
        and text stay sharp."""
        self.win.zoom = zoom
        self.dirty = True

    @contextmanager
    def _rendering(self, xf: OutTransform | None) -> Iterator[None]:
        """`_to_px` maps to the output pixels of `xf` while drawing."""
        self._xf = xf
        try:
            if xf is None:
                yield
            else:
                with style_scale(xf.style):
                    yield
        finally:
            self._xf = None

    def _render_live(self) -> np.ndarray:
        """The live video. The bases and names of the last snapshot stay on
        it, in board mm, until the next snapshot."""
        cfg, frame, view = self.cfg, self.frame, self.view
        top_down = self.top_down and view is not None
        _, rect_size = rect_transform(cfg)
        xf = self.win.out_transform(*(rect_size if top_down else (frame.shape[1], frame.shape[0])))
        with self._rendering(xf):
            if top_down:
                out = warp_board(frame, view, cfg, None if xf is None else (xf.matrix(), xf.size))
            else:
                out = frame.copy() if xf is None else xf.crop(frame)
                obs, reference = self.obs, self.monitor.reference
                corners, lost = board_corners_px(cfg, obs), (board_corners_px(cfg, reference) if reference else None)
                if xf is not None:
                    obs = {i: replace(t, corners=xf.apply(t.corners), center=xf.apply(t.center)[0]) for i, t in obs.items()}
                    corners = {k: xf.apply(p)[0] for k, p in corners.items()}
                    lost = None if lost is None else {k: xf.apply(p)[0] for k, p in lost.items()}
                draw_tags(out, obs, cfg, self.report)
                draw_board_corners(out, corners, lost)
            if view is not None:
                self._draw_board(out)
        return out if xf is not None else self.win.fit(out)

    def _minimap_on(self) -> bool:
        return self.minimap and self.map_layout is not None

    def _render_minimap(self) -> np.ndarray:
        """A drawn top-down board in place of the camera image: the layout,
        the grid, a disc for each base of the last snapshot with its name and
        health bar, and the selection. Same pixels per mm as the top-down view."""
        cfg = self.cfg
        _, (w, h) = rect_transform(cfg)
        xf = self.win.out_transform(w, h)
        if xf is not None:
            w, h = xf.size
        img = np.full((h, w, 3), MINIMAP_BACK_COLOR, np.uint8)
        with self._rendering(xf):
            (x0, y0), (x1, y1) = np.rint(self._to_px(np.array([[0.0, 0.0], [cfg.width_mm, cfg.height_mm]]))).astype(int)
            cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), MINIMAP_BOARD_COLOR, -1)
            self._draw_board(img, minimap=True)
        return img if xf is not None else self.win.fit(img)

    def _snapshot_image(self) -> tuple[np.ndarray, Any]:
        if self.dirty:
            img = self._render_snapshot()
            self.shown = (img, self.win.region)
            self.dirty = False
        return self.shown

    def _render_snapshot(self) -> np.ndarray:
        r, win = self.result, self.win
        if not r.ok:
            img = self.pipe.annotate(self.snap, r, banner=False)
            xf = win.out_transform(img.shape[1], img.shape[0])
            return win.fit(img) if xf is None else xf.crop(img)
        view = r.scratch.get("view")
        rectified = r.scratch.get("rectified") if win.top_down else None
        base = rectified if rectified is not None else self.snap
        xf = win.out_transform(base.shape[1], base.shape[0])
        with self._rendering(xf):
            if xf is None:
                img = win.base_image(self.snap, r)
            elif rectified is not None and view is not None:
                win.view = view
                img = warp_board(self.snap, view, self.cfg, (xf.matrix(), xf.size))  # the photo at the screen scale, not the rectified image made bigger
            else:
                win.view = view
                img = xf.crop(base)
            self._draw_board(img)
        return img if xf is not None else win.fit(img)

    def _draw_board(self, img: np.ndarray, minimap: bool = False) -> None:
        """Terrain, grid, the bases of the last snapshot and the selection,
        with the mapping of the shown image. `minimap`: the layout shows also
        with "Layout" off, and each base is a full disc."""
        to_px = self._to_px
        self._draw_terrain(img, to_px, always=minimap)
        if self.grid:
            draw_grid(img, self.cfg, to_px)
        if self.selected_light is not None and self.light_shown:
            draw_outline_mm(img, self._light_outlines()[self.selected_light], to_px, SELECTED_COLOR)
        if self.selected_opening is not None:
            points = self.openings[self.selected_opening].points
            draw_outline_mm(img, points, to_px, SELECTED_COLOR)
            draw_outline_mm(img, measure.offset_outline(points, measure.MM_PER_INCH), to_px, RANGE_ZONE_COLOR)
            draw_dashed_outline_mm(img, measure.offset_outline(points, OPENING_NEAR_IN * measure.MM_PER_INCH), to_px, RANGE_ZONE_COLOR)
        found = self._found()
        colors = {team: color for team, color in zip(self.team_slots, TEAM_COLORS) if team is not None}
        if minimap and found:
            labels = [x.label for x in self.session.idents] if self.session is not None else [None] * len(found)
            draw_base_discs(img, found, [NO_TEAM_COLOR if label is None else colors.get(label.partition("/")[0], NAME_SURE_COLOR) for label in labels], to_px)
        if self.session is not None:
            control = self._control(found) if self.marks else None
            if control:
                objectives = self._objectives()
                for i, k in control["objectives"]:
                    draw_objective_arrows(img, found[i].center_mm, found[i].diameter_mm, objectives[k], to_px)
            draw_idents(img, found, self.session.idents, to_px, scores=False, team_colors=colors, inside=minimap)
            self._draw_moves(img, found)  # over the names: an arrow from below ends under a name
            self._draw_proposed_move(img, found)
            bars = []
            for c, x in zip(found, self.session.idents):
                current, maximum = self._wounds_of(x.label)
                if maximum is not None:
                    bars.append((c.center_mm, c.diameter_mm, current, maximum))
            draw_health_bars(img, bars, to_px)
            draw_dead_marks(img, [(c.center_mm, c.diameter_mm) for c, x in zip(found, self.session.idents) if self._is_dead(x.label)], to_px)
            if control:
                for i, j in control["melee"]:
                    _, start, end = measure.rim_gap(found[i].center_mm, found[i].diameter_mm, found[j].center_mm, found[j].diameter_mm)
                    draw_melee_sign(img, 0.5 * (start + end), to_px)
        elif found:
            draw_bases(img, found, to_px)
        for i in self._near_opening(found):  # bases near the selected hatchway or breach point
            draw_circle_mm(img, found[i].center_mm, 0.5 * found[i].diameter_mm, to_px, RANGE_ZONE_COLOR)
        for k, t in enumerate(self._token_circles()):  # the selected token: `_draw_measure`
            if k != self.selected_token:
                draw_circle_mm(img, t.center_mm, 0.5 * t.diameter_mm, to_px, TOKEN_COLOR, heavy=False)
        self._draw_measure(img, found)
        self._draw_shot(img, found)

    def _near_opening(self, found: list) -> list[int]:
        """Indexes of the bases with the rim within `OPENING_NEAR_IN` of the
        selected hatchway or breach point."""
        if self.selected_opening is None or not found:
            return []
        points = self.openings[self.selected_opening].points
        return measure.near_polygon([c.center_mm for c in found], [c.diameter_mm for c in found], points, OPENING_NEAR_IN * measure.MM_PER_INCH)

    def _token_circles(self) -> list[Circle]:
        """The tokens as circles of `tokens_diameter_mm`, for the measurement."""
        d = self.cfg.tokens_diameter_mm
        return [Circle(np.asarray(c, float), d, d, 1.0, 0.0, 0.0) for c in self.tokens]

    def _source(self, found: list) -> Circle | None:
        """What the ring and the distance start from: the selected base or the selected token."""
        if self.selected is not None:
            return found[self.selected]
        if self.selected_token is not None:
            return self._token_circles()[self.selected_token]
        return None

    def _target_circle(self, found: list) -> Circle | None:
        """The second point of the distance: the target base or the target token."""
        if self.target is not None:
            return found[self.target]
        if self.target_token is not None:
            return self._token_circles()[self.target_token]
        return None

    def _moving(self) -> bool:
        """The movement measurement is on and applies: only to a selected base, not to a token."""
        return self.movement and self.selected is not None

    def _draw_measure(self, img: np.ndarray, found: list) -> None:
        """The selected base or token, its ring, the second base and the distance."""
        a = self._source(found)
        if a is None:
            return
        to_px, moving = self._to_px, self._moving()
        draw_circle_mm(img, a.center_mm, 0.5 * a.diameter_mm, to_px, SELECTED_COLOR)
        around = self._walls_on()
        if self.ring_in is not None and moving:
            field, outline = self._field(found)
            draw_range_mm(img, outline, to_px, MEASURE_COLOR)
        if moving:  # 1 in around each enemy: a move into it is a melee; over the movement area, so its fill does not tint it
            for i in self._enemy_indexes(found):
                draw_dashed_circle_mm(img, found[i].center_mm, 0.5 * found[i].diameter_mm + measure.MM_PER_INCH, to_px, RANGE_ZONE_COLOR)
        if self.ring_in is not None and moving:
            route = self._route(found)
            if route is not None:
                draw_move_mm(img, route[1], field.radius, route[2], route[0], to_px)
                for i in self._move_melee(found):
                    draw_melee_sign(img, found[i].center_mm, to_px, MOVE_MELEE_COLOR)
        elif self.ring_in is not None and around:
            draw_range_mm(img, self._range_around(a), to_px, MEASURE_COLOR)
        elif self.ring_in is not None:
            draw_circle_mm(img, a.center_mm, measure.ring_radius_mm(a.diameter_mm, self.ring_in), to_px, MEASURE_COLOR)
        tokens = self._token_circles()
        for c in [found[i] for i in self._in_ring(found)] + [tokens[k] for k in self._in_ring_tokens(found)]:  # other bases and tokens in the ring distance
            draw_circle_mm(img, c.center_mm, 0.5 * c.diameter_mm, to_px, RANGE_ZONE_COLOR)
        b = self._target_circle(found)
        if b is not None:
            draw_circle_mm(img, b.center_mm, 0.5 * b.diameter_mm, to_px, MEASURE_COLOR)
            if around:
                path = self._path_around(a, b)
                if path is not None:  # no line when the walls close all paths
                    draw_path_mm(img, path[1], f'{path[0] / measure.MM_PER_INCH:.2f}"', to_px)
            else:
                gap, start, end = measure.rim_gap(a.center_mm, a.diameter_mm, b.center_mm, b.diameter_mm)
                draw_rim_line(img, start, end, f'{gap / measure.MM_PER_INCH:.2f}"', to_px)

    # --- control marks --------------------------------------------------------------

    def _objectives(self) -> list[tuple[float, float]]:
        """Objective marker centres of the layout (none without a layout)."""
        return [s.center for s in self.terrain_shapes if s.kind == "objective"]

    def _control(self, found: list) -> dict[str, list[list[int]]] | None:
        """`melee`: pairs of base indexes of named operatives of two teams
        within 1 in (rim to rim); `objectives`: [base index, objective index]
        of named operatives within 1 in of an objective marker (needs a
        layout). None without names. Dead operatives are in no melee."""
        if self.session is None or not found:
            return None
        teams = [None if x.label is None else x.label.partition("/")[0] for x in self.session.idents]
        centers, diameters = [c.center_mm for c in found], [c.diameter_mm for c in found]
        alive = [None if self._is_dead(x.label) else t for x, t in zip(self.session.idents, teams)]
        named = [i for i, t in enumerate(teams) if t is not None]
        contacts = measure.objective_contacts([centers[i] for i in named], [diameters[i] for i in named], self._objectives(), self.cfg.terrain_objective_mm, self.cfg.terrain_objective_range_mm)
        return {
            "melee": [[i, j] for i, j in measure.melee_pairs(centers, diameters, alive)],
            "objectives": [[named[i], k] for i, k in contacts],
        }

    def _toggle_marks(self) -> None:
        self.marks = not self.marks
        self.dirty = True

    # --- movement -------------------------------------------------------------------

    def _enemy_indexes(self, found: list) -> list[int]:
        """Indexes of the bases of the other team than the selected base.
        Bases without a name are no enemies."""
        if self.session is None or self.selected is None:
            return []
        labels = [x.label for x in self.session.idents]
        mine = labels[self.selected]
        if mine is None:
            return []
        team = mine.partition("/")[0]
        return [i for i, label in enumerate(labels[: len(found)]) if label is not None and label.partition("/")[0] != team]

    def _enemies(self, found: list) -> list[tuple[tuple[float, float], float]]:
        """(centre, diameter) of the enemy bases: they block the movement of the selected base."""
        return [((float(found[i].center_mm[0]), float(found[i].center_mm[1])), float(found[i].diameter_mm)) for i in self._enemy_indexes(found)]

    def _move_melee(self, found: list) -> list[int]:
        """Indexes of the enemy bases that the move to the pointer comes
        within 1 in of (rim to rim), at any point of the move."""
        route = self._route(found)
        if route is None:
            return []
        a = found[self.selected]
        return [i for i in self._enemy_indexes(found) if measure.path_distance(route[1], found[i].center_mm) < 0.5 * a.diameter_mm + 0.5 * found[i].diameter_mm + measure.MM_PER_INCH]

    def _toggle_avoid_melee(self) -> None:
        self.avoid_melee = not self.avoid_melee
        self.dirty = True

    def _field(self, found: list) -> tuple[moves.MoveField, list[np.ndarray]]:
        """Movement field of the selected base for the ring distance, and its outline."""
        a, enemies = found[self.selected], self._enemies(found)
        # The base can go through all other bases, but it cannot stop on one.
        friends = [(xy, d) for i, c in enumerate(found) if i != self.selected for xy, d in [((float(c.center_mm[0]), float(c.center_mm[1])), float(c.diameter_mm))] if (xy, d) not in enemies]
        avoid = measure.MM_PER_INCH if self.avoid_melee else 0.0
        key = (self.map_layout, frozenset(self.opened), self._base_key(a), self.ring_in, tuple(enemies), tuple(friends), avoid)
        if self._move_field is None or self._move_field[0] != key:
            size = (self.cfg.width_mm, self.cfg.height_mm)
            rects, gaps = (), ()
            if self.map_layout is not None:
                shapes = self._shapes_now()
                xs, ys = self.cfg.grid_lines_mm()
                rects, gaps = walls.obstacles(shapes, size, (xs[0], ys[0], xs[-1], ys[-1]), also=walls.BLOCK_KINDS), walls.open_gaps(shapes)
            field = moves.move_field(a.center_mm, a.diameter_mm, self.ring_in, rects, gaps, enemies, size, friends, avoid)
            self._move_field = (key, field, field.outline())
            self._move_route = None
        return self._move_field[1], self._move_field[2]

    def _route(self, found: list):
        """The increments from the selected base to the pointer, or None."""
        if not self.movement or self.selected is None or self.ring_in is None or self.hover_mm is None or not found:
            return None
        field, _ = self._field(found)
        key = (self._move_field[0], float(self.hover_mm[0]), float(self.hover_mm[1]))
        if self._move_route is None or self._move_route[0] != key:
            self._move_route = (key, field.route(self.hover_mm))
        return self._move_route[1]

    def _move_state(self) -> dict[str, Any] | None:
        """`in`: inches of the move to the pointer, `increments`: inches of each straight increment."""
        route = self._route(self._found())
        return None if route is None else {"in": int(route[0]), "increments": [int(c) for c in route[2]]}

    def _toggle_movement(self) -> None:
        self._stop_shooting(restore=False)  # a new measurement replaces the paused one
        self.movement = not self.movement
        self.move_locked = False
        if self.movement and self.selected is not None:
            self.target = self.target_token = None  # no second base while the movement is measured
        self.dirty = True

    def _hover(self, x: float | None, y: float | None) -> None:
        """The mouse pointer is at this pixel of the image (None: not on the image)."""
        if self.shot_locked or self.move_locked:
            return
        at = None if x is None or y is None or not self._mapped() else self._to_mm(x, y)
        if (at is None) != (self.hover_mm is None) or (at is not None and not np.allclose(at, self.hover_mm)):
            self.hover_mm = at
            if (self.movement and self.ring_in is not None) or self.shooting:
                self.dirty = True

    # --- shooting -------------------------------------------------------------------

    def _toggle_shooting(self) -> None:
        """"Shoot at": targeting lines from the pointer to the selected base.
        Again (or `Esc`): stop."""
        if not self.shooting and self.selected is None:
            self.notice.say("click a base first")
            return
        if self.shooting:
            self._stop_shooting(restore=True)
        else:
            # the measurement (ring, second base, movement) waits until "Shoot at" stops
            self._paused_measure = (self.ring_in, self.target, self.target_token, self.movement)
            self.ring_in = self.target = self.target_token = None
            self.movement = self.move_locked = False
            self.shooting = True
        self.dirty = True

    def _stop_shooting(self, restore: bool) -> None:
        """Stop "Shoot at". `restore`: bring back the measurement that it paused."""
        paused, self._paused_measure = self._paused_measure, None
        self.shooting = self.shot_locked = False
        if restore and paused is not None:
            self.ring_in, self.target, self.target_token, self.movement = paused

    def _lock_at(self, x: float, y: float) -> None:
        """A left click while "Shoot at" is on, or on the movement area of a
        base with a ring: keep the shot or the route where the click is."""
        self.hover_mm = self._to_mm(x, y)
        if self.shooting:
            self.shot_locked = True
            self.notice.say("Shot locked. Push Unlock to move it.")
        else:
            self.move_locked = True
            self.notice.say("Movement locked. Push Unlock to move it.")
        self.dirty = True

    def _can_move_to(self, x: float, y: float) -> bool:
        """The pixel is on the movement area: the selected base has a route to it."""
        found = self._found()
        return bool(found) and self._field(found)[0].route(self._to_mm(x, y)) is not None

    def _unlock(self) -> None:
        """The pointer moves the shot or the route again."""
        if self.shot_locked or self.move_locked:
            self.shot_locked = self.move_locked = False
            self.dirty = True

    def _shooter_index(self, found: list) -> int | None:
        """The base under the pointer when it is not the selected base and
        not of the same team (a base without a name can be the shooter)."""
        if self.hover_mm is None:
            return None
        i = measure.base_at([c.center_mm for c in found], [c.diameter_mm for c in found], self.hover_mm, reach_mm=0.0)
        if i is None or i == self.selected:
            return None
        labels = [x.label for x in self.session.idents] if self.session is not None else []
        mine = labels[self.selected] if self.selected < len(labels) else None
        theirs = labels[i] if i < len(labels) else None
        if mine is not None and theirs is not None and mine.partition("/")[0] == theirs.partition("/")[0]:
            return None
        return i

    def _aim(self, found: list) -> tuple[shoot.Shot | None, int | None]:
        """The targeting lines from the pointer to the selected base and the
        shooter base under the pointer (kept until the pointer, a base or the
        terrain changes). (None, None) when "Shoot at" is off."""
        if not self.shooting or self.selected is None or self.hover_mm is None or self.selected >= len(found):
            return None, None
        a = found[self.selected]
        shooter = self._shooter_index(found)
        key = (
            self.map_layout,
            self._light_version,
            frozenset(self.opened),
            self._base_key(a),
            float(self.hover_mm[0]),
            float(self.hover_mm[1]),
            None if shooter is None else self._base_key(found[shooter]),
        )
        if self._shot is None or self._shot[0] != key:
            base = None if shooter is None else (found[shooter].center_mm, found[shooter].diameter_mm)
            self._shot = (key, shoot.aim(self.hover_mm, a.center_mm, a.diameter_mm, self._heavy_rects(), base, light=self._cover_outlines()), shooter)
        return self._shot[1], self._shot[2]

    def _light_outlines(self, cover: bool = False) -> list[np.ndarray]:
        """Outlines of the light terrain, in board mm, in the order of
        `selected_light`. `cover`: only the ones that give cover (no covered
        card symbol)."""
        return [s.points for s in self.terrain_shapes if s.kind == "light" and not (cover and s.covered)]

    def _cover_outlines(self) -> list[np.ndarray]:
        """Outlines of the terrain that gives cover only: the light terrain
        that gives cover (`_light_outlines(cover=True)`), then the light stubs."""
        return self._light_outlines(cover=True) + [s.points for s in self.terrain_shapes if s.kind == "light_stub"]

    def _heavy_rects(self) -> np.ndarray:
        """Heavy terrain of the layout: walls, pillars, closed hatchways and
        breach points, heavy standalone terrain and heavy stubs."""
        if self.map_layout is None:
            return np.zeros((0, 4))
        return walls.obstacles(self._shapes_now(), also=walls.HEAVY_KINDS)

    def _draw_shot(self, img: np.ndarray, found: list) -> None:
        """1 in around the target and the shooter, the targeting lines, the
        intervening heavy terrain and the light terrain that gives cover."""
        if not self.shooting or self.selected is None or self.selected >= len(found):
            return
        to_px, a = self._to_px, found[self.selected]
        draw_dashed_circle_mm(img, a.center_mm, 0.5 * a.diameter_mm + measure.MM_PER_INCH, to_px, RANGE_ZONE_COLOR)
        shot, shooter = self._aim(found)
        if shooter is not None:
            b = found[shooter]
            draw_dashed_circle_mm(img, b.center_mm, 0.5 * b.diameter_mm + measure.MM_PER_INCH, to_px, RANGE_ZONE_COLOR)
        if shot is not None:
            outlines = self._cover_outlines()
            draw_targeting_mm(img, shoot.facing_outline(shot.origin, a.center_mm, a.diameter_mm), shot.pieces, to_px, light_mm=[outlines[k] for k in shot.light])

    def _shot_state(self) -> dict[str, Any] | None:
        """`obscured`: from the heavy terrain in the targeting lines;
        `in_cover`: from heavy or light terrain (`cover_by`: "heavy", "light",
        "both" or None); `too_near`: terrain is in the target zone, but the
        target is within 2 in of the shooter; `intervening`: heavy pieces;
        `shooter`: base index under the pointer. None while "Shoot at" is off
        or the pointer is off the board or on the target."""
        shot, shooter = self._aim(self._found())
        if shot is None:
            return None
        return {
            "obscured": shot.obscured,
            "in_cover": shot.in_cover,
            "cover_by": shot.cover_by,
            "too_near": shot.too_near,
            "intervening": len(shot.pieces),
            "shooter": shooter,
        }

    # --- measurement around walls ---------------------------------------------------

    def _walls_on(self) -> bool:
        return self.around_walls and self.map_layout is not None

    def _nav(self) -> tuple[Any, walls.Navigator]:
        """The navigator of the layout with its open openings, and its key."""
        key = (self.map_layout, frozenset(self.opened))
        if self._navigator is None or self._navigator[0] != key:
            size = (self.cfg.width_mm, self.cfg.height_mm)
            xs, ys = self.cfg.grid_lines_mm()
            rects = walls.obstacles(self._shapes_now(), size, (xs[0], ys[0], xs[-1], ys[-1]))
            self._navigator = (key, walls.Navigator(rects, size))
        return self._navigator

    @staticmethod
    def _base_key(c) -> tuple[float, float, float]:
        return (float(c.center_mm[0]), float(c.center_mm[1]), float(c.diameter_mm))

    def _path_around(self, a, b) -> tuple[float, np.ndarray] | None:
        """Shortest path between two base rims around the walls (kept until a base or the terrain changes)."""
        nav_key, nav = self._nav()
        key = (nav_key, self._base_key(a), self._base_key(b))
        if self._wall_path is None or self._wall_path[0] != key:
            self._wall_path = (key, nav.path(a.center_mm, a.diameter_mm, b.center_mm, b.diameter_mm))
        return self._wall_path[1]

    def _range_around(self, a) -> list[np.ndarray]:
        """Outline of the area within the ring distance of the base, around the walls."""
        nav_key, nav = self._nav()
        key = (nav_key, self._base_key(a), self.ring_in)
        if self._wall_range is None or self._wall_range[0] != key:
            self._wall_range = (key, nav.reach(a.center_mm, a.diameter_mm, self.ring_in * measure.MM_PER_INCH))
        return self._wall_range[1]

    def _in_ring(self, found: list) -> list[int]:
        """Indexes of the other bases with the rim within the ring distance of
        the selected base or token (around the walls when that is on). Empty while
        movement is measured."""
        return self._in_ring_both(found)[0]

    def _in_ring_tokens(self, found: list) -> list[int]:
        """`_in_ring` for the tokens: indexes in `tokens`, without the selected token."""
        return self._in_ring_both(found)[1]

    def _in_ring_both(self, found: list) -> tuple[list[int], list[int]]:
        """(base indexes, token indexes) in the ring distance, kept until a base, a token or the terrain changes."""
        a = self._source(found)
        tokens = self._token_circles()
        if a is None or not self.ring_in or self._moving() or not (found or tokens):
            return [], []
        reach = self.ring_in * measure.MM_PER_INCH
        around = self._walls_on()
        nav_key, nav = self._nav() if around else (None, None)
        key = (nav_key, self.selected, self.selected_token, self._base_key(a), self.ring_in, tuple(self._base_key(c) for c in found), tuple(self.tokens))
        if self._ring_bases is None or self._ring_bases[0] != key:

            def near(b) -> bool:
                if around:
                    path = nav.path(a.center_mm, a.diameter_mm, b.center_mm, b.diameter_mm)
                    gap = np.inf if path is None else path[0]
                else:
                    gap = measure.rim_gap(a.center_mm, a.diameter_mm, b.center_mm, b.diameter_mm)[0]
                return gap <= reach

            bases = [i for i, b in enumerate(found) if i != self.selected and near(b)]
            near_tokens = [k for k, t in enumerate(tokens) if k != self.selected_token and near(t)]
            self._ring_bases = (key, (bases, near_tokens))
        return self._ring_bases[1]

    def _toggle_around_walls(self) -> None:
        self.around_walls = not self.around_walls
        self.dirty = True

    # --- mapping of the shown image -------------------------------------------------

    def _shown_view(self) -> tuple[bool, Any]:
        """(top-down, BoardView) of the image on the screen. The view is None
        when the live frame has no board fit."""
        if self._minimap_on():
            return True, None
        if self.frozen:
            return self.win.top_down, self.win.view
        return self.top_down and self.view is not None, self.view

    def _mapped(self) -> bool:
        """The shown image has a board mapping."""
        top_down, view = self._shown_view()
        return top_down or view is not None

    def _to_px(self, pts_mm) -> np.ndarray:
        """Board mm -> pixels of the image that is being drawn: source pixels
        (before `fit`), or output pixels of a zoomed render."""
        px = self._src_px(pts_mm)
        return px if self._xf is None else self._xf.apply(px)

    def _src_px(self, pts_mm) -> np.ndarray:
        """Board mm -> pixels of the shown source image, before `fit`."""
        top_down, view = self._shown_view()
        if top_down:
            return mm_to_rect(self.cfg, pts_mm)
        return view.mm_to_px(np.asarray(pts_mm, float).reshape(-1, 2))

    def _to_mm(self, x: float, y: float) -> np.ndarray | None:
        """Pixel of the returned image -> board mm, or None without a mapping."""
        if self.frozen and not self._minimap_on():
            return self.win.to_mm(x, y)
        top_down, view = self._shown_view()
        px = np.array([[x / self.win.scale, y / self.win.scale]])
        if top_down:
            return (px / self.cfg.rectify_px_per_mm - self.cfg.rectify_margin_mm)[0]
        return None if view is None else view.px_to_mm(px)[0]

    # --- state ------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        """All that a front end can show. JSON-safe."""
        if self.frozen and not self._minimap_on():
            self._snapshot_image()  # brings the scale and the view up to date
        s = self.session
        current = self.notice.current()
        self._update_kill_scores()
        return {
            "mode": "snapshot" if self.frozen else "live",
            "busy": self.busy,
            "model_ready": self._model_ready(),
            "progress": self._progress_state(),
            "top_down": self.win.top_down if self.frozen else self.top_down,
            "grid": self.grid,
            "terrain": self.terrain,
            "zones": self.zones,
            "keys": self.keys,
            "light_shown": self.light_shown,
            "minimap": self._minimap_on(),
            "marks": self.marks,
            "control": self._control(self._found()) if self.marks else None,
            "around_walls": self.around_walls,
            "movement": self.movement,
            "avoid_melee": self.avoid_melee,
            "move_melee": self._move_melee(self._found()),
            "move": self._move_state(),
            "shooting": self.shooting,
            "shot": self._shot_state(),
            "shot_locked": self.shot_locked,
            "move_locked": self.move_locked,
            "terrain_types": sorted(set(self.types.values())),
            "terrain_type": self.terrain_type,
            "terrain_pending": self._pending_type,
            "map_layouts": [e.name for e in self.maps if e.type_id == self._type_id()],
            "map_layout": self.map_layout,
            "drift": self._drift_state(),
            "camera": self.camera_up,
            "lens": self.lens.source,
            "resolution": None if self.frame is None else [int(self.frame.shape[1]), int(self.frame.shape[0])],  # newest frame
            "teams": sorted(self.gallery.team_dirs) if self.gallery is not None else self.teams,
            "team_choices": list(self.team_choices),
            "team_slots": list(self.team_slots),
            "rosters": self._rosters_state(),
            "scores": [x.to_dict(self._tac_ops_of(slot)) for slot, x in enumerate(self.scores)],
            "turn": self.turn,
            "turns": list(sc.TURNS),
            "crit_op": self.crit_op,
            "crit_ops": list(sc.CRIT_OPS),
            "reference_set": self.pipe.has_reference,
            "reference_stale": list(self.reference_stale),
            "reference_align": self.pipe.reference_options.align,
            "reference_light": self.pipe.reference_options.light,
            "snapshot_ok": None if self.result is None else bool(self.result.ok),
            "naming": s is not None,
            "bases": self._bases_state(),
            "selected": self.selected,
            "selected_operative": self.selected_operative,
            "selected_label": self._selected_label(),
            "adding": self.adding,
            "new_base": self.new_base,
            "right_click": self.right_click,
            "selected_opening": None if self.selected_opening is None else {"index": self.selected_opening, "kind": self.openings[self.selected_opening].kind, "open": self.selected_opening in self.opened},
            "near_opening": self._near_opening(self._found()),
            "light": self._light_state(),
            "selected_light": None if self.selected_light is None else self._light_state()[self.selected_light],
            "locating_light": self.locating_light,
            "tokens": self._tokens_state(),
            "selected_token": None if self.selected_token is None else self._tokens_state()[self.selected_token],
            "locating_token": self.locating_token,
            "light_files": sorted(self.pieces),
            "light_can_locate": self.terrain_map is not None and any(item.key in self.pieces for item in self.terrain_map.light),
            "openings": [{"index": i, "kind": sh.kind, "open": i in self.opened} for i, sh in enumerate(self.openings)],
            "selected_wounds": self._selected_wounds_state(),
            "target": self.target,
            "target_token": self.target_token,
            "ring_in": self.ring_in,
            "in_ring": self._in_ring(self._found()),
            "in_ring_tokens": self._in_ring_tokens(self._found()),
            "distance": self._distance_state(),
            "candidates": self._candidates_state(),
            "copy_choices": self._copy_choices_state(),
            "can_undo": s is not None and bool(s.added),
            "unconfirmed": 0 if s is None else sum(x.label is not None and not x.confirmed for x in s.idents),
            "notice": None if current is None else {"text": current[0], "level": self.notice.level},
            "debug": {
                "tags": None if self.report is None else int(self.report.visible),
                "fit_max_mm": None if self.view is None else _num(self.view.reproj_max_mm),
                "fps": _num(self.meter.fps),
                "detect_ms": _num(self.detect_ms),
            },
        }

    def _drift_state(self) -> dict[str, Any] | None:
        r = self.report
        if r is None:
            return None
        return {
            "status": r.status.name,
            "ok": bool(r.ok),
            "text": r.summary(),
            "lost": [int(i) for i in r.lost],
            "card": None if r.card is None else int(r.card),
        }

    def _found(self) -> list:
        """The bases of a snapshot that passed, else an empty list."""
        if self.result is None or not self.result.ok:
            return []
        return self.result.scratch.get("bases") or []

    def _distance_state(self) -> dict[str, Any] | None:
        """`around`: measured around the walls; then `mm` and `in` are None when there is no path."""
        found = self._found()
        a = self._source(found)
        b = self._target_circle(found)
        if a is None or b is None:
            return None
        if self._walls_on():
            path = self._path_around(a, b)
            if path is None:
                return {"mm": None, "in": None, "around": True}
            return {"mm": _num(path[0]), "in": _num(path[0] / measure.MM_PER_INCH), "around": True}
        gap = measure.rim_gap(a.center_mm, a.diameter_mm, b.center_mm, b.diameter_mm)[0]
        return {"mm": _num(gap), "in": _num(gap / measure.MM_PER_INCH), "around": False}

    def _positions_px(self, centers_mm: list) -> list[list[float] | None]:
        """Window pixels (whole image at 100%) of board points; None each
        without a board mapping (live frame without a board fit)."""
        if not centers_mm or not self._mapped():
            return [None] * len(centers_mm)
        px = np.asarray(self._src_px(np.array(centers_mm, float).reshape(-1, 2)), float).reshape(-1, 2) * self.win.scale
        return [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in px]

    def _tokens_state(self) -> list[dict[str, Any]]:
        positions = self._positions_px([np.asarray(c, float) for c in self.tokens])
        return [{"index": k, "center_mm": [round(float(c[0]), 1), round(float(c[1]), 1)], "diameter_mm": float(self.cfg.tokens_diameter_mm), "position_px": p} for k, (c, p) in enumerate(zip(self.tokens, positions))]

    def _bases_state(self) -> list[dict[str, Any]]:
        found = self._found()
        if not found:
            return []
        positions = self._positions_px([c.center_mm for c in found])
        idents = self.session.idents if self.session is not None else [None] * len(found)
        return [
            {
                "index": i,
                "diameter_mm": float(c.diameter_mm),
                "label": None if x is None else x.label,
                "type_label": None if x is None or x.label is None else idt.type_of(x.label),
                "copy": None if x is None or x.label is None else idt.copy_number(x.label),
                "name": None if x is None or x.label is None else idt.display_name(x.label),
                "score": None if x is None else _num(x.score),
                "sure": x is not None and bool(x.sure),
                "confirmed": x is not None and bool(x.confirmed),
                "wounds": self._wounds_of(None if x is None else x.label)[0],
                "max_wounds": self._wounds_of(None if x is None else x.label)[1],
                "dead": x is not None and self._is_dead(x.label),
                "model": None if x is None else self.models.get(x.label),
                "model_name": None if x is None or x.label not in self.models else idt.display_name(self.models[x.label]),
                "model_locked": x is not None and x.label in self.model_locked,
                "position_px": p,
            }
            for i, (c, x, p) in enumerate(zip(found, idents, positions))
        ]

    def _candidates_state(self) -> list[dict[str, Any]]:
        """The "Change operative" list of the selected base: one row for each
        model (original or `counts_as` variant) of each allowed type, best
        score first, then an "Auto model" row when the base's type has
        variants. No copy rows: `copy_choices` has them."""
        s, i = self.session, self.selected
        if s is None or i is None:
            return []
        x = s.idents[i]
        scores = dict(x.candidates)
        own = None if x.label is None else self._canonical(idt.type_of(x.label))
        variants = bool(self._model_labels(x.label))
        model = self.models.get(x.label) if variants else own
        locked = variants and x.label in self.model_locked
        guess = self._proposed() if i == self.new_base else None
        best = None if guess is None else x.candidates[0][0]  # the model of the proposed operative
        out = []
        for label in s.menu(i):
            current = label == model
            out.append({"label": label, "name": idt.display_name(label), "type_label": self._canonical(label), "score": _num(scores.get(label)), "current": current, "locked": current and locked, "auto": False, "proposed": label == best})
        if variants:
            out.append({"label": own, "name": "Auto model", "type_label": own, "score": None, "current": not locked, "locked": False, "auto": True})
        return out

    def _copy_choices_state(self) -> list[dict[str, Any]]:
        """The "Change ID" list of the selected base: the copies in play of its
        type. Empty when fewer than two copies are in play."""
        s, i = self.session, self.selected
        if s is None or i is None or s.idents[i].label is None:
            return []
        label = s.idents[i].label
        op = self._type_op(label)
        copies = [] if op is None or op.max == 1 else self._copies_of(op.label)
        if len(copies) < 2:
            return []
        return [{"label": c, "name": idt.display_name(c), "copy": idt.copy_number(c), "wounds": self._wounds_of(c)[0], "max_wounds": self._wounds_of(c)[1], "current": c == label} for c in copies]

    def _canonical(self, label: str) -> str:
        return self.gallery.canonical(label) if self.gallery is not None else label

    def _operatives_of(self, team: str) -> list[idt.Operative]:
        if team not in self._team_ops:
            try:
                self._team_ops[team] = idt.team_operatives(team, Path(self.gallery_root) / team)
            except (OSError, ValueError) as exc:
                self.notice.error(f"team {team}: {exc}")
                self._team_ops[team] = []
        return self._team_ops[team]

    def _team_info(self, team: str) -> idt.TeamInfo:
        if team not in self._team_infos:
            try:
                self._team_infos[team] = idt.read_team_info(Path(self.gallery_root) / team)
            except (OSError, ValueError) as exc:
                self.notice.error(f"team {team}: {exc}")
                self._team_infos[team] = idt.TeamInfo()
        return self._team_infos[team]

    def _tac_ops_of(self, slot: int) -> list[str]:
        """Tac Op choices of one side: from the archetypes of its team."""
        team = self.team_slots[slot]
        return [] if team is None else sc.tac_ops_for(self._team_info(team).archetypes)

    def _rosters_state(self) -> list[dict[str, Any] | None]:
        """The operatives of the team of each side, with the base that has
        their name in the last snapshot."""
        idents = self.session.idents if self.session is not None and self._found() else []
        out: list[dict[str, Any] | None] = []
        for slot, team in enumerate(self.team_slots):
            if team is None:
                out.append(None)
                continue
            rows = []
            for op in self._listed(slot):
                found = [(i, x) for i, x in enumerate(idents) if x.label == op.label]
                found.sort(key=lambda ix: not ix[1].confirmed)  # a confirmed name first
                i, x = found[0] if found else (None, None)
                rows.append(
                    {
                        "label": op.label,
                        "type_label": op.type_label,
                        "copy": op.copy,
                        "name": op.display,
                        "base_mm": op.base_mm,
                        "base_index": i,
                        "score": None if x is None else _num(x.score),
                        "confirmed": x is not None and bool(x.confirmed),
                        "wounds": self._wounds_of(op.label)[0],
                        "max_wounds": op.wounds,
                        "dead": self._is_dead(op.label),
                    }
                )
            in_play = self._copies_in_play()
            # Operatives that can go in the list: not in it, or with fewer copies than their `max`.
            missing = [{"label": op.label, "name": op.name, "max": op.max, "copies_in_play": in_play.get(op.label, 0)} for op in self._operatives_of(team) if in_play.get(op.label, 0) < op.max]
            out.append({"team": team, "operatives": rows, "missing": missing})
        return out

    # --- team lists -------------------------------------------------------------

    def _listed(self, slot: int) -> list[idt.Operative]:
        """Operatives in the team list of one side, by maximum wounds (highest
        first): one entry for each copy (`copy` set) of an operative with
        `max` > 1. A new list (`in_play` None) has `default_copies` of each
        operative."""
        team = self.team_slots[slot]
        if team is None:
            return []
        ops = self._operatives_of(team)
        if self.in_play[slot] is None:
            out = [replace(op, copy=k) if op.max > 1 else op for op in ops for k in range(1, op.default_copies + 1)]
        else:
            by_label = {op.label: op for op in ops}
            out = []
            for label in self.in_play[slot]:
                op, k = by_label.get(idt.type_of(label)), idt.copy_number(label)
                if op is not None and (k is None) == (op.max == 1) and (k is None or k <= op.max):
                    out.append(op if k is None else replace(op, copy=k))
        # Maximum wounds, highest first (no value last); the copies of one type stay together in copy order,
        # equal wounds keep the order of the file.
        first = {}
        for op in out:
            first.setdefault(op.type_label, len(first))
        return sorted(out, key=lambda op: (-(op.wounds or 0) if op.wounds is not None else 1, first[op.type_label], op.copy or 0))

    def _type_op(self, label: str | None) -> idt.Operative | None:
        """The team file operative of a type label or a copy label."""
        if label is None:
            return None
        t = idt.type_of(label)
        team = idt.split_label(t)[0]
        if team not in self.team_choices:
            return None
        return next((o for o in self._operatives_of(team) if o.label == t), None)

    def _copies_of(self, type_label: str) -> list[str]:
        """Labels of the copies in play of an operative type: from the team
        list of its side, else (the team is on no side) all `max` copies."""
        op = self._type_op(type_label)
        if op is None:
            return []
        if op.team in self.team_slots:
            slot = self.team_slots.index(op.team)
            return [o.label for o in self._listed(slot) if o.type_label == op.label]
        return [idt.copy_label(op.label, k) for k in range(1, op.max + 1)] if op.max > 1 else [op.label]

    def _copies_in_play(self) -> dict[str, int]:
        """Type label -> copies in the team lists (teams on a side only)."""
        out: dict[str, int] = {}
        for slot in range(TEAM_SLOTS):
            for op in self._listed(slot):
                out[op.type_label] = out.get(op.type_label, 0) + 1
        return out

    def _out_of_play(self) -> set[str]:
        """Labels of operatives that were removed from a team list (no copy in play)."""
        out: set[str] = set()
        for slot, team in enumerate(self.team_slots):
            if team is not None:
                listed = {op.type_label for op in self._listed(slot)}
                out |= {op.label for op in self._operatives_of(team) if op.label not in listed}
        return out

    def _update_roster(self) -> None:
        """Base sizes of the operatives in play (also for the b key, before
        the gallery loads), and the operatives that identification skips."""
        if any(t is not None for t in self.team_slots):
            sizes = [op.base_mm for slot in range(TEAM_SLOTS) for op in self._listed(slot)]
            self.pipe.set_roster(None if not sizes or any(s is None for s in sizes) else tuple(sorted(set(sizes))))
        else:
            self.pipe.set_roster(idt.roster_sizes(self.gallery_root, self.teams or self.team_choices))
        if self.gallery is not None:
            self.gallery.out_of_play = self._out_of_play()
            self.gallery.copies = self._copies_in_play()

    def _roster_add(self, slot: int, label: str) -> None:
        """Put an operative of the side's team at the end of its team list.
        For an operative with `max` > 1, a type label adds its lowest free
        copy; a copy label adds that copy."""
        if not self._valid_slot(slot):
            return
        team = self.team_slots[slot]
        listed = [op.label for op in self._listed(slot)]
        op = self._type_op(label) if team is not None else None
        k = idt.copy_number(label)
        if op is None or op.team != team or (op.max == 1 and k is not None) or (k is not None and k > op.max):
            self.notice.error(f"{label} cannot be added to this team list")
            return
        if op.max > 1:
            free = [idt.copy_label(op.label, n) for n in range(1, op.max + 1) if idt.copy_label(op.label, n) not in listed]
            if k is None and not free:
                self.notice.error(f"{op.name}: all {op.max} copies are in the team list")
                return
            label = free[0] if k is None else label
        if label in listed:
            self.notice.error(f"{idt.display_name(label)} cannot be added to this team list: it is in it already")
            return
        self.in_play[slot] = [*listed, label]
        self._update_roster()
        name = idt.display_name(label)
        self.notice.say(f"{name} added: push space to identify the operatives again" if self.result is not None else f"{name} added")

    def _roster_remove(self, slot: int) -> None:
        """Remove the selected operative from the team list of one side:
        identification does not give its name any more."""
        if not self._valid_slot(slot):
            return
        label = self._selected_label()
        listed = [op.label for op in self._listed(slot)]
        if label not in listed:
            self.notice.say("select an operative of this team list first")
            return
        self.in_play[slot] = [x for x in listed if x != label]
        if idt.copy_number(label) is not None:  # a copy that comes back starts again
            self.wounds.pop(label, None)
            self.positions.pop(label, None)
        self._drop_model(label)
        self._set_selected(None)
        self._update_roster()
        self.notice.say(f"{idt.display_name(label)} removed" + (": push space to identify the operatives again" if self.result is not None else ""))

    # --- game state -------------------------------------------------------------

    def _max_wounds(self, label: str | None) -> int | None:
        """Maximum wounds of an operative label, from its team file."""
        op = self._type_op(label)
        return None if op is None else op.wounds

    def _wounds_of(self, label: str | None) -> tuple[int | None, int | None]:
        """(current, maximum) wounds of an operative label. Both None when
        the team file has no maximum. An operative starts with all its wounds."""
        maximum = self._max_wounds(label)
        if maximum is None:
            return None, None
        return min(self.wounds.get(label, maximum), maximum), maximum

    def _is_dead(self, label: str | None) -> bool:
        """An operative with 0 wounds is dead."""
        return self._wounds_of(label)[0] == 0

    def _kill_grades(self) -> list[int]:
        """Kill grade of each side: from the not expendable operatives in the
        enemy team list (starting number) and how many of them are dead."""
        grades = []
        for slot in range(TEAM_SLOTS):
            enemy = [op for op in self._listed(TEAM_SLOTS - 1 - slot) if not op.expendable]
            grades.append(sc.kill_grade(len(enemy), sum(self._is_dead(op.label) for op in enemy)))
        return grades

    def _update_kill_scores(self) -> None:
        """Kill Op of each side is automatic (`score.kill_scores`)."""
        for score, (grade, bonus) in zip(self.scores, sc.kill_scores(self._kill_grades())):
            score.kill_grade, score.kill_bonus = grade, bonus

    def _selected_label(self) -> str | None:
        """Label of the selected base, else of the operative selected in a team list."""
        s, i = self.session, self.selected
        if i is None:
            return self.selected_operative
        if s is None or i >= len(s.idents):
            return None
        return s.idents[i].label

    def _selected_wounds_state(self) -> dict[str, Any] | None:
        """Wounds of the selected base: None without a named base, `max`
        None when the team file has no maximum wounds."""
        label = self._selected_label()
        if label is None:
            return None
        current, maximum = self._wounds_of(label)
        return {"label": label, "name": idt.display_name(label), "current": current, "max": maximum}

    def _valid_slot(self, slot: int) -> bool:
        if isinstance(slot, bool) or slot not in range(TEAM_SLOTS):
            self.notice.error(f"no team slot {slot!r}")
            return False
        return True

    def _score_of(self, slot: int) -> sc.Score | None:
        return self.scores[slot] if self._valid_slot(slot) else None

    def _score_skull(self, slot: int, category: str, tp: int | None, skull: int) -> None:
        """A click on a score skull of one side (see `score.skull_value`)."""
        score = self._score_of(slot)
        if score is None:
            return
        try:
            score.click_skull(category, tp, skull)
        except ValueError as exc:
            self.notice.error(str(exc))

    def _score_tac_op(self, slot: int, name: str | None) -> None:
        """The Tac Op of one side, or None. Only a Tac Op of the team's archetypes."""
        score = self._score_of(slot)
        if score is None:
            return
        if name is not None and name not in self._tac_ops_of(slot):
            self.notice.error(f"{name!r} is not a Tac Op of the archetypes of this team")
            return
        score.tac_op = name

    def _score_primary(self, slot: int, value: str) -> None:
        score = self._score_of(slot)
        if score is None:
            return
        try:
            score.set_primary(value)
        except ValueError as exc:
            self.notice.error(str(exc))

    def _score_cp(self, slot: int, delta: int) -> None:
        """Add `delta` command points to one side (never less than 0)."""
        score = self._score_of(slot)
        if score is None:
            return
        if isinstance(delta, bool) or not isinstance(delta, int):
            self.notice.error(f"delta must be a whole number, not {delta!r}")
            return
        score.add_cp(delta)

    def _game_turn(self, delta: int) -> None:
        """Add `delta` to the turning point, kept in `score.TURNS`."""
        if isinstance(delta, bool) or not isinstance(delta, int):
            self.notice.error(f"delta must be a whole number, not {delta!r}")
            return
        self.turn = min(max(self.turn + delta, sc.TURNS[0]), sc.TURNS[-1])

    def _game_crit_op(self, name: str | None) -> None:
        """The Crit Op of the game, or None. Only a name of `score.CRIT_OPS`."""
        if name is not None and name not in sc.CRIT_OPS:
            self.notice.error(f"{name!r} is not a Crit Op")
            return
        self.crit_op = name

    def _set_wounds(self, value: int, label: str | None = None) -> None:
        """Set the current wounds of an operative (default: the selected
        base), limited to 0 .. maximum."""
        label = self._selected_label() if label is None else label
        if label is None:
            self.notice.say("select a named operative first")
            return
        name = idt.display_name(label)
        maximum = self._max_wounds(label)
        if maximum is None:
            self.notice.error(f"{name} has no maximum wounds: add wounds to team.toml (battlesight enroll --wounds)")
            return
        try:
            value = int(value)
        except (TypeError, ValueError):
            self.notice.error(f"wounds must be a whole number, not {value!r}")
            return
        self.wounds[label] = max(0, min(value, maximum))
        self.dirty = True

    def _add_wounds(self, delta: int) -> None:
        label = self._selected_label()
        current = self._wounds_of(label)[0]
        self._set_wounds(delta if current is None else current + delta)

    def _toggle_opening(self) -> None:
        """Open a closed hatchway or breach point, or close an open one."""
        i = self.selected_opening
        if i is None:
            self.notice.say("click a hatchway or a breach point first")
            return
        self.opened ^= {i}
        self.dirty = True

    # --- actions ----------------------------------------------------------------

    def dispatch(self, action_id: str, **args) -> None:
        """Do one action of `ACTIONS`. An unknown or a shell action is a KeyError.
        Each action but those of `NO_AUTOSAVE` saves the state (`autosave`)."""
        self._handlers[action_id](**args)
        if action_id not in NO_AUTOSAVE:
            self.autosave()

    def autosave(self) -> None:
        """Write the game state to the auto-save folder of this run. It never
        raises: a problem is a notice (once for the same text)."""
        if not self.autosave_enabled:
            return
        try:
            savestate.write(self, self.autosave_path, self._save_cache)
            self._save_problem = None
        except (OSError, ValueError, TypeError) as exc:
            text = f"auto-save failed: {exc}"
            if text != self._save_problem:
                self.notice.error(text)
            self._save_problem = text

    def load_state(self, path: Path | str) -> bool:
        """Restore a saved state. False (with a notice) when it cannot be read."""
        try:
            savestate.apply(self, path)
        except savestate.StateError as exc:
            self.notice.error(f"state not loaded: {exc}")
            return False
        self.notice.ok(f"state restored from {path}")
        return True

    def restore_snapshot(self, frame: np.ndarray, circles: list, idents: list | None) -> None:
        """The snapshot of a saved state: detect on `frame` again (the board
        view, the base image), then set the saved bases and names as they were,
        also the bases that the user added or removed. `idents` None: no names."""
        self._close_snapshot()
        self.win.top_down = True
        self.snap = frame.copy()
        self.frozen = True
        self.result = result = self.pipe.analyze(self.snap, source="state", until="bases")
        self.dirty = True
        img = result.scratch.get("bases_image")
        if not result.ok or img is None:
            self.notice.error(f"saved snapshot: {failed_stage(result)}")
            return
        ref = used_reference(result.scratch, self.pipe.cache)
        crops = base_crops(img, circles, self.cfg)
        backgrounds = [] if ref is None else base_crops(ref, circles, self.cfg)
        result.scratch.update(bases=list(circles), base_crops=crops, base_backgrounds=backgrounds, idents=idents if idents is not None else [])
        if idents is None:
            return
        if not self.gallery_tried:
            self._load_gallery()
        if self.gallery is None:
            self.notice.error("saved names not shown: no gallery")
            return
        self.session = self._label_session(result, self.gallery)
        if self.session is not None and len(self.session.idents) != len(circles):
            raise ValueError("saved bases and names differ in count")

    def _need_frame(self) -> bool:
        if self.frame is None:
            self.notice.error("no camera frame yet")
            return False
        return True

    def _close_snapshot(self) -> None:
        if self.session is not None:  # the names of this identification are the old places of the next one
            found = self._found()
            named = {x.label: (np.asarray(found[k].center_mm, float), float(found[k].diameter_mm)) for k, x in enumerate(self.session.idents) if x.label is not None and k < len(found)}
            if named:
                self.last_positions = named
        self.moved_from = {}
        self.result = self.snap = self.session = self.shown = None
        self.selected = self.target = self.target_token = self.ring_in = self.selected_opening = self.new_base = self.selected_token = None
        self.adding = self.locating_light = self.locating_token = self.move_locked = False
        self._stop_shooting(restore=False)
        self.frozen = False

    def _load_gallery(self) -> None:
        self.gallery_tried = True
        teams = self.teams or idt.list_teams(self.gallery_root)
        if not teams:
            self.notice.error(f"no gallery teams in {self.gallery_root}: battlesight enroll")
            return
        self.gallery = load_gallery(teams, self.gallery_root, self.cfg)
        if self.gallery is None:
            self.notice.error("gallery: cannot load, see the Terminal")
        else:
            self.gallery.record = self.record_photos
            self.gallery.out_of_play = self._out_of_play()
            self.gallery.copies = self._copies_in_play()
        self.pipe.set_gallery(self.gallery)

    def _snapshot(self, name: bool) -> None:
        if name and not self._need_model():
            return
        if not self._need_frame():
            return
        with self._task(TASK_TEXT["snapshot.name" if name else "snapshot.bases"]) as step:
            self._run_snapshot(self.frame, name, step)

    def _run_snapshot(self, frame: np.ndarray, name: bool, step: Callable[[int, int], None] = lambda _d, _t: None) -> None:
        """Steps: the gallery load (the first time), each stage, the name session."""
        load = name and not self.gallery_tried
        before, after = int(load), int(name)
        if load:
            step(0, before + len(self.pipe.names) + after)
            self._load_gallery()
        self._close_snapshot()
        self.win.top_down = True  # a snapshot opens top-down, the v key changes it
        self.snap = frame.copy()
        self.frozen = True
        self.result = result = self.pipe.analyze(self.snap, source="camera", until=None if name else "bases", progress=lambda done, total: step(before + done, before + total + after))
        print(result.summary())
        gallery = self.gallery
        if name and gallery is not None and result.ok:
            self.session = self._label_session(result, gallery)
            if self.session is not None:
                self._pair_copies()
                self._update_models()
                self._find_moves()
            data = result.stages["ident"].data
            reuse = data.get("reuse", [])
            for k, b in enumerate(data.get("bases", [])):
                print(f"  {b['label'] or 'unknown':30s} {b['diameter_mm']:g} mm at {b['center_mm']} mm, score {b['score']}" + (f"  {self._reuse_text(reuse[k])}" if k < len(reuse) else ""))
            if reuse:
                print(f"  ident: {sum(r['reused'] for r in reuse)}/{len(reuse)} not moved, {data.get('embed_ms', 0):.0f} ms to read the others")
        else:
            for b in result.stages["bases"].data.get("bases", []) if "bases" in result.stages else []:
                print(f"  {b['diameter_mm']:g} mm at {b['center_mm']} mm, rim {b['coverage']:.0%} visible")
        if not result.ok:
            self.notice.error(failed_stage(result))
        elif not result.scratch.get("bases"):
            self.notice.error("no base found")
        elif name and gallery is not None and result.stages["ident"].message.startswith("gallery has no photos"):
            self.notice.error(result.stages["ident"].message)
        total = before + len(result.stages) + after
        step(total, total)
        self.dirty = True

    def _reuse_text(self, r: dict) -> str:
        """Stdout text of one base: kept (not moved) or read again, with the numbers behind the choice."""
        move, crop = self.cfg.ident_reuse_move_mm, self.cfg.ident_reuse_crop_diff
        if r["moved_mm"] is None:
            return f"read ({r['reason']})"
        text = f"moved {r['moved_mm']:g} mm" + (f" > {move:g}" if r["reason"] == "moved" else "")
        if r["diff"] is not None:
            text += f", crop diff {r['diff']:g}" + (f" > {crop:g}" if r["reason"] == "crop changed" else "")
        return ("kept (" if r["reused"] else "read (") + text + ")"

    def _find_moves(self) -> None:
        """`moved_from`: the old place of each named base that moved at least
        `ident_reuse_move_mm` since the last identification. A base with no
        old place, or one that did not move, gets nothing."""
        found = self._found()
        self.moved_from = {}
        for k, x in enumerate(self.session.idents):
            old = self.last_positions.get(x.label) if x.label is not None else None
            if old is None or k >= len(found):
                continue
            center, diameter = old
            if float(np.linalg.norm(np.asarray(found[k].center_mm, float) - center)) >= self.cfg.ident_reuse_move_mm:
                self.moved_from[x.label] = (center.copy(), diameter)

    def _proposed(self) -> str | None:
        """The most probable operative of the base that "Locate operative"
        made and that has no name yet: the best candidate, also one that
        another base holds (it moved). For a type with more than one copy: a
        copy with no base, else the copy on the nearest base. None without a
        candidate."""
        s, i, g = self.session, self.new_base, self.gallery
        if s is None or g is None or i is None or s.idents[i].label is not None or not s.idents[i].candidates:
            return None
        label = g.canonical(s.idents[i].candidates[0][0])
        op = self._type_op(label)
        if op is None or op.max == 1:
            return label
        copies = self._copies_of(op.label)
        if not copies:
            return None
        found = self._found()
        held = {x.label: found[k].center_mm for k, x in enumerate(s.idents) if x.label in copies}
        free = [c for c in copies if c not in held]
        return free[0] if free else min(held, key=lambda c: float(np.linalg.norm(np.asarray(held[c], float) - found[i].center_mm)))

    def _draw_proposed_move(self, img: np.ndarray, found: list) -> None:
        """The move trail to a located base from the place of its most
        probable operative: the base that holds that name now, else its place
        in the last identification."""
        label = self._proposed()
        if label is None:
            return
        old = next(((found[k].center_mm, found[k].diameter_mm) for k, x in enumerate(self.session.idents) if x.label == label), self.last_positions.get(label))
        if old is not None:
            draw_move_trail_mm(img, old[0], found[self.new_base].center_mm, old[1], self._to_px, SELECTED_COLOR)

    def _draw_moves(self, img: np.ndarray, found: list) -> None:
        """Dashed old base and an arrow to the new base, for each moved base
        whose name is not confirmed yet ("Accept all", "Accept ID", or a name
        or model chosen for it)."""
        for c, x in zip(found, self.session.idents):
            old = self.moved_from.get(x.label) if x.label is not None and not x.confirmed else None
            if old is not None:
                draw_move_trail_mm(img, old[0], c.center_mm, old[1], self._to_px, SELECTED_COLOR)

    @staticmethod
    def _label_session(result, gallery: idt.Gallery) -> idt.LabelSession | None:
        found = result.scratch.get("bases")
        if found is None:
            return None
        idents = result.scratch.get("idents") or [idt.Ident(None, float("-inf"), float("-inf")) for _ in found]
        centers = np.array([c.center_mm for c in found]).reshape(-1, 2)
        return idt.LabelSession(centers, [c.diameter_mm for c in found], list(result.scratch.get("base_crops", [])), list(idents), gallery, backgrounds=list(result.scratch.get("base_backgrounds", [])))

    def _set_selected(self, index: int | None) -> None:
        """A new selected base starts with no ring and no second base. Only
        one thing is selected: a base, an opening, a light terrain piece or a token."""
        self.selected = index
        self.target = self.target_token = self.ring_in = self.selected_opening = self.selected_operative = self.selected_light = self.selected_token = None
        self.move_locked = False
        self._stop_shooting(restore=False)
        if index != self.new_base:
            self.new_base = None
        self.dirty = True

    def _select_opening(self, index: int | None) -> None:
        self._set_selected(None)
        self.selected_opening = index

    def _deselect(self) -> None:
        self._set_selected(None)

    def _select_index(self, index: int) -> None:
        """Select base `index` of the last snapshot (for example from a team list)."""
        if not 0 <= index < len(self._found()):
            self.notice.error(f"no base {index}")
            return
        self._set_selected(index)

    def _select_operative(self, label: str) -> None:
        """Select an operative of a team list: its base when the snapshot
        has its name (a confirmed name first), else the operative alone
        (name and wounds, no base)."""
        if not any(op.label == label for slot in range(TEAM_SLOTS) for op in self._listed(slot)):
            self.notice.error(f"{label} is not in a team list")
            return
        idents = self.session.idents if self.session is not None and self._found() else []
        found = sorted((i for i, x in enumerate(idents) if x.label == label), key=lambda i: not idents[i].confirmed)
        self._set_selected(found[0] if found else None)
        if not found:
            self.selected_operative = label

    def _back(self) -> None:
        """Go back to the live video, from the snapshot or the minimap. The
        bases, names and selection of the snapshot stay, in board mm, until
        the next snapshot. In the live
        video the key clears the selection. While a base, a terrain piece or
        a token is located, it only stops that."""
        if self.adding or self.locating_light or self.locating_token:
            self.adding = self.locating_light = self.locating_token = False
        elif self.shooting:
            self._toggle_shooting()
        elif self.frozen or self._minimap_on():
            self._show_live()
        else:
            self._deselect()

    def _show_live(self) -> None:
        """The live video. The bases, names and selection of the snapshot stay."""
        self.frozen = self.minimap = False
        self.dirty = True

    def _show_snapshot(self) -> None:
        """The last snapshot again. With no snapshot yet, the video stops on
        the current frame: a snapshot with no bases."""
        if self.result is None:
            if not self._need_frame():
                return
            self._still_snapshot()
        self.minimap = False
        self.frozen = True
        self.dirty = True

    def _still_snapshot(self) -> bool:
        """A snapshot of the current frame with no bases and no names: only
        the board fit (corners, rectify). False when the board fit failed;
        the frame stays on the screen."""
        self._close_snapshot()
        self.win.top_down = True
        self.snap = self.frame.copy()
        self.frozen = True
        self.result = result = self.pipe.analyze(self.snap, source="camera", until="rectify")
        self.dirty = True
        if not result.ok:
            self.notice.error(failed_stage(result))
            return False
        img = bases_image(self.snap, result.scratch["view"], self.cfg)
        result.scratch.update(bases=[], bases_image=img, idents=[], base_crops=[], base_backgrounds=[])
        return True

    def _toggle_view(self) -> None:
        """The live view and the snapshot each have their own view."""
        if self.frozen:
            self.win.top_down = not self.win.top_down
        else:
            self.top_down = not self.top_down
        self.dirty = True

    def _toggle_grid(self) -> None:
        self.grid = not self.grid
        self.dirty = True

    # --- terrain map ----------------------------------------------------------------

    def _read_maps(self) -> None:
        self.maps, problems = ter.list_maps(self.terrain_root)
        for text in problems:
            self.notice.error(f"map file not used: {text}")
        # A type has a type file, or at least a map.
        self.types = {**{e.type_id: e.terrain for e in reversed(self.maps)}, **terrain_types(self.terrain_root)}
        names = sorted(set(self.types.values()))
        own = self.types.get(self.cfg.type_id) or (self.cfg.name if self.cfg.name in names else None)
        self.terrain_type = own or (names[0] if names else None)
        self._read_pieces()

    def _type_id(self, name: str | None = None) -> str | None:
        """Folder of the terrain type `name` (default: the chosen type)."""
        name = name or self.terrain_type
        return next((k for k, v in self.types.items() if v == name), None)

    def _read_pieces(self) -> None:
        """The piece files of the terrain type."""
        type_id = self._type_id()
        self.pieces, problems = ({}, []) if type_id is None else ter.load_pieces(ter.pieces_folder(self.terrain_root, type_id))
        for text in problems:
            self.notice.error(f"piece file not used: {text}")

    def _build_shapes(self) -> None:
        """The shapes of the layout, the light terrain at its poses. The
        openings keep their order, so `opened` stays valid."""
        self.terrain_shapes = [] if self.terrain_map is None else ter.shapes(self.terrain_map, self.cfg, self.pieces, self.light_poses)
        for key, center, angle in self.loose_light:  # after the light items of the layout: `selected_light`
            self.terrain_shapes.append(ter.Shape("light", self.pieces[key].at(center, angle), center, name=key, located=True))
        self.terrain_shapes += [ter.Shape("light_key", np.array([center]), center, name=key) for key, center, _ in self.loose_light]
        self._cover_card_symbols()
        self.openings = [s for s in self.terrain_shapes if s.kind in OPENING_KINDS]
        self._light_version += 1
        self.dirty = True

    def _cover_card_symbols(self) -> None:
        """A card symbol (and its key) with an identified piece on it, for
        example a piece of another key or of "Locate terrain": `covered`.
        The light shapes and the light keys are in the same order."""
        light = [i for i, s in enumerate(self.terrain_shapes) if s.kind == "light"]
        keys = [i for i, s in enumerate(self.terrain_shapes) if s.kind == "light_key"]
        found = [self.terrain_shapes[i] for i in light if self.terrain_shapes[i].located]

        def inside(point, poly) -> bool:
            return cv2.pointPolygonTest(poly.points.astype(np.float32).reshape(-1, 1, 2), (float(point[0]), float(point[1])), False) >= 0

        for n, i in enumerate(light):
            card = self.terrain_shapes[i]
            if card.located or not any(inside(f.center, card) or inside(card.center, f) for f in found):
                continue
            self.terrain_shapes[i] = replace(card, covered=True)
            if n < len(keys):
                self.terrain_shapes[keys[n]] = replace(self.terrain_shapes[keys[n]], covered=True)
            if self.selected_light == n:
                self.selected_light = None

    # --- light terrain on the board -------------------------------------------------

    def _top_down_image(self) -> np.ndarray | None:
        """The top-down image for the search: of the snapshot while it is on
        the screen, else of the newest frame."""
        if self.frozen and self.result is not None and self.result.scratch.get("bases_image") is not None:
            return self.result.scratch["bases_image"]
        if self.frame is None or self.view is None:
            return None
        return bases_image(self.frame, self.view, self.cfg)

    def _locate_light(self) -> None:
        """"Identify all terrain": search each light terrain piece of the
        layout that has a piece file and no pose yet. A piece that was
        found keeps its pose (later a model can hide it) until "Remove ID"."""
        if self.terrain_map is None:
            self.notice.say("choose a layout first")
            return
        todo = [k for k, item in enumerate(self.terrain_map.light) if item.key in self.pieces and k not in self.light_poses]
        no_file = sorted({item.key for item in self.terrain_map.light if item.key not in self.pieces})
        image = self._top_down_image() if todo else None
        if todo and image is None:
            self.notice.error("no board in the image: the terrain cannot be identified")
            return
        with self._task(TASK_TEXT["light.locate"]) as step:
            missed = self._search_layout_light(todo, image, step)
        if todo:
            self._build_shapes()
        located = sum(1 for k, item in enumerate(self.terrain_map.light) if k in self.light_poses)
        text = f"light terrain: {located} of {len(self.terrain_map.light)} identified"
        if missed:
            text += f"; not found: {', '.join(missed)}"
        if no_file:
            text += f"; no outline file: {', '.join(no_file)}"
        (self.notice.say if missed or no_file else self.notice.ok)(text)

    def _search_layout_light(self, todo: list[int], image: np.ndarray | None, step: Callable[[int, int], None]) -> list[str]:
        """Search the light items `todo` of the layout (one step each). Returns the keys that were not found."""
        scale = self.cfg.bases_px_per_mm
        missed = []
        for n, k in enumerate(todo):
            step(n, len(todo))
            item = self.terrain_map.light[k]
            pose = lightfit.locate(
                image,
                scale,
                (-BASES_MARGIN_MM, -BASES_MARGIN_MM),
                self.pieces[item.key].outline,
                ter.light_rect(item, self.cfg, self.cfg.light_margin_mm),  # the card footprint, with a margin
                item.at,
                item.angle_deg,
                min_score=self.cfg.light_min_score,
            )
            if pose.confirmed:
                self.light_poses[k] = (pose.center_mm, pose.angle_deg)
            else:
                missed.append(item.key)
            print(f"  light terrain {item.key}: {'found' if pose.confirmed else 'not found'}, score {pose.score:.2f}, at ({pose.center_mm[0]:.0f}, {pose.center_mm[1]:.0f}) mm, {pose.angle_deg:.0f} deg")
        step(len(todo), len(todo))
        return missed

    def _remove_light(self) -> None:
        """"Remove ID": the selected piece goes back to the card symbol."""
        k, items = self.selected_light, self._light_items()
        if k is not None and k >= len(items) and k - len(items) < len(self.loose_light):
            del self.loose_light[k - len(items)]  # no item of the layout: the piece goes away
            self.selected_light = None
        elif k is not None and k in self.light_poses:
            del self.light_poses[k]
        else:
            self.notice.say("click an identified light terrain piece first")
            return
        self._build_shapes()

    def _light_items(self) -> tuple[ter.Light, ...]:
        return () if self.terrain_map is None else tuple(self.terrain_map.light)

    def _start_locating_light(self) -> None:
        """"Locate terrain": the next click is on a light terrain piece on
        the board. `Esc` stops it. It needs no layout."""
        if not self.pieces:
            self.notice.error("no outline file of a light terrain piece")
            return
        self._locate_image = self._top_down_image()  # also the pointer crop: one board warp
        if self._locate_image is None:
            self.notice.error("no board in the image: the terrain cannot be located")
            return
        self.adding = self.locating_token = False
        self.locating_light = True
        self._set_selected(None)
        self.notice.say("click the terrain piece, Esc to cancel")

    def _locate_light_at(self, x: float, y: float) -> None:
        """The click of "Locate terrain" at pixel (x, y): `_locate_light_mm`."""
        self.locating_light = False
        at = self._to_mm(x, y)
        if at is None:
            print("locate terrain: no board position under the click")
            return
        image, self._locate_image = self._locate_image, None
        self._locate_light_mm((float(at[0]), float(at[1])), image)

    def _locate_selected_light(self) -> None:
        """"Identify terrain here": "Locate terrain" at the centre of the
        selected card symbol. The found piece becomes the selection."""
        k = self.selected_light
        items = self._light_state()
        if k is None or k >= len(items) or items[k]["located"]:
            self.notice.say("click a light terrain piece that is not identified first")
            return
        found = self._locate_light_mm(tuple(items[k]["center_mm"]))
        if found is not None:
            self._select_light(found)

    def _locate_light_mm(self, at: tuple[float, float], image: np.ndarray | None = None) -> int | None:
        """Search each piece file around the board point `at`
        (`lightfit.locate_at`: only poses with the point in the outline).
        The best piece that is found must have a score `[light] min_margin`
        above the next piece. Else nothing changes, a notice tells why and
        the scores go to standard output. With a layout, the piece becomes the
        nearest item of its key that has no pose; else a piece of its own
        (`loose_light`). Returns the index of the found piece in the light
        shapes (as `selected_light`), else None. `image`: the top-down image
        to search, else `_light_image`."""
        image = self._top_down_image() if image is None else image
        if image is None:
            self.notice.error("no board in the image: the terrain cannot be located")
            return None
        if any(cv2.pointPolygonTest(s.points.astype(np.float32).reshape(-1, 1, 2), at, False) >= 0 for s in self.terrain_shapes if s.kind == "light" and s.located):
            print("locate terrain: the piece there is identified already")
            return None
        with self._task(TASK_TEXT["light.locate_at"]) as step:
            res = lightfit.locate_at(image, self.cfg.bases_px_per_mm, (-BASES_MARGIN_MM, -BASES_MARGIN_MM), {k: p.outline for k, p in self.pieces.items()}, at, self.cfg.light_min_score, self.cfg.light_min_margin, progress=step)
        print("  locate terrain: " + ", ".join(f"{k} {v:.2f}{' found' if k in res.found else ''}" for k, v in res.scores.items()))
        if not res.found:
            print(f"locate terrain: no piece found at ({at[0]:.0f}, {at[1]:.0f}) mm")
            self.notice.say("no light terrain piece found there: click the middle of the piece")
            return None
        if res.key is None:
            first, second = res.found[:2]
            print(f"locate terrain: no clear result at ({at[0]:.0f}, {at[1]:.0f}) mm: {first} {res.scores[first]:.2f}, {second} {res.scores[second]:.2f}")
            self.notice.say(f"light terrain not sure: {first} or {second}")
            return None
        key, pose = res.key, res.pose
        free = [k for k, item in enumerate(self._light_items()) if item.key == key and k not in self.light_poses]
        if free:
            k = min(free, key=lambda k: float(np.hypot(*np.subtract(self.terrain_map.light[k].at, pose.center_mm))))
            self.light_poses[k] = (pose.center_mm, pose.angle_deg)
        else:
            self.loose_light.append((key, pose.center_mm, pose.angle_deg))
            k = len(self._light_items()) + len(self.loose_light) - 1
        self._build_shapes()
        self.notice.ok(f"light terrain {key} located")
        return k

    # --- tokens -----------------------------------------------------------------------

    def _start_locating_token(self) -> None:
        """"Locate token": the next click is on a token on the board. `Esc`
        stops it. It needs no snapshot and no reference (a reference helps)."""
        self._locate_image = self._top_down_image()  # also the pointer crop: one board warp
        if self._locate_image is None:
            self.notice.error("no board in the image: the token cannot be located")
            return
        self.adding = self.locating_light = False
        self.locating_token = True
        self._set_selected(None)
        self.notice.say("click the token, Esc to cancel")

    def _locate_token_at(self, x: float, y: float) -> None:
        """The click of "Locate token" at pixel (x, y): `pipeline.find_token_near`
        on the top-down image of the start. A new token is selected. With no
        token there, "Locate token" stays on: the user clicks again."""
        at = self._to_mm(x, y)
        image = self._locate_image
        if at is None or image is None:
            print("locate token: no board position under the click")
            return
        others = [(c.center_mm, c.diameter_mm) for c in (*self._found(), *self._token_circles())]
        with self._task(TASK_TEXT["token.locate"]) as step:
            circle = find_token_near(image, self.cfg, at, self.pipe.cache.get("bases_reference"), others)
            step(1, 1)
        if circle is None:
            self.notice.error(f"no {self.cfg.tokens_diameter_mm:g} mm token found there: click the middle of the token")
            return
        print(f"locate token: ({circle.center_mm[0]:.1f}, {circle.center_mm[1]:.1f}) mm, edge coverage {circle.coverage:.2f}")
        self.locating_token, self._locate_image = False, None
        self.tokens.append((float(circle.center_mm[0]), float(circle.center_mm[1])))
        self._select_token(len(self.tokens) - 1)
        self.notice.ok("token located")

    def _token_under(self, x: float, y: float) -> int | None:
        """The token at pixel (x, y) of the returned image."""
        p_mm = self._to_mm(x, y) if self.tokens else None
        if p_mm is None:
            return None
        return measure.base_at([np.asarray(c, float) for c in self.tokens], [self.cfg.tokens_diameter_mm] * len(self.tokens), p_mm)

    def _select_token(self, index: int | None) -> None:
        self._set_selected(None)
        self.selected_token = index

    def _remove_token(self) -> None:
        """"Remove token": the selected token goes."""
        k = self.selected_token
        if k is None or k >= len(self.tokens):
            self.notice.say("click a token first")
            return
        del self.tokens[k]
        self._set_selected(None)
        self.notice.say("token removed")

    def _light_state(self) -> list[dict[str, Any]]:
        """Each light terrain piece: `located`: found on the board (real
        outline at `center_mm`, `angle_deg`; else the card symbol at the
        place of the layout card); `outline`: it has a piece file."""
        out = []
        for k, item in enumerate(self._light_items()):
            center, angle = self.light_poses.get(k, (item.at, item.angle_deg))
            out.append({"index": k, "key": item.key, "center_mm": [round(float(center[0]), 1), round(float(center[1]), 1)], "angle_deg": round(float(angle), 1), "located": k in self.light_poses, "outline": item.key in self.pieces})
        for key, center, angle in self.loose_light:
            out.append({"index": len(out), "key": key, "center_mm": [round(float(center[0]), 1), round(float(center[1]), 1)], "angle_deg": round(float(angle), 1), "located": True, "outline": True})
        return out

    def _light_under(self, x: float, y: float) -> int | None:
        """The light terrain piece at pixel (x, y) of the returned image. A
        covered card symbol is not clicked."""
        shapes = [s for s in self.terrain_shapes if s.kind == "light"]
        p_mm = self._to_mm(x, y) if shapes else None
        if p_mm is None:
            return None
        for k, shape in enumerate(shapes):
            if not shape.covered and cv2.pointPolygonTest(shape.points.astype(np.float32).reshape(-1, 1, 2), (float(p_mm[0]), float(p_mm[1])), False) >= 0:
                return k
        return None

    def _select_light(self, index: int | None) -> None:
        self._set_selected(None)
        self.selected_light = index

    def _shapes_now(self) -> list[ter.Shape]:
        """The shapes of the layout, the open openings with `open` set."""
        opened = {id(self.openings[i]) for i in self.opened}
        return [replace(s, open=True) if id(s) in opened else s for s in self.terrain_shapes]

    def _draw_terrain(self, img: np.ndarray, to_px, always: bool = False) -> None:
        """`always`: the layout shows also with "Layout" off (the minimap)."""
        on = self.terrain or always
        switch = {
            "zone": self.zones,
            "wall_key": self.keys,
            "teleporter_key": self.keys,
            "heavy_key": self.keys,
            "pillar_split": self.keys,
            "top_pipe": self.keys,
            "light_key": self.keys and self.light_shown,
            "light": self.light_shown and (on or self.terrain_map is None),
        }  # no layout: only pieces of "Locate terrain"
        shown = [s for s in self._shapes_now() if switch.get(s.kind, on) and not s.covered]
        if shown:
            draw_terrain(img, shown, to_px)

    def _toggle_terrain(self) -> None:
        self.terrain = not self.terrain
        self.dirty = True

    def _toggle_zones(self) -> None:
        self.zones = not self.zones
        self.dirty = True

    def _toggle_keys(self) -> None:
        self.keys = not self.keys
        self.dirty = True

    def _toggle_light(self) -> None:
        self.light_shown = not self.light_shown
        self.dirty = True

    def _show_minimap(self) -> None:
        """The minimap over the live video or the snapshot. It needs a layout."""
        if self.map_layout is None:
            self.minimap = False
            self.notice.say("choose a layout first")
            return
        self.minimap = True
        self.dirty = True

    def _set_terrain_type(self, name: str) -> None:
        """The terrain type of the list. A change of the config removes the
        board positions of the operatives, so then it needs a second choice."""
        pending, self._pending_type = self._pending_type, None
        reload = self.switch is not None and self._type_id(name) not in (None, self.cfg.type_id)
        known = self.positions or self.last_positions  # copies, and all named bases of the last identification
        if name != self.terrain_type and reload and known and pending != name:
            self._pending_type = name
            self.notice.say(f"choose {name} again: the board positions of the operatives are lost")
            return
        self._switch_type(name)

    def _switch_type(self, name: str) -> None:
        """A new terrain type starts with no layout. With a `switch`, also its
        config: the board, the grid and the terrain sizes."""
        type_id = self._type_id(name)
        if type_id is None:
            self.notice.error(f"no terrain type {name!r} in {self.terrain_root}")
            return
        if name == self.terrain_type:
            return
        cfg = None
        if self.switch is not None and type_id != self.cfg.type_id:
            try:
                cfg = self.switch.load(type_id)
            except (OSError, ValueError, KeyError) as exc:
                self.notice.error(f"terrain type {name} not loaded: {exc}")
                return
        self._set_map_layout(None)
        if cfg is not None:
            self._use_config(cfg)
        self.terrain_type = name
        self._read_pieces()

    def _build_for(self, cfg: BoardConfig) -> None:
        """The config and the parts built from it with the camera of the run."""
        self.cfg = cfg
        self.board = BoardTracker(cfg, self.camera_settings, self.frame_size)
        self.lens, self.detector, self.monitor = self.board.lens, self.board.detector, self.board.monitor
        self.pipe = Pipeline(cfg, None, self.camera_settings)

    def _use_config(self, cfg: BoardConfig) -> None:
        """Build again all that holds the config. Teams, wounds and score stay."""
        self._close_snapshot()
        self.last_positions, self.positions = {}, {}
        self.selected_operative = None
        self._build_for(cfg)
        self.gallery, self.gallery_tried = None, False  # the gallery holds the config
        win = BoardWindow(cfg, self.win.display_width)
        win.top_down, win.zoom = self.win.top_down, self.win.zoom
        self.win = win
        self.obs, self.report, self.view, self.last_status = {}, None, None, None
        self._ring_bases = self._shot = None
        path = self.switch.reference(cfg.type_id)
        self.reference_path = None if path is None else Path(path)
        self.reference_frame = None if self.reference_path is None else load_reference(self.pipe, self.reference_path)
        try:
            self.switch.remember(cfg.type_id)
        except OSError as exc:
            self.notice.error(f"terrain type not kept for the next start: {exc}")
        self.dirty = True

    def _set_map_layout(self, name: str | None) -> None:
        """Load the layout `name` of the terrain type, or no layout for None.
        A bad file gives a notice and leaves no layout. Without a layout the
        minimap goes off."""
        self._load_map_layout(name)
        if self.map_layout is None:
            self.minimap = False

    def _load_map_layout(self, name: str | None) -> None:
        self.dirty = True
        self.map_layout, self.terrain_shapes, self.openings, self.selected_opening = None, [], [], None
        self.terrain_map, self.light_poses, self.loose_light = None, {}, []  # the pieces found on the board belong to the layout that was on
        self.selected_light = None
        self._light_version += 1
        self.opened = set()  # a new layout starts with all hatchways and breach points closed
        self._navigator = self._wall_path = self._wall_range = self._move_field = self._move_route = None
        if name is None:
            return
        entry = next((e for e in self.maps if e.type_id == self._type_id() and e.name == name), None)
        if entry is None:
            self.notice.error(f"no layout {name!r} of terrain type {self.terrain_type!r}")
            return
        try:
            tmap = ter.load_map(entry.path, self.cfg)
        except ter.MapError as exc:
            self.notice.error(f"map not loaded: {exc}")
            return
        self.terrain_map = tmap
        self.map_layout, self.terrain = name, True
        self._build_shapes()
        self.around_walls = True  # the rule of the terrain: no measurement through walls
        self.notice.ok(f"map {tmap.terrain} / {tmap.name}")

    # --- teams ------------------------------------------------------------------

    def _set_team(self, slot: int, name: str | None) -> None:
        """The team of one side, or None. The gallery loads again at the next
        identification; the names of the last snapshot stay until then."""
        if slot not in range(TEAM_SLOTS):
            self.notice.error(f"no team slot {slot}")
            return
        if name is not None and name not in self.team_choices:
            self.notice.error(f"no team {name!r} in {self.gallery_root}")
            return
        if name is not None and name in self.team_slots and self.team_slots[slot] != name:
            self.notice.error(f"{name} is on the other side already")
            return
        if self.team_slots[slot] == name:
            return
        old = self.team_slots[slot]
        if old is not None:  # the copies of the old team are gone
            self.positions = {k: v for k, v in self.positions.items() if idt.split_label(k)[0] != old}
            self.models = {k: v for k, v in self.models.items() if idt.split_label(k)[0] != old}
            self.model_locked = {k for k in self.model_locked if idt.split_label(k)[0] != old}
        self.team_slots[slot] = name
        self.teams = [t for t in self.team_slots if t] or None
        if self.scores[slot].tac_op not in self._tac_ops_of(slot):  # not a Tac Op of the new team
            self.scores[slot].tac_op = None
        self.in_play[slot] = None  # a new team starts with `default_copies` of each operative
        self.gallery, self.gallery_tried = None, False
        self.pipe.set_gallery(None)
        self._update_roster()
        self.notice.say("teams changed: push space to identify the operatives again" if self.result is not None else f"teams: {', '.join(self.teams or ['all'])}")

    def _take_reference(self) -> None:
        if not self._need_frame():
            return
        try:
            self.pipe.set_reference(self.frame)
            self.reference_frame = self.frame.copy()
            self.reference_stale = []
            if self.reference_path is None:
                self.notice.ok("empty-board reference set for this run, not saved")
                return
            self.reference_path.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(self.reference_path), self.frame)
            self.notice.ok(f"empty-board reference saved to {self.reference_path}")
        except ValueError as exc:
            self.notice.error(f"no reference: {exc}")

    def _clear_reference(self) -> None:
        self.pipe.clear_reference()
        self.reference_frame = None
        self.reference_stale = []
        self.notice.say("empty-board reference cleared: single-frame detection")

    def _check_reference(self, frame: np.ndarray) -> None:
        """`reference_stale` from the newest frame, plus the fallback of the
        last snapshot. A notice when the reference stops to fit."""
        if not self.pipe.has_reference or self.view is None:
            reasons = []
        else:
            reasons = stale_reasons(self.pipe.reference_info, frame, self.view, self.cfg)
        snap = self._snapshot_reference()
        if snap is not None and snap.get("fallback"):
            reasons += [r for r in snap["stale"] if r.startswith("changed area")]
        if bool(reasons) == bool(self.reference_stale):
            self._stale_frames = 0
            if reasons:
                self.reference_stale = reasons  # the newest numbers
            return
        # A change counts after `settle_frames` frames in a row: a hand over the board is no light change.
        self._stale_frames += 1
        if self._stale_frames < self.cfg.settle_frames and not (snap is not None and snap.get("fallback")):
            return
        self._stale_frames = 0
        if reasons:
            self.notice.error("empty-board reference does not fit: " + "; ".join(reasons) + ". Take a new one (e) on the empty board.")
            print("reference stale: " + "; ".join(reasons))
        self.reference_stale = reasons

    def _snapshot_reference(self) -> dict | None:
        """Reference data of the bases stage of the last snapshot, or None."""
        r = self.result
        if r is None or "bases" not in r.stages:
            return None
        return r.stages["bases"].data.get("reference")

    def _toggle_reference_align(self) -> None:
        on = not self.pipe.reference_options.align
        self.pipe.set_reference_options(align=on)
        self.notice.say(f"align reference: {'on' if on else 'off'} (from the next identification)")
        self.dirty = True

    def _toggle_reference_light(self) -> None:
        on = not self.pipe.reference_options.light
        self.pipe.set_reference_options(light=on)
        self.notice.say(f"match light of the reference: {'on' if on else 'off'} (from the next identification)")
        self.dirty = True

    def _base_under(self, x: float, y: float) -> int | None:
        """The base at pixel (x, y) of the returned image."""
        found = self._found()
        p_mm = self._to_mm(x, y) if found else None
        if p_mm is None:
            return None
        return measure.base_at([c.center_mm for c in found], [c.diameter_mm for c in found], p_mm)

    def _opening_under(self, x: float, y: float) -> int | None:
        """The hatchway or breach point at pixel (x, y) of the returned image."""
        p_mm = self._to_mm(x, y) if self.openings else None
        if p_mm is None:
            return None
        best, index = -OPENING_HIT_MM, None
        for i, sh in enumerate(self.openings):
            d = cv2.pointPolygonTest(sh.points.astype(np.float32).reshape(-1, 1, 2), (float(p_mm[0]), float(p_mm[1])), True)
            if d >= best:
                best, index = d, i
        return index

    def _click(self, x: float, y: float) -> None:
        """A left click selects the base there (a click on the selected base
        takes it away). Without a base there, a click on a token, a hatchway, a
        breach point or a light terrain piece selects it. A right click measures (`_select_for_names`)."""
        if not self._mapped():
            return
        if self.locating_light:
            self._locate_light_at(x, y)
            return
        if self.locating_token:
            self._locate_token_at(x, y)
            return
        if self.adding:
            self._add_at(x, y)
            return
        if self.shooting or (self.movement and self.ring_in is not None and self.selected is not None):
            if self.shot_locked or self.move_locked:
                return
            if self.shooting or self._can_move_to(x, y):
                self._lock_at(x, y)
                return
        index = self._base_under(x, y)
        token = self._token_under(x, y) if index is None else None
        if token is not None:
            self._select_token(None if token == self.selected_token else token)
        elif index is None:
            opening = self._opening_under(x, y)
            light = self._light_under(x, y) if opening is None else None
            if light is not None:
                self._select_light(None if light == self.selected_light else light)
            else:
                self._select_opening(None if opening == self.selected_opening else opening)
        else:
            self._set_selected(None if index == self.selected else index)

    def _select_for_names(self, x: float, y: float) -> None:
        """A right click. With a selected base or token, a right click on another base
        or token makes it the target of the distance (again: takes it away; nothing while
        the movement of a base is measured). Else the
        base there becomes the selected base, to fix its name (a front end
        can open its name popup: `right_click` is "name"); a token there becomes the selected token."""
        self.right_click = None
        if not self._mapped():
            return
        index = self._base_under(x, y)
        token = self._token_under(x, y) if index is None else None
        source = self.selected is not None or self.selected_token is not None
        if token is not None and not source:
            self._select_token(token)
            return
        if index is None and token is None:
            self._select_opening(self._opening_under(x, y))
            return
        on_source = index == self.selected if token is None else token == self.selected_token
        if source and not on_source:
            if self._moving():
                return
            self._stop_shooting(restore=False)
            if token is None:
                self.target, self.target_token = (None if index == self.target else index), None
            else:
                self.target, self.target_token = None, (None if token == self.target_token else token)
            self.right_click = "measure"
            self.dirty = True
            return
        if index is None:  # a right click on the selected token
            return
        self.right_click = "name"
        self._set_selected(index)
        s = self.session
        if s is None:
            self.notice.error("push space to name the operatives")
        elif not s.menu(index):
            self.notice.error(f"no operative with a {s.diameters_mm[index]:g} mm base in the gallery: battlesight enroll")

    def _set_ring(self, inches: int | None) -> None:
        if self.selected is None and self.selected_token is None:
            self.notice.say("click a base or a token first")
            return
        self._stop_shooting(restore=False)
        self.move_locked = False
        self.ring_in = inches
        self.dirty = True

    def _choose(self, label: str, index: int | None = None) -> None:
        """Set the name of base `index` (default: the selected base). A front
        end can give the index, so the order of a close and a choice of its
        popup does not matter. Base `index` is selected after it."""
        s = self.session
        index = self.selected if index is None else index
        if s is None or index is None:
            return
        picked, photo = label, None
        located = index == self.new_base  # "Locate operative": its name leaves the old place
        guess = self._proposed() if located else None
        if self.gallery is not None and (canon := self.gallery.canonical(label)) != label:  # a variant model names its original
            photo, label = idt.type_of(label), canon
        if guess is not None and idt.copy_number(label) is None and idt.type_of(guess) == label:
            label = guess  # the copy of the move trail
        else:
            label = self._copy_for(label, index)
        if label is None:
            return
        old = s.idents[index].label
        left = next((k for k, x in enumerate(s.idents) if k != index and x.label == label), None) if located else None
        before = {k: (self.models.get(k), k in self.model_locked) for k in (old, label) if k is not None}
        path = s.choose(label, index, photo)
        if idt.copy_number(picked) is not None:  # "Change ID": the models stay with the bases (the miniatures)
            if old is not None and old != label:
                self._set_model(label, before[old])
                if any(x.label == old for x in s.idents):  # a swap: the other base keeps its miniature too
                    self._set_model(old, before[label])
        elif self._model_labels(label):  # "Change operative": the chosen model, locked
            self._set_model(label, (idt.type_of(picked), True))
        found = self._found()
        for k, x in enumerate(s.idents):  # the chosen copy and the copy of a swap are where the user says
            if x.label is not None and idt.copy_number(x.label) is not None and x.label in (label, old) and k < len(found):
                self.positions[x.label] = np.asarray(found[k].center_mm, float)
        self.new_base = None
        if left is not None:  # the base at the old place goes, its gallery photos stay
            self._drop_base(left, keep_photos=True)
            index -= left < index
        self._set_selected(index)  # the named base stays selected
        name = idt.display_name(label)
        if path is None:
            print(f"named {label}: the gallery has this photo already, no photo added")
            self.notice.ok(f"named {name}, the gallery has this photo already")
        else:
            print(f"named {label}: added {path}")
            self.notice.ok(f"named {name}, photo added to the gallery")
        self.dirty = True

    def _copy_for(self, label: str, index: int) -> str | None:
        """The label that a name choice gives base `index`. For a type label of
        an operative with `max` > 1: the copy that the base has, else a copy
        in play that has no base, else the first copy (the bases swap). None
        (with a notice) when no copy is in play."""
        op = self._type_op(label)
        if op is None or op.max == 1:
            return label
        copies = self._copies_of(op.label)
        if idt.copy_number(label) is not None:
            if label not in copies:
                self.notice.error(f"{idt.display_name(label)} is not in a team list")
                return None
            return label
        if not copies:
            self.notice.error(f"no {op.name} in the team list: add one first")
            return None
        mine = self.session.idents[index].label
        if mine in copies:
            return mine
        held = {x.label for x in self.session.idents}
        free = [c for c in copies if c not in held]
        return (free or copies)[0]

    # --- copies ---------------------------------------------------------------------

    def _pair_copies(self) -> None:
        """Give each base with the type label of an operative with `max` > 1
        one copy of it: the pairing with the shortest total distance to the
        last known positions of the copies (`positions`). A swap of two
        copies that costs less than `copies_swap_margin_mm` makes both names
        unsure when the copies have a different state. The positions of the
        sure bases change."""
        from scipy.optimize import linear_sum_assignment

        s, found = self.session, self._found()
        by_type: dict[str, list[int]] = {}
        for i, x in enumerate(s.idents):
            op = self._type_op(x.label)
            if op is not None and op.max > 1 and idt.copy_number(x.label) is None:
                by_type.setdefault(op.label, []).append(i)
        new_cost, margin = self.cfg.copies_new_cost_mm, self.cfg.copies_swap_margin_mm
        for t, bases in by_type.items():
            copies = self._copies_of(t)
            if not copies:
                continue
            centers = np.array([found[i].center_mm for i in bases], float).reshape(-1, 2)

            def dist(b: int, c: str) -> float:
                p = self.positions.get(c)
                return new_cost if p is None else float(np.linalg.norm(centers[b] - p))

            cost = np.array([[dist(b, c) for c in copies] for b in range(len(bases))])
            rows, cols = linear_sum_assignment(cost)
            pick = dict(zip(rows.tolist(), cols.tolist()))
            # Copies with no position (first snapshot): lowest number to the base nearest the top-left corner.
            new = sorted((b for b, c in pick.items() if copies[c] not in self.positions), key=lambda b: float(np.hypot(*centers[b])))
            for b, c in zip(new, sorted(pick[b] for b in new)):
                pick[b] = c
            on_base = {c: b for b, c in pick.items()}
            state = [self._wounds_of(c)[0] for c in copies]
            unsure: set[int] = set()
            for b, c in pick.items():
                for c2 in range(len(copies)):
                    if c2 == c or state[c2] == state[c]:
                        continue
                    b2 = on_base.get(c2)
                    extra = dist(b, copies[c2]) - dist(b, copies[c])
                    if b2 is not None:
                        extra += dist(b2, copies[c]) - dist(b2, copies[c2])
                    if extra < margin:
                        unsure.add(b)
                        if b2 is not None:
                            unsure.add(b2)
            for b, i in enumerate(bases):
                x = s.idents[i]
                if b not in pick:  # more bases than copies in play: the name stays the type
                    continue
                label = copies[pick[b]]
                s.idents[i] = idt.Ident(label, x.score, x.margin, x.candidates, sure=x.sure and b not in unsure, confirmed=False, masked=x.masked)
                if b not in unsure:
                    self.positions[label] = centers[b].copy()

    # --- models (counts_as variants) ------------------------------------------------

    def _model_labels(self, label: str | None) -> list[str]:
        """Type labels of the models of the type of a live label: the original
        first, then its variants. Empty when the type has no variant (or there
        is no gallery)."""
        g = self.gallery
        if g is None or label is None:
            return []
        k = g.index(g.canonical(idt.type_of(label)))
        if k is None:
            return []
        members = sorted(g.members(k), key=lambda j: j != k)
        return [g.operatives[j].label for j in members] if len(members) > 1 else []

    def _read_model(self, label: str | None, ident: idt.Ident, force: bool = False) -> None:
        """The auto model of live label `label` from the model scores of
        `ident`: the best model when there is none yet (or with `force`), else
        only on a sure base that it wins by `models_switch_margin`. A locked
        model does not change."""
        models = self._model_labels(label)
        if not models or label in self.model_locked:
            return
        scores = dict(ident.candidates)
        known = [(scores[m], m) for m in models if m in scores and np.isfinite(scores[m])]
        if not known:
            return
        best_score, best = max(known)
        current = self.models.get(label)
        if current is None or force or (ident.sure and best_score - scores.get(current, -np.inf) >= self.cfg.models_switch_margin):
            self.models[label] = best

    def _update_models(self) -> None:
        """The auto model of each named base of the snapshot."""
        if self.session is None:
            return
        for x in self.session.idents:
            if x.label is not None:
                self._read_model(x.label, x)

    def _set_model(self, label: str, model: tuple[str | None, bool]) -> None:
        name, locked = model
        if name is None:
            self.models.pop(label, None)
        else:
            self.models[label] = name
        if locked:
            self.model_locked.add(label)
        else:
            self.model_locked.discard(label)

    def _drop_model(self, label: str) -> None:
        self.models.pop(label, None)
        self.model_locked.discard(label)

    def _model_auto(self, index: int | None = None) -> None:
        """"Auto model": the model of the base's copy is read from the
        identification again, and the user's choice (the lock) goes."""
        s = self.session
        index = self.selected if index is None else index
        if s is None or index is None or not 0 <= index < len(s.idents):
            return
        x = s.idents[index]
        if not self._model_labels(x.label):
            self.notice.say("this operative has one model only")
            return
        self.model_locked.discard(x.label)
        self._read_model(x.label, x, force=True)
        self.notice.ok(f"{idt.display_name(x.label)}: auto model")
        self.dirty = True

    def _remove_base(self, index: int | None = None) -> None:
        """Remove base `index` (default: the selected base) from the snapshot:
        a false base, for example terrain or board print. The later bases move
        one index down. Gallery photos that a name fix added for it go too."""
        found = self._found()
        index = self.selected if index is None else index
        if index is None or not 0 <= index < len(found):
            self.notice.say("click a base first")
            return
        removed = self._drop_base(index)
        self._set_selected(None)
        for path in removed:
            print(f"removed {path}")
        self.notice.say("base removed" + (f", {len(removed)} gallery photo removed" if len(removed) == 1 else f", {len(removed)} gallery photos removed" if removed else ""))
        self.dirty = True

    def _drop_base(self, index: int, keep_photos: bool = False) -> list:
        """Take base `index` out of the snapshot and its name session. Returns
        the gallery photos that went with it."""
        found = self._found()
        scratch = self.result.scratch
        scratch["bases"] = [c for k, c in enumerate(found) if k != index]
        for key in ("idents", "base_crops", "base_backgrounds"):
            items = scratch.get(key)
            if items is not None and index < len(items):
                scratch[key] = [x for k, x in enumerate(items) if k != index]
        return self.session.remove(index, keep_photos) if self.session is not None else []

    def _start_adding(self) -> None:
        """"Locate operative": the next click is the centre of a base that the
        detector missed. `Esc` stops it."""
        if self.adding or not self._need_model():
            return
        self.locating_light = self.locating_token = False
        if not self.frozen and self.session is None and not self._need_frame():
            return
        self.busy = True
        try:
            if self.on_busy is not None:
                self.on_busy(self.current())
            ready = self._prepare_adding()
        finally:
            self.busy = False
        if ready:
            self.adding = True
            self._set_selected(None)
            self.notice.say("click the centre of the base, Esc to cancel")

    def _prepare_adding(self) -> bool:
        """A snapshot with a name session for "Locate operative". In the live
        video, always a new snapshot of the frame: with the bases and names of
        the last identification (`_refresh_snapshot`), or, with no names yet,
        with no bases (the user adds each one). A snapshot of bases only (`b`) gets a name
        session with its bases unknown."""
        if not self.gallery_tried:
            self._load_gallery()
        gallery = self.gallery
        if gallery is None:
            self.notice.error("no gallery: cannot name an operative")
            return False
        if not self.frozen and self.session is not None:
            return self._refresh_snapshot()
        if not self.frozen and not self._still_snapshot():
            return False
        result = self.result
        if result is None or not result.ok or result.scratch.get("bases_image") is None:
            self.notice.error("no board in the snapshot: push space")
            return False
        if self.session is None:
            found = self._found()
            img, ref = result.scratch["bases_image"], used_reference(result.scratch, self.pipe.cache)
            result.scratch["base_crops"] = base_crops(img, found, self.cfg)
            result.scratch["base_backgrounds"] = [] if ref is None else base_crops(ref, found, self.cfg)
            self.session = self._label_session(result, gallery)
            self.dirty = True
        return True

    def _refresh_snapshot(self) -> bool:
        """The current frame as the snapshot, with the bases of the last
        identification at their board places. The name session stays, so each
        base keeps the crop of its identification (a later name fix must not
        learn from a place that the operative left). False when the board fit
        failed; the last snapshot stays."""
        if not self._need_frame():
            return False
        snap = self.frame.copy()
        result = self.pipe.analyze(snap, source="camera", until="rectify")
        if not result.ok:
            self.notice.error(failed_stage(result))
            return False
        old = self.result.scratch
        result.scratch.update({key: old[key] for key in ("bases", "idents", "base_crops", "base_backgrounds", "reference_used") if key in old})
        result.scratch["bases_image"] = bases_image(snap, result.scratch["view"], self.cfg)
        self.snap, self.result = snap, result
        self.frozen = True
        self.win.top_down = True
        self.dirty = True
        return True

    def _add_at(self, x: float, y: float) -> None:
        """Search a base (also a part of its rim) around the clicked point of
        the snapshot, add it and name it as the gallery says. The new base is
        selected, and the front end shows its name list."""
        s, gallery = self.session, self.gallery
        at = self._to_mm(x, y)
        img = self.result.scratch.get("bases_image") if s is not None and gallery is not None else None
        if at is None or img is None:
            self.adding = False
            return
        found = self._found()
        with self._task(TASK_TEXT["base.add"]) as step:
            circle = find_base_near(img, self.cfg, at, gallery.base_sizes(), [(c.center_mm, c.diameter_mm) for c in found])
            step(1, 2)
            if circle is not None:
                crop = base_crops(img, [circle], self.cfg)[0]
                ref = used_reference(self.result.scratch, self.pipe.cache)
                background = None if ref is None else base_crops(ref, [circle], self.cfg)[0]
                ident = idt.identify([crop], [circle.diameter_mm], gallery, [] if background is None else [background], [circle.center_mm])[0] if len(gallery) else None
                step(2, 2)
        if circle is None:
            self.notice.error("no base found there: click the centre of the base")  # self.adding stays on, the user clicks again
            return
        self.adding = False
        if ident is not None:
            op = self._type_op(ident.label)
            if op is not None and op.max > 1:  # a copy that has no base, else the user decides
                held = {x.label for x in s.idents}
                free = [c for c in self._copies_of(op.label) if c not in held]
                ident = replace(ident, label=free[0]) if free else idt.Ident(None, ident.score, -np.inf, ident.candidates)
            elif ident.label is not None and any(x.label == ident.label for x in s.idents):
                ident = idt.Ident(None, ident.score, -np.inf, ident.candidates)  # the name is on another base: the user decides
        else:
            ident = idt.Ident(None, float("-inf"), float("-inf"))
        index = s.add(circle.center_mm, circle.diameter_mm, crop, ident, background)
        if ident.label is not None and idt.copy_number(ident.label) is not None:
            self.positions[ident.label] = np.asarray(circle.center_mm, float)
        if ident.label is not None:
            self._read_model(ident.label, ident)
        scratch = self.result.scratch
        scratch["bases"] = [*found, circle]
        for key, item in (("idents", ident), ("base_crops", crop), ("base_backgrounds", background)):
            if scratch.get(key) is not None and item is not None:
                scratch[key] = [*scratch[key], item]
        self._set_selected(index)
        self.new_base = index
        old_place = self.last_positions.get(ident.label)
        if old_place is not None and float(np.linalg.norm(old_place[0] - circle.center_mm)) >= self.cfg.ident_reuse_move_mm:
            self.moved_from[ident.label] = old_place
        if not s.menu(index):
            self.notice.error(f"no operative with a {circle.diameter_mm:g} mm base in the gallery: battlesight enroll")
        else:
            self.notice.say(f"base found ({circle.diameter_mm:g} mm): choose the operative")

    def _accept_all(self) -> None:
        if self.session is None:
            self.notice.error("push space first")
            return
        added = self.session.accept_all()
        new = sum(p is not None for p in added)
        same = len(added) - new
        self.notice.ok(f"accepted {len(added)} names, {new} photos added to the gallery" + (f", {same} already in the gallery" if same else ""))
        self.dirty = True

    def _reject_all(self) -> None:
        """"Reject all": remove each base that has no confirmed name from the
        snapshot (a suggested name or no name), as "Remove ID" does. Bases
        with a confirmed name stay. A selected base that stays keeps the
        selection (at its new index)."""
        if self.session is None:
            self.notice.error("push space first")
            return
        drop = [i for i, x in enumerate(self.session.idents) if not x.confirmed]
        selected = self.selected
        for i in reversed(drop):  # the later bases move one index down
            self._drop_base(i)
        if selected is not None and selected not in drop:
            selected -= sum(i < selected for i in drop)
        else:
            selected = None
        if drop:
            self._set_selected(selected)
        self.notice.say(f"removed {len(drop)} bases with no accepted name")
        self.dirty = True

    def _accept_selected(self, index: int | None = None) -> None:
        """"Accept ID": confirm the name of base `index` (default: the selected
        base) and add its crop to the gallery, as "Accept all" does for one base."""
        s = self.session
        index = self.selected if index is None else index
        if s is None or index is None or not 0 <= index < len(s.idents):
            self.notice.say("click a base first")
            return
        x = s.idents[index]
        if x.label is None or x.confirmed:
            return
        path = s.choose(x.label, index, x.photo_label)  # the base stays selected, with its ring and target
        name = idt.display_name(x.label)
        if path is None:
            self.notice.ok(f"accepted {name}, the gallery has this photo already")
        else:
            print(f"accepted {x.label}: added {path}")
            self.notice.ok(f"accepted {name}, photo added to the gallery")
        self.dirty = True

    def _undo(self) -> None:
        if self.session is None:
            self.notice.error("push space first")
            return
        done, path = self.session.undo()
        if not done:
            self.notice.error("nothing to undo")
        else:
            self.notice.say("name removed" if path is None else f"removed {path.name}")
        self.dirty = True

    def _save_frame(self) -> None:
        if not self._need_frame():
            return
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.snapshot_dir / time.strftime("snap_%Y%m%d_%H%M%S.png")
        cv2.imwrite(str(path), self.frame)
        print(f"saved {path}")
        self.notice.ok(f"saved {path.name}")

    def _save_state(self) -> None:
        """"Save state": the game state in its own folder `saves_dir/<time>_turn<n>`."""
        base = self.saves_dir / f"{time.strftime('%Y-%m-%d_%H%M')}_turn{self.turn}"
        folder, n = base, 1
        while folder.exists():
            n += 1
            folder = base.with_name(f"{base.name}-{n}")
        try:
            savestate.write(self, folder)
        except (OSError, ValueError, TypeError) as exc:
            self.notice.error(f"state not saved: {exc}")
            return
        print(f"saved state {folder}")
        self.notice.ok(f"state saved: {folder.name}")

    def _set_ui_layout(self, name: str) -> None:
        """The front end tells its layout, so a saved state keeps it."""
        self.ui_layout = name
