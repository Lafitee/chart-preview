"""Limit only pitch/zoom inputs before the native Realize polynomial.

Do not modify Tilt, BIL_RotZ, Morphing2, LaneX, notes, timing or audio.
"""
import math
from SpatialEffects import CameraGraph, graph_rows


KNEE = .45
LIMIT = .6
DEFAULT_GAIN = .25


def bounded(value):
    magnitude = abs(value)
    if magnitude <= KNEE: return value
    limited = KNEE+(LIMIT-KNEE)*math.tanh((magnitude-KNEE)/(LIMIT-KNEE))
    return math.copysign(limited, value)


def camera_rows(points, controller, direction, timing, end, gain, warnings):
    if not points: return []
    graph = CameraGraph(points)
    peak = max(abs(v*gain/100) for _, a, b, _ in graph.points for v in (a,b))
    if peak > KNEE:
        warnings.add(f'{controller} 的极端幅度已平滑压缩：输入峰值 {peak:.4f} → {abs(bounded(peak)):.4f}，保护上限 ±{LIMIT:g}')
    return graph_rows(points, controller, direction*gain/100, '', timing, end, warnings, bounded, KNEE)


def report(data, rows, options):
    graphs=data.get('camera',{}).get('cam',{}).get('body',{})
    tracks={}
    for key,controller,gain_key in [('zoom_top','CAM_RotX','pitch_gain'),('zoom_bottom','CAM_Radi','zoom_gain')]:
        points=graphs.get(key,[])
        if not points:continue
        graph=CameraGraph(points)
        peak=max(abs(v*options[gain_key]/100) for _,a,b,_ in graph.points for v in (a,b))
        values=[abs(float(v)) for row in rows if (f:=row.split())[1]==controller for v in f[4:6]]
        tracks[key]={'gain':options[gain_key], 'native_input_peak_before_limit':peak,
                     'native_output_peak':max(values,default=0), 'compressed':bool(options['camera_comfort_limits'] and peak>KNEE)}
    return {'enabled':options['camera_comfort_limits'],'linear_knee':KNEE,'native_input_limit':LIMIT,
            'tracks':tracks,'special_rotation_preserved':True,'judgment_and_audio_clock_unchanged':True,
            'game_visual_verified':False}
