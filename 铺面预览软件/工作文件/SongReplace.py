"""Plan replacements using recorded audio/chart identity, without losing charts."""
from copy import deepcopy
import hashlib
from pathlib import Path
import re

from ModTarget import DB_PATHS, MAX_SONG_ID, check_directory, exists, read_database, song_key
from SongIds import SongIdConflict
from SongMerge import assign_slots


def replacement_songs(state, songs, matches):
    jobs = []
    for song_id in sorted({i for match in matches for i in match["ids"]}):
        if not 1 <= song_id <= MAX_SONG_ID:
            raise ValueError(f"旧歌曲编号 {song_id} 超出兼容范围，请先迁移编号。")
        record = state.audio_records.get(song_id)
        if not record or not record["chart_signatures"]:
            raise ValueError(f"编号 {song_id} 缺少可靠的歌曲识别记录，不能自动替换。")
        family = [song for song in songs if song["audio_sha256"] == record["audio_sha256"] and
                  song_key(song.get("base_title", song["title"]), song["artist"]) ==
                  song_key(record.get("title", ""), record.get("artist", ""))]
        available = {chart["signature"]: chart for song in family for chart in song["_charts"]}
        missing = set(record["chart_signatures"]) - available.keys()
        if missing:
            raise ValueError(f"编号 {song_id} 还有 {len(missing)} 张旧铺面未包含在本次选择中；请勾选该曲全部来源和难度后再替换，以免丢失铺面。")
        entries = [entry for entry in state.database.document.findall("music") if int(entry.get("id")) == song_id]
        if len(entries) != 1:
            raise ValueError(f"编号 {song_id} 的数据库登记不唯一，不能自动替换。")
        # Rebuild each existing group separately. A selection can span several
        # groups or several old copies, each of which keeps its existing ID.
        charts = [deepcopy(available[sig]) for sig in record["chart_signatures"]]
        for chart in charts:
            chart["slot"] = chart["original_slot"]
        charts = assign_slots(charts)
        if len(charts) > 5 or len({c["slot"] for c in charts}) != len(charts):
            raise ValueError(f"编号 {song_id} 的旧难度分组无效，不能自动替换。")
        old_title = entries[0].findtext("info/title_name")
        exact = next((s for s in family if set(s["chart_signatures"]) == set(record["chart_signatures"])), None)
        source = exact or family[0]
        jobs.append((song_id, {**source, "title": source["title"] if exact else old_title or source["title"],
                              "chart_signatures": [c["signature"] for c in charts], "_charts": charts}))
    return jobs


def replacement_paths(state, ids):
    """Only standard, identity-verified export folders and this ID's jackets."""
    paths = []
    databases = [read_database(state.path / rel, (state.path / rel).read_bytes())
                 for rel in DB_PATHS if exists(state.path / rel)]
    music = state.path / "music"
    folders = check_directory(music) if ids else []
    for song_id in ids:
        rows = [[e for e in db.document.findall("music") if e.get("id", "").isdigit() and int(e.get("id")) == song_id]
                for db in databases]
        entries = [r[0] for r in rows if len(r) == 1]
        names = {e.findtext("info/ascii", "").casefold() for e in entries}
        if any(len(r) > 1 for r in rows) or not entries or len(names) != 1 or not next(iter(names)):
            raise ValueError(f"编号 {song_id} 在目标数据库中有冲突的资源名称，不能自动替换。")
        candidates = [p for p in folders if re.match(rf"^0*{song_id}_", p.name, re.I)]
        if len(candidates) != 1 or candidates[0].name.split("_", 1)[1].casefold() not in names:
            raise ValueError(f"编号 {song_id} 的旧歌曲资源不唯一或与数据库不符，不能自动替换。")
        folder = candidates[0]
        check_directory(folder)
        if not (folder / "歌曲识别.json").is_file():
            raise ValueError(f"编号 {song_id} 缺少歌曲识别文件，不能自动替换。")
        for item in checked_files(folder):
            if item.suffix.casefold() in {".ksh", ".kson"} or (item.suffix.casefold() in {".vox", ".2dx"} and not re.match(rf"^0*{song_id}_", item.name, re.I)):
                raise ValueError(f"旧资源目录中含有其他歌曲铺面或音频，请先整理：{item}")
        paths.append(folder.relative_to(state.path))
    graphics = state.path / "graphics"
    if exists(graphics):
        for atlas in check_directory(graphics):
            if re.fullmatch(r"s_jacket\d+_ifs", atlas.name, re.I):
                for path in check_directory(atlas):
                    match = re.match(r"^jk_(\d+)_", path.name, re.I)
                    if match and int(match[1]) in ids:
                        if path.is_symlink() or path.is_junction() or not path.is_file():
                            raise ValueError(f"旧曲绘资源不可用：{path}")
                        paths.append(path.relative_to(state.path))
    return sorted(paths, key=lambda p: p.as_posix().casefold())


def checked_files(root):
    for child in sorted(check_directory(root), key=lambda p: p.name.casefold()):
        if child.is_symlink() or child.is_junction():
            raise ValueError(f"旧资源包含链接，不能自动替换：{child}")
        if child.is_dir():
            yield from checked_files(child)
        elif child.is_file():
            yield child
        else:
            raise ValueError(f"旧资源不可用：{child}")


def replacement_snapshot(state, ids):
    paths = replacement_paths(state, ids)
    digest = hashlib.sha256()
    for relative in paths:
        path = state.path / relative
        digest.update(relative.as_posix().encode("utf-8") + b"\0")
        for item in checked_files(path) if path.is_dir() else [path]:
            stat = item.stat()
            digest.update(item.relative_to(state.path).as_posix().encode("utf-8") + b"\0")
            digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    return paths, digest.hexdigest()


def check_replacement_ids(state, registry, ids):
    conflicts = []
    for row in registry.records:
        if row["id"] not in ids:
            continue
        outside = [p for p in row["source"].splitlines() if not Path(p).is_absolute() or not Path(p).resolve().is_relative_to(state.path)]
        if outside:
            conflicts.append({**row, "source": "\n".join(outside)})
    if conflicts:
        raise SongIdConflict(conflicts)


def replacement_plan(state, songs, matches, registry):
    if not matches:
        return {"replace_count": 0, "replace_ids": [], "replace_token": "", "replace_error": ""}
    try:
        jobs = replacement_songs(state, songs, matches)
        ids = [song_id for song_id, _ in jobs]
        check_replacement_ids(state, registry, ids)
        _, token = replacement_snapshot(state, ids)
        return {"replace_count": len(ids), "replace_ids": ids, "replace_token": token, "replace_error": ""}
    except (ValueError, OSError) as error:
        return {"replace_count": 0, "replace_ids": [], "replace_token": "", "replace_error": str(error)}
