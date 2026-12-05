"""Round bases and tokens of known diameters in the top-down image.

Priority 3 of the plan. Pure geometry, no training:

1. Optional foreground mask: difference to an empty-board reference image,
   rectified the same way. Without a reference the whole board is searched.
2. Proposals: every strong edge pixel votes for the centre that lies one
   radius inward along its gradient (dark rim inside, lighter board outside),
   once for each known diameter. Peaks of the vote maps are the proposals.
3. Verification: rays from the proposed centre. On each ray the rim edge is
   the strongest dark-to-light step near the expected radius, with a dark
   band inside it. A robust circle fit to these edge points gives the centre
   and diameter. `coverage` is the part of the rim that supports the fit, so
   a model or a wall can hide part of the rim.
4. The fitted diameter picks the nearest size class. The centre is fitted
   again with the radius of that class.

The diameter is the base bottom, where it touches the board. The bottom edge
lies on the play surface, so the board plane homography maps it without
parallax. The top of the base is smaller and is not used.

A token has no dark rim: its face can be lighter or darker than the board.
`CircleParams.any_polarity` accepts both (an edge with the darker side
inside or outside the circle), for the token search (`pipeline.find_token_near`).

All functions work on one image in rectified pixels: px = (mm + origin_mm) * px_per_mm.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import BoardConfig

N_RAYS = 120
# Rim band samples inside the edge. The visible black bevel is 1 to 3 mm wide:
# narrow on the side away from the camera, so the samples stay near the edge.
RIM_IN_MM = (0.5, 1.0)
RIM_OUT_MM = 1.25  # board sample outside the edge
# `any_polarity` (tokens): one sample inside the edge, the near one. A token
# can have a thin dark edge around a light face: the far sample is on the face.
FIXED_MIN_RAYS = 0.25  # part of the rays with an edge, fixed-radius fit


@dataclass(frozen=True)
class CircleParams:
    diameters_mm: tuple[float, ...]
    px_per_mm: float
    origin_mm: float = 0.0  # board origin in the image, in mm from the image corner
    diameter_tol_mm: float = 3.0  # fitted diameter must be this close to a class
    min_coverage: float = 0.5  # part of the rim with edge support
    min_contrast: float = 12.0  # L (0..255) step from rim to board, at least
    rim_ratio: float = 0.75  # rim band L at most this part of the board L just outside
    search_mm: float = 3.5  # ray search band around the proposal radius
    max_proposals: int = 150  # per diameter
    min_foreground: float = 0.25  # with a reference: part of the disc that changed
    fixed_radius: bool = False  # keep the class radius in the fit (the search for one known base)
    any_polarity: bool = False  # also a light disc on a darker board (a token), not only a dark rim
    min_arc: float = 0.0  # longest unbroken part of the rim with edge support (0..1); board print gives short pieces only

    @classmethod
    def from_config(cls, cfg: BoardConfig, origin_mm: float) -> CircleParams:
        return cls(
            diameters_mm=cfg.bases_diameters_mm,
            px_per_mm=cfg.bases_px_per_mm,
            origin_mm=origin_mm,
            diameter_tol_mm=cfg.bases_diameter_tol_mm,
            min_coverage=cfg.bases_min_coverage,
            min_contrast=cfg.bases_min_contrast,
            rim_ratio=cfg.bases_rim_ratio,
            min_foreground=cfg.bases_min_foreground,
        )


@dataclass
class Circle:
    center_mm: np.ndarray  # (2,) board mm
    diameter_mm: float  # size class
    fit_diameter_mm: float  # free fit, before the size class was chosen
    coverage: float  # 0..1, part of the rim that supports the fit
    rms_mm: float  # residual of the supporting edge points
    contrast: float  # median L step from the rim band to the board outside

    def to_dict(self) -> dict:
        return {
            "center_mm": [round(float(v), 2) for v in self.center_mm],
            "diameter_mm": self.diameter_mm,
            "fit_diameter_mm": round(self.fit_diameter_mm, 2),
            "coverage": round(self.coverage, 3),
            "rms_mm": round(self.rms_mm, 3),
            "contrast": round(self.contrast, 1),
        }


def lightness(img: np.ndarray) -> np.ndarray:
    """L channel of Lab, 0..255, float32."""
    if img.ndim == 2:
        return img.astype(np.float32)
    return cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)


def foreground_mask(img: np.ndarray, reference: np.ndarray, threshold: float = 25.0, tolerance_px: int = 0) -> np.ndarray:
    """Pixels that differ from the empty-board reference (bool, same size).
    Distance in Lab after a small blur, so noise and small shifts do not count.
    With `tolerance_px` a pixel counts as the same when its colour lies
    between the lowest and the highest reference value (per channel) within
    that radius: a reference that is a little off (an edge of a wall that the
    camera sees from a new place) does not count as changed."""
    a = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32), (0, 0), 2.0)
    b = cv2.GaussianBlur(cv2.cvtColor(reference, cv2.COLOR_BGR2LAB).astype(np.float32), (0, 0), 2.0)
    if tolerance_px > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * tolerance_px + 1, 2 * tolerance_px + 1))
        lo, hi = cv2.erode(b, k), cv2.dilate(b, k)
        d = np.linalg.norm(np.maximum(lo - a, 0.0) + np.maximum(a - hi, 0.0), axis=2)
    else:
        d = np.linalg.norm(a - b, axis=2)
    fg = (d > threshold).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return fg > 0


ALIGN_STEPS_PX_PER_MM = (0.5, 2.0)  # coarse, then fine: the scales of the alignment search


@dataclass(frozen=True)
class Alignment:
    """Result of `align_reference`: the move of the reference onto the
    frame, in mm and degrees. `ok` False: no fit, or a move larger than the
    limit; the reference stays as it was."""

    dx_mm: float
    dy_mm: float
    angle_deg: float
    ok: bool

    def to_dict(self) -> dict:
        return {"dx_mm": round(self.dx_mm, 2), "dy_mm": round(self.dy_mm, 2), "angle_deg": round(self.angle_deg, 3), "ok": self.ok}


def align_reference(img: np.ndarray, reference: np.ndarray, px_per_mm: float, max_shift_mm: float, mask: np.ndarray | None = None) -> tuple[np.ndarray, Alignment]:
    """The reference (same size as `img`) moved and turned onto `img`
    (ECC, Euclidean motion, coarse to fine). `mask` (bool) limits the pixels
    that count, for example to the board. The operatives in `img` are
    outliers: they are a small part of the board. A move of more than
    `max_shift_mm` is not trusted: the reference is returned unchanged."""
    h, w = img.shape[:2]
    gray_a = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray_b = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY).astype(np.float32)
    warp = np.eye(2, 3, dtype=np.float32)  # in full-size pixels
    criteria = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 100, 1e-5)
    for step in ALIGN_STEPS_PX_PER_MM:
        s = min(1.0, step / px_per_mm)
        a = cv2.resize(gray_a, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        b = cv2.resize(gray_b, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        m = None if mask is None else cv2.resize(mask.astype(np.uint8), (a.shape[1], a.shape[0]), interpolation=cv2.INTER_NEAREST)
        small = warp.copy()
        small[:, 2] *= s
        try:
            _, small = cv2.findTransformECC(a, b, small, cv2.MOTION_EUCLIDEAN, criteria, m, 5)
        except cv2.error:
            return reference, Alignment(0.0, 0.0, 0.0, False)
        warp = small.copy()
        warp[:, 2] /= s
    # warp maps `img` pixels to reference pixels: the image centre of the
    # reference lies at R^T (c - t) in `img`.
    c = np.array([0.5 * w, 0.5 * h])
    moved = warp[:, :2].T.astype(np.float64) @ (c - warp[:, 2])
    dx, dy = (float(v) for v in (moved - c) / px_per_mm)
    angle = -float(np.degrees(np.arctan2(warp[1, 0], warp[0, 0])))
    # The turn moves the far edge of the image too: count it in the limit.
    far = abs(np.radians(angle)) * 0.5 * float(np.hypot(w, h)) / px_per_mm
    if not np.isfinite(dx + dy + angle) or np.hypot(dx, dy) + far > max_shift_mm:
        return reference, Alignment(dx, dy, angle, False)
    out = cv2.warpAffine(reference, warp, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    return out, Alignment(dx, dy, angle, True)


LIGHT_CELL_MM = 4.0  # `normalize_light` works on cells of this size


def normalize_light(img: np.ndarray, reference: np.ndarray, px_per_mm: float, window_mm: float) -> tuple[np.ndarray, float]:
    """The reference with the light of `img`: per Lab channel, the local
    median of `img` minus the local median of the reference (a window of
    `window_mm`) is added to the reference. A median ignores the operatives,
    because they cover a small part of each window. Returns (reference,
    median L change)."""
    h, w = img.shape[:2]
    s = 1.0 / (LIGHT_CELL_MM * px_per_mm)
    la = cv2.cvtColor(cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2LAB)
    lb = cv2.cvtColor(cv2.resize(reference, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2LAB)
    k = max(3, int(round(window_mm / LIGHT_CELL_MM)) | 1)
    k = min(k, (min(la.shape[:2]) - 1) | 1)
    off = cv2.medianBlur(la, k).astype(np.float32) - cv2.medianBlur(lb, k).astype(np.float32)
    off = cv2.resize(off, (w, h), interpolation=cv2.INTER_LINEAR)
    lab = cv2.cvtColor(reference, cv2.COLOR_BGR2LAB).astype(np.float32) + off
    out = cv2.cvtColor(np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_Lab2BGR)
    return out, float(np.median(off[..., 0]))


def _gradients(L: np.ndarray, px_per_mm: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    g = cv2.GaussianBlur(L, (0, 0), max(0.8, 0.35 * px_per_mm))
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 8.0
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 8.0
    return g, gx, gy


def _rim_test(inner: np.ndarray, inner2: np.ndarray, outer: np.ndarray, p: CircleParams) -> np.ndarray:
    """Dark rim band inside the edge, lighter board outside. `inner` and
    `inner2` are L at two depths into the rim band: a thin printed line is
    dark at one of them only."""
    rim = np.maximum(inner, inner2)
    return (outer - rim > p.min_contrast) & (rim < p.rim_ratio * outer)


def _face_test(inner: np.ndarray, inner2: np.ndarray, outer: np.ndarray, p: CircleParams) -> np.ndarray:
    """`_rim_test` the other way round (`any_polarity`): a light face inside
    the edge, a darker board outside."""
    face = np.minimum(inner, inner2)
    return (face - outer > p.min_contrast) & (outer < p.rim_ratio * face)


def _proposals(g: np.ndarray, gx: np.ndarray, gy: np.ndarray, p: CircleParams, allowed: np.ndarray, edge_min: float) -> list[tuple[float, float, float]]:
    """(x, y, diameter) proposals from gradient votes, best first per diameter.
    Only edge pixels that pass the rim test vote."""
    mag = np.hypot(gx, gy)
    ys, xs = np.nonzero(mag > edge_min)
    nx, ny = gx[ys, xs] / mag[ys, xs], gy[ys, xs] / mag[ys, xs]
    s = p.px_per_mm

    def at(depth_mm: float) -> np.ndarray:  # nearest pixel is enough for a vote
        h, w = g.shape
        x = np.clip(np.rint(xs + depth_mm * s * nx).astype(np.int64), 0, w - 1)
        y = np.clip(np.rint(ys + depth_mm * s * ny).astype(np.int64), 0, h - 1)
        return g[y, x]

    # The gradient points from dark to light. A dark rim: the centre lies
    # against the gradient; a light face (`any_polarity`): along it.
    far = RIM_IN_MM[0] if p.any_polarity else RIM_IN_MM[1]
    ok = _rim_test(at(-RIM_IN_MM[0]), at(-far), at(RIM_OUT_MM), p)
    sides = [(ok, -1.0)]
    if p.any_polarity:
        sides.append((_face_test(at(RIM_IN_MM[0]), at(far), at(-RIM_OUT_MM), p), 1.0))
    xs, ys = np.concatenate([xs[k] for k, _ in sides]), np.concatenate([ys[k] for k, _ in sides])
    nx, ny = np.concatenate([sign * nx[k] for k, sign in sides]), np.concatenate([sign * ny[k] for k, sign in sides])  # towards the centre
    small = allowed[::2, ::2]  # votes go to a half-resolution map
    out = []
    for d in p.diameters_mm:
        acc = np.zeros(small.shape, np.float32)
        for r_mm in (0.5 * d - 0.75, 0.5 * d, 0.5 * d + 0.75):
            r = r_mm * p.px_per_mm
            cx = np.rint((xs + r * nx) / 2).astype(np.int64)
            cy = np.rint((ys + r * ny) / 2).astype(np.int64)
            ok = (cx >= 0) & (cx < acc.shape[1]) & (cy >= 0) & (cy < acc.shape[0])
            np.add.at(acc, (cy[ok], cx[ok]), 1.0)
        acc = cv2.GaussianBlur(acc, (0, 0), 1.0)
        acc[~small] = 0
        k = int(0.25 * d * p.px_per_mm) | 1
        peaks = np.argwhere((acc == cv2.dilate(acc, np.ones((k, k), np.uint8))) & (acc > 0))
        vals = acc[peaks[:, 0], peaks[:, 1]]
        for i in np.argsort(-vals)[: p.max_proposals]:
            y, x = peaks[i] * 2
            out.append((float(x), float(y), float(d)))
    return out


def _sample(img: np.ndarray, X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    return cv2.remap(img, X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _ray_edges(g: np.ndarray, x0: float, y0: float, r: float, p: CircleParams, light: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rim edge on each ray from (x0, y0) near radius r.

    `light` (with `any_polarity`): the edge of a light face to a darker
    board in place of a dark rim to a lighter board.

    Returns (radius px per ray, NaN where no rim edge; rim band L; board L outside)."""
    s = p.px_per_mm
    a = np.linspace(0, 2 * np.pi, N_RAYS, endpoint=False)
    ca, sa = np.cos(a)[:, None], np.sin(a)[:, None]
    step = 0.5
    k_in = [int(round(v * s / step)) for v in RIM_IN_MM]
    k_out = int(round(RIM_OUT_MM * s / step))
    lo = max(r - p.search_mm * s, 2.0) - k_in[1] * step
    rs = np.arange(lo, r + p.search_mm * s + (k_out + 1) * step, step)
    prof = _sample(g, x0 + ca * rs[None, :], y0 + sa * rs[None, :])
    d = np.gradient(prof, axis=1) / step  # L per px, outward
    in_a = np.roll(prof, k_in[0], axis=1)
    in_b = in_a if p.any_polarity else np.roll(prof, k_in[1], axis=1)
    inner = np.maximum(in_a, in_b)  # rim band, inside each sample
    outer = np.roll(prof, -k_out, axis=1)
    if light:
        inner = np.minimum(in_a, in_b)  # the face
        ok = _face_test(inner, inner, outer, p) & (d < 0)
    else:
        ok = _rim_test(inner, inner, outer, p) & (d > 0)
    ok[:, : k_in[1]] = ok[:, -k_out:] = False
    score = np.where(ok, np.abs(d), 0.0)
    j = score.argmax(axis=1)
    rows = np.arange(N_RAYS)
    found = score[rows, j] > 0
    jj = np.clip(j, 1, len(rs) - 2)
    a_, b_, c_ = d[rows, jj - 1], d[rows, jj], d[rows, jj + 1]
    den = a_ - 2 * b_ + c_
    with np.errstate(divide="ignore", invalid="ignore"):
        off = np.where(np.abs(den) > 1e-9, 0.5 * (a_ - c_) / den, 0.0)
    rad = rs[jj] + 0.5 * np.clip(off, -1, 1)
    rad = np.where(found, rad, np.nan)
    return rad, inner[rows, j], outer[rows, j]


def _fit_circle(pts: np.ndarray, r_fixed: float | None = None, center: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    """Least squares circle through pts (N, 2). With r_fixed only the centre moves."""
    if r_fixed is None:
        A = np.c_[2 * pts, np.ones(len(pts))]
        b = (pts**2).sum(axis=1)
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
        c = sol[:2]
        return c, float(np.sqrt(max(sol[2] + c @ c, 1e-9)))
    c = pts.mean(axis=0) if center is None else center.astype(np.float64).copy()
    for _ in range(10):  # Gauss-Newton on |p - c| - r
        v = pts - c
        n = np.linalg.norm(v, axis=1)
        n = np.maximum(n, 1e-9)
        res = n - r_fixed
        J = -v / n[:, None]
        step, *_ = np.linalg.lstsq(J, -res, rcond=None)
        c = c + step
        if np.linalg.norm(step) < 1e-3:
            break
    return c, r_fixed


def _verify(g: np.ndarray, x0: float, y0: float, d_mm: float, p: CircleParams) -> Circle | None:
    s = p.px_per_mm
    a = np.linspace(0, 2 * np.pi, N_RAYS, endpoint=False)
    dirs = np.c_[np.cos(a), np.sin(a)]
    c = np.array([x0, y0], dtype=np.float64)
    r = 0.5 * d_mm * s
    tol = 1.0 * s  # edge point within 1 mm of the circle supports it
    free_r = r
    for it in range(3):  # rays from the better centre each round
        rad, inner, outer = _ray_edges(g, c[0], c[1], r if it == 0 else free_r, p)
        good = ~np.isnan(rad)
        if good.sum() < 0.3 * N_RAYS:
            return None
        pts = c + dirs[good] * rad[good, None]
        keep = np.ones(len(pts), bool)
        cc, rr = c, free_r
        for _ in range(4):  # drop outliers: model and wall edges
            if keep.sum() < 0.3 * N_RAYS:
                return None
            cc, rr = _fit_circle(pts[keep])
            res = np.abs(np.linalg.norm(pts - cc, axis=1) - rr)
            keep = res < max(tol, 2.5 * np.median(res[keep]) * 1.4826)
        if np.linalg.norm(cc - c) > 0.5 * r or abs(rr - r) > (p.search_mm + 1.0) * s:
            return None
        c, free_r = cc, rr
    fit_d = 2 * free_r / s
    classes = np.array(p.diameters_mm, dtype=np.float64)
    k = int(np.abs(classes - fit_d).argmin())
    if abs(classes[k] - fit_d) > p.diameter_tol_mm:
        return None
    r_cls = 0.5 * classes[k] * s
    # Final pass: rays and fit with the class radius.
    rad, inner, outer = _ray_edges(g, c[0], c[1], r_cls, p)
    good = ~np.isnan(rad)
    if good.sum() < 0.3 * N_RAYS:
        return None
    pts = c + dirs[good] * rad[good, None]
    keep = np.abs(rad[good] - r_cls) < 2 * tol
    if keep.sum() < 0.3 * N_RAYS:
        return None
    cc = c
    for _ in range(3):
        cc, _ = _fit_circle(pts[keep], r_cls, cc)
        res = np.abs(np.linalg.norm(pts - cc, axis=1) - r_cls)
        keep = res < tol
        if keep.sum() < 0.3 * N_RAYS:
            return None
    coverage = float(keep.sum()) / N_RAYS
    if coverage < p.min_coverage:
        return None
    contrast = float(np.median(np.abs(outer[good] - inner[good])[keep]))  # a light face: inner > outer
    rms = float(np.sqrt((res[keep] ** 2).mean())) / s
    center_mm = cc / s - p.origin_mm
    return Circle(center_mm, float(classes[k]), float(fit_d), coverage, rms, contrast)


def _verify_fixed(g: np.ndarray, x0: float, y0: float, d_mm: float, p: CircleParams) -> Circle | None:
    """`_verify` with the radius of the class from the start: a free fit goes
    to the model or a shadow when most of the rim is hidden. With
    `any_polarity`: one fit for each side (dark inside, light inside), the
    better one. The edge of a token keeps one side all round, the board print
    near it has both."""
    if not p.any_polarity:
        return _verify_side(g, x0, y0, d_mm, p, False)
    fits = [c for c in (_verify_side(g, x0, y0, d_mm, p, light) for light in (False, True)) if c is not None]
    return max(fits, key=lambda c: (c.coverage, -c.rms_mm)) if fits else None


def _verify_side(g: np.ndarray, x0: float, y0: float, d_mm: float, p: CircleParams, light: bool) -> Circle | None:
    """`_verify_fixed` with the edges of one side (`_ray_edges`)."""
    s = p.px_per_mm
    a = np.linspace(0, 2 * np.pi, N_RAYS, endpoint=False)
    dirs = np.c_[np.cos(a), np.sin(a)]
    seed = np.array([x0, y0], dtype=np.float64)
    c = seed
    r = 0.5 * d_mm * s
    tol = 1.0 * s
    min_rays = FIXED_MIN_RAYS * N_RAYS
    for _ in range(4):  # rays from the better centre each round
        rad, inner, outer = _ray_edges(g, c[0], c[1], r, p, light)
        good = ~np.isnan(rad)
        if good.sum() < min_rays:
            return None
        pts = c + dirs[good] * rad[good, None]
        keep = np.abs(rad[good] - r) < 2.5 * tol
        if keep.sum() < min_rays:
            return None
        cc = c
        for _ in range(3):
            cc, _r = _fit_circle(pts[keep], r, cc)
            res = np.abs(np.linalg.norm(pts - cc, axis=1) - r)
            keep = res < tol
            if keep.sum() < min_rays:
                return None
        if np.linalg.norm(cc - seed) > 0.5 * r:
            return None
        c = cc
    coverage = float(keep.sum()) / N_RAYS
    if coverage < p.min_coverage:
        return None
    if p.min_arc > 0:
        support = np.zeros(N_RAYS, bool)
        support[np.flatnonzero(good)[keep]] = True
        if _longest_arc(support) < p.min_arc:
            return None
    contrast = float(np.median(np.abs(outer[good] - inner[good])[keep]))  # a light face: inner > outer
    rms = float(np.sqrt((res[keep] ** 2).mean())) / s
    return Circle(c / s - p.origin_mm, float(d_mm), float(d_mm), coverage, rms, contrast)


def _longest_arc(support: np.ndarray) -> float:
    """Longest run of consecutive True rays (around the circle), as a part of all rays."""
    if support.all():
        return 1.0
    start = int(np.argmin(support))  # a gap: the runs do not wrap around from here
    best = run = 0
    for v in np.roll(support, -start):
        run = run + 1 if v else 0
        best = max(best, run)
    return best / len(support)


def find_circles(img: np.ndarray, p: CircleParams, region: np.ndarray | None = None, foreground: np.ndarray | None = None) -> list[Circle]:
    """Circles of the known diameters in the rectified image `img` (BGR or grey).

    `region` (bool, image size): where centres may lie, for example the board.
    `foreground` (bool): pixels that differ from the empty-board reference;
    a circle needs `min_foreground` of its disc there. Best circles first,
    no two overlapping.
    """
    L = lightness(img)
    g, gx, gy = _gradients(L, p.px_per_mm)
    allowed = np.ones(L.shape, bool) if region is None else region.copy()
    if foreground is not None:
        k = int(0.3 * min(p.diameters_mm) * p.px_per_mm) | 1
        allowed &= cv2.dilate(foreground.astype(np.uint8), np.ones((k, k), np.uint8)) > 0
    props = _proposals(g, gx, gy, p, allowed, edge_min=0.5 * p.min_contrast / p.px_per_mm)
    found: list[Circle] = []
    verify = _verify_fixed if p.fixed_radius else _verify
    for x, y, d in props:
        c = verify(g, x, y, d, p)
        if c is not None:
            found.append(c)
    if foreground is not None:
        found = [c for c in found if _disc_fraction(foreground, c, p) >= p.min_foreground]
    return _suppress(found)


def _disc_fraction(mask: np.ndarray, c: Circle, p: CircleParams) -> float:
    s = p.px_per_mm
    cx, cy = (c.center_mm + p.origin_mm) * s
    r = 0.5 * c.diameter_mm * s
    x0, x1 = int(max(cx - r, 0)), int(min(cx + r + 1, mask.shape[1]))
    y0, y1 = int(max(cy - r, 0)), int(min(cy + r + 1, mask.shape[0]))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    yy, xx = np.mgrid[y0:y1, x0:x1]
    disc = (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r
    return float(mask[y0:y1, x0:x1][disc].mean()) if disc.any() else 0.0


def _suppress(found: list[Circle]) -> list[Circle]:
    """Keep the best circle of each overlapping group. Bases can touch, not overlap."""
    found = sorted(found, key=lambda c: (-c.coverage, c.rms_mm))
    keep: list[Circle] = []
    for c in found:
        if any(np.linalg.norm(c.center_mm - k.center_mm) < 0.8 * 0.5 * (c.diameter_mm + k.diameter_mm) for k in keep):
            continue
        keep.append(c)
    return keep
