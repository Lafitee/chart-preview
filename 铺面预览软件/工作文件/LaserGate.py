"""Resolve KSON laser gate windows and the VOX presets that can play them."""

from bisect import bisect_right
import math
import re

from convert_latent import RATE, np, number
from LaserAudio import effect_events, fixed_value


LENGTH = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)(ms|s)?|1/[1-9]\d*")
# Beat divisions observed in original VOX Gate presets.
NATIVE_GATE_DIVIDERS = (3, 4, 6, 8, 12, 16, 32)


def gate_parameters(values):
    length = str(values.get("wave_length", "0")).rsplit(">", 1)[-1].strip()
    match = LENGTH.fullmatch(length)
    if match is None:
        raise ValueError("unsupported gate length")
    unit = match[1]
    period = number(length.removesuffix(unit)) if unit else number(length)
    if not math.isfinite(period):
        raise ValueError("invalid gate length")
    if unit == "ms":
        period /= 1000
    rate = fixed_value(values.get("rate", "50%"), "mix") / 100
    mix = fixed_value(values.get("mix", "0%>90%"), "mix") / 100
    return period, unit is not None, rate, mix


def laser_spans(lanes):
    spans = sorted((start + points[0][0], start + points[-1][0])
                   for lane in lanes for start, points, *_ in lane if len(points) > 1)
    merged = []
    for start, stop in spans:
        if stop <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(stop, merged[-1][1])
        else:
            merged.append((start, stop))
    return merged


def gate_timeline(effects, chart_end):
    definitions = dict(effects.get("def", []))
    selected = "peaking_filter"
    schedule = [(0, None)]
    for pulse, switches, _, live in effect_events(effects):
        if pulse >= chart_end:
            break
        if switches:
            selected = switches[-1]
        effect = definitions.get(selected, {})
        state = None
        if effect.get("type", selected) == "gate":
            state = (selected, {**effect.get("v", {}), **live.get(selected, {})})
        if state != schedule[-1][1]:
            schedule.append((pulse, state))
    return [*schedule, (chart_end, None)]


def render_window(audio, start, stop, settings, timing):
    period, timed, rate, mix = settings
    rendered = False
    while start < stop:
        start_seconds = timing.seconds(start)
        first = math.ceil(start_seconds * RATE)
        if first >= len(audio):
            break
        measure_start, measure_stop = timing.source_bounds(start)
        segment_end = min(measure_stop, stop)
        bpm_index = bisect_right(timing.pulses, start) - 1
        if not timed and bpm_index + 1 < len(timing.pulses):
            segment_end = min(segment_end, timing.pulses[bpm_index + 1])
        last = min(len(audio), math.ceil(timing.seconds(segment_end) * RATE))
        seconds = np.arange(first, last) / RATE
        if timed:
            cycles = (seconds - timing.seconds(measure_start)) / period
        else:
            pulses_per_second = timing.bpms[bpm_index][1] * 4
            pulses = start + (seconds - start_seconds) * pulses_per_second
            cycles = (pulses - float(measure_start)) / (period * float(measure_stop - measure_start))
        quiet = np.remainder(cycles + 1e-10, 1) >= rate
        if quiet.any():
            block = audio[first:last]
            block[quiet] *= 1 - mix
            rendered = True
        start = segment_end
    return rendered


def gate_windows(effects, lanes, warnings):
    if not effects.get("pulse_event"):
        return
    spans = laser_spans(lanes)
    if not spans:
        return
    ends = [end for _, end in spans]
    timeline = gate_timeline(effects, ends[-1])
    for (start, state), (stop, _) in zip(timeline, timeline[1:]):
        i = bisect_right(ends, start)
        if state is None or i == len(spans) or spans[i][0] >= stop:
            continue
        name, values = state
        try:
            settings = gate_parameters(values)
        except (ValueError, ZeroDivisionError, OverflowError):
            warnings.add(f"激光 Gate {name} 含无法移植的参数，相关区间沿用可用滤镜")
            continue
        period, _, rate, mix = settings
        if not period or not mix or rate == 1:
            continue
        while i < len(spans) and spans[i][0] < stop:
            first, last = spans[i]
            yield max(first, start), min(last, stop), name, settings
            i += 1


def native_gate_row(settings):
    period, timed, rate, mix = settings
    if timed or rate != 0.5:
        return None
    for divisor in NATIVE_GATE_DIVIDERS:
        if math.isclose(period, 1 / (2 * divisor), rel_tol=1e-9):
            return f"2,\t{mix * 100:.2f},\t{divisor},\t1.00"
    return None


def bake_laser_gates(audio, windows, timing, warnings):
    baked = set()
    for start, stop, name, settings in windows:
        if render_window(audio, start, stop, settings, timing):
            baked.add(name)
    for name in sorted(baked):
        warnings.add(f"激光 Gate {name} 已预渲染到该难度的 2DX，固定断音随伴奏播放，原版滤镜沿用前一可用预设")
    return baked
