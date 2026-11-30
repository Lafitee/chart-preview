"""Build an experimental VOX v10 / 2DX package from the supplied KSON.

This is a converter for this chart, not a complete KSON implementation.
Original files are read only. See converted/conversion_report.json for losses.
Format references: https://kson.dev/docs/format-spec/kson_format/
https://github.com/SirusDoma/VoxCharger and https://github.com/mon/2dxTools
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/vendor"))
import imageio_ffmpeg
import numpy as np
from PIL import Image

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
RATE = 44100


def run_ffmpeg(args):
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", *map(str, args)],
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", errors="replace"))
    return r.stdout


def decode(path):
    return np.frombuffer(run_ffmpeg(["-i", path, "-map", "0:a:0", "-ac", "2",
                                    "-ar", RATE, "-f", "f32le", "pipe:1"]),
                         dtype="<f4").reshape(-1, 2).copy()


def value_pair(value):
    return value if isinstance(value, list) else (value, value)


def curve_rate(x, curve):
    # Quadratic Bezier, as specified by libkson Util/GraphCurve.cpp.
    a, b = curve
    if a == b:
        return x
    lo, hi = 0.0, 1.0
    for _ in range(40):
        t = (lo + hi) / 2
        if 2 * (1 - t) * t * a + t * t < x:
            lo = t
        else:
            hi = t
    t = (lo + hi) / 2
    return 2 * (1 - t) * t * b + t * t


def ticks(pulse):
    if pulse % 5:
        raise ValueError(f"Cannot exactly represent KSON pulse {pulse} at 48 PPQN")
    return pulse // 5


def stamp(pulse):
    t = ticks(pulse)
    return f"{t // 192 + 1:03d},{t // 48 % 4 + 1:02d},{t % 48:02d}"


def section(name, rows):
    return f"#{name}\n" + "\n".join(rows) + ("\n" if rows else "") + "#END\n\n"


def number(s):
    s = str(s)
    if s.endswith("%"):
        return float(s[:-1]) / 100
    if s.endswith("samples"):
        return float(s[:-7])
    if "/" in s:
        a, b = s.split("/")
        return float(a) / float(b)
    return float(s)


def fx_row(name, params):
    # VOX effects have different parameter scales; these are audible approximations.
    mix = number(params.get("mix", "100%")) * 100
    wl = number(params.get("wave_length", "1/8"))
    if name == "retrigger":
        return f"1,\t{round(1 / wl / 2)},\t{mix:.2f},\t2.00,\t1.00,\t0.85,\t0.15"
    if name == "gate":
        return f"2,\t{mix:.2f},\t{round(1 / wl / 2)},\t1.00"
    if name == "bitcrusher":
        return f"7,\t{mix:.2f},\t{round(number(params.get('reduction', '5samples')))}"
    if name == "flanger":
        return (f"12,\t{mix:.2f},\t{number(params.get('delay', '90samples')):.2f},"
                f"\t{number(params.get('depth', '90samples')):.2f},"
                f"\t{number(params.get('period', '1')) * 4:.2f}")
    if name == "pitch_shift":
        return f"9,\t{mix:.2f},\t{number(params.get('pitch', '0')):.2f}"
    if name == "tapestop":
        return f"4,\t{mix:.2f},\t{number(params.get('speed', '50%')) * 10:.2f},\t0.25"
    if name == "wobble":
        return f"6,\t0,\t3,\t{mix:.2f},\t500.00,\t20000.00,\t{wl * 4:.6f},\t1.41"
    raise ValueError(f"Unsupported FX: {name}")


def graph_points(points, min_step=40):
    """Expand curves, retaining original points and all immediate changes.

    Laser subdivisions are at least 8 VOX ticks apart, avoiding closely spaced
    points that old chart tools may treat as slams. Camera may use finer steps.
    """
    out = []
    for i, point in enumerate(points):
        y, v = point[:2]
        out.append([y, v])
        if i + 1 == len(points):
            continue
        y2, v2 = points[i + 1][:2]
        curve = point[2] if len(point) > 2 else [0, 0]
        if curve[0] == curve[1]:
            continue
        start = value_pair(v)[1]
        end = value_pair(v2)[0]
        count = max(1, (y2 - y) // min_step)
        for j in range(1, count):
            pulse = y + round((y2 - y) * j / count / 5) * 5
            rate = curve_rate((pulse - y) / (y2 - y), curve)
            out.append([pulse, start + (end - start) * rate])
    return out


def write_2dx(path, samples, scratch):
    pcm = scratch / (path.stem + ".pcm.wav")
    adpcm = scratch / (path.stem + ".adpcm.wav")
    import wave
    with wave.open(str(pcm), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(samples, -1, 1) * 32767).round().astype("<i2").tobytes())
    run_ffmpeg(["-y", "-i", pcm, "-map_metadata", "-1", "-c:a", "adpcm_ms",
                "-block_size", "256", "-ar", RATE, "-ac", "2", adpcm])
    encoded = adpcm.read_bytes()
    chunks = {}
    cursor = 12
    while cursor + 8 <= len(encoded):
        tag, length = struct.unpack_from("<4sI", encoded, cursor)
        chunks[tag] = encoded[cursor + 8:cursor + 8 + length]
        cursor += 8 + length + length % 2
    # Match the supplied game's WAV layout. FFmpeg's MS-ADPCM encoder writes
    # its nominal bitrate here; use the actual bytes per second for 256-byte
    # blocks, and omit optional metadata chunks for legacy readers.
    fmt = bytearray(chunks[b"fmt "])
    assert struct.unpack_from("<HHI", fmt) == (2, 2, RATE)
    assert struct.unpack_from("<H", fmt, 12)[0] == 256
    assert struct.unpack_from("<H", fmt, 18)[0] == 244
    struct.pack_into("<I", fmt, 8, round(RATE * 256 / 244))
    body = b"WAVE"
    for tag, payload in ((b"fmt ", bytes(fmt)), (b"fact", chunks[b"fact"]),
                         (b"data", chunks[b"data"])):
        body += tag + struct.pack("<I", len(payload)) + payload
        body += bytes(len(payload) % 2)
    wav = b"RIFF" + struct.pack("<I", len(body)) + body
    adpcm.write_bytes(wav)
    entry = struct.pack("<4sIIhhhhI", b"2DX9", 24, len(wav), 0x3231, -1, 64, 1, 0)
    header = path.name.encode("ascii")[:16].ljust(16, b"\0")
    header += struct.pack("<II", 76, 1) + bytes(48) + struct.pack("<I", 76)
    path.write_bytes(header + entry + wav)
    pcm.unlink()
    adpcm.unlink()
    return {"seconds_pcm": len(samples) / RATE, "bytes": path.stat().st_size}


def extract_2dx(path, destination):
    b = path.read_bytes()
    header_size, count = struct.unpack_from("<II", b, 16)
    assert header_size >= 72 + 4 * count and count == 1
    offset = struct.unpack_from("<I", b, 72)[0]
    magic, entry_size, size = struct.unpack_from("<4sII", b, offset)
    assert magic == b"2DX9" and entry_size == 24
    wav = b[offset + entry_size: offset + entry_size + size]
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    destination.write_bytes(wav)


def main():
    source = next(ROOT.glob("Latent*/latent/mxm.kson"))
    d = json.loads(source.read_text("utf-8-sig"))
    assert d["format_version"] == 1
    assert d["beat"].get("time_sig", [[0, [4, 4]]]) == [[0, [4, 4]]]
    assert not d["beat"].get("stop") and not d["beat"].get("scroll_speed")
    assert d["beat"]["bpm"] == [[0, 201.0]]
    assert not d["audio"]["bgm"].get("offset", 0)
    out = ROOT / "converted/0035_shera"
    inspection = ROOT / "inspection"
    scratch = ROOT / "tools/work"
    for p in (out, inspection, scratch):
        p.mkdir(parents=True, exist_ok=True)
    report = {"status": "experimental; not tested in game", "source": str(source.relative_to(ROOT)),
              "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "meta": d["meta"], "vox_version": 10, "ppqn": 48, "bpm": 201,
              "output": str(out.relative_to(ROOT)), "counts": {}, "limitations": [
                  "KSON curves are approximated by linear VOX segments with 7-bit coordinates.",
                  "FX are mapped to VOX native effect parameters; algorithms and sound may differ.",
                  "Custom chip samples are mixed into BGM and play even if the key is missed.",
                  "Spin/half-spin/swing use nearest known VOX preset; exact duration may differ.",
                  "Laser filter gain changes and 40ms peaking-filter delay are not reproduced.",
                  "KSM night/snow background is not included; the target game uses its own background.",
                  "Preview shortened from KSON 15 seconds to 10 seconds for legacy 2DX compatibility.",
                  "Uses existing song ID 0035 and 5m slot; existing database title/level is unchanged.",
                  "No game runtime or music_db.xml is present; loading and sync need in-game validation."
              ]}

    # Custom FX chip samples cannot be directly addressed by the old VOX chip codes.
    audio = decode(source.parent / d["audio"]["bgm"]["filename"])
    audio *= d["audio"]["bgm"].get("vol", 1.0)
    chip_events = []
    for name, lanes in d["audio"]["key_sound"]["fx"]["chip_event"].items():
        sample = decode(source.parent / name)
        for lane, events in enumerate(lanes):
            for event in events:
                y, params = (event, {}) if isinstance(event, int) else event
                assert y in d["note"]["fx"][lane]
                start = round(y / 240 * 60 / 201 * RATE)
                end = min(start + len(sample), len(audio))
                audio[start:end] += sample[:end - start] * params.get("vol", 1.0)
                chip_events.append({"sample": name, "lane": lane, "pulse": y,
                                    "seconds": start / RATE, "volume": params.get("vol", 1.0)})
    peak = float(np.max(np.abs(audio)))
    gain = min(1.0, 0.99 / peak) if peak else 1.0
    audio *= gain
    report["audio_peak_before_gain"] = peak
    report["audio_global_gain"] = gain
    report["baked_key_sounds"] = chip_events
    report["full_audio"] = write_2dx(out / "0035_shera.2dx", audio, scratch)
    preview_offset = d["audio"]["bgm"]["preview"]["offset"] / 1000
    start = round(preview_offset * RATE)
    preview = audio[start:start + 10 * RATE].copy()
    fade = min(RATE, len(preview) // 2)
    preview[:fade] *= np.linspace(0, 1, fade)[:, None]
    preview[-fade:] *= np.linspace(1, 0, fade)[:, None]
    report["preview"] = write_2dx(out / "0035_shera_pre.2dx", preview, scratch)
    report["preview"]["source_offset_seconds"] = preview_offset
    extract_2dx(out / "0035_shera_pre.2dx", inspection / "Latent_Kingdom_preview.wav")
    for p in (ROOT / "0035_shera").glob("*.2dx"):
        extract_2dx(p, inspection / (p.stem + ".wav"))

    # Deduplicate native effects to fit the twelve legacy VOX effect slots.
    effects = []
    invocations = [{}, {}]
    for name, lanes in d["audio"]["audio_effect"]["fx"]["long_event"].items():
        for lane, events in enumerate(lanes):
            for event in events:
                y, params = (event, {}) if isinstance(event, int) else event
                row = fx_row(name, params)
                if row not in effects:
                    effects.append(row)
                assert y not in invocations[lane]
                invocations[lane][y] = effects.index(row) + 2
    assert len(effects) <= 12
    report["native_fx_effects"] = effects
    tracks = {i: [] for i in range(1, 9)}
    for kind, track_ids in (("bt", [3, 4, 5, 6]), ("fx", [2, 7])):
        chips, holds = 0, 0
        used_invocations = [set(), set()]
        for lane, notes in enumerate(d["note"][kind]):
            for note in notes:
                y, length = (note, 0) if isinstance(note, int) else note
                chips += length == 0
                holds += length > 0
                fx = 0
                if kind == "fx" and length:
                    inside = [p for p in invocations[lane] if y <= p < y + length]
                    # Mid-hold effect changes need a different representation.
                    assert not inside or inside == [y], (lane, y, inside)
                    fx = invocations[lane].get(y, 0)
                    used_invocations[lane].update(inside)
                tracks[track_ids[lane]].append(f"{stamp(y)}\t{ticks(length)}\t{fx}")
        if kind == "fx":
            assert all(set(invocations[i]) == used_invocations[i] for i in range(2))
        report["counts"][kind] = {"chip": chips, "hold": holds}

    laser_filters = []
    for name, positions in d["audio"]["audio_effect"]["laser"]["pulse_event"].items():
        for y in positions:
            laser_filters.append((y, {"peaking_filter": 0, "low_pass_filter": 1,
                                       "high_pass_filter": 3}[name]))
    laser_filters.sort()
    filter_times = [x[0] for x in laser_filters]

    def filter_at(y):
        return laser_filters[max(0, bisect.bisect_right(filter_times, y) - 1)][1]

    patterns = d["camera"]["cam"]["pattern"]["laser"]["slam_event"]
    spins = {}
    preset_report = []
    for name, events in patterns.items():
        for y, direction, length in events:
            # Native v10 impact values: full, half, 3 beats, 3 measures, swing.
            if name == "swing":
                code = 5
            elif name == "half_spin":
                code = 2
            else:
                code = min([(960, 1), (720, 3), (2880, 4)], key=lambda v: abs(v[0] - length))[1]
            spins[(y, direction)] = code
            preset_report.append({"type": name, "pulse": y, "source_length": length,
                                  "native_preset": code})
    report["spin_preset_mapping"] = preset_report
    slams, curves, segments, added_points = 0, 0, 0, 0
    for lane, source_sections in enumerate(d["note"]["laser"]):
        for source_section in source_sections:
            y0, points = source_section[:2]
            width = source_section[2] if len(source_section) > 2 else 1
            curves += sum(len(p) > 2 and p[2][0] != p[2][1] for p in points)
            expanded = graph_points(points)
            added_points += len(expanded) - len(points)
            # Insert exact filter change positions, interpolating the existing graph.
            for y, _ in laser_filters:
                ry = y - y0
                if not points[0][0] < ry < points[-1][0] or any(p[0] == ry for p in expanded):
                    continue
                j = bisect.bisect_right([p[0] for p in expanded], ry) - 1
                p, q = expanded[j:j + 2]
                value = value_pair(p[1])[1] + (value_pair(q[1])[0] - value_pair(p[1])[1]) * (ry - p[0]) / (q[0] - p[0])
                expanded.insert(j + 1, [ry, value])
            rows = []
            for ry, value in expanded:
                y = y0 + ry
                before, after = value_pair(value)
                slam = before != after
                direction = 1 if after > before else -1
                impact = spins.get((y, direction), 0) if slam else 0
                if slam:
                    slams += 1
                vals = [before, after] if slam else [before]
                for i, v in enumerate(vals):
                    rows.append([y, max(0, min(127, math.floor(v * 127 + 0.5))),
                                 impact if i == 0 else 0, filter_at(y), width])
            assert len(rows) >= 2
            for i, (y, pos, impact, fil, width) in enumerate(rows):
                flag = 1 if i == 0 else 2 if i == len(rows) - 1 else 0
                tracks[(1, 8)[lane]].append(f"{stamp(y)}\t{pos}\t{flag}\t{impact}\t{fil}\t{width}\t0")
            segments += 1
    report["counts"]["laser"] = {"sections": segments, "slams": slams,
                                         "curved_intervals": curves, "curve_extra_points": added_points}

    end_pulse = math.ceil(len(audio) / RATE * 201 / 60 / 4) * 960
    report["end_position"] = stamp(end_pulse)
    text = "// SOUND VOLTEX OUTPUT TEXT FILE\n// Experimental KSON conversion; see conversion_report.json\n\n"
    text += section("FORMAT VERSION", ["10"])
    text += section("BEAT INFO", ["001,01,00\t4\t4", "002,01,00\t4\t4"])
    text += section("BPM INFO", ["001,01,00\t201.0000\t4"])
    tilt_codes = {"normal": 0, "bigger": 1, "keep_bigger": 2}
    text += section("TILT MODE INFO", [f"{stamp(y)}\t{tilt_codes[v]}" for y, v in d["camera"]["tilt"]])
    text += section("LYRIC INFO", []) + section("END POSITION", [stamp(end_pulse)])
    text += section("TAB EFFECT INFO", ["1,\t90.00,\t400.00,\t18000.00,\t0.70",
                        "1,\t90.00,\t600.00,\t15000.00,\t5.00", "2,\t90.00,\t40.00,\t5000.00,\t0.70",
                        "2,\t90.00,\t40.00,\t2000.00,\t3.00", "3,\t100.00,\t30"])
    effect_rows = []
    for row in effects:
        effect_rows += [row, "0,\t0,\t0,\t0,\t0,\t0,\t0", ""]
    for _ in range(12 - len(effects)):
        effect_rows += ["0,\t0,\t0,\t0,\t0,\t0,\t0"] * 2 + [""]
    text += section("FXBUTTON EFFECT INFO", effect_rows)
    text += section("TAB PARAM ASSIGN INFO", [f"{i},\t0,\t0.00,\t0.00" for i in range(12) for _ in range(2)])
    text += section("REVERB EFFECT PARAM", [])
    for i in range(1, 9):
        text += section(f"TRACK{i}", tracks[i])
    text += section("TRACK AUTO TAB", [])
    camera_rows = ["001,01,00\tRealize\t3\t0\t36.12\t60.12\t100.12\t0.00",
                   "001,01,00\tRealize\t4\t0\t0.62\t0.72\t1.03\t0.00",
                   "001,01,00\tAIRL_ScaX\t1\t0\t0.00\t1.00\t0.00\t0.00",
                   "001,01,00\tAIRR_ScaX\t1\t0\t0.00\t2.00\t0.00\t0.00"]
    for name, points in d["camera"]["cam"]["body"].items():
        assert name == "zoom_bottom", name
        points = graph_points([[0, 0.0], *points], min_step=10) if points[0][0] else graph_points(points, min_step=10)
        for i, (y, value) in enumerate(points):
            before, after = value_pair(value)
            if before != after:
                camera_rows.append(f"{stamp(y)}\tCAM_Radi\t2\t0\t{-before / 100:.6f}\t{-after / 100:.6f}\t0.00\t0.00")
            if i + 1 < len(points):
                next_y, next_v = points[i + 1]
                length, end = next_y - y, value_pair(next_v)[0]
            else:
                length, end = end_pulse - y, after
            camera_rows.append(f"{stamp(y)}\tCAM_Radi\t2\t{ticks(length)}\t{-after / 100:.6f}\t{-end / 100:.6f}\t0.00\t0.00")
    text += section("SPCONTROLER", camera_rows)
    (out / "0035_shera_5m.vox").write_text(text, encoding="ascii", newline="\r\n")
    jacket = Image.open(source.parent / d["meta"]["jacket_filename"]).convert("RGB")
    for suffix, size in (("", 300), ("_b", 676), ("_s", 108)):
        jacket.resize((size, size), Image.Resampling.LANCZOS).save(out / f"jk_0035_1{suffix}.png")
    report["jacket_note"] = "400x400 source resized to 300, 676 and 108 pixels; 676 is an upscale."
    report["track_rows"] = {str(i): len(rows) for i, rows in tracks.items()}
    report["files"] = {p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                        for p in sorted(out.iterdir()) if p.is_file()}
    (ROOT / "converted/conversion_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(out), "counts": report["counts"], "effects": len(effects),
                      "full_seconds": len(audio) / RATE, "end": report["end_position"]}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
