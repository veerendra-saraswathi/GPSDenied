"""The estimator interface and the first implementation: an error-state Kalman filter.

The filter integrates the gyros and accelerometers and corrects with
- the barometer and altimeter (height, and weakly position through the terrain's slope);
- visual odometry: the shift between the current thermal frame and a recent keyframe;
- map matching: where the current frame lies on the georeferenced thermal map. This is the
  only correction that bounds the drift to a few metres.

Error state (22): position enu (3), velocity enu (3), attitude (3, small rotation in the enu
frame: R_true = exp(phi) R), accelerometer bias (3), gyro bias (3), barometer bias (1), the
keyframe's view point (2), the map's shift (2), and the spot the last match was asked about (2).

The map's shift is how far matches lie from the truth here because the map itself, or the
matcher on this ground, is out by a few metres. It lasts from one match to the next, so
averaging many matches does not remove it. Without it the filter takes a thousand matches
that are all 8 m out for a thousand independent ones and claims far less error than it has.
Little can tell the shift from the position, so its main effect is an honest claim.

A learned matcher takes most of a second, and the fixes cannot wait for it. Given an executor
it runs in the background while the filter carries on. The spot it was asked about stays in the
state, with its correlations, so an answer that comes late still corrects the moment the
picture was taken, and through the correlations the position now.

Attitude is estimated here rather than taken from the vehicle's AHRS because tilt error
moves the point below the camera: 1 deg is 8 m from 480 m up. Tilt also leaks gravity into
the horizontal acceleration, which the map and odometry corrections make visible, so the
filter can hold it to about the accelerometer bias divided by g.
"""

from __future__ import annotations

import math
from concurrent.futures import Executor, Future
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from .camera import Camera, orthorectify, rot_exp, rot_zyx, rpy_from_rot
from .correlate import high_pass, ncc_match
from .events import AltimeterSample, BaroSample, Event, ImuSample, InitialState, PositionFix, ThermalFrame
from .geo import LocalFrame
from .maps import GeoGrid

G = 9.80665
P, V, PHI, BA, BG = slice(0, 3), slice(3, 6), slice(6, 9), slice(9, 12), slice(12, 15)
PHI_E, PHI_N, PHI_U, BB, Q, S, M = 6, 7, 8, 15, slice(16, 18), slice(18, 20), slice(20, 22)
N = 22


class Estimator(Protocol):
    """Feed sensor events in time order; a fix comes back whenever one is due (10 Hz)."""

    def process(self, event: Event) -> PositionFix | None: ...


@dataclass(frozen=True)
class MapMatch:
    east_m: float  # where the patch's centre lies on the map
    north_m: float
    sigma_m: float  # one axis; EkfConfig.map_shift_m covers errors shared by neighbouring matches


class MapMatcher(Protocol):
    """Finds a levelled, north-up thermal patch on a map of the matcher's own.

    It reports position only. The learned matcher tried so far does not notice a turned patch,
    and passing on its "no turn" as a measurement locked heading errors in."""

    px: int  # patch size it wants
    gsd_m: float

    def match(self, patch: np.ndarray, east_m: float, north_m: float) -> MapMatch | None: ...


@dataclass(frozen=True)
class EkfConfig:
    output_hz: float = 10.0
    use_vo: bool = True
    use_map: bool = True
    patch_px: int = 64
    # process noise
    accel_psd: float = 1e-3  # (m/s^2)^2/Hz: noise plus vibration and integration error
    gyro_walk: float = math.radians(0.012)  # per sqrt(s)
    # start uncertainty
    tilt_sigma: float = math.radians(1.0)  # a small AHRS in motion
    yaw_sigma: float = math.radians(3.0)
    baro_walk: float = 0.12  # m per sqrt(s)
    # visual odometry
    vo_sigma_m: float = 1.0
    vo_min_score: float = 0.8
    vo_template_px: int = 32
    key_dist_m: float = 36.0  # the template must stay inside the keyframe: (64 - 32) / 2 px x 3 m = 48 m
    key_age_s: float = 4.0
    # map matching
    map_period_s: float = 1.0
    map_sigma_m: float = 3.0
    map_high_pass_px: int = 10
    map_min_score: float = 0.4
    map_min_distinct: float = 1.3
    map_yaw_sigma: float = math.radians(0.7)
    map_max_search_m: float = 450.0
    matcher_min_cover: float = 0.85  # part of the patch a MapMatcher needs to see
    # how far the map may be out here, one axis, and the distance over which that changes; 0: a perfect map
    map_shift_m: float = 0.0
    map_shift_length_m: float = 1000.0
    gate: float = 13.8  # chi-square, about 0.3 % for 3 degrees of freedom


class ThermalInertialEkf:
    def __init__(self, camera: Camera, reference: GeoGrid, dem: GeoGrid, frame: LocalFrame, init: InitialState,
                 config: EkfConfig | None = None, matcher: MapMatcher | None = None, background: Executor | None = None):
        self.camera, self.reference, self.dem, self.frame = camera, reference, dem, frame
        self.cfg = config or EkfConfig()
        self.matcher = matcher  # None: correlate with `reference`
        self.background = background  # where the matcher runs; None: here, and the fixes wait for it
        self.asked: tuple[float, Future] | None = None  # the picture's time and the match being worked out
        self.match_lag_s: list[float] = []  # flight time from each picture to the use of its match
        self.x = np.zeros(N)
        self.x[P] = np.array(frame.to_local(init.lat_deg, init.lon_deg, init.alt_m), dtype=float)
        self.x[V] = init.vel_enu
        sig = np.zeros(N)
        sig[P], sig[V] = init.sigma_pos_m, init.sigma_vel_mps
        sig[PHI] = self.cfg.tilt_sigma, self.cfg.tilt_sigma, self.cfg.yaw_sigma
        sig[BA], sig[BG], sig[BB] = 0.05, math.radians(0.02), 8.0
        sig[S] = self.cfg.map_shift_m
        self.C = np.diag(sig**2)
        self.t = init.t
        self.R: np.ndarray | None = None  # body to enu
        self.last_absolute = init.t
        self.next_output = init.t
        self.next_map = init.t
        self.key: tuple[float, np.ndarray] | None = None  # time and patch; its view point is state Q
        self.key_turn = 0.0  # heading correction made since the keyframe was levelled
        self.rejected: list[np.ndarray] = []
        self.stats = {"map_used": 0, "map_weak": 0, "map_gated": 0, "map_reset": 0, "vo_used": 0, "vo_weak": 0}
        self._phi = np.eye(N)

    def process(self, event: Event) -> PositionFix | None:
        if self.asked is not None and self.asked[1].done():
            taken, answer = self.asked
            self.asked = None
            self.match_lag_s.append(self.t - taken)
            self._answered(taken, answer.result())
        if isinstance(event, ImuSample):
            self._predict(event)
            if event.t >= self.next_output - 1e-6:
                self.next_output += 1.0 / self.cfg.output_hz
                return self._fix()
        elif self.R is None:
            return None  # nothing can be used before the first attitude
        elif isinstance(event, BaroSample):
            H = np.zeros((1, N))
            H[0, 2] = H[0, BB] = 1.0
            self._update(np.array([event.alt_m - self.x[2] - self.x[BB]]), H, np.array([[0.5**2]]))
        elif isinstance(event, AltimeterSample):
            self._altimeter(event)
        elif isinstance(event, ThermalFrame):
            self._thermal(event)
        return None

    # --- prediction -------------------------------------------------------------------

    def _predict(self, s: ImuSample) -> None:
        if self.R is None:
            self.R = rot_zyx(*s.rpy_ahrs)
        dt = s.t - self.t
        self.t = s.t
        if dt <= 0:
            return
        x = self.x
        self.R = R = self.R @ rot_exp((s.gyro_b - x[BG]) * dt)
        f = R @ (s.accel_b - x[BA])  # specific force in enu
        a = f - (0.0, 0.0, G)
        x[P] += x[V] * dt + 0.5 * a * dt * dt
        x[V] += a * dt

        F = self._phi
        F[0, 3] = F[1, 4] = F[2, 5] = dt
        F[V, PHI] = np.array([[0.0, f[2], -f[1]], [-f[2], 0.0, f[0]], [f[1], -f[0], 0.0]]) * dt  # phi x f
        F[V, BA] = -R * dt
        F[PHI, BG] = -R * dt
        keep = math.exp(-math.hypot(x[3], x[4]) * dt / self.cfg.map_shift_length_m)
        x[S] *= keep
        F[18, 18] = F[19, 19] = keep
        C = F @ self.C @ F.T
        d = np.einsum("ii->i", C)
        d[V] += self.cfg.accel_psd * dt
        d[PHI] += self.cfg.gyro_walk**2 * dt
        d[BA] += 1e-7 * dt
        d[BG] += 1e-12 * dt
        d[BB] += self.cfg.baro_walk**2 * dt
        d[S] += self.cfg.map_shift_m**2 * (1.0 - keep**2)
        self.C = C

    # --- corrections ------------------------------------------------------------------

    def _update(self, r: np.ndarray, H: np.ndarray, R: np.ndarray, gate: float | None = None) -> bool:
        PHt = self.C @ H.T
        inn = H @ PHt + R
        inv = np.linalg.inv(inn)
        if gate is not None and float(r @ inv @ r) > gate:
            return False
        K = PHt @ inv
        self.x += K @ r
        self.R = rot_exp(self.x[PHI]) @ self.R  # the attitude correction moves into R
        self.key_turn += self.x[PHI_U]
        self.x[PHI] = 0.0
        A = np.eye(N) - K @ H
        self.C = A @ self.C @ A.T + K @ R @ K.T  # Joseph form stays symmetric and positive
        return True

    def _altimeter(self, z: AltimeterSample) -> None:
        if not math.isfinite(z.range_m):
            return
        down = -self.R[:, 2]
        spot = self.x[:2] + z.range_m * down[:2]
        ground = float(self.dem.sample(*spot))
        ge, gn = self.dem.gradient(*spot)
        if not (math.isfinite(ground) and math.isfinite(ge) and math.isfinite(gn)):
            return
        H = np.zeros((1, N))
        H[0, 0], H[0, 1], H[0, 2] = -ge, -gn, 1.0
        # Beam tilt error grows with the lean of the beam; terrain-model error is about 2 m.
        sigma = 2.0 + 0.005 * z.range_m + z.range_m * math.hypot(down[0], down[1]) * math.sqrt(self.C[PHI_E, PHI_E])
        self._update(np.array([-z.range_m * down[2] - (self.x[2] - ground)]), H, np.array([[sigma**2]]), gate=16.0)

    def _view(self) -> tuple[np.ndarray, np.ndarray, float]:
        """The ground point at the centre of an orthorectified patch, its Jacobian, and the
        height above ground. The point is below the vehicle, moved by height x tilt error."""
        ground = float(self.dem.sample(self.x[0], self.x[1]))
        agl = max(20.0, self.x[2] - ground) if math.isfinite(ground) else 300.0
        J = np.zeros((2, N))
        J[0, 0] = J[1, 1] = 1.0
        J[0, PHI_N], J[1, PHI_E] = -agl, agl
        return self.x[:2].copy(), J, agl

    def _thermal(self, f: ThermalFrame) -> None:
        cfg = self.cfg
        if not (cfg.use_vo or cfg.use_map):
            return
        gsd = self.reference.gsd_m
        _, _, agl = self._view()
        rpy = rpy_from_rot(self.R)
        patch, cover = orthorectify(self.camera, f.counts, rpy, agl, gsd, cfg.patch_px)
        if cover < 0.6:  # a steep turn low down: too little of the patch was seen
            return
        if cfg.use_vo:
            self._visual_odometry(f.t, patch)
        if cfg.use_map and f.t >= self.next_map - 1e-6 and self.asked is None:
            self.next_map = f.t + cfg.map_period_s
            self._match_map(f.t, f.counts, rpy, agl)

    def _visual_odometry(self, t: float, patch: np.ndarray) -> None:
        cfg = self.cfg
        view, J, _ = self._view()
        moved = view - self.x[Q]
        # Past 2 deg of correction the keyframe no longer lines up with new frames: start again.
        if self.key is not None and abs(self.key_turn) < math.radians(2.0):
            edge = (cfg.patch_px - cfg.vo_template_px) // 2
            m = ncc_match(self.key[1], patch[edge:-edge, edge:-edge])
            centre = (cfg.patch_px - 1) / 2
            gsd = self.reference.gsd_m
            z = np.array([(m.col - centre) * gsd, (centre - m.row) * gsd])
            # The shift is in the keyframe's old heading; without this the filter would be told
            # about an error it has already corrected, again with every frame, and overshoot.
            z += self.key_turn * np.array([-z[1], z[0]])
            if m.score >= cfg.vo_min_score:
                H = J.copy()
                H[0, 16] = H[1, 17] = -1.0
                H[0, PHI_U], H[1, PHI_U] = moved[1], -moved[0]  # a yaw error turns the measured shift
                ok = self._update(z - moved, H, np.eye(2) * cfg.vo_sigma_m**2, gate=cfg.gate)
                self.stats["vo_used" if ok else "vo_weak"] += 1
            else:
                self.stats["vo_weak"] += 1
            if t - self.key[0] < cfg.key_age_s and math.hypot(*moved) < cfg.key_dist_m:
                return
        # New keyframe: its view point replaces state Q, with its correlations.
        view, J, _ = self._view()
        T = np.eye(N)
        T[Q] = J
        self.x[Q] = view
        self.C = T @ self.C @ T.T
        self.key = (t, patch)
        self.key_turn = 0.0

    def _match_map(self, t: float, counts: np.ndarray, rpy: np.ndarray, agl: float) -> None:
        cfg = self.cfg
        view, J, _ = self._view()
        J[0, 18] = J[1, 19] = 1.0  # a match is where we are plus the map's shift
        expected = view + self.x[S]
        if self.matcher is not None:
            # In a turn the camera looks to one side: match the ground it sees, not the ground below.
            axis = -self.R[:, 2]
            aside = agl * axis[:2] / max(-axis[2], 0.5)
            patch, cover = orthorectify(self.camera, counts, rpy, agl, self.matcher.gsd_m, self.matcher.px, aside)
            if cover <= self.cfg.matcher_min_cover:
                self.stats["map_weak"] += 1
                return
            spot = expected + aside
            J[0, PHI_U], J[1, PHI_U] = -aside[1], aside[0]  # a heading error swings the spot looked at
            T = np.eye(N)
            T[M] = J
            self.x[M] = spot
            self.C = T @ self.C @ T.T
            patch = np.where(np.isfinite(patch), patch, np.nanmean(patch))
            if self.background is None:
                self._answered(t, self.matcher.match(patch, *spot))
            else:
                self.asked = t, self.background.submit(self.matcher.match, patch, *spot)
            return
        gsd = self.reference.gsd_m
        spread = J @ self.C @ J.T
        sigma = math.sqrt(max(spread[0, 0], spread[1, 1]))
        search = min(cfg.map_max_search_m, 4 * sigma + 30.0)
        win = self.reference.window(expected[0], expected[1], cfg.patch_px // 2 + math.ceil(search / gsd))
        if win is None:
            self.stats["map_weak"] += 1
            return
        window, e0, n0 = win
        window = high_pass(window, cfg.map_high_pass_px)
        # Try the heading the filter believes and one either side: a heading error rotates the
        # patch and weakens the match, and the best heading measures the heading error.
        step = max(math.radians(1.5), 1.5 * math.sqrt(self.C[PHI_U, PHI_U]))
        matches = []
        for turn in (-step, 0.0, step):
            patch, _ = orthorectify(self.camera, counts, rpy + (0.0, 0.0, turn), agl, gsd, cfg.patch_px)
            matches.append(ncc_match(window, high_pass(patch, cfg.map_high_pass_px)))
        best = max(range(3), key=lambda i: matches[i].score)
        m = matches[best]
        if m.score < cfg.map_min_score or m.distinct < cfg.map_min_distinct:
            self.stats["map_weak"] += 1
            return
        lo, mid, hi = (x.score for x in matches)
        if best == 1:
            turn, turn_sigma = 0.5 * step * (lo - hi) / (lo - 2 * mid + hi), cfg.map_yaw_sigma
        else:
            turn, turn_sigma = (best - 1) * step, step
        found = np.array([e0 + m.col * gsd, n0 - m.row * gsd])
        self._use_match(t, np.array([*(found - expected), turn]), J, cfg.map_sigma_m, turn_sigma)

    def _answered(self, t: float, found: MapMatch | None) -> None:
        if found is None:
            self.stats["map_weak"] += 1
            return
        self._use_match(t, np.array([found.east_m, found.north_m]) - self.x[M], np.eye(N)[M], found.sigma_m)

    def _use_match(self, t: float, r: np.ndarray, J: np.ndarray, sigma: float, turn_sigma: float | None = None) -> None:
        """Correct with a match: r is (east, north[, heading]) found minus expected."""
        H, var = J, [sigma**2, sigma**2]
        if turn_sigma is not None:
            H = np.vstack([J, np.eye(N)[PHI_U]])
            var.append(turn_sigma**2)
        if self._update(r, H, np.diag(var), gate=self.cfg.gate):
            self.stats["map_used"] += 1
            self.last_absolute = t
            self.rejected.clear()
            return
        self.stats["map_gated"] += 1
        # Good matches that keep agreeing with each other but not with the filter mean the
        # filter is wrong: widen its position uncertainty so the next one is accepted.
        self.rejected.append(r[:2])
        recent = np.array(self.rejected[-5:])
        if len(recent) == 5 and np.all(np.ptp(recent, axis=0) < 15.0):
            self.C[0, 0] += float(r[0] ** 2)
            self.C[1, 1] += float(r[1] ** 2)
            self.key = None
            self.rejected.clear()
            self.stats["map_reset"] += 1

    # --- output -----------------------------------------------------------------------

    def _fix(self) -> PositionFix:
        lat, lon, h = self.frame.to_geodetic(self.x[0], self.x[1], self.x[2])
        sigma = math.sqrt(0.5 * (self.C[0, 0] + self.C[1, 1]))
        return PositionFix(self.t, float(lat), float(lon), float(h), sigma, self.t - self.last_absolute)
