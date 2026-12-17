"""Export the selected KSON song as VOX 12, 2DX, jackets and a song database entry."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import traceback
from uuid import uuid4
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from convert_latent import RATE, curve_rate, fx_row, np, number, section, value_pair, write_2dx
from verify_conversion import inspect_2dx, read_vox
from ModTarget import (DEFAULT_SONG_ID, MAX_SONG_ID, Database, duplicates, encode_database,
                       next_song_id, publish_package, resource_slug_limit, scan_target, stage_database, staging_directory)
from SongAssets import SongAudio, write_jackets
from SongNames import song_basename
from LaserAudio import LEGACY_CODES, effect_events, map_audio
from LaserGate import bake_laser_gates, gate_windows, native_gate_row
from SongIds import SongIdConflict, allocate_ids, ensure_registry_unchanged, scan_registry
from SongMerge import (MANIFEST, check_merge_token, duplicate_note, ensure_sources_unchanged, file_hash, manifest, prepare_songs)
from SongReplace import check_replacement_ids, replacement_plan, replacement_snapshot, replacement_songs
from VisualEffects import native_scroll_rows, scroll_report
from SpatialEffects import TRACKS as SPATIAL_TRACKS, spatial_rows, spatial_report
from CameraReadability import DEFAULT_GAIN as READABLE_CAMERA_GAIN, camera_rows as readable_camera_rows, report as readability_report

SONG_ID = DEFAULT_SONG_ID
BATCH_NAME = "ksm_1"
BATCH_FORMAT = "ksm-layeredfs-1"
THUMBNAIL_ATLAS = "s_jacket01_ifs"
PULSES_PER_TICK = 5
REMAP_TIMING_ERROR = 0.002
LASER_CURVE_ERROR = 0.0001
LEAD_IN_TAG = "// Empty lead-in measure: 1"
CAMERA_DEFAULTS = {"rebuild_auto_tilt": True, "auto_tilt_gain": 0.6, "manual_tilt_gain": 0.6,
                   "pitch_gain": READABLE_CAMERA_GAIN, "zoom_gain": READABLE_CAMERA_GAIN, "auto_smoothing_ms": 100.0, "scroll_effects": True,
                   "side_gain": 1.0, "split_gain": 1.0, "rotation_gain": 1.0, "camera_comfort_limits": True}
AUTO_TILT_SCALES = {"normal": 1.0, "bigger": 1.75, "biggest": 2.5,
                    "keep_normal": 1.0, "keep_bigger": 1.75, "keep_biggest": 2.5}
SLOTS = {"1n": "novice", "2a": "advanced", "3e": "exhaust", "4i": "infinite", "5m": "maximum"}
DIFFICULTIES = {
    "1n": ("1n", "nov", "novice", "light"),
    "2a": ("2a", "adv", "advanced", "challenge"),
    "3e": ("3e", "exh", "exhaust", "extended"),
    "4i": ("4i", "inf", "infinite", "grv", "gravity", "hvn", "heavenly", "vvd", "vivid", "xcd", "exceed"),
    "5m": ("5m", "mxm", "maximum"),
}
INFINITE_CODES = {"grv": 3, "gravity": 3, "hvn": 4, "heavenly": 4, "vvd": 5, "vivid": 5, "xcd": 6, "exceed": 6}
EMPTY_EFFECT = "0,\t0,\t0,\t0,\t0,\t0,\t0"
FX_PRESET_COUNT = 12
BASE_CAMERA = ["001,01,00\tRealize\t3\t0\t36.12\t60.12\t100.12\t0.00",
               "001,01,00\tRealize\t4\t0\t0.62\t0.72\t1.03\t0.00",
               "001,01,00\tAIRL_ScaX\t1\t0\t0.00\t1.00\t0.00\t0.00",
               "001,01,00\tAIRR_ScaX\t1\t0\t0.00\t2.00\t0.00\t0.00"]


def get(data, *keys, default=None):
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            return default
        data = data[key]
    return data


def chart_slot(meta, source):
    names = (source.stem.lower(), str(meta.get("difficulty", "")).lower())
    for name in names:
        for slot, aliases in DIFFICULTIES.items():
            if name in aliases:
                return slot, INFINITE_CODES.get(name, INFINITE_CODES.get(names[1], 2))
    index = meta.get("difficulty", 3)
    if isinstance(index, int) and 0 <= index <= 4:
        return ("1n", "2a", "3e", "5m", "5m")[index], 0
    raise ValueError(f"无法确定原版难度槽位：{source.name}（{index}）")


def within(path, root):
    resolved = Path(path).resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError(f"文件路径不在本次导入的文件夹内：{resolved}")
    return resolved


class Timing:
    def __init__(self, beat):
        self.snapped = set()
        self.bpms = sorted(beat.get("bpm", []))
        if not self.bpms or self.bpms[0][0] != 0 or any(not math.isfinite(b) or b <= 0 for _, b in self.bpms):
            raise ValueError("缺少有效的起始 BPM")
        self.pulses = [p for p, _ in self.bpms]
        self.elapsed = [0.0]
        for (p, b), (q, _) in zip(self.bpms, self.bpms[1:]):
            if p >= q:
                raise ValueError("同一位置存在多个 BPM")
            self.elapsed.append(self.elapsed[-1] + (q - p) / 240 * 60 / b)

        self.source_signatures = {0: (4, 4), **{int(m): tuple(sig) for m, sig in beat.get("time_sig", [])}}
        self.signatures = {}
        self.remapped = {}
        transitions = []
        scale = Fraction(1)
        for m, (n, d) in sorted(self.source_signatures.items()):
            if m < 0 or n <= 0 or d <= 0:
                raise ValueError(f"第 {m + 1} 小节的拍号 {n}/{d} 无效")
            replacement = d
            if 192 % d:
                replacement = min((1, 2, 4, 8, 16, 32, 64), key=lambda unit: abs(d - unit))
                self.remapped[m] = (n, d, replacement)
            self.signatures[m] = n, replacement
            next_scale = Fraction(d, replacement)
            if next_scale != scale:
                transitions.append(m)
            scale = next_scale
        self.source_measures = [Fraction(0)]
        self.measures = [0]
        self.beat_ticks = []
        self.resample_ticks = []
        self.playback_anchors = []
        self.vox_bpms = self.playback_bpms(transitions)

    def source_measure_at(self, pulse):
        while self.source_measures[-1] <= pulse:
            self.extend()
        return bisect_right(self.source_measures, pulse) - 1

    def source_bounds(self, pulse):
        m = self.source_measure_at(pulse)
        return self.source_measures[m], self.source_measures[m + 1]

    def raw_tick(self, pulse):
        if not self.remapped:
            return pulse / PULSES_PER_TICK
        m = self.source_measure_at(pulse)
        start, stop = self.source_measures[m:m + 2]
        return self.measures[m] + (pulse - start) * (self.measures[m + 1] - self.measures[m]) / (stop - start)

    def tick(self, pulse, *, record=True):
        if pulse < 0:
            raise ValueError(f"无效的负时间位置：{pulse}")
        raw = self.raw_tick(pulse)
        tick = math.floor(raw + Fraction(1, 2)) if self.remapped else (pulse + 2) // PULSES_PER_TICK
        if record and raw != tick:
            self.snapped.add(pulse)
        return int(tick)

    def pulse_at_tick(self, tick):
        if not self.remapped:
            return tick * PULSES_PER_TICK
        m = self.measure_at(tick)
        start, stop = self.source_measures[m:m + 2]
        return start + (stop - start) * Fraction(tick - self.measures[m], self.measures[m + 1] - self.measures[m])

    def sample_pulse(self, tick):
        if not self.playback_anchors:
            return self.pulse_at_tick(tick)
        i = bisect_right(self.playback_anchors, tick, key=lambda point: point[0]) - 1
        start, seconds = self.playback_anchors[i]
        seconds += (tick - start) * 60 / (48 * self.vox_bpms[i][1])
        return self.pulse_at_seconds(seconds)

    def extend(self):
        m = len(self.beat_ticks)
        if m >= 20000:
            raise ValueError("铺面超过 20,000 小节")
        if m == 0 or m in self.signatures:
            self.signature = self.signatures[m]
            self.source_signature = self.source_signatures[m]
        n, d = self.signature
        unit = 192 // d
        self.beat_ticks.append(unit)
        self.measures.append(self.measures[-1] + n * unit)
        n, d = self.source_signature
        self.source_measures.append(self.source_measures[-1] + Fraction(960 * n, d))

    def measure_at(self, tick):
        while self.measures[-1] <= tick:
            self.extend()
        return bisect_right(self.measures, tick) - 1

    def stamp(self, tick):
        m = self.measure_at(tick)
        beat, offset = divmod(tick - self.measures[m], self.beat_ticks[m])
        return f"{m + 1:03d},{beat + 1:02d},{offset:02d}"

    def seconds(self, pulse):
        i = bisect_right(self.pulses, pulse) - 1
        return self.elapsed[i] + (pulse - self.pulses[i]) / 240 * 60 / self.bpms[i][1]

    def pulse_at_seconds(self, seconds):
        i = bisect_right(self.elapsed, seconds) - 1
        return self.pulses[i] + (seconds - self.elapsed[i]) * self.bpms[i][1] * 4

    @staticmethod
    def anchors_bpms(anchors, tail_bpm):
        bpms = [(a, (b - a) * 60 / (48 * (q - p))) for (a, p), (b, q) in zip(anchors, anchors[1:])]
        return [*bpms, (anchors[-1][0], tail_bpm)]

    def playback_bpms(self, transitions):
        if not self.remapped:
            bpms = [(self.tick(p), bpm) for p, bpm in self.bpms]
            if any(a >= b for (a, _), (b, _) in zip(bpms, bpms[1:])):
                raise ValueError("两个 BPM 变速点落入同一 VOX tick")
            return bpms

        while transitions and len(self.source_measures) <= transitions[-1]:
            self.extend()
        boundaries = [self.source_measures[m] for m in transitions]
        # Fit the tempo between retained grid points to the original playback clock.
        by_tick = {self.tick(p): p for p in sorted(set(self.pulses) | set(boundaries))}
        by_tick[0] = 0
        self.playback_anchors = [(tick, self.seconds(pulse)) for tick, pulse in by_tick.items()]
        pulse = next(reversed(by_tick.values()))
        m = self.source_measure_at(pulse)
        factor = (self.measures[m + 1] - self.measures[m]) * PULSES_PER_TICK
        factor /= self.source_measures[m + 1] - self.source_measures[m]
        return self.anchors_bpms(self.playback_anchors, self.bpms[-1][1] * factor)

    def fit_note_timing(self, pulses):
        if not self.remapped:
            return
        groups = {}
        for pulse in sorted(set(pulses)):
            seconds = self.seconds(pulse)
            same_tick = groups.setdefault(self.tick(pulse), [seconds, seconds])
            same_tick[1] = seconds
        protected = dict(self.playback_anchors)
        last_tick, last_time = self.playback_anchors[-1]
        tail_bpm = self.vox_bpms[-1][1]
        if groups and max(groups) > last_tick:
            tail = max(groups) + 48
            protected[tail] = last_time + (tail - last_tick) * 60 / (48 * tail_bpm)
        candidates = {tick: (first + last) / 2 for tick, (first, last) in groups.items()}
        candidates.update(protected)
        samples = sorted(candidates.items())
        kept = retain_linear_samples(samples, protected, REMAP_TIMING_ERROR)
        self.playback_anchors = [samples[0], *kept, samples[-1]] if len(samples) > 1 else samples
        self.vox_bpms = self.anchors_bpms(self.playback_anchors, tail_bpm)
        self.resample_ticks = [tick for tick, _ in self.playback_anchors]

    def end_tick(self, seconds, last_tick):
        audio_end = math.ceil(self.raw_tick(self.pulse_at_seconds(seconds)))
        while len(self.beat_ticks) <= max(self.signatures) or self.measures[-1] <= last_tick or self.measures[-1] < audio_end:
            self.extend()
        return self.measures[-1]


def event(value):
    return (value, {}) if isinstance(value, int) else value


def fx_on_value(value):
    # KSON FX holds use OnMin. Preserve a minus sign on the first value.
    active = str(value).rsplit(">", 1)[-1].strip()
    sign = int(active.startswith("-"))
    return active[:sign] + active[sign:].split("-", 1)[0].strip()


def effect_length_ms(value, bpm):
    text = str(value).strip()
    if text.endswith("ms"): result = float(text[:-2])
    elif text.endswith("s"): result = float(text[:-1]) * 1000
    else: result = number(text) * 240000 / bpm
    if not math.isfinite(result) or result < 0: raise ValueError("invalid effect duration")
    return result


def native_fx(name, params, bpm=120):
    params = {key: fx_on_value(value) for key, value in params.items()}
    if name == "sidechain":
        ratio = number(params.get("ratio", "5"))
        period = number(params.get("period", "1/4")) * 4
        if not 1 <= ratio <= 100: raise ValueError("invalid sidechain ratio")
        mix = number(params.get("mix", "100%")) * (1 - 1 / ratio) * 100
        if not 1 <= ratio <= 100 or not math.isfinite(period) or period <= 0 or not 0 <= mix <= 100:
            raise ValueError("invalid sidechain parameters")
        hold = round(effect_length_ms(params.get("hold_time", "50ms"), bpm))
        attack = max(1, round(effect_length_ms(params.get("attack_time", "10ms"), bpm)))
        release = max(1, round(effect_length_ms(params.get("release_time", "1/8"), bpm)))
        if max(hold, attack, release) > 60000: raise ValueError("sidechain duration too large")
        return f"5,\t{mix:.2f},\t{period:.6f},\t{hold},\t{attack},\t{release}"
    if name == "echo":
        length = effect_length_ms(params.get("wave_length", "0"), bpm) * bpm / 240000
        if length == 0: return None
        repeats = round(1 / length / 2)
        mix = number(params.get("mix", "100%")) * 100
        feedback = number(params.get("feedback_level", "60%"))
        period = number(params.get("update_period", "0")) * 4
        if not 1 <= repeats <= 128 or not 0 <= feedback <= 1 or not 0 <= mix <= 100 or not math.isfinite(period) or period < 0:
            raise ValueError("invalid echo parameters")
        return f"8,\t{repeats},\t{mix:.2f},\t{period or 2:.6f},\t{feedback:.6f},\t1.00,\t0.15,\t0.00"
    if name == "phaser":
        mix = number(params.get("mix", "50%")) * 100
        period = round(number(params.get("period", "1/2")) * 4)
        feedback = number(params.get("feedback", "35%"))
        width = round(number(params.get("stereo_width", "75%")) * 100)
        gain = abs(float(str(params.get("hi_cut_gain", "-8dB")).removesuffix("dB")))
        return f"3,\t{mix:.2f},\t{period},\t{feedback:.2f},\t{width},\t{gain:.2f}"
    return fx_row(name, params)


def fx_presets(data, warnings):
    fx = get(data, "audio", "audio_effect", "fx", default={})
    definitions = dict(fx.get("def", []))
    holds = [{note[0]: note[0] + note[1] for note in lane if isinstance(note, list) and note[1]}
             for lane in get(data, "note", "fx", default=[])]
    invocations = [{}, {}]
    bpms = sorted(data.get("beat", {}).get("bpm", [[0, 120]]))
    for name, lanes in fx.get("long_event", {}).items():
        definition = definitions.get(name, {})
        effect = definition.get("type", name)
        changes = {key: sorted(points, key=lambda point: point[0])
                   for key, points in fx.get("param_change", {}).get(name, {}).items()}
        change_pulses = sorted({pulse for points in changes.values() for pulse, _ in points})
        for lane, events in enumerate(lanes):
            for raw in events:
                pulse, parameters = event(raw)
                if effect == "":
                    invocations[lane][pulse] = EMPTY_EFFECT
                    continue
                live = {}
                for key, points in changes.items():
                    i = bisect_right(points, pulse, key=lambda point: point[0]) - 1
                    if i >= 0:
                        live[key] = points[i][1]
                try:
                    combined = {**definition.get("v", {}), **live, **parameters}
                    version = str(get(data, "compat", "ksh_version", default=""))[:3]
                    if effect == "sidechain" and name in definitions and "release_time" not in combined and version.isdigit() and int(version) < 200:
                        combined["release_time"] = "1/16"
                    bpm = bpms[bisect_right(bpms, pulse, key=lambda p: p[0]) - 1][1]
                    row = native_fx(effect, combined, bpm)
                except (ValueError, TypeError, ZeroDivisionError, OverflowError):
                    warnings.add(f"无法映射 FX 音效或参数：{name}，该音效已省略")
                    continue
                if row is None:
                    invocations[lane][pulse] = EMPTY_EFFECT
                    continue
                if effect in ("echo", "sidechain"):
                    warnings.add(f"FX {effect} 使用原版实时预设近似；包络、反馈或自动取样更新响应可能不同")
                invocations[lane][pulse] = row
                if lane < len(holds) and pulse in holds[lane]:
                    i = bisect_right(change_pulses, pulse)
                    if i < len(change_pulses) and change_pulses[i] < holds[lane][pulse]:
                        warnings.add(f"FX 音效 {name} 在同一长条内采用起点参数")
    used = Counter(row for mapping, notes in zip(invocations, holds) for y, row in mapping.items() if y in notes and row != EMPTY_EFFECT)
    rows = list(used)
    if len(used) > FX_PRESET_COUNT:
        rows = [row for row, _ in used.most_common(FX_PRESET_COUNT)]
        warnings.add("FX 参数组合超过 12 个槽位，保留使用次数最多的 12 个")
    if used:
        warnings.add("FX 音效使用原版参数近似")
    return {row: i + 2 for i, row in enumerate(rows)}, invocations


def gate_events(data, timing, warnings, presets):
    effects = get(data, "audio", "audio_effect", "laser", default={})
    lanes = get(data, "note", "laser", default=[])
    auto_tabs, fallback, handled = [], [], set()
    for window in gate_windows(effects, lanes, warnings):
        start, end, name, settings = window
        row = native_gate_row(settings)
        handled.add(name)
        if row is None or not all(timing.raw_tick(pulse) == timing.tick(pulse, record=False) for pulse in (start, end)):
            fallback.append(window)
            warnings.add(f"激光 Gate {name} 的参数或时间采用预渲染近似")
            continue
        if row not in presets:
            if len(presets) == FX_PRESET_COUNT:
                fallback.append(window)
                warnings.add(f"激光 Gate {name} 因原版 FX 预设槽已满采用预渲染")
                continue
            presets[row] = len(presets) + 2
        auto_tabs.append((timing.tick(start), timing.tick(end), presets[row]))
        warnings.add(f"激光 Gate {name} 使用 VOX 实时 Gate 预设近似")
    return auto_tabs, fallback, handled


def fx_chip_presets(data, warnings, presets):
    events = get(data, "audio", "key_sound", "fx", "chip_event", default={})
    short_notes = [{note[0] if isinstance(note, list) else note for note in lane
                    if not isinstance(note, list) or note[1] == 0}
                   for lane in get(data, "note", "fx", default=[])]
    chips = [{}, {}]
    wanted = Counter()
    for filename, lanes in events.items():
        for i, (lane, notes) in enumerate(zip(lanes, short_notes)):
            for raw in lane:
                pulse, params = event(raw)
                if pulse not in notes:
                    warnings.add(f"FX 短键采样 {filename} 没有对应的短键")
                    continue
                volume = params.get("vol", 1)
                if not isinstance(volume, (int, float)) or not 0 < volume < math.inf:
                    continue
                if pulse in chips[i]:
                    warnings.add("同一 FX 短键的多个采样采用一个原版短键预设近似")
                    continue
                # This retrigger layout is used by zero-length FX notes in original VOX charts.
                mix = min(volume, 1) * 95
                row = f"1,\t4,\t{mix:.2f},\t2.00,\t1.00,\t0.85,\t0.15"
                chips[i][pulse] = row, filename
                wanted[row] += 1

    for row, _ in wanted.most_common():
        if row not in presets and len(presets) < FX_PRESET_COUNT:
            presets[row] = len(presets) + 2
    # Reuse an equivalent retrigger shape at the nearest available mix if slots are full.
    available = []
    for row, index in presets.items():
        fields = row.split(",\t")
        if len(fields) == 7 and fields[:2] == ["1", "4"] and fields[3:] == ["2.00", "1.00", "0.85", "0.15"]:
            available.append((float(fields[2]), index))
    assigned = [{}, {}]
    for source, target in zip(chips, assigned):
        for pulse, (row, filename) in source.items():
            index = presets.get(row)
            if index is None and available:
                mix = float(row.split(",\t")[2])
                _, index = min(available, key=lambda candidate: abs(candidate[0] - mix))
                warnings.add("FX 短键预设槽已满，部分短键采用最接近的混合强度")
            if index is None:
                warnings.add(f"FX 短键采样 {filename} 没有可用的原版实时预设，已保留短键")
                continue
            target[pulse] = index
            warnings.add(f"FX 短键采样 {filename} 使用原版短键 Retrigger 实时效果近似")
    return assigned


def button_tracks(data, timing, warnings, indices, invocations, chips):
    tracks = {}
    last = 0
    for kind, ids in (("bt", (3, 4, 5, 6)), ("fx", (2, 7))):
        lanes = get(data, "note", kind, default=[])
        for i, track in enumerate(ids):
            rows = tracks[track] = []
            previous_start, previous_end = -1, -1
            notes = lanes[i] if i < len(lanes) else []
            for note in notes:
                y, length = (note, 0) if isinstance(note, int) else note
                start, end = timing.tick(y), timing.tick(y + length)
                if start <= previous_start or start < previous_end or length > 0 and start == end:
                    raise ValueError(f"{kind.upper()} 第 {i + 1} 轨在位置 {y} 无法在 VOX 时间格保留全部音符")
                previous_start, previous_end = start, end
                fx = 0
                if kind == "fx":
                    if length:
                        if any(y < p < y + length for p in invocations[i]):
                            warnings.add("FX 长条中途的音效切换未移植")
                        fx = indices.get(invocations[i].get(y), 0)
                    else:
                        fx = chips[i].get(y, 0)
                rows.append(f"{timing.stamp(start)}\t{end - start}\t{fx}")
                last = max(last, end)
    return tracks, last


def retain_linear_samples(points, protected, tolerance):
    """Drop dense interior samples only when linear interpolation stays within tolerance."""
    last = len(points) - 1
    keep = {0, last}
    keep.update(i for i, (tick, _) in enumerate(points) if tick in protected)
    bounds = sorted(keep)
    pending = list(zip(bounds, bounds[1:]))
    while pending:
        left, right = pending.pop()
        start, pos = points[left]
        end, target = points[right]
        slope = (target - pos) / (end - start)
        worst, split = tolerance, None
        for i in range(left + 1, right):
            tick, actual = points[i]
            error = abs(actual - (pos + slope * (tick - start)))
            if error > worst:
                worst, split = error, i
        if split is not None:
            keep.add(split)
            pending.extend(((left, split), (split, right)))
    return [points[i] for i in sorted(keep) if 0 < i < last]


def laser_tracks(data, timing, warnings, handled_gates, auto_tabs):
    laser_fx = get(data, "audio", "audio_effect", "laser", default={})
    # Straight segments continue to carry the legacy filter markers.
    previous_filter_ticks = {0, *timing.resample_ticks}
    for name, positions in laser_fx.get("pulse_event", {}).items():
        if name in LEGACY_CODES:
            previous_filter_ticks.update(timing.tick(pulse) for pulse in positions)
    filter_times = sorted(previous_filter_ticks)
    gains = laser_fx.get("legacy", {}).get("filter_gain", [])
    protected_ticks = {timing.tick(p, record=False) for p, *_ in effect_events(laser_fx, (p for p, _ in gains))}
    protected_ticks.update(timing.tick(p, record=False) for p in timing.pulses)
    protected_ticks.update(timing.resample_ticks)
    protected_ticks.update(tick for start, end, _ in auto_tabs for tick in (start, end))
    spins = {}
    for name, events in get(data, "camera", "cam", "pattern", "laser", "slam_event", default={}).items():
        if name not in ("spin", "half_spin", "swing"):
            warnings.add(f"未移植旋钮镜头事件：{name}")
            continue
        for y, direction, length, *_ in events:
            code = {"swing": 5, "half_spin": 2}.get(name)
            if code is None:
                code = min(((960, 1), (720, 3), (2880, 4)), key=lambda item: abs(item[0] - length))[1]
            spins[y, 1 if direction > 0 else -1] = code
    if spins:
        warnings.add("旋钮镜头旋转使用原版预设近似")

    geometry = {1: [], 8: []}
    last, added = 0, 0
    for track, lane in zip((1, 8), get(data, "note", "laser", default=[])):
        previous_end = -1
        for start, points, *wide in lane:
            anchors = [(start + p[0], timing.tick(start + p[0]), p[1], p[2] if len(p) > 2 else (0, 0)) for p in points]
            if not anchors:
                continue
            if anchors[0][1] < previous_end or any(a[1] >= b[1] for a, b in zip(anchors, anchors[1:])):
                raise ValueError(f"旋钮轨 {track} 在位置 {start} 无法在 VOX 时间格保留全部节点")
            width = wide[0] if wide else 1
            rows = []
            for i, (pulse, tick, value, curve) in enumerate(anchors):
                before, after = value_pair(value)
                impact = spins.get((pulse, 1 if after > before else -1), 0)
                rows.append((tick, before, impact if before != after else 0))
                if before != after:
                    rows.append((tick, after, 0))
                if i + 1 == len(anchors):
                    continue
                next_pulse, next_tick, next_value, _ = anchors[i + 1]
                target = value_pair(next_value)[0]
                curved = curve[0] != curve[1]
                if curved:
                    samples = range(tick + 1, next_tick)
                else:
                    samples = filter_times[bisect_right(filter_times, tick):bisect_right(filter_times, next_tick - 1)]
                sampled_points = []
                for t in samples:
                    rate = (timing.sample_pulse(t) - pulse) / (next_pulse - pulse)
                    if timing.remapped:
                        rate = min(1, max(0, rate))
                    sampled = after + (target - after) * curve_rate(rate, curve)
                    sampled_points.append((t, sampled))
                if curved:
                    sampled_points = retain_linear_samples([(tick, after), *sampled_points, (next_tick, target)],
                                                            protected_ticks, LASER_CURVE_ERROR / width)
                    added += len(sampled_points)
                rows.extend((t, pos, 0) for t, pos in sampled_points)
            if len(rows) == 1:
                raise ValueError(f"旋钮轨 {track} 在位置 {start} 只有单个点，缺少结束节点")
            section = []
            for i, (t, pos, impact) in enumerate(rows):
                flag = 1 if i == 0 else 2 if i == len(rows) - 1 else 0
                section.append((t, pos, flag, impact, width))
            geometry[track].append(section)
            previous_end = rows[-1][0]
            last = max(last, previous_end)
    results, tab_effects = map_audio(laser_fx, geometry, timing, warnings, handled_gates, auto_tabs)
    return results, last, added, tab_effects


def tilt_values(value):
    """Decode the incoming value, outgoing value and outgoing curve of a tilt point."""
    curve = (0, 0)
    if isinstance(value, list) and len(value) == 2 and isinstance(value[1], list):
        value, curve = value
    if isinstance(value, list):
        if len(value) != 2 or isinstance(value[0], str):
            raise ValueError("invalid tilt pair")
        before, after = value
    else:
        before = after = value
    if len(curve) != 2 or any(type(k) not in (int, float) or not 0 <= k <= 1 for k in curve):
        raise ValueError("invalid tilt curve")
    for angle in (before, after):
        if not isinstance(angle, str) and (type(angle) not in (int, float) or not -100 <= angle <= 100):
            raise ValueError("invalid tilt amount")
    return before, after, curve


def split_tilt_segment(segment, tick):
    start, stop, first, last = segment
    middle = first + (last - first) * (tick - start) / (stop - start)
    return [(start, tick, first, middle), (tick, stop, middle, last)]


def camera_options(value=None):
    result = dict(CAMERA_DEFAULTS)
    if value is None:
        return result
    if not isinstance(value, dict):
        raise ValueError("镜头设置必须为对象")
    for name, default in result.items():
        if name not in value:
            continue
        item = value[name]
        if isinstance(default, bool):
            if type(item) is not bool:
                raise ValueError(f"镜头设置 {name} 必须为布尔值")
        elif type(item) not in (int, float) or not math.isfinite(item) or not 0 <= item <= (300 if name.endswith("_ms") else 1.5):
            raise ValueError(f"镜头设置 {name} 超出范围")
        result[name] = item
    return result


def tilt_events(runs, timing):
    events = []
    for original in runs:
        run = list(original)
        if not run:
            continue
        # Native 2/3 markers delimit a manual override; automatic roll must not
        # be added a second time to the reconstructed camera.
        first_segment = run[0]
        if len(run) > 1 or first_segment[2] != first_segment[3]:
            start, stop = first_segment[:2]
            if stop - start > 1:
                run[:1] = split_tilt_segment(first_segment, start + 1)
            start, stop = run[-1][:2]
            if stop - start > 1:
                run[-1:] = split_tilt_segment(run[-1], stop - 1)
        markers = {0: 1} if len(run) == 1 else {0: 2, len(run) - 1: 3}
        for i, (start, stop, first, last) in enumerate(run):
            angle_range = f"{first + 0.0:.6f}\t{last + 0.0:.6f}"
            events.append(f"{timing.stamp(start)}\tTilt\t2\t{stop - start}\t{angle_range}\t{markers.get(i, 0):.2f}\t0.00")
    return events


def tilt_changes(points, timing, warnings):
    changes = {}
    for pulse, value, *_ in sorted(points, key=lambda point: point[0]):
        try:
            before, after, curve = tilt_values(value)
        except ValueError:
            warnings.add("忽略格式无效的手动倾斜点")
            continue
        if isinstance(after, str) and after != "zero" and after not in AUTO_TILT_SCALES:
            warnings.add(f"忽略未知的倾斜模式 {after}")
            continue
        tick = timing.tick(pulse)
        if tick in changes:
            before = changes[tick][0]
            warnings.add("同一 VOX tick 内的倾斜变化合并为一次切换")
        changes[tick] = before, after, curve
    return changes


class LaserTilt:
    """Read source laser geometry for camera sampling, without editing notes."""
    def __init__(self, lanes, timing):
        self.lanes, self.boundaries = [], set()
        for lane in lanes:
            sections = []
            for start, points, *wide in lane:
                anchors = [(timing.tick(start + p[0], record=False), start + p[0],
                            value_pair(p[1]), p[2] if len(p) > 2 else (0, 0)) for p in points]
                if len(anchors) < 2:
                    continue
                self.boundaries.update(a[0] for a in anchors)
                sections.append((anchors[0][0], anchors[-1][0], anchors,
                                 [a[0] for a in anchors], wide[0] if wide else 1))
            self.lanes.append((sections, [s[0] for s in sections]))
        self.timing = timing

    def value(self, tick, before=False):
        total = 0.0
        for lane, (sections, starts) in enumerate(self.lanes):
            index = bisect_right(starts, tick) - 1
            if before and index >= 0 and starts[index] == tick:
                index -= 1
            if index < 0:
                continue
            start, stop, anchors, ticks, width = sections[index]
            if tick > stop or (tick == stop and not before):
                continue
            i = bisect_right(ticks, tick) - 1
            a, pulse, pair, curve = anchors[i]
            if tick == a:
                value = pair[0 if before else 1]
            else:
                b, next_pulse, target, _ = anchors[i + 1]
                rate = min(1, max(0, (self.timing.sample_pulse(tick) - pulse) / (next_pulse - pulse)))
                value = pair[1] + (target[0] - pair[1]) * curve_rate(rate, curve)
            # A wide laser extends symmetrically beyond the normal highway.
            value = (value - 0.5) * width + 0.5
            total += value if lane == 0 else value - 1
        return max(-1.0, min(1.0, total))


def rebuilt_tilt_rows(data, timing, end, warnings, options):
    changes = tilt_changes(get(data, "camera", "tilt") or [], timing, warnings)
    changes.setdefault(0, ("normal", "normal", (0, 0)))
    ticks = sorted(t for t in changes if t < end)
    lasers = LaserTilt(get(data, "note", "laser", default=[]), timing)
    protected = {0, end, *ticks, *lasers.boundaries, *(t for t, _ in timing.vox_bpms), *timing.resample_ticks}
    grid = sorted({*range(0, end, 2), *protected})
    runs, previous = [], 0.0
    tau = options["auto_smoothing_ms"] / 1000
    for i, start in enumerate(ticks):
        stop = ticks[i + 1] if i + 1 < len(ticks) else end
        _, after, curve = changes[start]
        boundaries = [start, *grid[bisect_right(grid, start):bisect_right(grid, stop - 1)], stop]
        if isinstance(after, str) and after != "zero":
            scale = AUTO_TILT_SCALES[after]
            keep = after.startswith("keep_")
            held = 0.0

            def target(tick, before=False):
                nonlocal held
                value = lasers.value(tick, before)
                if keep:
                    if held == 0 or value * held > 0 and abs(value) > abs(held):
                        held = value
                    value = held
                return value * scale

            gain = options["auto_tilt_gain"]
            current = -previous / gain if gain else 0.0
            prior_target, prior_time = target(start), timing.seconds(timing.sample_pulse(start))
            if not tau:
                current = prior_target
            samples = [(start, -current * gain)]
            for tick in boundaries[1:]:
                value = target(tick, before=True)
                now = timing.seconds(timing.sample_pulse(tick))
                dt = now - prior_time
                if not tau:
                    current = value
                elif dt > 0:
                    # Exact first-order response to this linear target segment.
                    slope = (value - prior_target) / dt
                    current = value - slope * tau + (current - prior_target + slope * tau) * math.exp(-dt / tau)
                incoming = -current * gain
                samples.append((tick, incoming))
                prior_target, prior_time = target(tick), now
                if not tau and tick < stop:
                    outgoing = -prior_target * gain
                    if outgoing != incoming:
                        # Keep instantaneous source slams/releases as a handoff
                        # between rows, rather than interpolating across them.
                        runs.extend((a, b, x, y) for (a, x), (b, y) in zip(samples, samples[1:]))
                        samples = [(tick, outgoing)]
        else:
            target_tick = ticks[i + 1] if i + 1 < len(ticks) else end
            value = changes[target_tick][0] if i + 1 < len(ticks) else after
            if after == "zero":
                after = value = 0
            elif isinstance(value, str):
                value = after
            first_pulse, last_pulse = timing.sample_pulse(start), timing.sample_pulse(target_tick)
            samples = [(tick, -options["manual_tilt_gain"] *
                        (after + (value - after) * curve_rate((timing.sample_pulse(tick) - first_pulse) /
                                                            (last_pulse - first_pulse), curve))) for tick in boundaries]
        previous = samples[-1][1]
        kept = retain_linear_samples(samples, protected, 0.0001) if len(samples) > 2 else []
        samples = [samples[0], *kept, samples[-1]]
        runs.extend((a, b, first, last) for (a, first), (b, last) in zip(samples, samples[1:]) if b > a)
    warnings.add("自动侧倾按源旋钮轨迹重建为镜头事件；强度与平滑为可调近似，镜头不随玩家脱轨改变，旋转/摇摆预设保留")
    return [f"{timing.stamp(0)}\t0"], tilt_events([runs], timing)


def tilt_rows(points, timing, end, warnings, gain=1.0):
    codes = {"normal": 0, "bigger": 1, "keep_bigger": 2, "biggest": 1, "keep_normal": 2, "keep_biggest": 2}
    approximations = {"biggest": "bigger", "keep_normal": "keep_bigger", "keep_biggest": "keep_bigger"}
    changes = tilt_changes(points, timing, warnings)

    modes, runs = [], []
    ticks = list(changes)
    bpm_ticks = [tick for tick, _ in timing.vox_bpms]
    for i, start in enumerate(ticks):
        if start >= end:
            break
        _, after, curve = changes[start]
        if isinstance(after, str) and after != "zero":
            modes.append(f"{timing.stamp(start)}\t{codes[after]}")
            if after in approximations:
                warnings.add(f"倾斜模式 {after} 使用原版 {approximations[after]} 预设近似")
            continue

        target_tick = ticks[i + 1] if i + 1 < len(ticks) else end
        target = changes[target_tick][0] if i + 1 < len(ticks) else after
        if after == "zero":
            after = target = 0
        elif isinstance(target, str):
            target = after
        stop = min(target_tick, end)
        if not runs or runs[-1][-1][1] != start:
            runs.append([])
        # A VOX row interpolates linearly. Sample curved tilt separately from notes.
        boundaries = {start, stop}
        if after != target:
            boundaries.update(t for t in bpm_ticks if start < t < stop)
            if curve[0] != curve[1]:
                boundaries.update(range(start + 2, stop, 2))
        # Use the opposite sign for the native Tilt controller, as in VoxCharger.
        first_pulse, last_pulse = timing.sample_pulse(start), timing.sample_pulse(target_tick)
        samples = [
            (tick, -gain * (after + (target - after) * curve_rate((timing.sample_pulse(tick) - first_pulse) / (last_pulse - first_pulse), curve)))
            for tick in sorted(boundaries)
        ]
        runs[-1].extend((a, b, first, last) for (a, first), (b, last) in zip(samples, samples[1:]))

    return modes, tilt_events(runs, timing)


def camera_track_rows(graph, controller, direction, timing, end, gain=1.0):
    points = list(graph)
    if points and points[0][0]:
        points.insert(0, [0, 0])
    expanded = []
    for i, (pulse, value, *curves) in enumerate(points):
        tick = timing.tick(pulse)
        expanded.append((tick, value))
        if i + 1 == len(points):
            continue
        q, target, *_ = points[i + 1]
        next_tick = timing.tick(q)
        curve = curves[0] if curves else (0, 0)
        samples = set(timing.resample_ticks[bisect_right(timing.resample_ticks, tick):bisect_right(timing.resample_ticks, next_tick - 1)])
        if curve[0] != curve[1]:
            samples.update(range(tick + 2, next_tick, 2))
        a, b = value_pair(value)[1], value_pair(target)[0]
        for t in sorted(samples):
            rate = (timing.sample_pulse(t) - pulse) / (q - pulse)
            if timing.remapped:
                rate = min(1, max(0, rate))
            expanded.append((t, a + (b - a) * curve_rate(rate, curve)))
    for i, (t, value) in enumerate(expanded):
        before, after = value_pair(value)
        prefix = f"{timing.stamp(t)}\t{controller}\t2"
        if before != after:
            yield f"{prefix}\t0\t{gain * direction * before / 100:.6f}\t{gain * direction * after / 100:.6f}\t0.00\t0.00"
        q, target = expanded[i + 1] if i + 1 < len(expanded) else (max(end, t), after)
        yield f"{prefix}\t{q - t}\t{gain * direction * after / 100:.6f}\t{gain * direction * value_pair(target)[0] / 100:.6f}\t0.00\t0.00"


def camera_rows(data, timing, end, warnings, options):
    if options["rebuild_auto_tilt"]:
        tilt, events = rebuilt_tilt_rows(data, timing, end, warnings, options)
    else:
        tilt, events = tilt_rows(get(data, "camera", "tilt") or [], timing, end, warnings, options["manual_tilt_gain"])
    rows = list(BASE_CAMERA)
    graphs = get(data, "camera", "cam", "body", default={})
    for name in graphs.keys() - {"zoom_bottom", "zoom_top", *SPATIAL_TRACKS}:
        warnings.add(f"未移植镜头轨道：{name}")
    version = str(get(data, "compat", "ksh_version", default=""))[:3]
    if graphs.get("zoom_top") and version.isdigit() and int(version) < 167:
        warnings.add("旧版 KSH 的 zoom_top 平移以原版俯仰镜头近似")
    if options["camera_comfort_limits"]:
        rows.extend(readable_camera_rows(graphs.get("zoom_bottom", []), "CAM_Radi", -1, timing, end, options["zoom_gain"], warnings))
        rows.extend(readable_camera_rows(graphs.get("zoom_top", []), "CAM_RotX", 1, timing, end, options["pitch_gain"], warnings))
    else:
        rows.extend(camera_track_rows(graphs.get("zoom_bottom", []), "CAM_Radi", -1, timing, end, options["zoom_gain"]))
        rows.extend(camera_track_rows(graphs.get("zoom_top", []), "CAM_RotX", 1, timing, end, options["pitch_gain"]))
    rows.extend(spatial_rows(data, timing, end, warnings, options))
    rows.extend(native_scroll_rows(data, timing, end, warnings, options["scroll_effects"]))
    return tilt, rows + events


def build_vox(data, timing, seconds, warnings, camera=None):
    camera = camera_options(camera)
    beat = data.get("beat", {})
    if data.get("bg"):
        warnings.add("KSM 背景使用原版默认背景替代")
    for n, source, replacement in sorted(set(timing.remapped.values())):
        warnings.add(f"拍号 {n}/{source} 已换算为 {n}/{replacement}，使用补偿 BPM 对齐原曲时间")
    if timing.remapped:
        timing.fit_note_timing(note_positions(data.get("note", {})))
    presets, invocations = fx_presets(data, warnings)
    auto_tabs, fallback, handled_gates = gate_events(data, timing, warnings, presets)
    chips = fx_chip_presets(data, warnings, presets)
    tracks, last_buttons = button_tracks(data, timing, warnings, presets, invocations, chips)
    effects = [line for row in list(presets) + [EMPTY_EFFECT] * (FX_PRESET_COUNT - len(presets))
               for line in (row, EMPTY_EFFECT, "")]
    lasers, last_laser, added, tab_effects = laser_tracks(data, timing, warnings, handled_gates, auto_tabs)
    tracks.update(lasers)
    end = timing.end_tick(seconds, max(last_buttons, last_laser, timing.tick(timing.pulses[-1])))
    tilt, camera = camera_rows(data, timing, end, warnings, camera)
    signatures = [f"{m + 1:03d},01,00\t{n}\t{d}" for m, (n, d) in sorted(timing.signatures.items())]
    if len(signatures) == 1:
        signatures.append(signatures[0].replace("001,01,00", "002,01,00", 1))
    bpm = [f"{timing.stamp(tick)}\t{value:.4f}\t4" for tick, value in timing.vox_bpms]
    sections = [
        ("FORMAT VERSION", ["12"]), ("BEAT INFO", signatures), ("BPM INFO", bpm),
        ("TILT MODE INFO", tilt), ("LYRIC INFO", []), ("END POSITION", [timing.stamp(end)]),
        ("TAB EFFECT INFO", tab_effects), ("FXBUTTON EFFECT INFO", effects),
        ("TAB PARAM ASSIGN INFO", [f"{i},\t0,\t0.00,\t0.00" for i in range(12) for _ in range(2)]),
        ("REVERB EFFECT PARAM", []),
        *((f"TRACK{i}", tracks[i]) for i in range(1, 9)),
        ("TRACK AUTO TAB", [f"{timing.stamp(a)}\t{b - a}\t{index}" for a, b, index in auto_tabs]),
        ("SPCONTROLER", camera),
    ]
    if timing.snapped:
        warnings.add(f"{len(timing.snapped)} 个时间位置调整到最近的 VOX tick")
    return "// SOUND VOLTEX OUTPUT TEXT FILE\n// VOX 12: error-bounded floating-point lasers\n\n" + "".join(
        section(name, rows) for name, rows in sections
    ), added, fallback


def prepend_empty_measure(vox, timing):
    """Shift the serialized chart by one measure without changing source timing.

    Audio effects are still rendered against the unshifted source clock, then
    their complete audio is padded by the same amount. This avoids applying
    the new delay twice or changing curve samples and note durations.
    """
    if LEAD_IN_TAG in vox:
        raise ValueError("铺面已添加空白起始小节，不能重复添加")
    numerator, denominator = timing.signatures[0]
    # Use exactly the tempo precision written into the VOX, including timing
    # compensation for source signatures that do not fit its integer grid.
    bpm = float(f"{timing.vox_bpms[0][1]:.4f}")
    seconds = numerator * (4 / denominator) * 60 / bpm
    samples = round(seconds * RATE)
    timed = {"BEAT INFO", "BPM INFO", "TILT MODE INFO", "LYRIC INFO", "END POSITION",
             "TRACK AUTO TAB", "SPCONTROLER", *(f"TRACK{i}" for i in range(1, 9))}
    timestamp = re.compile(r"^(\d+),(\d+),(\d+)(?=\s|$)")
    rows, active = [LEAD_IN_TAG], None
    for row in vox.splitlines():
        if row.startswith("#"):
            active = row[1:] if row != "#END" else None
            rows.append(row)
            if active == "BEAT INFO":
                rows.append(f"001,01,00\t{numerator}\t{denominator}")
            elif active == "BPM INFO":
                rows.append(f"001,01,00\t{bpm:.4f}\t4")
            elif active == "TILT MODE INFO":
                rows.append("001,01,00\t0")
            continue
        # Native camera setup must exist before the empty bar is displayed;
        # authored camera/tilt movements move with the source chart.
        if active in timed and not (active == "SPCONTROLER" and row in BASE_CAMERA):
            row = timestamp.sub(lambda m: f"{int(m[1]) + 1:03d},{m[2]},{m[3]}", row, count=1)
        rows.append(row)
    return "\n".join(rows) + "\n", {"measures": 1, "time_signature": [numerator, denominator],
            "bpm": bpm, "measure_seconds": seconds, "audio_samples": samples,
            "audio_seconds": samples / RATE}


def prepend_audio_silence(audio, samples):
    return np.pad(audio, ((samples, 0), (0, 0)))


def note_positions(notes):
    for name in ("bt", "fx"):
        for lane in notes.get(name, []):
            for note in lane:
                if isinstance(note, int):
                    yield note
                else:
                    yield note[0]
                    yield sum(note)
    for lane in notes.get("laser", []):
        for start, points, *_ in lane:
            yield from (start + point[0] for point in points)


def last_note(data):
    notes = data.get("note", {})
    buttons = (sum(note) if isinstance(note, list) else note
               for name in ("bt", "fx") for lane in notes.get(name, []) for note in lane)
    lasers = (start + points[-1][0]
              for lane in notes.get("laser", []) for start, points, *_ in lane if points)
    return max(max(buttons, default=0), max(lasers, default=0))


def mixed_audio(data, source, timing, assets, warnings, make_preview, expected_audio_hash=None):
    bgm = get(data, "audio", "bgm", default={})
    # KSH/KSON offset is the audio-file position of chart pulse zero:
    # positive -> trim audio; negative -> prepend silence. Notes keep their
    # source pulse positions, so the offset must only be applied once.
    shift = -round(bgm.get("offset", 0) * RATE / 1000)
    expected = max(0, round(timing.seconds(last_note(data)) * RATE) - shift)
    path, sound = assets.main(source, bgm.get("filename"), warnings, min(RATE * 30, expected // 2))
    if expected_audio_hash and file_hash(path, assets.hashes) != expected_audio_hash:
        raise ValueError("实际主音频与合并时识别的文件不一致，请修复音频引用后重新扫描")
    audio = sound.copy()
    if shift > 0:
        audio = np.pad(audio, ((shift, 0), (0, 0)))
    elif shift < 0:
        audio = audio[-shift:].copy()
    if not len(audio):
        raise ValueError("音频为空，或音频偏移超过了曲长")
    audio *= bgm.get("vol", 1.0)
    if get(data, "audio", "bgm", "legacy", "fp_filenames"):
        warnings.add("备用效果音轨未移植")
    peak = float(np.max(np.abs(audio)))
    if peak > 0.99:
        audio *= 0.99 / peak
    preview = assets.preview(source, path, bgm, audio, shift, warnings) if make_preview else None
    return audio, preview


def node(parent, name, value, kind=None):
    child = ET.SubElement(parent, name, {"__type": kind} if kind else {})
    child.text = str(value)


def encode_difficulty(level, generation):
    if generation not in (6, 7):
        raise ValueError("难度格式仅支持六代或七代")
    value = Decimal(str(level))
    if not value.is_finite():
        raise ValueError("铺面等级必须是有效数字")
    if generation == 6:
        return int(max(0, min(99, value)))
    return int((max(Decimal(0), min(Decimal('25.5'), value)) * 10).to_integral_value(rounding=ROUND_HALF_UP))


def database_entry(basename, charts, title, artist, song_id, generation=7):
    music = ET.Element("music", id=str(song_id))
    info = ET.SubElement(music, "info")
    first = charts[0]["meta"]
    bpms = [b for c in charts for _, b in c["timing"].bpms]
    for name, value, kind in (
        ("label", song_id, None),
        ("title_name", title, None), ("title_yomigana", first.get("title_translit", title), None),
        ("artist_name", artist, None), ("artist_yomigana", first.get("artist_translit", artist), None),
        ("ascii", basename.split("_", 1)[1], None),
        ("bpm_max", round(max(bpms) * 100), "u32"), ("bpm_min", round(min(bpms) * 100), "u32"),
        ("distribution_date", date.today().strftime("%Y%m%d"), "u32"), ("volume", 100, "u16"),
        ("bg_no", 1, "u16"), ("genre", 0, "u8"), ("is_fixed", 1, "u8"), ("version", 6, "u8"),
        ("demo_pri", 0, "s8"), ("inf_ver", next((c["inf"] for c in charts if c["slot"] == "4i"), 0), "u8"),
    ):
        node(info, name, value, kind)
    difficulties = ET.SubElement(music, "difficulty")
    by_slot = {chart["slot"]: chart["meta"] for chart in charts}
    for slot, name in SLOTS.items():
        if slot == "5m" and slot not in by_slot:
            continue
        meta = by_slot.get(slot, {})
        entry = ET.SubElement(difficulties, name)
        for field, value, kind in (
            ("difnum", encode_difficulty(meta.get("level", 0), generation), "u8"),
            ("illustrator", meta.get("jacket_author", "-"), None),
            ("effected_by", meta.get("chart_author", "-"), None), ("price", -1, "s32"),
            ("limited", 3, "u8"), ("jacket_print", -2, "s32"), ("jacket_mask", 0, "s32"),
        ):
            node(entry, field, value, kind)
        radar = ET.SubElement(entry, "radar")
        for field in ("notes", "peak", "tsumami", "tricky", "hand-trip", "one-hand"):
            node(radar, field, 0, "u8")
    return music


def write_database(path, entries):
    root = ET.Element("mdb")
    root.extend(entries)
    changes = []
    path.write_bytes(encode_database(Database(root, "cp932", "shift-jis"), changes))
    return changes


def read_charts(request, root, allow_collisions=False):
    charts, slots = [], set()
    for entry in request["charts"]:
        own_root = Path(entry.get("root") or root).resolve(strict=True)
        source = within(entry["path"], own_root)
        raw = source.read_bytes()
        decimal_level = None
        if source.suffix.casefold() == ".ksh":
            tool = Path(__file__).with_name("ksh2kson.exe")
            result = subprocess.run([str(tool)], input=raw, capture_output=True, timeout=30,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode or not result.stdout:
                message = result.stderr.decode("utf-8", errors="replace").strip()
                raise ValueError(f"无法解析 KSH {source.name}：{message}")
            data = json.loads(result.stdout.decode("utf-8-sig"))
            # libkson reads KSH level as an integer. Preserve decimal headers
            # before chart grouping, while keeping the parser's other metadata.
            for line in raw.removeprefix(b'\xef\xbb\xbf').splitlines():
                if line.strip() == b'--':
                    break
                match = re.fullmatch(rb'\s*level\s*=\s*([0-9]{1,2}\.[0-9]+)\s*', line, re.I)
                if match:
                    decimal_level = float(match[1])
                    break
        else:
            data = json.loads(raw.decode("utf-8-sig"))
        if data.get("format_version", 1) != 1:
            raise ValueError(f"暂不支持 {source.name} 的 KSON 版本")
        meta = data["meta"]
        # Keep the original libkson data for the identity hash used by old
        # mods. Decimal precision affects sorting and export metadata only.
        if decimal_level is not None:
            meta = {**meta, "level": decimal_level}
        slot, inf = chart_slot(meta, source)
        if slot in slots and not allow_collisions:
            raise ValueError(f"多个难度对应同一个原版槽位 {slot}，请检查：{source}")
        slots.add(slot)
        shift = -round(get(data, "audio", "bgm", default={}).get("offset", 0) * RATE / 1000)
        expected = max(0, round(Timing(data.get("beat", {})).seconds(last_note(data)) * RATE) - shift)
        charts.append({"source": source, "root": own_root, "source_sha256": hashlib.sha256(raw).hexdigest(),
                       "minimum_samples": min(RATE * 30, expected // 2), "data": data, "meta": meta, "slot": slot, "inf": inf, "jacket": entry.get("jacket")})
    if not charts:
        raise ValueError("当前歌曲没有可转的 KSH 或 KSON 铺面")
    return charts


def name_song(request, charts, song_id, mod_name="ksm_1"):
    readings = (chart["meta"].get("title_translit") for chart in charts)
    return song_basename(request["title"], song_id, readings, resource_slug_limit(song_id, mod_name))


def convert_song(request, charts, root, package, scratch, basename, song_id, naming_notes, thumbnails=None):
    options = camera_options(request.get("camera_options"))
    generation = request.get("difficulty_generation", 7)
    assets_by_root, results = {}, []
    for chart in charts:
        own_root = chart.get("root", root)
        if own_root not in assets_by_root:
            assets_by_root[own_root] = SongAudio(own_root, [c for c in charts if c.get("root", root) == own_root])
    for index, chart in enumerate(charts):
        source, data, slot = chart["source"], chart["data"], chart["slot"]
        own_root = chart.get("root", root)
        warnings = set(chart.get("preparation_warnings", []))
        difnum = encode_difficulty(chart["meta"].get("level", 0), generation)
        if chart.get("original_slot", slot) != slot:
            warnings.add(f"合并铺面按等级映射难度槽：{chart['original_slot']} → {slot}；原等级与铺师保留")
        try:
            timing = chart["timing"] = Timing(data.get("beat", {}))
            assets = assets_by_root[own_root]
            audio, preview = mixed_audio(data, source, timing, assets, warnings, index == 0, chart.get("audio_sha256"))
            vox, added, fallback_gates = build_vox(data, timing, len(audio) / RATE, warnings, options)
            vox, lead_in = prepend_empty_measure(vox, timing)
            padded_audio = prepend_audio_silence(audio, lead_in["audio_samples"])
            audio_hash = hashlib.sha256(memoryview(np.ascontiguousarray(padded_audio))).digest()
            if index == 0:
                base_hash = audio_hash
                full = package / (basename + ".2dx")
                write_2dx(full, padded_audio, scratch)
                inspect_2dx(full, require_audible=False)
                short = package / (basename + "_pre.2dx")
                write_2dx(short, preview, scratch)
                inspect_2dx(short, require_audible=False)
            baked_gates = bake_laser_gates(audio, fallback_gates, timing, warnings)
            if baked_gates or audio_hash != base_hash:
                full = package / f"{basename}_{slot}.2dx"
                write_2dx(full, prepend_audio_silence(audio, lead_in["audio_samples"]) if baked_gates else padded_audio, scratch)
                inspect_2dx(full, require_audible=False)
            path = package / f"{basename}_{slot}.vox"
            path.write_text(vox, encoding="ascii", newline="\r\n")
            sections = read_vox(path)
            if sections.get("FORMAT VERSION") != ["12"] or any(f"TRACK{i}" not in sections for i in range(1, 9)):
                raise ValueError("VOX 回读未通过")
            results.append({
                "source": str(source.relative_to(own_root)), "source_root": str(own_root), "file": path.name, "slot": slot,
                "original_slot": chart.get("original_slot", slot), "chart_author": chart["meta"].get("chart_author", ""),
                "level": chart["meta"].get("level", 0), "difnum": difnum, "chart_signature": chart.get("signature"),
                "scroll_effects": scroll_report(data, sections.get("SPCONTROLER", [])),
                "spatial_effects": spatial_report(data, sections.get("SPCONTROLER", []), options),
                "camera_readability": readability_report(data, sections.get("SPCONTROLER", []), options),
                "curve_extra_points": added, "track_rows": {f"TRACK{i}": len(sections[f"TRACK{i}"]) for i in range(1, 9)},
                "native_laser_fx_events": len(sections.get("TRACK AUTO TAB", [])),
                "native_fx_chip_events": sum(length == "0" and effect != "0" for track in ("TRACK2", "TRACK7")
                                             for _, length, effect in map(str.split, sections[track])),
                "source_bgm_offset_ms": get(data, "audio", "bgm", default={}).get("offset", 0),
                "audio_shift_samples": -round(get(data, "audio", "bgm", default={}).get("offset", 0) * RATE / 1000),
                "lead_in": lead_in,
                "total_audio_shift_samples": lead_in["audio_samples"] - round(get(data, "audio", "bgm", default={}).get("offset", 0) * RATE / 1000),
                "warnings": sorted(warnings),
            })
        except Exception as e:
            raise ValueError(f"{source.parent.name} / {source.name}：{str(e) or type(e).__name__}") from e
    title, artist = request["title"], request["artist"]
    resource_notes = write_jackets(package, charts, root, request.get("jacket"), title, song_id, thumbnails)
    report = {
        "title": title, "artist": artist, "song_id": song_id, "game_folder": basename, "vox_version": 12,
        "laser_sample_interval_kson_pulses": PULSES_PER_TICK,
        "laser_curve_max_extra_error": LASER_CURVE_ERROR, "charts": results,
        "empty_lead_in_measures": 1,
        "difficulty_generation": generation,
        "camera_options": options, "camera_mapping_version": 4,
        "resource_notes": resource_notes, "naming_notes": naming_notes,
        "verification": "VOX and 2DX read-back; game not launched",
    }
    if request.get("audio_sha256"):
        report.update(audio_sha256=request["audio_sha256"], chart_signatures=request["chart_signatures"],
                      base_title=request.get("base_title", title), merge_group_index=request["group_index"], merge_group_count=request["group_count"])
        write_report(package / MANIFEST, {**manifest(request), "difficulty_generation": generation})
    return database_entry(basename, charts, title, artist, song_id, generation), report


def write_report(path, report):
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def summary(path, reports):
    charts = [chart for song in reports for chart in song["charts"]]
    return {"path": str(path), "songs": len(reports), "charts": len(charts),
            "warnings": sum(len(chart["warnings"]) for chart in charts) +
                        sum(len(song["resource_notes"]) + len(song["naming_notes"]) +
                            len(song.get("database_text_substitutions", [])) for song in reports)}


def export(request):
    root = Path(request["root"]).resolve(strict=True)
    songs, merge_token, sources, merge_summary = prepare_songs([request], root, read_charts)
    check_merge_token(request, merge_token)
    state = scan_target(root / "转铺", request.get("game_roots", []))
    if request.get("token") and request["token"] != state.token:
        raise ValueError("目标数据库或资源已变化，请重新扫描后再转铺")
    registry = scan_registry(state, request)
    start_id = allocate_ids(registry, request, len(songs))
    output_root = root / "转铺"
    output_root.mkdir(exist_ok=True)
    output_root = within(output_root, root)
    reports, pending = [], []
    with staging_directory(output_root, ".转铺-") as scratch:
        for index, song in enumerate(songs):
            song_id = start_id + index
            charts = song["_charts"]
            basename, naming_notes = name_song(song, charts, song_id)
            destination = output_root / basename
            if destination.exists():
                raise FileExistsError(f"已存在同名转铺文件夹，请先移走已有结果：{destination}")
            package = scratch / basename; package.mkdir()
            entry, report = convert_song({**song, "camera_options": request.get("camera_options"), "difficulty_generation": request.get("difficulty_generation", 7)}, charts, root, package, scratch, basename, song_id, naming_notes)
            report["database_text_substitutions"] = write_database(package / "music_db.xml", [entry])
            write_report(package / "转铺报告.json", report)
            reports.append(report); pending.append((package, destination))
        ensure_registry_unchanged(registry, state, request)
        ensure_sources_unchanged(sources)
        moved = []
        try:
            for package, destination in pending:
                package.rename(destination); moved.append((package, destination))
        except Exception:
            for package, destination in reversed(moved): destination.rename(package)
            raise
    return {**summary(pending[0][1] if len(pending) == 1 else output_root, reports), "merge_summary": merge_summary}


def first_song_id(state):
    return next_song_id(state)


def batch_plan(request):
    state = scan_target(request["target"], request.get("game_roots", []))
    songs, merge_token, _, merge_summary = prepare_songs(request["songs"], request.get("root") or state.path.parent, read_charts) if request["songs"] else ([], "", {}, "")
    merge_summary += duplicate_note(state, songs)
    registry = scan_registry(state, request)
    matches = duplicates(state, songs)
    return {
        "path": str(state.path), "token": state.token, "next_id": registry.next_id,
        "id_token": registry.token, "occupied": registry.records, "max_id": MAX_SONG_ID,
        "duplicates": matches, "planned_songs": len(songs), "merge_token": merge_token,
        "merge_summary": merge_summary,
        **replacement_plan(state, songs, matches, registry),
    }


def export_batch(request, progress=None):
    root = Path(request["root"]).resolve(strict=True)
    state = scan_target(request.get("target") or (root / BATCH_NAME), request.get("game_roots", []))
    if request.get("token") and state.token != request["token"]:
        raise ValueError("目标数据库或资源已变化，请重新扫描后再转铺")
    songs = request["songs"]
    if not songs:
        raise ValueError("请至少勾选一首歌曲")
    songs, merge_token, sources, merge_summary = prepare_songs(songs, root, read_charts)
    check_merge_token(request, merge_token)
    matches = duplicates(state, songs)
    policy = request.get("duplicate_policy")
    if matches and policy not in {"skip", "add", "replace"}:
        raise ValueError("目标已收录部分歌曲，请选择跳过、替换已有转铺或追加副本")
    registry = scan_registry(state, request)
    if request.get("id_token") and request["id_token"] != registry.token:
        raise ValueError("扫描路径下的编号占用情况已变化，请重新扫描并确认起始编号")
    replacements = replacement_songs(state, songs, matches) if policy == "replace" else []
    replace_ids = [song_id for song_id, _ in replacements]
    replace_token = None
    if replacements:
        check_replacement_ids(state, registry, replace_ids)
        _, replace_token = replacement_snapshot(state, replace_ids)
        if request.get("replace_token") and request["replace_token"] != replace_token:
            raise ValueError("待替换的旧歌曲资源已变化，请重新扫描后再转铺")
    skipped = matches if policy == "skip" else []
    excluded = {m["index"] for m in matches} if policy in {"skip", "replace"} else set()
    songs = [song for i, song in enumerate(songs) if i not in excluded]
    if not songs and not replacements:
        return {**summary(state.path, []), "skipped": len(skipped), "replaced": 0, "added": 0}
    start_id = allocate_ids(registry, request, len(songs)) if songs else None
    jobs = replacements + [(start_id + index, song) for index, song in enumerate(songs)]
    entries, reports = [], []
    stage_parent = state.path if state.has_folder else state.path.parent
    with staging_directory(stage_parent, ".ksm-append-") as scratch:
        package = scratch / "package"
        thumbnails = package / "graphics" / THUMBNAIL_ATLAS
        thumbnails.mkdir(parents=True)
        for index, (song_id, song) in enumerate(jobs):
            if progress is not None:
                progress({"progress": index + 1, "total": len(jobs), "title": song["title"]})
            song_root = Path(song.get("root") or root).resolve(strict=True)
            charts = song["_charts"]
            basename, naming_notes = name_song(song, charts, song_id, state.path.name)
            music = package / "music" / basename
            music.mkdir(parents=True)
            entry, report = convert_song({**song, "camera_options": request.get("camera_options"), "difficulty_generation": request.get("difficulty_generation", 7)}, charts, song_root, music, scratch, basename, song_id, naming_notes, thumbnails)
            entries.append(entry)
            report["operation"] = "replace" if song_id in replace_ids else "add"
            reports.append(report)
        text_changes = stage_database(package, state, entries, replace_ids)
        for report in reports:
            report["database_text_substitutions"] = [c for c in text_changes if c["song_id"] == str(report["song_id"])]
        report_name = (f"替换转铺报告_{uuid4().hex[:12]}.json" if replacements else
                       f"追加转铺报告_{start_id}-{start_id + len(songs) - 1}.json" if state.has_folder else "转铺报告.json")
        write_report(package / report_name, {
            "format": BATCH_FORMAT, "thumbnail_atlas": THUMBNAIL_ATLAS, "songs": reports,
            "difficulty_generation": request.get("difficulty_generation", 7),
            "scan_issues": request.get("scan_issues", []), "skipped": skipped,
            "duplicate_policy": policy, "replaced_ids": replace_ids, "replaced": len(replacements), "added": len(songs),
            "database_text_substitutions": text_changes,
            "start_id": start_id, "end_id": start_id + len(songs) - 1 if songs else None,
        })
        ensure_registry_unchanged(registry, state, request)
        ensure_sources_unchanged(sources)
        publish_package(package, state, replace_ids, replace_token)
    return {**summary(state.path, reports), "skipped": len(skipped), "replaced": len(replacements), "added": len(songs),
            "next_id": start_id if start_id is not None else registry.next_id, "merge_summary": merge_summary}


def emit(result):
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        if "song" in request:
            request = {**request["song"], **{k: v for k, v in request.items() if k != "song"}}
        if request.get("action") == "plan":
            emit(batch_plan(request))
        else:
            emit(export_batch(request, emit) if "songs" in request else export(request))
    except Exception as error:
        message = str(error) or type(error).__name__
        if "--diagnostics" in sys.argv[1:]:
            traceback.print_exc(file=sys.stderr)
            emit({"error": message, "error_code": "id_conflict" if isinstance(error, SongIdConflict) else "export_error",
                  "conflicts": error.conflicts if isinstance(error, SongIdConflict) else []})
        else:
            print(message, file=sys.stderr)
        sys.exit(1)
