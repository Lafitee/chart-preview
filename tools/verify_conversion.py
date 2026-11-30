"""Independent read-back checks for this conversion; does not run the game."""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/vendor"))
import imageio_ffmpeg
import numpy as np
from PIL import Image


def read_vox(path):
    sections = {}
    current = None
    for line in path.read_text("ascii").splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        if line == "#END":
            assert current is not None
            current = None
        elif line.startswith("#"):
            assert current is None
            current = line[1:]
            assert current not in sections
            sections[current] = []
        else:
            assert current
            sections[current].append(line)
    assert current is None
    return sections


def pulse(s):
    m, b, t = map(int, s.split(","))
    assert m >= 1 and 1 <= b <= 4 and 0 <= t < 48
    return ((m - 1) * 192 + (b - 1) * 48 + t) * 5


def inspect_2dx(path, *, require_audible=True):
    b = path.read_bytes()
    assert struct.unpack_from("<II", b, 16) == (76, 1)
    assert struct.unpack_from("<I", b, 72)[0] == 76
    magic, head, length = struct.unpack_from("<4sII", b, 76)
    assert magic == b"2DX9" and head == 24 and length + 100 == len(b)
    w = b[100:]
    assert w[:4] == b"RIFF" and w[8:12] == b"WAVE"
    assert struct.unpack_from("<I", w, 4)[0] + 8 == len(w)
    chunks, cursor = {}, 12
    while cursor < len(w):
        tag, length = struct.unpack_from("<4sI", w, cursor)
        chunks[tag] = w[cursor + 8:cursor + 8 + length]
        cursor += 8 + length + length % 2
    assert cursor == len(w)
    fmt = chunks[b"fmt "]
    code, channels, rate, byte_rate, block, bits = struct.unpack_from("<HHIIHH", fmt)
    assert (code, channels, rate, byte_rate, block, bits) == (2, 2, 44100, 46269, 256, 4)
    assert struct.unpack_from("<H", fmt, 18)[0] == 244
    assert len(chunks[b"data"]) % block == 0
    declared_frames = struct.unpack("<I", chunks[b"fact"])[0]
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", "pipe:0",
               "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1"]
    r = subprocess.run(command, input=w, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert r.returncode == 0, r.stderr
    decoded = np.frombuffer(r.stdout, dtype="<f4").reshape(-1, 2)
    assert np.isfinite(decoded).all()
    assert abs(len(decoded) - declared_frames) < 244
    if require_audible:
        assert np.max(np.abs(decoded)) > 0.01
    return {"codec": "MS-ADPCM", "channels": channels, "sample_rate": rate,
            "block_size": block, "samples_per_block": 244,
            "seconds": declared_frames / rate, "decoded_seconds": len(decoded) / rate,
            "decoder_errors": r.stderr.decode("utf-8", errors="replace")}


def main():
    source = next(ROOT.glob("Latent*/latent/mxm.kson"))
    d = json.loads(source.read_text("utf-8"))
    out = ROOT / "converted/0035_shera"
    s = read_vox(out / "0035_shera_5m.vox")
    original = read_vox(ROOT / "0035_shera/0035_shera_5m.vox")
    assert set(s) == set(original)
    assert s["FORMAT VERSION"] == ["10"]
    assert s["BPM INFO"] == ["001,01,00\t201.0000\t4"]
    buttons = {}
    for kind, ids in (("bt", [3, 4, 5, 6]), ("fx", [2, 7])):
        for lane, track_id in enumerate(ids):
            expected = [tuple([note, 0]) if isinstance(note, int) else tuple(note)
                        for note in d["note"][kind][lane]]
            actual = []
            for line in s[f"TRACK{track_id}"]:
                t, length, effect = line.split()
                length, effect = int(length), int(effect)
                assert length >= 0
                assert effect == 0 if kind == "bt" or length == 0 else 0 <= effect <= 13
                actual.append((pulse(t), length * 5))
            assert actual == expected, (kind, lane)
            buttons[f"{kind}_{lane}"] = {"notes": len(actual), "timing_exact": True}
    laser = {}
    for lane, track_id in enumerate([1, 8]):
        groups, current = [], None
        last = -1
        for line in s[f"TRACK{track_id}"]:
            t, pos, flag, impact, fil, width, unused = line.split()
            y, pos, flag, width = pulse(t), int(pos), int(flag), int(width)
            assert 0 <= pos <= 127 and width in (1, 2)
            assert y >= last
            last = y
            if flag == 1:
                assert current is None
                current = []
            assert current is not None
            current.append((y, pos, width))
            if flag == 2:
                groups.append(current)
                current = None
        assert current is None
        expected_groups = d["note"]["laser"][lane]
        assert len(groups) == len(expected_groups)
        slam_count, original_points = 0, 0
        for actual, expected in zip(groups, expected_groups):
            start, points = expected[:2]
            width = expected[2] if len(expected) > 2 else 1
            assert actual[0][0] == start and actual[-1][0] == start + points[-1][0]
            for ry, value, *rest in points:
                values = value if isinstance(value, list) else [value]
                expected_positions = [int(v * 127 + 0.5) for v in values]
                actual_positions = [pos for y, pos, w in actual if y == start + ry]
                # Equal-valued graph pairs are not slams.
                if len(expected_positions) == 2 and expected_positions[0] == expected_positions[1]:
                    expected_positions = expected_positions[:1]
                assert actual_positions == expected_positions, (lane, start, ry)
                original_points += len(expected_positions)
            assert all(w == width for _, _, w in actual)
            for a, b in zip(actual, actual[1:]):
                if a[0] == b[0] and a[1] != b[1]:
                    slam_count += 1
        laser[str(lane)] = {"sections": len(groups), "slams": slam_count,
                            "original_anchor_values_preserved": original_points}
    assert sum(v["slams"] for v in laser.values()) == 245
    audio = {p.name: inspect_2dx(p) for p in out.glob("*.2dx")}
    images = {}
    for suffix, size in (("", 300), ("_b", 676), ("_s", 108)):
        p = out / f"jk_0035_1{suffix}.png"
        with Image.open(p) as image:
            image.load()
            assert image.size == (size, size) and image.format == "PNG"
            images[p.name] = list(image.size)
    source_files = [*list((ROOT / "0035_shera").iterdir()),
                    *list(source.parent.iterdir()), ROOT / "soundvoltex.dll"]
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in source_files if p.is_file()}
    report = {"result": "PASS: static and decode checks; game runtime untested",
              "same_vox_section_names_as_reference": True, "button_tracks": buttons,
              "laser_tracks": laser, "audio": audio, "images": images,
              "original_file_hashes": hashes,
              "runtime_tested": False, "database_available": False}
    (ROOT / "converted/validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "original_file_hashes"}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
