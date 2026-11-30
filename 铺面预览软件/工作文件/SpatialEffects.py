"""Independent camera graphs -> native spatial controller curves.

Morphing2 and BIL_RotZ have shipped-chart examples. LaneX is a registered
legacy controller, so its visual response must be checked on the target game.
Nothing here rewrites note coordinates, judgment times, tempo or audio.
"""
from bisect import bisect_left, bisect_right
import math

from VisualEffects import ScrollGraph, parameter


SPATIAL_VERSION = 1
# The native split accumulator is raw * 0.125 per half. Adjacent outer BT
# centers are 0.175 apart (the center gutter is slightly wider). Use that
# spacing as the calibration unit for KSON's one-lane gap at split=100:
# 0.175 / (2 * 0.125) = 0.7 native units. Skin/gutter differences remain.
NATIVE_BT_WIDTH = 0.175
SPLIT_SCALE = NATIVE_BT_WIDTH / (2 * 0.125 * 100)
TRACKS = {
    'zoom_side': ('LaneX', 0.01, '', 'side_gain'),
    'center_split': ('Morphing2', SPLIT_SCALE, 'f', 'split_gain'),
    'rotation_deg': ('BIL_RotZ', 1.0, 'd', 'rotation_gain'),
}


def rate(x, curve):
    a, b = curve
    if a == b: return x
    t = parameter(x, a)
    return 2*b*t + (1-2*b)*t*t


class CameraGraph(ScrollGraph):
    def __init__(self, points):
        super().__init__(points)
        # Camera graphs default to zero, unlike scroll speed.
        if not any(point[0] == 0 for point in points):
            self.points[0] = (0, 0.0, 0.0, (0.0, 0.0))
        if any(abs(v) > 65535 for _, a, b, _ in self.points for v in (a, b)):
            raise ValueError('镜头轨道数值超出 KSON 范围（±65535）')

    def value(self, pulse, incoming=False):
        index = bisect_left(self.pulses, pulse) if incoming else bisect_right(self.pulses, pulse)
        if incoming and index < len(self.points) and self.points[index][0] == pulse:
            return self.points[index][1]
        index = max(0, index-1)
        first, _, initial, curve = self.points[index]
        if index+1 == len(self.points): return initial
        last, target, _, _ = self.points[index+1]
        x = min(1.0, max(0.0, float((pulse-first)/(last-first))))
        return initial+(target-initial)*rate(x, curve)


def decimal(value):
    if not math.isfinite(value): raise ValueError('原生镜头参数必须是有限数值')
    text = f'{value + 0.0:.9f}'.rstrip('0').rstrip('.')
    return '0' if text in ('', '-0') else text


def graph_rows(points, controller, scale, prefix, timing, end, warnings, transform=None, transform_knee=None):
    """Preserve steps; sample nonlinear spans on every available VOX tick."""
    if not points: return []
    graph = CameraGraph(points)
    final_pulse = timing.sample_pulse(end)
    if graph.pulses[-1] > final_pulse:
        warnings.add(f'{controller} 在歌曲结束后的节点已截断至 END POSITION')
    nodes = {}
    for pulse, before, after, curve in graph.points:
        if pulse > final_pulse: break
        tick = timing.tick(pulse)
        if tick in nodes:
            warnings.add(f'{controller} 的多个节点落在同一 VOX tick，保留首个入值与最后出值')
            before = nodes[tick][0]
        nodes[tick] = (before, after)
    for index, (pulse, _, initial, curve) in enumerate(graph.points[:-1]):
        if pulse >= final_pulse: break
        q, target, _, _ = graph.points[index+1]
        tick = timing.tick(pulse)
        next_tick = timing.tick(q) if q <= final_pulse else end
        samples = set(timing.resample_ticks[bisect_right(timing.resample_ticks, tick):bisect_left(timing.resample_ticks, next_tick)])
        curved = curve[0] != curve[1]
        transformed = transform is not None and (transform_knee is None or max(abs(initial*scale), abs(target*scale)) > transform_knee)
        if initial != target and (curved or transformed): samples.update(range(tick+1, next_tick))
        for t in samples:
            if t not in nodes:
                value = graph.value(timing.sample_pulse(t))
                nodes[t] = (value, value)
    if end not in nodes:
        value = graph.value(final_pulse)
        nodes[end] = (value, value)
    ordered = sorted(nodes.items())
    rows = []
    for index, (tick, (before, after)) in enumerate(ordered):
        header = f'{timing.stamp(tick)}\t{controller}\t2'
        convert = transform if transform is not None else lambda value: value
        first, last = prefix+decimal(convert(before*scale)), prefix+decimal(convert(after*scale))
        if first != last:
            rows.append(f'{header}\t0\t{first}\t{last}\t0\t0')
        q, target = ordered[index+1] if index+1 < len(ordered) else (max(end, tick), (after, after))
        finish = prefix+decimal(convert(target[0]*scale))
        rows.append(f'{header}\t{q-tick}\t{last}\t{finish}\t0\t0')
    return rows


def spatial_rows(data, timing, end, warnings, options):
    graphs = data.get('camera', {}).get('cam', {}).get('body', {})
    rows = []
    for name, (controller, scale, prefix, setting) in TRACKS.items():
        points = graphs.get(name, [])
        if not points: continue
        gain = options[setting]
        # Validate even when disabled, consistently with the other graph paths.
        CameraGraph(points)
        if not gain:
            warnings.add(f'镜头轨道 {name} 已在转铺设置中关闭')
            continue
        rows.extend(graph_rows(points, controller, scale*gain, prefix, timing, end, warnings))
        if name == 'zoom_side':
            warnings.add('横移使用实验性 LaneX 原生输出；该指令虽已注册，目标游戏是否执行及位移比例仍需实机核对')
        elif name == 'center_split':
            warnings.add('中央分裂使用原版 Morphing2，按四条 BT 轨道宽度换算；极端间隙、重叠及皮肤裁切仍需实机核对')
        else:
            warnings.add('独立角度旋转使用原版 BIL_RotZ 的度数参数，与侧倾及特殊旋转分别输出；旋转中心与背景跟随可能有差异')
    return rows


def spatial_report(data, rows, options):
    graphs = data.get('camera', {}).get('cam', {}).get('body', {})
    result = {}
    for name, (controller, scale, prefix, setting) in TRACKS.items():
        points = graphs.get(name, [])
        if not points: continue
        graph = CameraGraph(points)
        values = [v for _, a, b, _ in graph.points for v in (a, b)]
        result[name] = {'controller': controller, 'source_points': len(points),
                        'source_range': [min(values), max(values)], 'gain': options[setting],
                        'native_scale_per_source_unit': scale*options[setting], 'value_prefix': prefix,
                        'native_rows': sum(r.split()[1] == controller for r in rows),
                        'runtime_visual_verified': False,
                        'mapping_status': 'experimental_registered_command' if name == 'zoom_side' else 'native_reference_approximation'}
    return {'version': SPATIAL_VERSION, 'tracks': result, 'judgment_and_audio_clock_unchanged': True,
            'laser_coordinates_unchanged': True, 'special_rotation_preserved': True}
