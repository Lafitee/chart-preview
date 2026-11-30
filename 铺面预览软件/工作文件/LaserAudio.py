"""Map KSON laser audio to the available VOX 12 filter presets."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import math
import re


LEGACY_CODES = {"peaking_filter": 0, "low_pass_filter": 1, "high_pass_filter": 3}
FILTER_CODES = {**LEGACY_CODES, "bitcrusher": 5}
FILTER_SLOTS = {1: (1, 2), 3: (3, 4), 5: (5,)}
AUTO_TAB_FILTER = 6
# Retain the reference game's default TAB table except for the presets in use.
TAB_DEFAULTS = {
    1: (1, 90, 400, 18000, 0.70),
    2: (1, 90, 600, 15000, 5.00),
    3: (2, 90, 40, 5000, 0.70),
    4: (2, 90, 40, 2000, 3.00),
    5: (3, 100, 30),
}
PARAMETERS = {
    1: ("mix", "freq", "freq_max", "q"),
    3: ("mix", "freq", "freq_max", "q"),
    5: ("mix", "reduction"),
}
NUMBER = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(%|/\d+|kHz|Hz|samples)?", re.IGNORECASE)


def parameter_value(match, key):
    value = float(match[1])
    unit = (match[2] or "").lower()
    if not math.isfinite(value):
        raise ValueError("invalid parameter")
    if key == "mix":
        if not unit and 0 <= value <= 1:
            return value * 100
        if unit == "%" and 0 <= value <= 100:
            return value
        if unit.startswith("/") and value == 1 and int(unit[1:]) > 0:
            return 100 / int(unit[1:])
    if key in ("freq", "freq_max") and unit in ("hz", "khz"):
        hz = value * (1000 if unit == "khz" else 1)
        if 0 < hz <= 22050:
            return hz
    if key == "q" and not unit and 0.1 <= value <= 50:
        return value
    if key == "reduction" and unit == "samples" and 0 <= value < 2 ** 31 and value.is_integer():
        return int(value)
    raise ValueError("invalid or unsupported parameter")


def fixed_value(raw, key):
    # Use one active value. A true OnMin-OnMax range requires cursor-based
    # modulation that these static VOX fields do not express.
    active = str(raw).rsplit(">", 1)[-1].strip()
    match = NUMBER.match(active)
    if match is None:
        raise ValueError("invalid parameter")
    value = parameter_value(match, key)
    tail = active[match.end():].strip()
    if tail:
        maximum = NUMBER.fullmatch(tail[1:].strip()) if tail.startswith("-") else None
        if maximum is None or not math.isclose(value, parameter_value(maximum, key)):
            raise ValueError("position-dependent parameter")
    return round(value, 2)


def effect_events(effects, extra_pulses=()):
    """Walk switches and persistent parameter changes in KSON pulse order."""
    changes, switches = defaultdict(dict), defaultdict(list)
    for name, parameters in effects.get("param_change", {}).items():
        for key, points in parameters.items():
            for pulse, value in points:
                changes[pulse][name, key] = value
    for name, pulses in effects.get("pulse_event", {}).items():
        for pulse in pulses:
            switches[pulse].append(name)
    live_values = defaultdict(dict)
    for pulse in sorted({0} | set(switches) | set(changes) | set(extra_pulses)):
        updated = changes.get(pulse, {})
        for (name, key), value in updated.items():
            live_values[name][key] = value
        yield pulse, switches.get(pulse, ()), updated, live_values


def audio_schedule(effects, timing, warnings, handled_gates):
    definitions = dict(effects.get("def", []))
    gains = dict(effects.get("legacy", {}).get("filter_gain", []))
    selected, gain = "peaking_filter", None
    schedule = {}
    for pulse, switches, updated, live_values in effect_events(effects, gains):
        for name, _ in updated:
            if name not in handled_gates and definitions.get(name, {}).get("type", name) not in FILTER_CODES:
                warnings.add(f"激光音效 {name} 的参数变化未找到原版对应项")
        if pulse in gains:
            setting = gains[pulse]
            if isinstance(setting, (int, float)) and 0 <= setting <= 1:
                gain = setting
            else:
                warnings.add("激光轨包含无效的旧式增益值")
        known = 0
        for name in switches:
            kind = definitions.get(name, {}).get("type", name)
            if kind in FILTER_CODES:
                selected = name
                known += 1
            elif name not in handled_gates:
                warnings.add(f"未映射的激光音效 {name}（{kind}），沿用可用滤镜")
        if known > 1:
            warnings.add("同一时刻的多个激光滤镜使用单个原版预设")
        definition = definitions.get(selected, {})
        kind = definition.get("type", selected)
        code = FILTER_CODES[kind]
        values = {**definition.get("v", {}), **live_values.get(selected, {})}
        row = list(TAB_DEFAULTS.get(code, ()))
        keys = PARAMETERS.get(code, ())
        if code == 0 and (values or (gain is not None and selected not in definitions)):
            warnings.add("峰值滤镜自定义增益或参数使用原版峰值预设")
        if code in (1, 3) and gain is not None and selected not in definitions and "q" not in values:
            row[-1] = round(2 + (3.2 if code == 1 else 6) * gain, 2)
        for key, value in values.items():
            if key not in keys:
                if code != 0:
                    warnings.add(f"激光滤镜 {selected} 的 {key} 采用原版预设")
                continue
            try:
                row[1 + keys.index(key)] = fixed_value(value, key)
            except ValueError:
                warnings.add(f"激光滤镜 {selected} 的 {key} 含无法映射的值或旋钮范围")
        schedule[timing.tick(pulse, record=False)] = (code, tuple(row))
    return schedule


def format_table(table):
    result = []
    for kind, mix, *values in table.values():
        fields = [str(values[0])] if kind == 3 else [f"{value:.2f}" for value in values]
        result.append(",\t".join([str(kind), f"{mix:.2f}", *fields]))
    return result


def nearest(values, choices):
    return min(choices, key=lambda row: sum(abs(a - b) / max(abs(a), abs(b), 1) for a, b in zip(values, row)))


def add_auto_tab_boundaries(geometry, windows):
    cuts = sorted({tick for start, end, _ in windows for tick in (start, end)})
    if not cuts:
        return
    for lane in geometry.values():
        for i, section in enumerate(lane):
            expanded = []
            for a, b in zip(section, section[1:]):
                expanded.append(a)
                start, pos, _, _, width = a
                end, target = b[:2]
                # Interior rows carry the filter switch on the existing straight segment.
                for tick in cuts[bisect_right(cuts, start):bisect_left(cuts, end)]:
                    x = pos + (target - pos) * (tick - start) / (end - start)
                    expanded.append((tick, x, 0, 0, width))
            lane[i] = [*expanded, section[-1]]


def map_audio(effects, geometry, timing, warnings, handled_gates=(), auto_tabs=()):
    schedule = audio_schedule(effects, timing, warnings, handled_gates)
    add_auto_tab_boundaries(geometry, auto_tabs)
    times = sorted(schedule)
    weight = Counter()
    for lane in geometry.values():
        for section in lane:
            for i, point in enumerate(section):
                tick = point[0]
                following = section[i + 1][0] if i + 1 < len(section) else tick
                profile = schedule[times[bisect_right(times, tick) - 1]]
                weight[profile] += max(1, following - tick)

    if weight[(0, ())] and effects.get("peaking_filter_delay"):
        warnings.add(f"峰值滤镜延时 {effects['peaking_filter_delay']} ms 采用原版时机")
    assigned = {(0, ()): 0}
    table = dict(TAB_DEFAULTS)
    for code, slots in FILTER_SLOTS.items():
        used = [row for (kind, row), _ in weight.most_common() if kind == code]
        if not used:
            continue
        keep = used[:len(slots)]
        if TAB_DEFAULTS[code] in keep:
            keep.remove(TAB_DEFAULTS[code])
            keep.insert(0, TAB_DEFAULTS[code])
        for slot, row in zip(slots, keep):
            table[slot] = row
            assigned[code, row] = slot
        if any(row != TAB_DEFAULTS[code] for row in keep):
            warnings.add(f"激光音效使用 {len(keep)} 个原版滤镜预设近似参数（编号 {'、'.join(map(str, slots[:len(keep)]))}）")
        for row in used[len(slots):]:
            assigned[code, row] = assigned[code, nearest(row, keep)]
        if len(used) > len(slots):
            warnings.add(f"激光滤镜 {code} 超出原版预设数量，部分参数采用最接近的预设")

    profiles = [schedule[tick] for tick in times]
    shifted = set()
    for lane in geometry.values():
        for section in lane:
            for a, b in zip(section, section[1:]):
                start, end = a[0], b[0]
                if end <= start:
                    continue
                # Keep every gameplay node intact. Only the existing nodes
                # can carry newly mapped filter controls.
                for i in range(bisect_right(times, start), bisect_left(times, end)):
                    if profiles[i] != profiles[i - 1]:
                        shifted.add(times[i])
    if shifted:
        warnings.add(f"{len(shifted)} 处激光音效切换位于两个轨迹节点之间，后续节点采用当时的音效状态")

    rows = {1: [], 8: []}
    auto_starts = [start for start, _, _ in auto_tabs]
    for track, lane in geometry.items():
        for section in lane:
            for tick, pos, flag, impact, width in section:
                code = assigned[profiles[bisect_right(times, tick) - 1]]
                auto_index = bisect_right(auto_starts, tick) - 1
                if auto_index >= 0:
                    end = auto_tabs[auto_index][1]
                    if tick < end or (flag == 2 and tick == end and section[0][0] < end):
                        code = AUTO_TAB_FILTER
                rows[track].append(f"{timing.stamp(tick)}\t{pos:.9f}\t{flag}\t{impact}\t{code}\t{width}\t0")
    return rows, format_table(table)
