"""Map independent KSON scrolling to the game's native ManualSpeed events.

The source BPM/note/audio clocks are never edited. Each native grid interval
uses the source graph's mean multiplier, preserving scroll distance at grid
boundaries rather than accumulating a left-sampling error on long curves.
"""
from bisect import bisect_right
import math


def pair(value):
    values = value if isinstance(value, (list, tuple)) else (value, value)
    if len(values) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise ValueError("滚速值必须为有限数值或两个数值组成的瞬切")
    return tuple(map(float, values))


def parameter(x, a):
    x = min(1.0, max(0.0, x))
    root = math.sqrt(max(0.0, a*a + x - 2*a*x))
    return (a-root) / (2*a-1) if a < .25 else x / (a+root)


def curve_area(x, curve):
    a, b = curve
    if a == b: return x*x/2
    t = parameter(x, a)
    return 2*a*b*t*t + (4*b*(1-2*a)+2*a*(1-2*b))*t**3/3 + (1-2*b)*(1-2*a)*t**4/2


class ScrollGraph:
    def __init__(self, points):
        self.points = []
        for point in sorted(points, key=lambda p: p[0]):
            pulse, value, *extra = point
            if type(pulse) is not int or pulse < 0: raise ValueError("滚速节点位置无效")
            before, after = pair(value)
            curve = tuple(extra[0]) if extra else (0.0, 0.0)
            if len(curve) != 2 or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in curve):
                raise ValueError("滚速曲线控制点必须在 0–1 内")
            if self.points and pulse == self.points[-1][0]: raise ValueError("同一位置存在多个滚速节点")
            self.points.append((pulse, before, after, curve))
        if not self.points or self.points[0][0] != 0:
            self.points.insert(0, (0, 1.0, 1.0, (0.0, 0.0)))
        self.pulses = [p[0] for p in self.points]

    def area(self, first, last):
        result = 0.0
        while first < last:
            i = bisect_right(self.pulses, first) - 1
            p, _, value, curve = self.points[i]
            if i + 1 == len(self.points): return result + (last-first)*value
            q, target, _, _ = self.points[i+1]
            stop = min(q, last)
            a, b = float((first-p)/(q-p)), float((stop-p)/(q-p))
            result += value*(stop-first) + (target-value)*(q-p)*(curve_area(b, curve)-curve_area(a, curve))
            first = stop
        return float(result)


def stop_ranges(points):
    result = []
    for start, length in sorted(points):
        if type(start) is not int or type(length) is not int or start < 0 or length < 0:
            raise ValueError("停止线的位置和长度必须为非负整数")
        if length == 0: continue
        end = start + length
        if result and start <= result[-1][1]: result[-1] = (result[-1][0], max(end, result[-1][1]))
        else: result.append((start, end))
    return result


def visible_area(graph, stops, first, last):
    area = graph.area(first, last)
    for start, end in stops:
        if end <= first: continue
        if start >= last: break
        area -= graph.area(max(first, start), min(last, end))
    return area


def native_scroll_rows(data, timing, end, warnings, enabled=True):
    beat = data.get("beat", {})
    graph = ScrollGraph(beat.get("scroll_speed", []))
    stops = stop_ranges(beat.get("stop", []))
    if not stops and all(a == b == 1 for _, a, b, _ in graph.points): return []
    if not enabled:
        warnings.add("停止线与独立滚速变化未移植：已在镜头设置中关闭铺面滚速演出")
        return []
    for pulse, *_ in graph.points: timing.tick(pulse)
    for start, stop in stops: timing.tick(start); timing.tick(stop)
    rows, previous = [], None
    for tick in range(end):
        first, last = timing.sample_pulse(tick), timing.sample_pulse(tick+1)
        if last <= first: raise ValueError("滚速采样时间格必须递增")
        value = visible_area(graph, stops, first, last) / float(last-first)
        if not math.isfinite(value) or abs(value) > 3.4e38:
            raise ValueError("滚速数值超出原版浮点范围")
        text = f"{value + 0.0:.9f}".rstrip("0").rstrip(".")
        if text in ("-0", ""): text = "0"
        if text == previous: continue
        # Actual original VOX uses work=0, duration=0 and f-prefixed floats,
        # including f0, negative rates, large one-tick pulses and f1 resets.
        rows.append(f"{timing.stamp(tick)}\tManualSpeed\t0\t0\tf{text}\t0.00\t0.00\t0.00")
        previous = text
    if previous != "1":
        rows.append(f"{timing.stamp(end)}\tManualSpeed\t0\t0\tf1\t0.00\t0.00\t0.00")
    warnings.add("独立滚速、停顿及倒流使用原版 ManualSpeed；曲线按 VOX tick 的平均倍率近似，判定与音频时钟不变")
    if timing.remapped:
        warnings.add("特殊拍号的视觉滚动沿用补偿后的时间格，显示距离比例可能与 KSM 有差异")
    return rows


def scroll_report(data, rows):
    graph = ScrollGraph(data.get("beat", {}).get("scroll_speed", []))
    values = [v for _, first, last, _ in graph.points for v in (first, last)]
    if data.get("beat", {}).get("stop"): values.append(0.0)
    controls = [r.split() for r in rows if "\tManualSpeed\t" in r]
    return {"source_scroll_points": len(data.get("beat", {}).get("scroll_speed", [])),
            "source_stops": len(data.get("beat", {}).get("stop", [])),
            "source_min_rate": min(values), "source_max_rate": max(values),
            "native_manual_speed_rows": len(controls), "method": "native_ManualSpeed_tick_mean" if controls else "none",
            "independent_of_camera_gain": True, "judgment_and_audio_clock_unchanged": True}
