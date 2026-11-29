"""Battle Sight: augmented reality overlay for Kill Team.

    battlesight [--team A [B]] [--source S | --image-source FILE] [--reference FILE]   live app
    battlesight enroll --team NAME --operative NAME [--base-mm 32] [--wounds 15] [--counts-as ORIGINAL] [--expendable | --not-expendable] [--default-copies N] [--archetype ARCH ...] [--faction-counter TEXT] [--operative-count N|N-M] [--images PATH...]
    battlesight gallery --team A [B]
    battlesight calibrate [--source S | --images PATH...]
    battlesight image-pipeline PATH... [--reference FILE] [--team A [B]] [--out DIR] [--json FILE|-] [--show]
    battlesight map FILE... [--out DIR]

Live app: tracks the four corner cards on every frame (the board position
updates by itself when the board or the camera moves) and shows the camera or
the board from above. Keys: space find the bases and name them, b find the
bases only, v camera / top-down view, g grid, e take the empty-board
reference, c clear it, click a base then a name to fix it, a accept all
names, - and + wounds of the selected operative, o open or close the
selected hatchway or breach point, u undo the last gallery photo, s save the frame, h help, Esc close
the menu or the snapshot, q quit.

Camera values (source, frame size, frame rate, lens) are in data/camera.toml
(--camera-file): tools/list_cameras.py and battlesight calibrate write it.
--source overrides the saved source for one run.

enroll: adds gallery photos of one operative (live, or --images).
gallery: lists the gallery and checks each photo against the rest.
calibrate: lens calibration with the ChArUco sheet (tools/make_charuco.py).
image-pipeline: runs all stages on saved photos, writes a JSON report and
overlay images. Exit code 0 all stages passed, 1 a stage failed, 2 bad input.
map: checks terrain map files (data/terrain/<type>/maps/) and draws each on an empty board
(--out). Exit code 0 all files good, 1 a file has an error, 2 a file is missing.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from . import __version__
from . import ident as idt
from .bench import is_reference
from .calib import CharucoFinder, TagDetector, calibrate_lens
from .camera import DEFAULT_CAMERA_FILE, Camera, CameraSettings, ImageSource, parse_source
from .config import CORNER_NAMES, DEFAULT_CONFIG, DEFAULT_TERRAIN_ROOT, BoardConfig, remember_terrain, terrain_types
from .live import DISPLAY_WIDTH, BoardTracker, BoardWindow, FpsMeter, LiveSession, Notice, TypeSwitch, default_reference, failed_stage, load_gallery, load_reference
from .colors import CHARUCO_CORNER_COLOR, ENROLL_CANDIDATE_COLOR, ENROLL_FOUND_COLOR, STATUS_ERROR_COLOR, STATUS_HINT_COLOR, STATUS_OK_COLOR
from .overlay import draw_bases, draw_crosshair, draw_text_banner, fit_to_width
from .pipeline import SCHEMA_VERSION, BasesSearch, Pipeline, base_crops, bases_image, find_base_near
from .rectify import warp_board

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
MAX_TEAMS = 2  # two teams play


def _add_camera_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--source", default=None, help="camera index, stream URL such as http://PHONE-IP:8080/video, or scrcpy[:SERIAL] (Android phone over USB), for this run (default: saved in --camera-file, else 0)")
    p.add_argument("--camera-file", default=str(DEFAULT_CAMERA_FILE), help="camera settings and lens calibration (tools/list_cameras.py, calibrate)")
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="general settings TOML")


def _add_terrain_arg(p: argparse.ArgumentParser, types: list[str]) -> None:
    p.add_argument("--terrain", default=None, choices=types, help="terrain type (default: the last choice of the live app)")


def _load_config(args: argparse.Namespace) -> BoardConfig:
    return BoardConfig.load(args.config, getattr(args, "terrain", None))


def _add_gallery_args(p: argparse.ArgumentParser, required: bool) -> None:
    p.add_argument("--team", nargs="+", required=required, default=None, metavar="NAME", help=f"team folders under --gallery-root, 1 or {MAX_TEAMS}")
    p.add_argument("--gallery-root", default=str(idt.DEFAULT_GALLERY_ROOT), help="folder with one folder per team")


def _check_teams(args: argparse.Namespace) -> bool:
    if args.team and len(args.team) > MAX_TEAMS:
        print(f"error: --team takes 1 or {MAX_TEAMS} teams, got {len(args.team)}", file=sys.stderr)
        return False
    return True


def _apply_camera_settings(args: argparse.Namespace) -> None:
    """Fill the camera options that the command line left out from the saved settings."""
    path = Path(args.camera_file)
    settings = CameraSettings.load(path).override(source=None if args.source is None else parse_source(args.source), width=None, height=None, fps=None)
    if path.exists():
        print(f"camera settings: {path} (--source overrides the saved source)")
    args.camera = settings
    args.source, args.width, args.height, args.fps = settings.source, settings.width, settings.height, settings.fps


def _open_camera(args: argparse.Namespace) -> Camera | None:
    cam = Camera(args.source, args.width, args.height, args.fps)
    if not cam.open():
        print(f"cannot open camera source {args.source!r}. See docs/setup.md, Troubleshooting.", file=sys.stderr)
        if cam.error:
            print(cam.error, file=sys.stderr)
        return None
    w, h = cam.size
    asked = "size set by the stream" if cam.stream else f"requested {args.width}x{args.height}"
    print(f"camera {args.source}: {w}x{h} @ {cam.reported_fps:.0f} fps ({asked})")
    return cam


def _open_image_source(path: str) -> ImageSource | None:
    source = ImageSource(path)
    if not source.open():
        print(f"error: cannot read image {path}", file=sys.stderr)
        return None
    w, h = source.size
    print(f"image source {path}: {w}x{h}, the same frame on each read")
    return source


def _load_gallery(args: argparse.Namespace, cfg: BoardConfig, log=sys.stdout, quiet: bool = False) -> idt.Gallery | None:
    """Gallery of the --team options, or None (with a message) on an error."""
    return load_gallery(args.team, args.gallery_root, cfg, log, quiet)


def corner_warning(cfg: BoardConfig, obs: dict) -> str | None:
    """Warning text when the camera does not see all four corner cards, else None."""
    missing = [i for i in cfg.tag_ids if i not in obs]
    if not missing:
        return None
    names = ", ".join(f"{i} {CORNER_NAMES[cfg.corner_index(i)]}" for i in missing)
    return f"CORNERS NOT SEEN: {4 - len(missing)}/4 cards, missing {names}"


class _CornerCheck:
    """Finds the corner cards on live frames (every `every` frames, to keep the
    window fast) and draws a red warning strip when one is not seen."""

    def __init__(self, cfg: BoardConfig, every: int = 3):
        self.cfg = cfg
        self.detector = TagDetector(cfg)
        self.every = max(1, every)
        self.count = 0
        self.warning: str | None = None

    def update(self, frame, obs: dict | None = None) -> str | None:
        """Check `frame`, or the tags `obs` found on it already (each frame)."""
        if obs is not None:
            self.warning = corner_warning(self.cfg, obs)
        elif self.count % self.every == 0:
            self.warning = corner_warning(self.cfg, self.detector.detect(frame))
        self.count += 1
        return self.warning

    def draw(self, img, notice: Notice | None = None, info: tuple[str, tuple[int, int, int]] | None = None):
        """`img` with the strips under the status strip: the corner warning,
        `info` (text, color), then the last message of `notice`. A copy when
        something is drawn."""
        strips = []
        if self.warning is not None:
            strips.append((self.warning, STATUS_ERROR_COLOR, "space will fail"))
        if info is not None:
            strips.append((*info, ""))
        if notice is not None and notice.current() is not None:
            strips.append((*notice.current(), ""))
        if not strips:
            return img
        img = img.copy()
        for row, (text, color, extra) in enumerate(strips, start=1):
            draw_text_banner(img, text, color, extra, row=row)
        return img


def _gallery_teams(args: argparse.Namespace) -> list[str]:
    """--team, else every team folder of the gallery root."""
    return list(args.team) if args.team else idt.list_teams(args.gallery_root)


def cmd_live(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if not _check_teams(args):
        return 2
    cam = _open_image_source(args.image_source) if args.image_source else _open_camera(args)
    if cam is None:
        return 2
    # The saved reference is from the live camera: it does not fit another image.
    start = cfg.type_id

    def reference_of(type_id: str):
        if args.reference and type_id == start:
            return args.reference
        return None if args.image_source else default_reference(type_id)

    switch = TypeSwitch(lambda type_id: BoardConfig.load(args.config, type_id), reference_of, lambda type_id: remember_terrain(args.config, type_id))
    session = LiveSession(cfg, args.camera, cam.size, args.team, args.gallery_root, reference_of(start), record_photos=not args.image_source, switch=switch)
    session.start_preload()  # the identification model loads while the window opens
    if args.state and not session.load_state(args.state):
        print(session.notice.current()[0], file=sys.stderr)
        return 2
    lens = session.lens
    print(f"board {cfg.name} {cfg.width_mm:.0f}x{cfg.height_mm:.0f} mm, lens {lens.source}, fx {lens.K[0, 0]:.0f} px")
    from .ui.shell import run_window  # Qt loads only for the live app

    return run_window(session, cam)


def _enroll_candidates(result, base_mm: float | None) -> list[int]:
    found = result.scratch.get("bases") or []
    return [i for i, c in enumerate(found) if base_mm is None or c.diameter_mm == base_mm]


def leave_one_out_text(right: int, total: int, misses: list[tuple[str, str]], shown: int = 2) -> str:
    """One line for the info bar: the score and the most frequent misses
    (operative names without the team, so that the line fits)."""
    if not total:
        return "leave-one-out: needs two photos or more of operatives with the same base size"
    text = f"leave-one-out: {right}/{total} photos named right ({right / total:.0%})"
    if not misses:
        return text
    pairs = Counter((idt.split_label(true)[1], idt.split_label(guess)[1]) for true, guess in misses).most_common()
    parts = [f"{true} as {guess}" + (f" x{n}" if n > 1 else "") for (true, guess), n in pairs[:shown]]
    if len(pairs) > shown:
        parts.append(f"+{len(pairs) - shown} more")
    return f"{text}: {', '.join(parts)}"


WEAK_MIN_WRONG = 2  # an operative is weak with this many wrong photos or more,
WEAK_MIN_RATE = 0.1  # and this part of its photos or more


def weak_operatives(misses: list[tuple[str, str]], counts: dict[str, int]) -> list[tuple[str, int, int]]:
    """(label, wrong photos, photos) of the operatives that the leave-one-out
    test names wrong too often, worst first. These need more photos."""
    wrong = Counter(true for true, _ in misses)
    out = [(label, n, counts.get(label, 0)) for label, n in wrong.items() if n >= WEAK_MIN_WRONG and n >= WEAK_MIN_RATE * counts.get(label, 0)]
    return sorted(out, key=lambda w: (-w[1] / max(w[2], 1), w[0]))


def weak_text(weak: list[tuple[str, int, int]], shown: int = 3) -> str:
    """Short advice for the info bar, "" when no operative is weak."""
    if not weak:
        return ""
    names = [idt.split_label(label)[1] for label, _, _ in weak[:shown]]
    return "add photos of " + ", ".join(names) + (f", +{len(weak) - shown} more" if len(weak) > shown else "")


def _print_leave_one_out(right: int, total: int, misses: list[tuple[str, str]], counts: dict[str, int] | None = None) -> None:
    print(leave_one_out_text(right, total, []))
    for true, guess in misses:
        print(f"  {true} looked like {guess}")
    for label, n, photos in weak_operatives(misses, counts or {}):
        looks = ", ".join(idt.split_label(g)[1] for g, _ in Counter(guess for true, guess in misses if true == label).most_common(2))
        print(f"  weak: {label}, {n} of {photos} photos wrong (looks like {looks}). Add photos of it: other places on the board, other directions.")


def _enroll_background(result, i: int) -> np.ndarray | None:
    """Empty-board crop of found base i, None when there is no reference."""
    backgrounds = result.scratch["base_backgrounds"]
    return backgrounds[i] if backgrounds else None


def cmd_enroll(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    args.team = [args.team]
    gallery = _load_gallery(args, cfg)
    if gallery is None:
        return 2
    team = args.team[0]
    try:
        name = idt.check_name(args.operative, "operative")
        if args.base_mm is not None and args.base_mm not in cfg.bases_diameters_mm:
            raise ValueError(f"--base-mm {args.base_mm:g} is not in [bases] diameters_mm {list(cfg.bases_diameters_mm)}")
        op = gallery.ensure_operative(team, name, args.base_mm, args.wounds, args.expendable, args.counts_as, args.default_copies)
        if args.archetype is not None or args.faction_counter is not None or args.operative_count is not None:
            count = args.operative_count
            count = int(count) if count is not None and count.strip().isdigit() else count
            info = gallery.set_team_info(team, args.archetype, args.faction_counter, count)
            ne = "-" if info.operative_count is None else "-".join(dict.fromkeys(map(str, info.operative_count)))
            print(f"{team}: archetype {', '.join(info.archetypes) or '-'}, faction-counter {info.faction_counter or '-'}, operative-count {ne} saved in {idt.TEAM_FILE}")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    label = op.label
    if op.counts_as is not None:
        print(f"{label}: counts as {' or '.join(op.targets)} (own photos; base size, wounds and name on the screen are the original's) saved in {idt.TEAM_FILE}")
    if args.expendable is not None:
        print(f"{label}: expendable {'yes' if op.expendable else 'no'} saved in {idt.TEAM_FILE}")
    if args.default_copies is not None:
        print(f"{label}: default_copies {op.default_copies} saved in {idt.TEAM_FILE}")
    if args.wounds is not None:
        print(f"{label}: maximum wounds {op.wounds} saved in {idt.TEAM_FILE}")
    pipe = Pipeline(cfg, "ident", args.camera)
    if args.images:
        if args.reference:
            load_reference(pipe, Path(args.reference))
        if not pipe.has_reference:
            print("no empty-board reference: the photos get no background crop (--reference)")
        images, errors = collect_images(args.images)
        added = 0
        for path in images:
            frame = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if frame is None:
                errors.append(f"{path}: cannot read image")
                continue
            result = pipe.analyze(frame, source=str(path))
            if not result.ok:
                print(f"skip {path}: {result.summary()}")
                continue
            base_mm = op.base_mm
            cand = _enroll_candidates(result, base_mm)
            if len(cand) != 1:
                print(f"skip {path}: {len(cand)} bases{'' if base_mm is None else f' of {base_mm:g} mm'}, need exactly one")
                continue
            c = result.scratch["bases"][cand[0]]
            try:
                out = gallery.add(label, result.scratch["base_crops"][cand[0]], c.diameter_mm, _enroll_background(result, cand[0]))
            except idt.DuplicatePhoto as exc:
                print(f"skip {path}: {exc}")
                continue
            op = gallery.operatives[gallery.index(label)]
            added += 1
            print(f"added {out} ({c.diameter_mm:g} mm at {np.round(c.center_mm, 1).tolist()} mm)")
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        print(f"{label}: {gallery.counts()[label]} photos")
        return 2 if errors else (0 if added else 1)

    reference_path = Path(args.reference or default_reference(cfg.type_id))
    load_reference(pipe, reference_path)
    cam = _open_camera(args)
    if cam is None:
        return 2
    print(f"enroll {label}: space grab, click the base when there are more (Esc back when the right base has no circle), u undo, e take the empty-board reference, t test the gallery, l locate: click the centre of the base (Esc stops), v view, q quit. Turn and move the model between grabs.")
    window = "Battle Sight - enroll"
    cv2.namedWindow(window, cv2.WINDOW_NORMAL)
    win = BoardWindow(cfg, DISPLAY_WIDTH)
    # locate: the next click on the live view is the centre of the base (l key)
    state = {"result": None, "snap": None, "added": [], "click": None, "test": None, "relaxed": False, "pointer": None, "top_down": win.top_down, "locate": False, "locate_at": None, "marked": None}

    def on_mouse(event, x, y, flags, _):
        if event == cv2.EVENT_MOUSEMOVE:
            state["pointer"] = (x, y)
        if event == cv2.EVENT_LBUTTONDOWN:
            if state["locate"]:
                state["locate_at"] = (x, y)
            elif state["result"] is not None:
                state["click"] = win.to_mm(x, y)

    cv2.setMouseCallback(window, on_mouse)
    check = _CornerCheck(cfg)
    board = BoardTracker(cfg, args.camera)  # perspective of the live view, as in the live app
    notice = Notice()
    meter = FpsMeter()

    def find(snap, relaxed: bool):
        size = None if op.base_mm is None else (op.base_mm,)
        return pipe.analyze(snap, source="camera", search=BasesSearch(None, size, relaxed))

    def add(i: int) -> None:
        r = state["result"]
        c = r.scratch["bases"][i]
        add_crop(r.scratch["base_crops"][i], c.diameter_mm, _enroll_background(r, i), c)

    def add_crop(crop, diameter_mm: float, background, circle=None) -> None:
        nonlocal op
        try:
            path = gallery.add(label, crop, diameter_mm, background)
        except idt.DuplicatePhoto:
            state["result"] = None
            notice.error(f"the gallery has this photo already: turn and move {op.name}, then push space")
            return
        op = gallery.operatives[gallery.index(label)]
        state["added"].append(path)
        state["result"] = None
        state["marked"] = circle  # green circle on the live view until the next grab
        state["test"] = None  # the gallery changed
        print(f"added {path}")
        notice.ok(f"photo #{gallery.counts()[label]} added. Turn and move {op.name}, then push space.")

    def leave_pick() -> bool:
        """Back to the live view from the base choice. False when no choice is open."""
        if state["result"] is None:
            return False
        state["result"], state["snap"], state["click"] = None, None, None
        notice.say("no photo added: move the model or push l, then push space")
        return True

    def locate(frame, x: float, y: float) -> None:
        """Search the base around the clicked point of the live view (the
        "Locate operative" search of the live app) and add its crop. The
        held board fit of the live view maps the click, so a covered card
        does no harm."""
        view = board.view
        if view is None:
            notice.error("board not found: all 4 corner cards must be seen once")
            return
        px = np.array([[x / win.scale, y / win.scale]])
        at = (px / cfg.rectify_px_per_mm - cfg.rectify_margin_mm)[0] if win.top_down else view.px_to_mm(px)[0]
        img = bases_image(frame, view, cfg)
        sizes = None if op.base_mm is None else (op.base_mm,)
        circle = find_base_near(img, cfg, at, sizes)
        if circle is None:
            notice.error("no base found there: click the centre of the base, Esc to stop")  # locate stays on
            return
        state["locate"] = False
        ref = pipe.cache.get("bases_reference")
        background = None if ref is None else base_crops(ref, [circle], cfg)[0]
        print(f"located a {circle.diameter_mm:g} mm base at {np.round(circle.center_mm, 1).tolist()} mm")
        add_crop(base_crops(img, [circle], cfg)[0], circle.diameter_mm, background, circle)

    def stop_locate() -> bool:
        """Esc while locate waits for a click. False when it does not wait."""
        if not state["locate"]:
            return False
        state["locate"], state["locate_at"] = False, None
        notice.say("locate stopped")
        return True

    while True:
        frame = cam.read()
        if frame is None:
            meter.reset()
            key = cv2.waitKey(100) & 0xFF
            if key == ord("q") or (key == 27 and not stop_locate() and not leave_pick()):
                break
            continue
        meter.tick(time.monotonic())
        board.update(frame)
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or (key == 27 and not stop_locate() and not leave_pick()):
            break
        if key == ord("v"):
            state["top_down"] = not state["top_down"]
        if state["result"] is None:
            win.top_down = state["top_down"] and board.view is not None  # the live view
        else:
            win.top_down = state["top_down"]  # the snapshot of the base choice
        if key == ord("l"):
            leave_pick()
            state["locate"], state["locate_at"] = True, None
            notice.say(f"click the centre of the base of {op.name}, Esc to stop")
        if state["locate_at"] is not None:
            (x, y), state["locate_at"] = state["locate_at"], None
            locate(frame, x, y)
        if key == ord("u"):
            if state["added"]:
                path = state["added"].pop()
                number = gallery.counts()[label]
                gallery.remove(path)
                state["test"] = None  # the gallery changed
                notice.say(f"removed photo #{number} ({path.name}): {gallery.counts()[label]} photos left")
            else:
                notice.error("nothing to undo")
        if key == ord("e"):
            try:
                pipe.set_reference(frame)
                reference_path.parent.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(reference_path), frame)
                notice.ok(f"empty-board reference saved to {reference_path}")
            except ValueError as exc:
                notice.error(f"no reference: {exc}")
        if key == ord("t"):
            right, total, misses = gallery.leave_one_out()
            _print_leave_one_out(right, total, misses, gallery.counts())
            advice = weak_text(weak_operatives(misses, gallery.counts()))
            state["test"] = (leave_one_out_text(right, total, misses) + (f". {advice[0].upper()}{advice[1:]}" if advice else ""), STATUS_OK_COLOR if total and not misses else STATUS_HINT_COLOR)
        if key == ord(" "):
            stop_locate()
            state["marked"] = None
            snap = frame.copy()
            result = find(snap, False)
            state["relaxed"] = result.ok and not _enroll_candidates(result, op.base_mm)
            if state["relaxed"]:
                result = find(snap, True)
            state["result"], state["snap"] = (result, snap) if result.ok else (None, None)
            if not result.ok:
                print(result.summary())
                notice.error(failed_stage(result))
            else:
                cand = _enroll_candidates(result, op.base_mm)
                if not cand:
                    notice.error("no base found" + ("" if op.base_mm is None else f" of {op.base_mm:g} mm") + ": the base edge must be visible")
                    state["result"] = None
                elif state["relaxed"]:
                    notice.say(f"not sure: click the base of {op.name} only if a yellow circle fits it, else push space")
                elif len(cand) == 1:
                    add(cand[0])
                else:
                    notice.say(f"{len(cand)} bases: click the base of {op.name}")
        r = state["result"]
        video = f"{frame.shape[1]}x{frame.shape[0]} {'--' if meter.fps is None else f'{meter.fps:.0f}'} fps"
        if r is not None and state["click"] is not None:
            p_mm, state["click"] = state["click"], None
            found = r.scratch["bases"]
            cand = _enroll_candidates(r, op.base_mm)
            if p_mm is not None and cand:
                d = [np.linalg.norm(found[i].center_mm - p_mm) for i in cand]
                k = int(np.argmin(d))
                if d[k] <= 0.5 * found[cand[k]].diameter_mm + 5.0:
                    add(cand[k])
                else:
                    notice.error("no base here: click inside a yellow circle")
        if r is not None and state["result"] is not None:
            img = win.base_image(state["snap"], r)
            draw_bases(img, [r.scratch["bases"][i] for i in _enroll_candidates(r, op.base_mm)], win.to_px, ENROLL_CANDIDATE_COLOR)
            ask = f"not sure: click the base of {op.name}" if state["relaxed"] else f"click the base of {op.name}"
            draw_text_banner(img, ask, STATUS_HINT_COLOR, f"{video}, {gallery.counts()[label]} photos, Esc back")
        else:
            img = warp_board(frame, board.view, cfg) if win.top_down else frame.copy()
            if state["marked"] is not None and board.view is not None:
                to_px = win.to_px if win.top_down else (lambda pts: board.view.mm_to_px(np.asarray(pts, float).reshape(-1, 2)))
                draw_bases(img, [state["marked"]], to_px, ENROLL_FOUND_COLOR)
            if state["locate"]:
                draw_text_banner(img, f"locate {op.name}: click the centre of its base", STATUS_HINT_COLOR, f"{video}, {gallery.counts()[label]} photos, Esc stop")
            elif pipe.has_reference:
                draw_text_banner(img, f"enroll {op.name}: push space", STATUS_OK_COLOR, f"{video}, {gallery.counts()[label]} photos, aim for 10 to 20")
            else:
                draw_text_banner(img, f"enroll {op.name}: no background saved, push e on the empty board", STATUS_HINT_COLOR, f"{video}, {gallery.counts()[label]} photos, aim for 10 to 20")
        check.update(frame, board.obs)
        shown = check.draw(win.fit(img), notice, state["test"])
        if state["locate"] and state["pointer"] is not None:
            shown = shown.copy()
            draw_crosshair(shown, state["pointer"])  # an OpenCV window cannot change the mouse cursor
        cv2.imshow(window, shown)
    cam.release()
    cv2.destroyAllWindows()
    return 0


def cmd_gallery(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if not _check_teams(args):
        return 2
    gallery = _load_gallery(args, cfg)
    if gallery is None:
        return 2
    counts = gallery.counts()
    for op in gallery.operatives:
        base = "?" if op.base_mm is None else f"{op.base_mm:g} mm"
        print(f"  {op.label:32s} base {base:7s} {counts[op.label]:3d} photos" + ("" if op.counts_as is None else f"  counts as {' or '.join(op.targets)}"))
    _print_leave_one_out(*gallery.leave_one_out(), counts)
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    finder = CharucoFinder()
    views = []
    size = None
    if args.images:
        images, errors = collect_images(args.images)
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        if errors or not images:
            return 2
        for path in images:
            frame = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if frame is None:
                print(f"error: {path}: cannot read image", file=sys.stderr)
                return 2
            h, w = frame.shape[:2]
            if size is not None and size != (w, h):
                print(f"error: {path}: size {w}x{h}, other images {size[0]}x{size[1]}", file=sys.stderr)
                return 2
            size = (w, h)
            found = finder.detect(frame)
            print(f"{path}: {0 if found is None else len(found[0])} corners")
            if found is not None:
                views.append(found)
    else:
        cam = _open_camera(args)
        if cam is None:
            return 2
        size = cam.size
        print("keys: space grab view, c calibrate and save, q quit")
        window = "Battle Sight - calibrate"
        while True:
            frame = cam.read()
            if frame is None:
                if cv2.waitKey(100) in (27, ord("q")):
                    break
                continue
            found = finder.detect(frame)
            out = frame.copy()
            if found is not None:
                for p in found[1]:
                    cv2.circle(out, (int(p[0]), int(p[1])), max(3, out.shape[1] // 500), CHARUCO_CORNER_COLOR, -1)
            n = 0 if found is None else len(found[0])
            draw_text_banner(out, f"{len(views)} views, {n} corners in frame", STATUS_OK_COLOR if found is not None else STATUS_HINT_COLOR, "space grab  c calibrate  q quit")
            cv2.imshow(window, fit_to_width(out, DISPLAY_WIDTH))
            key = cv2.waitKey(1) & 0xFF
            if key == ord(" ") and found is not None:
                views.append(found)
                print(f"view {len(views)}: {n} corners")
            if key == ord("c") or key in (27, ord("q")):
                break
        cam.release()
        cv2.destroyAllWindows()
    if len(views) < max(3, args.min_views):
        print(f"need {max(3, args.min_views)} views with the target, got {len(views)}", file=sys.stderr)
        return 1
    lens = calibrate_lens(views, size)
    # Load the file again: only [lens] changes, not the camera options of this run.
    CameraSettings.load(args.camera_file).with_lens(lens, len(views)).save(args.camera_file)
    print(f"rms {lens.rms_px:.3f} px, fx {lens.K[0, 0]:.1f} fy {lens.K[1, 1]:.1f}, dist {lens.dist.round(4).tolist()}")
    print(f"wrote [lens] to {args.camera_file}")
    return 0


def collect_images(inputs: list[str]) -> tuple[list[Path], list[str]]:
    """Expand files and folders (not recursive) into a sorted image list.
    A folder gives no `<name>.empty.*` references. A file named here always counts.
    Returns (images, errors)."""
    images: list[Path] = []
    errors: list[str] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            found = sorted(q for q in p.iterdir() if q.suffix.lower() in IMAGE_SUFFIXES and not is_reference(q))
            if not found:
                errors.append(f"{p}: no images in folder")
            images.extend(found)
        elif p.is_file():
            images.append(p)
        else:
            errors.append(f"{p}: not found")
    return images, errors


def cmd_image_pipeline(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if not _check_teams(args):
        return 2
    # Keep stdout clean for the JSON report when it goes there.
    log = sys.stderr if args.json == "-" else sys.stdout
    gallery = None
    # No --team: every team folder of the gallery root.
    args.team = _gallery_teams(args) or None
    if args.team is None and not args.quiet:
        print(f"no gallery teams in {args.gallery_root}: the ident stage names nothing (battlesight enroll)", file=log)
    if args.team:
        gallery = _load_gallery(args, cfg, log, args.quiet)
        if gallery is None:
            return 2
    pipe = Pipeline(cfg, None, CameraSettings.load(args.camera_file), gallery=gallery)
    if args.reference:
        ref = cv2.imread(args.reference, cv2.IMREAD_COLOR)
        if ref is None:
            print(f"error: {args.reference}: cannot read the empty-board reference", file=sys.stderr)
            return 2
        try:
            pipe.set_reference(ref)
        except ValueError as exc:
            print(f"error: {args.reference}: {exc}", file=sys.stderr)
            return 2
        if not args.quiet:
            print(f"empty-board reference: {args.reference}", file=log)
    images, errors = collect_images(args.inputs)
    out_dir = Path(args.out) if args.out else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
    window = "Battle Sight - image-pipeline"
    reports = []
    any_failed = False
    for path in images:
        frame = cv2.imread(str(path), cv2.IMREAD_COLOR)  # applies EXIF orientation
        if frame is None:
            errors.append(f"{path}: cannot read image")
            continue
        result = pipe.analyze(frame, source=str(path))
        reports.append(result.to_dict())
        any_failed |= not result.ok
        if not args.quiet:
            print(f"{'ok  ' if result.ok else 'FAIL'} {path}  {result.summary()}", file=log)
        if out_dir or args.show:
            overlay = pipe.annotate(frame, result)
            views = pipe.views(frame, result)
            if out_dir:
                cv2.imwrite(str(out_dir / f"{path.stem}.overlay.jpg"), overlay, [cv2.IMWRITE_JPEG_QUALITY, 90])
                for name, img in views.items():
                    cv2.imwrite(str(out_dir / f"{path.stem}.{name}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
                (out_dir / f"{path.stem}.json").write_text(json.dumps(result.to_dict(), indent=2))
            if args.show:
                cv2.imshow(window, fit_to_width(overlay, DISPLAY_WIDTH))
                for name, img in views.items():
                    cv2.imshow(f"{window} - {name}", fit_to_width(img, DISPLAY_WIDTH))
                if cv2.waitKey(0) & 0xFF in (27, ord("q")):
                    break
    if args.show:
        cv2.destroyAllWindows()
    for e in errors:
        print(f"error: {e}", file=sys.stderr)

    report = {
        "schema": SCHEMA_VERSION,
        "config": str(args.config),
        "stages": pipe.names,
        "reference": args.reference,
        "teams": None if gallery is None else sorted(gallery.team_dirs),
        "ok": not any_failed and not errors,
        "errors": errors,
        "images": reports,
    }
    if args.json == "-":
        json.dump(report, sys.stdout, indent=2)
        sys.stdout.write("\n")
    elif args.json:
        Path(args.json).write_text(json.dumps(report, indent=2))
    if errors or not images:
        return 2
    return 1 if any_failed else 0


def render_map(tmap, cfg: BoardConfig) -> np.ndarray:
    """A map file on an empty top-down board, with the grid and its numbers."""
    from .colors import MAP_BOARD_COLOR, MAP_GRID_COLOR, MAP_PAPER_COLOR, MAP_TEXT_COLOR
    from .overlay import draw_grid, draw_terrain
    from .rectify import mm_to_rect
    from .terrain import pieces_for, shapes

    m, ppm = cfg.rectify_margin_mm, cfg.rectify_px_per_mm
    w, h = int(round((cfg.width_mm + 2 * m) * ppm)), int(round((cfg.height_mm + 2 * m) * ppm))
    img = np.full((h, w, 3), MAP_PAPER_COLOR, np.uint8)
    to_px = lambda p: mm_to_rect(cfg, p)  # noqa: E731
    board = np.rint(to_px(cfg.board_corners_mm())).astype(np.int32)
    cv2.fillPoly(img, [board], MAP_BOARD_COLOR)
    draw_grid(img, cfg, to_px, color=MAP_GRID_COLOR, outline=MAP_TEXT_COLOR)
    pieces = pieces_for(tmap)[0]
    poses = {k: (item.at, item.angle_deg) for k, item in enumerate(tmap.light) if item.key in pieces}
    draw_terrain(img, shapes(tmap, cfg, pieces, poses), to_px)  # the recorded outlines of the light terrain, at the card pose
    xs, ys = cfg.grid_lines_mm()
    for k, x in enumerate(xs):
        p = to_px(np.array([[x, -m / 2]]))[0]
        cv2.putText(img, str(k), (int(p[0]) - 8, int(p[1]) + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.8, MAP_TEXT_COLOR, 2, cv2.LINE_AA)
    for k, y in enumerate(ys):
        p = to_px(np.array([[-m / 2, y]]))[0]
        cv2.putText(img, str(k), (int(p[0]) - 8, int(p[1]) + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.8, MAP_TEXT_COLOR, 2, cv2.LINE_AA)
    cv2.putText(img, f"{tmap.terrain} / {tmap.name}", (10, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.7, MAP_TEXT_COLOR, 2, cv2.LINE_AA)
    return img


def _type_of_map(path: Path) -> str | None:
    """The terrain type of a map file in `data/terrain/<type>/maps/`, else None."""
    p = path.resolve()
    if p.parent.name == "maps" and len(p.parents) > 2 and p.parents[2] == DEFAULT_TERRAIN_ROOT.resolve():
        return p.parents[1].name
    return None


def cmd_map(args: argparse.Namespace) -> int:
    from .terrain import MapError, load_map, summary

    try:
        with open(args.config, "rb") as fh:
            complete = "board" in tomllib.load(fh)  # a settings file with all values: no type file over it
    except (OSError, ValueError) as exc:
        print(f"error: settings file {args.config}: {exc}", file=sys.stderr)
        return 2
    out_dir = Path(args.out) if args.out else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    missing = bad = 0
    for name in args.files:
        path = Path(name)
        if not path.is_file():
            print(f"error: {path}: no such file", file=sys.stderr)
            missing += 1
            continue
        try:
            cfg = BoardConfig.load(args.config, None if complete else _type_of_map(path))
            tmap = load_map(path, cfg)
        except (MapError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            bad += 1
            continue
        print(f"ok   {path}: {summary(tmap)}")
        if out_dir is not None:
            target = out_dir / f"{path.stem}.png"
            cv2.imwrite(str(target), render_map(tmap, cfg))
            print(f"     drawn to {target}")
    return 2 if missing else 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="battlesight", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"battlesight {__version__}")
    # No command: the live app. Its options are on the main parser.
    _add_camera_args(parser)
    _add_gallery_args(parser, required=False)
    parser.add_argument("--reference", default=None, metavar="FILE", help=f"empty-board photo: loaded at start, written by the e key (default: data/snapshots/<terrain type>/empty_board.png)")
    parser.add_argument("--state", default=None, metavar="FOLDER", help="restore a saved game state (a folder of data/saves, from the Save state button or an auto-save); this run saves a new auto-save")
    parser.add_argument("--image-source", default=None, metavar="FILE", help="use one image file instead of the camera, for debugging and tests")
    parser.set_defaults(func=cmd_live)
    sub = parser.add_subparsers(dest="command", metavar="command")
    types = list(terrain_types())  # read the type files once for all subcommands

    p = sub.add_parser("enroll", help="add gallery photos of one operative")
    _add_terrain_arg(p, types)
    _add_camera_args(p)
    p.add_argument("--team", required=True, help="team folder under --gallery-root")
    p.add_argument("--gallery-root", default=str(idt.DEFAULT_GALLERY_ROOT), help="folder with one folder per team")
    p.add_argument("--operative", required=True, help="operative name, for example \"Boss Nob\"")
    p.add_argument("--base-mm", type=float, default=None, help="base diameter; only bases of this size are taken (default: from team.toml, else the found base)")
    p.add_argument("--counts-as", default=None, metavar="OPERATIVE", help="enroll the operative as another model of this original operative (own photos, but the screen shows the original, with its base size and wounds); sets counts_as in team.toml")
    p.add_argument("--wounds", type=int, default=None, metavar="W", help="maximum wounds of the operative; sets or replaces the value in team.toml at the start")
    p.add_argument("--expendable", dest="expendable", action="store_const", const=True, default=None, help="mark the operative as expendable; sets or replaces the value in team.toml at the start")
    p.add_argument("--not-expendable", dest="expendable", action="store_const", const=False, help="clear the expendable mark of the operative")
    p.add_argument("--default-copies", type=int, default=None, metavar="N", help="copies of the operative in a new team list, 0 to max of team.toml; sets or replaces the value in team.toml at the start")
    p.add_argument("--archetype", nargs="+", choices=idt.ARCHETYPES, default=None, metavar="ARCH", help=f"archetypes of the team ({', '.join(idt.ARCHETYPES)}); replaces the value in team.toml")
    p.add_argument("--operative-count", default=None, metavar="N|N-M", help="count of operatives of the team, a number or a range like 4-6; replaces the value in team.toml, an empty text clears it")
    p.add_argument("--faction-counter", default=None, metavar="TEXT", help="faction counter of the team; replaces the value in team.toml, an empty text clears it")
    p.add_argument("--images", nargs="+", default=None, help="take the crops from image files or folders (one base each) instead of the camera")
    p.add_argument("--reference", default=None, metavar="FILE", help="empty-board photo for the bases stage")
    p.set_defaults(func=cmd_enroll)

    p = sub.add_parser("gallery", help="list the gallery and check each photo against the rest")
    _add_terrain_arg(p, types)
    _add_gallery_args(p, required=True)
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="general settings TOML")
    p.set_defaults(func=cmd_gallery)

    p = sub.add_parser("calibrate", help="lens calibration with the ChArUco sheet")
    _add_camera_args(p)
    p.add_argument("--images", nargs="+", default=None, help="calibrate from image files or folders instead of the camera")
    p.add_argument("--min-views", type=int, default=10, help="fewest views with the target")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("image-pipeline", help="run all stages on saved photos")
    _add_terrain_arg(p, types)
    p.add_argument("inputs", nargs="+", help="image files or folders of images")
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="general settings TOML")
    p.add_argument("--camera-file", default=str(DEFAULT_CAMERA_FILE), help="camera settings with the lens calibration ([lens])")
    p.add_argument("--reference", default=None, metavar="FILE", help="empty-board photo (terrain, no operatives) from the same camera and light, for the bases stage")
    _add_gallery_args(p, required=False)
    p.add_argument("--out", default=None, help="folder for <name>.overlay.jpg, <name>.<view>.jpg and <name>.json per image")
    p.add_argument("--json", default=None, metavar="FILE", help="write the combined JSON report to FILE, or - for stdout")
    p.add_argument("--show", action="store_true", help="show each overlay in a window (any key next, q quit)")
    p.add_argument("-q", "--quiet", action="store_true", help="no per-image status lines")
    p.set_defaults(func=cmd_image_pipeline)

    p = sub.add_parser("map", help="check terrain map files and draw them on an empty board")
    p.add_argument("files", nargs="+", help="map files (data/terrain/<type>/maps/<layout>.toml)")
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="general settings TOML; the folder of a map file gives its terrain type")
    p.add_argument("--out", default=None, help="folder for <file>.png, the map drawn on an empty board")
    p.set_defaults(func=cmd_map)
    args = parser.parse_args(argv)
    if args.image_source and args.func is not cmd_live:
        parser.error("--image-source works only with the live app (no command)")
    if args.image_source and args.source is not None:
        parser.error("use --source or --image-source, not both")
    if args.func in (cmd_live, cmd_enroll, cmd_calibrate):
        _apply_camera_settings(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
