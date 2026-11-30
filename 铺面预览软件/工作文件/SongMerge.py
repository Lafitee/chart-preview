"""Group source charts by exact main-audio content and preserve all charts."""
from copy import deepcopy
import hashlib
from itertools import combinations
import json
from pathlib import Path

from ModTarget import song_key
from SongAssets import AUDIO_TYPES, SongAudio, named_file

SLOTS = ("1n", "2a", "3e", "4i", "5m")
MANIFEST = "歌曲识别.json"


def file_hash(path, cache):
    path = Path(path).resolve()
    if path not in cache:
        with path.open("rb") as stream:
            cache[path] = hashlib.file_digest(stream, "sha256").hexdigest()
    return cache[path]


def chart_signature(chart, audio_hash, cache):
    data = deepcopy(chart["data"])
    # Resource spelling and artwork do not turn the same authored chart into
    # another difficulty. Timing, offsets, volume, camera and FX remain hashed.
    meta = data.get("meta", {})
    for key in ("title", "title_translit", "artist", "artist_translit", "jacket_filename", "jacket_author"):
        meta.pop(key, None)
    bgm = data.get("audio", {}).get("bgm", {})
    bgm.pop("filename", None)
    bgm.pop("preview", None)
    bgm.pop("preview_filename", None)
    resources = []
    sound = chart["data"].get("audio", {}).get("key_sound", {})
    for lane, event in (("fx", "chip_event"), ("laser", "slam_event")):
        for name in sound.get(lane, {}).get(event, {}):
            path = named_file(chart["source"], name, chart["root"], AUDIO_TYPES)
            resources.append((name, file_hash(path, cache) if path else "missing"))
    value = {"chart": data, "main_audio_sha256": audio_hash, "samples": sorted(resources)}
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def assign_slots(charts):
    charts = sorted(charts, key=lambda c: (float(c["meta"].get("level", 0)), SLOTS.index(c["original_slot"]),
                                           str(c["meta"].get("chart_author", "")).casefold(), c.get("signature", ""), str(c["source"]).casefold()))
    preferred = [SLOTS.index(c["original_slot"]) for c in charts]
    if len(set(preferred)) == len(preferred):
        return charts  # Preserve a source song's already distinct native slots.
    indices = min(combinations(range(5), len(charts)), key=lambda seq: (sum(abs(a - b) for a, b in zip(seq, preferred)), -sum(seq), seq))
    for chart, index in zip(charts, indices):
        chart["slot"] = SLOTS[index]
        if chart["slot"] == "4i" and chart["original_slot"] != "4i": chart["inf"] = 2
    return charts


def prepare_songs(songs, default_root, reader):
    cache, buckets, source_files, source_cache = {}, {}, {}, {}
    input_charts = 0
    for request in songs:
        root = Path(request.get("root") or default_root).resolve(strict=True)
        # The reader checks every source against its own declared scan root.
        charts = reader(request, root, allow_collisions=True)
        assets_by_root = {}
        for chart in charts:
            input_charts += 1
            key = (chart["root"], chart["source"])
            if key in source_cache:
                chart = dict(source_cache[key])
            else:
                chart["original_slot"] = chart["slot"]
                chart["source_sha256"] = chart.get("source_sha256") or file_hash(chart["source"], cache)
                cache[chart["source"]] = chart["source_sha256"]
                source_files[chart["source"]] = chart["source_sha256"]
                name = chart["data"].get("audio", {}).get("bgm", {}).get("filename")
                path = named_file(chart["source"], name, chart["root"], AUDIO_TYPES)
                notes = set()
                if path is None:
                    # Keep the existing media-repair rules when a reference is
                    # missing. Only infer identity after choosing an actual file.
                    own_root = chart["root"]
                    if own_root not in assets_by_root:
                        assets_by_root[own_root] = SongAudio(own_root, [c for c in charts if c["root"] == own_root])
                    path, _ = assets_by_root[own_root].main(chart["source"], name, notes, chart.get("minimum_samples", 0))
                audio_hash = file_hash(path, cache)
                source_files[path] = audio_hash
                chart.update(audio_path=path, audio_sha256=audio_hash, preparation_warnings=sorted(notes))
                chart["signature"] = chart_signature(chart, audio_hash, cache)
                source_cache[key] = dict(chart)
            title = request.get("base_title") or request["title"]
            bucket_key = (*song_key(title, request["artist"]), chart["audio_sha256"])
            if bucket_key not in buckets:
                buckets[bucket_key] = {"title": title, "artist": request["artist"], "root": str(root),
                                       "jacket": request.get("jacket"), "charts": []}
            buckets[bucket_key]["charts"].append(chart)
    prepared, removed = [], 0
    for bucket in buckets.values():
        unique = {}
        for chart in bucket["charts"]:
            if chart["signature"] in unique:
                removed += 1
            else:
                unique[chart["signature"]] = chart
        ordered = sorted(unique.values(), key=lambda c: (float(c["meta"].get("level", 0)), SLOTS.index(c["original_slot"]),
                                                         str(c["meta"].get("chart_author", "")).casefold(), c["signature"]))
        count = (len(ordered) + 4) // 5
        for i in range(count):
            charts = assign_slots(ordered[i * 5:i * 5 + 5])
            group = {key: value for key, value in bucket.items() if key != "charts"}
            group.update(base_title=bucket["title"], audio_sha256=charts[0]["audio_sha256"],
                         chart_signatures=[c["signature"] for c in charts], group_index=i + 1, group_count=count,
                         _charts=charts)
            if count > 1: group["title"] += f" [CHART {i + 1}/{count}]"
            prepared.append(group)
    source_files.update(cache)
    evidence = {"files": sorted((str(p), value) for p, value in source_files.items()),
                "groups": [(g["title"], g["artist"], g["audio_sha256"], g["chart_signatures"]) for g in prepared]}
    token = hashlib.sha256(json.dumps(evidence, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    summary = f"音频内容识别：{len(songs)} 个来源 → {len(prepared)} 首 / {sum(len(g['_charts']) for g in prepared)} 张铺面"
    if removed: summary += f" · 去除 {removed} 张完全相同的铺面副本"
    return prepared, token, source_files, summary


def check_merge_token(request, token):
    if request.get("merge_token") and request["merge_token"] != token:
        raise ValueError("源铺面或主音频已变化，歌曲合并结果可能不同，请重新扫描后确认编号")


def ensure_sources_unchanged(files):
    cache = {}
    for path, expected in files.items():
        if file_hash(path, cache) != expected:
            raise ValueError(f"转铺期间源文件已变化，未发布结果，请重新扫描：{path}")


def manifest(request):
    return {"version": 1, "title": request.get("base_title", request["title"]), "artist": request["artist"],
            "audio_sha256": request["audio_sha256"], "chart_signatures": request["chart_signatures"]}


def duplicate_note(state, songs):
    unknown = 0
    for song in songs:
        names = state.songs.get(song_key(song["title"], song["artist"]), set()) | state.songs.get(song_key(song.get("base_title", song["title"]), song["artist"]), set())
        if any(i not in state.audio_records for i in names): unknown += 1
    return f" · {unknown} 个同名旧记录无音频指纹，将独立新增" if unknown else ""
