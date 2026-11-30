"""Plan, apply and undo physical library changes. Never modifies files during planning."""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback
from uuid import uuid4
from xml.etree import ElementTree as ET

from ModTarget import (DB_PATHS, DEFAULT_SONG_ID, MAX_SONG_ID, MAX_NATIVE_PATH_BYTES, Database, encode_database,
                       game_roots_for, native_reservations, read_database)

COMPONENT_DIRECTORY = Path(__file__).resolve().parent
HERE = Path(os.environ.get("CHART_PREVIEW_DATA_DIR", str(COMPONENT_DIRECTORY))).resolve()
HISTORY = HERE / "曲库管理记录"
SETTINGS = HERE / "歌曲扫描路径.json"
PROTECTED = Path(r"C:\aaa1\game\sdvx hdd\contents")
IGNORED = {"曲库管理记录", ".chart-manager-trash"}
TEXT_TYPES = {".xml", ".json", ".vox", ".ksh", ".kson"}
AUDIO_TYPES = {".wav", ".ogg", ".mp3", ".flac", ".opus", ".m4a", ".aac", ".aif", ".aiff"}
MEDIA_TYPES = AUDIO_TYPES | {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".tga", ".2dx", ".mp4", ".avi", ".wmv", ".mkv", ".webm"}
VOX_NAME = re.compile(r"^(\d+)_(.+)_([1-6][naeimu])\.vox$", re.I)


def managed_name(name):
    return name in IGNORED or name.startswith(".chart-manager-")


def path_key(path):
    return str(Path(path).absolute()).rstrip("\\/").casefold()


def same(a, b):
    return path_key(a) == path_key(b)


def under(path, root):
    return Path(path).is_relative_to(Path(root))


def checked(path, *, exists=True):
    original = Path(path).absolute()
    for part in (original, *original.parents):
        if part.is_symlink() or part.is_junction():
            raise ValueError(f"链接目录不能直接管理，请添加实际文件夹路径：{part}")
    resolved = original.resolve(strict=exists)
    if same(resolved, PROTECTED) or under(resolved, PROTECTED):
        raise ValueError("原版游戏 contents 文件夹已设为只读，不能在此管理文件。")
    for ancestor in (resolved, *resolved.parents):
        if ancestor.name.casefold() == "contents" and (ancestor / "data_mods").is_dir() and not under(resolved, ancestor / "data_mods"):
            raise ValueError("游戏本体文件保持只读，请选择 data_mods 下的具体 Mod 文件夹。")
    if resolved == Path(resolved.anchor):
        raise ValueError("不能把整个磁盘作为管理对象。")
    return resolved


def scope(path, paths, *, exists=True, whole=False):
    resolved = checked(path, exists=exists)
    allowed = []
    for item in paths:
        if item.get("Enabled", True) and Path(item["Path"]).is_dir():
            try:
                allowed.append(checked(item["Path"]))
            except ValueError:
                continue
    if not any(under(resolved, root) for root in allowed):
        raise ValueError(f"操作对象不在已启用扫描路径内，请添加完整歌曲包或 Mod 文件夹：{resolved}")
    if whole and (same(resolved, HERE) or under(HERE, resolved)):
        raise ValueError("这个分类包含预览软件本身，不能整体删除、改名或移动。请选择歌曲包的实际文件夹。")
    return resolved


def files(root):
    root = checked(root)
    for parent, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not managed_name(d))
        for name in dirs:
            checked(Path(parent) / name)
        for name in sorted(names):
            if managed_name(name):
                continue
            path = checked(Path(parent) / name)
            if path.is_file():
                yield path


def digest(path):
    path = Path(path)
    if not path.exists():
        return None
    checked(path)
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    result = hashlib.sha256()
    for item in files(path):
        stat = item.stat()
        data = hashlib.sha256(item.read_bytes()).hexdigest() if item.suffix.lower() in TEXT_TYPES else f"{stat.st_size}:{stat.st_mtime_ns}"
        result.update((item.relative_to(path).as_posix() + "\0" + data + "\n").encode("utf-8"))
    return result.hexdigest()


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")


def atomic_write(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def encode_db(db, changes=None):
    return encode_database(db, changes)


def read_dbs(root):
    result = {}
    for relative in DB_PATHS:
        path = root / relative
        if path.exists():
            checked(path)
            result[path] = read_database(path, path.read_bytes())
    return result


def song_ids(root, databases=None):
    ids = set()
    for db in (databases if databases is not None else read_dbs(root)).values():
        for entry in db.document.findall("music"):
            if not entry.get("id", "").isdigit():
                raise ValueError(f"数据库有无效歌曲编号：{root}")
            ids.add(int(entry.get("id")))
    for path in files(root):
        match = VOX_NAME.match(path.name) or re.match(r"^jk_(\d+)_", path.name, re.I)
        if match:
            ids.add(int(match[1]))
    return ids


def normalize_paths(paths):
    seen, result = set(), []
    for item in paths:
        path = str(Path(item["Path"]).resolve())
        kind = "mod" if item["Kind"] == "mod" else "ksm"
        key = kind + "\0" + path_key(path)
        if key not in seen:
            seen.add(key)
            result.append({"Path": path, "Kind": kind, "Enabled": item.get("Enabled", True)})
    return result


def valid_folder_name(text):
    text = text.strip()
    if not text or text in {".", ".."} or re.search(r'[<>:"/\\|?*\x00-\x1f]', text) or text.endswith((".", " ")):
        raise ValueError("文件夹名称不能为空，且不能包含路径分隔符或 Windows 特殊字符。")
    if text.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *{f"COM{i}" for i in range(1, 10)}, *{f"LPT{i}" for i in range(1, 10)}}:
        raise ValueError("这个名称是 Windows 保留名称，请换一个名称。")
    return text


def unique_folder(parent, name, reserved):
    name = valid_folder_name(name)
    candidate = parent / name
    index = 2
    while candidate.exists() or path_key(candidate) in reserved:
        candidate = parent / f"{name}_{index}"
        index += 1
    reserved.add(path_key(candidate))
    return candidate


def same_volume(source, target):
    return Path(source).drive.casefold() == Path(target).drive.casefold()


@dataclass
class Plan:
    request: dict
    operation_id: str
    title: str = ""
    details: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    moves: list = field(default_factory=list)
    builds: list = field(default_factory=list)
    writes: dict = field(default_factory=dict)
    watched: set = field(default_factory=set)
    reserved: set = field(default_factory=set)
    mappings: list = field(default_factory=list)
    selected_chart: str | None = None
    paths: list = field(default_factory=list)

    def watch(self, path):
        self.watched.add(Path(path))

    def move(self, source, destination):
        source, destination = checked(source), checked(destination, exists=False)
        if destination.exists():
            raise FileExistsError(f"目标已存在，不会覆盖：{destination}")
        if source.is_dir() and under(destination, source):
            raise ValueError("不能把文件夹移动到自身内部。")
        if any(same(source, old[0]) or under(source, old[0]) or under(old[0], source) for old in self.moves):
            raise ValueError(f"操作中存在重复或互相包含的移动对象：{source}")
        self.moves.append((source, destination))
        self.watch(source)
        self.watch(destination)

    def trash(self, source):
        source = checked(source)
        base = HISTORY / self.operation_id / "回收文件" if source.drive.lower() == HERE.drive.lower() else source.parent / ".chart-manager-trash" / self.operation_id
        destination = base / f"{len(self.moves):04d}_{source.name}"
        self.move(source, destination)

    def write(self, path, data):
        path = checked(path, exists=False)
        self.writes[path] = data
        self.watch(path)

    def response(self):
        state = {str(path): digest(path) for path in sorted(self.watched)}
        signature = {"request": self.request, "state": state, "moves": [(str(a), str(b)) for a, b in self.moves],
                     "builds": self.builds, "writes": {str(p): hashlib.sha256(v).hexdigest() for p, v in self.writes.items()}}
        signature["request"] = {k: v for k, v in self.request.items() if k not in {"action", "token", "operation_id"}}
        token = hashlib.sha256(json_bytes(signature)).hexdigest()
        return {"operation_id": self.operation_id, "token": token, "title": self.title, "details": self.details,
                "warnings": self.warnings, "mappings": self.mappings, "paths": self.paths,
                "selected_chart": self.selected_chart, "message": self.title + "完成"}


def rewrite_registry(plan, source, target=None, *, folded=False):
    new = []
    for item in plan.paths:
        path = Path(item["Path"])
        if under(path, source):
            if target is None or (folded and item["Kind"] != "mod"):
                continue
            item = {**item, "Path": str(target / path.relative_to(source))}
        new.append(item)
    plan.paths = normalize_paths(new)


def chart_json(path, cache):
    if path not in cache:
        if path.suffix.lower() == ".kson":
            cache[path] = json.loads(path.read_text("utf-8-sig"))
        elif path.suffix.lower() == ".ksh":
            result = subprocess.run([str(COMPONENT_DIRECTORY / "ksh2kson.exe")], input=path.read_bytes(), capture_output=True, timeout=30,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise ValueError(f"KSH 文件无法解析，未改动任何歌曲：{path}")
            cache[path] = json.loads(result.stdout.decode("utf-8-sig"))
    return cache[path]


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)


def resolve_resource(chart, reference, root):
    if not reference or len(reference) > 1024 or "\n" in reference or "\0" in reference:
        return None
    try:
        relative = Path(reference.replace("\\", "/"))
        candidates = [relative] if relative.is_absolute() else [folder / relative for folder in (chart.parent, *chart.parent.parents) if under(folder, root)]
        for candidate in candidates:
            variants = [candidate] if candidate.suffix else [candidate.with_suffix(ext) for ext in sorted(MEDIA_TYPES)]
            for variant in variants:
                if variant.is_file():
                    resolved = checked(variant)
                    if not under(resolved, root):
                        raise ValueError(f"资源引用在扫描路径外，请先添加共同上级路径：{chart} → {reference}")
                    return resolved
    except (OSError, ValueError) as error:
        if isinstance(error, ValueError):
            raise
    return None


def ksm_references(chart, root, cache):
    data = chart_json(chart, cache)
    references = {}
    candidates = [data.get("meta", {}).get("jacket_filename", "")]
    for key in ("audio", "audio_effect", "bg"):
        candidates.extend(strings(data.get(key, {})))
    for text in candidates:
        if any(text.lower().endswith(ext) for ext in MEDIA_TYPES) or text == data.get("meta", {}).get("jacket_filename"):
            found = resolve_resource(chart, text, root)
            if found:
                references[text] = found
    return references


def raw_charts(song):
    result = set()
    for name in song["charts"]:
        chart = checked(name)
        result.add(chart)
        if chart.suffix.lower() in {".kson", ".ksh"}:
            for sibling in chart.parent.iterdir():
                if sibling.stem.casefold() == chart.stem.casefold() and sibling.suffix.lower() in {".ksh", ".kson"}:
                    result.add(checked(sibling))
    return result


def add_ksm_song(plan, song, destination, delete=False):
    root = scope(song["collection"], plan.paths)
    charts = raw_charts(song)
    if any(not under(path, root) for path in charts):
        raise ValueError("歌曲铺面不在其分类文件夹内。")
    unit = Path(os.path.commonpath([str(path.parent) for path in charts]))
    plan.details += [f"源 KSM 分类：{root}", f"歌曲文件位置：{unit}"]
    own_files = set(charts)
    refs, cache = {}, {}
    for chart in charts:
        refs[chart] = ksm_references(chart, root, cache)
        own_files.update(refs[chart].values())
    jacket = song.get("jacket")
    if jacket and Path(jacket).is_file() and under(Path(jacket).resolve(), root):
        own_files.add(checked(jacket))
    audio = [p for p in unit.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_TYPES]
    if len(audio) == 1:
        own_files.add(checked(audio[0]))
    others = [p for p in files(root) if p.suffix.lower() in {".ksh", ".kson"} and p not in charts]
    shared = set()
    for other in others:
        shared.update(ksm_references(other, root, cache).values())
    for other in plan.request.get("songs", []):
        if other.get("jacket") and not set(other["charts"]) & {str(p) for p in charts}:
            shared.add(Path(other["jacket"]).resolve())
    private = not any(under(p, unit) for p in others) and not any(under(p, unit) for p in shared)
    private = private and not any(p.suffix.lower() == ".vox" for p in files(unit))
    scope(unit, plan.paths, whole=private)
    removable = {p for p in own_files if p not in shared}
    if shared & own_files:
        plan.details.append(f"保留其他歌曲共用的 {len(shared & own_files)} 个资源文件。")
    if delete:
        count = sum(1 for _ in files(unit)) + sum(not under(p, unit) for p in removable) if private else len(removable)
        plan.details.append(f"将移入管理回收区：{count} 个文件；其他歌曲使用的资源会保留。")
        if private:
            plan.trash(unit)
            for path in sorted(removable):
                if not under(path, unit):
                    plan.trash(path)
            if same(unit, root):
                rewrite_registry(plan, root)
        else:
            for path in sorted(removable):
                plan.trash(path)
        plan.details.append(f"删除歌曲「{song['title']}」的所有 KSH/KSON 难度；原文件移入管理回收区。")
        return
    name = unit.name if private else re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", song["title"]).strip(" .") or "song"
    target = unique_folder(destination, name, plan.reserved)
    copied = set(files(unit)) if private else own_files.copy()
    copied.update(own_files)
    mapping = {}
    for path in copied:
        if under(path, unit):
            mapping[path] = target / path.relative_to(unit)
        else:
            unique = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:10]
            mapping[path] = target / ".assets" / (unique + "_" + path.name)
    rewrites, jackets = {}, {}
    for chart, references in refs.items():
        changes = {}
        for text, resource in references.items():
            moved_chart = mapping[chart]
            moved_resource = mapping[resource]
            if resolve_resource(chart, text, root) == resource:
                new_ref = os.path.relpath(moved_resource, moved_chart.parent).replace("\\", "/")
                changes[text] = new_ref
        rewrites[str(mapping[chart].relative_to(target))] = changes
        chart_jacket = song.get("chart_jackets", {}).get(str(chart)) or jacket
        declared = chart_json(chart, cache).get("meta", {}).get("jacket_filename")
        if chart_jacket and Path(chart_jacket).resolve() in mapping and not resolve_resource(chart, declared, root):
            jackets[str(mapping[chart].relative_to(target))] = os.path.relpath(mapping[Path(chart_jacket).resolve()], mapping[chart].parent).replace("\\", "/")
    plan.builds.append({"target": str(target), "files": [[str(p), str(q.relative_to(target))] for p, q in sorted(mapping.items())], "rewrites": rewrites, "jackets": jackets, "audio_headers": False})
    for path in copied:
        plan.watch(path)
    plan.watch(target)
    if private:
        plan.trash(unit)
        for path in sorted(removable):
            if not under(path, unit):
                plan.trash(path)
        if same(unit, root):
            rewrite_registry(plan, root)
    else:
        for path in sorted(removable):
            plan.trash(path)
    current = Path(plan.request.get("current_chart") or sorted(charts)[0])
    plan.selected_chart = str(mapping.get(current, mapping[sorted(charts)[0]]))
    plan.details.append(f"移动「{song['title']}」的全部难度、音频和曲绘到：{target}")
    plan.details.append("同步修正 KSH/KSON 内的相对资源路径。")


def move_ksm_collection(plan, source, target):
    if target.exists():
        raise FileExistsError(f"目标文件夹已存在，不会覆盖：{target}")
    source_files = list(files(source))
    cache, rewrites = {}, {}
    for chart in source_files:
        if chart.suffix.lower() not in {".ksh", ".kson"}:
            continue
        references = ksm_references(chart, source, cache)
        changes = {text: os.path.relpath(target / resource.relative_to(source), (target / chart.relative_to(source)).parent).replace("\\", "/")
                   for text, resource in references.items() if Path(text.replace("\\", "/")).is_absolute()}
        if changes:
            rewrites[str(chart.relative_to(source))] = changes
    if rewrites or not same_volume(source, target):
        plan.builds.append({"target": str(target), "files": [[str(path), str(path.relative_to(source))] for path in source_files],
                            "rewrites": rewrites, "audio_headers": False})
        plan.watch(source)
        plan.watch(target)
        plan.trash(source)
        if rewrites:
            plan.details.append(f"同步将 {len(rewrites)} 份铺面中的绝对资源路径改为包内相对路径。")
    else:
        plan.move(source, target)


def vox_entries(song, databases, require=True):
    pairs = {}
    for name in song["charts"]:
        path = checked(name)
        match = VOX_NAME.match(path.name)
        if not match:
            raise ValueError(f"无法识别 VOX 资源编号：{path.name}")
        key = (int(match[1]), match[2])
        pairs.setdefault(key, set()).add(path.parent)
    result = []
    for (song_id, ascii_name), directories in pairs.items():
        found = []
        for db in databases.values():
            for entry in db.document.findall("music"):
                if int(entry.get("id", "-1")) == song_id:
                    if (entry.findtext("info/ascii") or "").casefold() != ascii_name.casefold():
                        raise ValueError(f"源数据库编号 {song_id} 对应多个资源名，需要先修正这个冲突。")
                    found.append(entry)
        if require and not found:
            raise ValueError(f"没有找到歌曲 {song_id} 的数据库登记，无法保证移动后游戏可读取。请添加完整 Mod 文件夹。")
        result.append((song_id, ascii_name, directories, found[0] if found else None))
    return result


def thumbnail_files(root, song_id):
    graphics = root / "graphics"
    if graphics.is_dir():
        for path in files(graphics):
            if re.match(rf"^jk_0*{song_id}_", path.name, re.I):
                yield path


def vox_rename(name, old_id, ascii_name, new_id):
    name = re.sub(rf"^0*{old_id}_{re.escape(ascii_name)}(?=[_.])", f"{new_id:04d}_{ascii_name}", name, flags=re.I)
    return re.sub(rf"^jk_0*{old_id}_", f"jk_{new_id:04d}_", name, flags=re.I)


def add_vox_songs(plan, songs, source, destination, delete=False):
    plan.details.append(f"源 Mod 分类：{source}")
    source_dbs = read_dbs(source)
    destination_dbs = {} if delete else read_dbs(destination)
    identities = [identity for song in songs for identity in vox_entries(song, source_dbs, not delete)]
    selected_ids = {identity[0] for identity in identities}
    occupied = set() if delete else song_ids(destination, destination_dbs)
    native_games = () if delete else game_roots_for(destination)
    if native_games:
        reserved, _ = native_reservations(native_games, [source, destination])
        occupied.update(reserved)
    for collection in plan.request.get("mod_collections", []):
        collection = Path(collection).resolve()
        if same(collection, source) or (not delete and same(collection, destination)) or not collection.is_dir():
            continue
        try:
            checked(collection)
            read_only = False
        except ValueError:
            read_only = True
        if read_only:
            for relative in DB_PATHS:
                database_path = collection / relative
                if database_path.is_file():
                    db = read_database(database_path, database_path.read_bytes())
                    occupied.update(int(entry.get("id")) for entry in db.document.findall("music") if entry.get("id", "").isdigit())
        else:
            occupied.update(song_ids(collection))
    occupied.update(song_ids(source, source_dbs) - selected_ids)
    if not delete and not destination_dbs:
        if any(p.is_dir() and read_dbs(p) for p in destination.iterdir() if not managed_name(p.name)):
            raise ValueError("目标是多个 Mod 的上层目录，请选择一个具体 Mod 文件夹或空文件夹。")
        destination_dbs[destination / DB_PATHS[0]] = Database(ET.Element("mdb"), "cp932", "shift-jis")
    if not delete:
        if any(p.is_file() and p.suffix.lower() == ".vox" for p in destination.iterdir()):
            raise ValueError("目标是单曲导出包，请选择标准 Mod 或空文件夹；单曲导出包可以作为移动来源。")
        if not any(path.parent == destination / "others" for path in destination_dbs):
            primary_copy = deepcopy(next(iter(destination_dbs.values())))
            destination_dbs = {destination / DB_PATHS[0]: primary_copy, **destination_dbs}
    primary = next(iter(destination_dbs.values()), None)
    all_charts = {checked(name) for song in songs for name in song["charts"]}
    remove_files = set()
    remove_folders = set()
    for old_id, ascii_name, directories, entry in identities:
        plan.details.append(f"歌曲：{entry.findtext('info/title_name', ascii_name) if entry is not None else ascii_name} · 原编号 {old_id}")
        new_id = old_id
        if not delete:
            if new_id in occupied or native_games and not 1 <= new_id <= MAX_SONG_ID:
                if native_games:
                    new_id = max((i for i in occupied if 0 < i <= MAX_SONG_ID), default=DEFAULT_SONG_ID - 1) + 1
                else:
                    new_id = max(DEFAULT_SONG_ID, max(occupied, default=DEFAULT_SONG_ID - 1) + 1)
            if native_games and new_id > MAX_SONG_ID:
                raise ValueError(f"目标游戏可用编号不足，原生兼容上限为 {MAX_SONG_ID}。")
            occupied.add(new_id)
            updated = deepcopy(entry)
            updated.set("id", str(new_id))
            label = updated.find("info/label")
            if label is not None:
                label.text = str(new_id)
            primary.document.append(updated)
            plan.mappings.append({"title": entry.findtext("info/title_name", ascii_name), "old_id": old_id, "new_id": new_id})
        for directory in sorted(directories):
            if not under(directory, source):
                raise ValueError("VOX 铺面不在其 Mod 分类内。")
            names = list(files(directory))
            foreign = [p for p in names if p.suffix.lower() in {".vox", ".ksh", ".kson"} and
                       not re.match(rf"^0*{old_id}_{re.escape(ascii_name)}_[1-6][naeimu]\.vox$", p.name, re.I)]
            private = directory != source and not foreign
            own = names if private else [p for p in names if p.parent == directory and
                (re.match(rf"^0*{old_id}_{re.escape(ascii_name)}(?=[_.])", p.name, re.I) or re.match(rf"^jk_0*{old_id}_", p.name, re.I))]
            identity_file = directory / "歌曲识别.json"
            source_ids = {int(e.get("id")) for db in source_dbs.values() for e in db.document.findall("music") if e.get("id", "").isdigit()}
            if not private and identity_file.is_file() and source_ids == {old_id} and identity_file not in own:
                own.append(identity_file)
            if not delete:
                target = destination / "music" / f"{new_id:04d}_{ascii_name}"
                if target.exists() or path_key(target) in plan.reserved:
                    raise ValueError(f"目标中已有同名资源文件夹：{target}")
                plan.reserved.add(path_key(target))
                mapped = []
                for path in own:
                    relative = path.relative_to(directory)
                    relative = relative.with_name(vox_rename(relative.name, old_id, ascii_name, new_id))
                    mapped.append([str(path), str(relative)])
                    if same(path, plan.request.get("current_chart") or "") or plan.selected_chart is None and path.suffix.lower() == ".vox":
                        plan.selected_chart = str(target / relative)
                    plan.watch(path)
                plan.builds.append({"target": str(target), "files": mapped, "rewrites": {}, "audio_headers": old_id != new_id})
                plan.watch(target)
            if private:
                remove_folders.add(directory)
            else:
                remove_files.update(own)
        thumbnails = list(thumbnail_files(source, old_id))
        names = {path.name.casefold() for path in thumbnails}
        for directory in directories:
            for path in directory.iterdir():
                if path.is_file() and re.match(rf"^jk_0*{old_id}_\d+_t\.png$", path.name, re.I) and path.name.casefold() not in names:
                    thumbnails.append(path)
                    names.add(path.name.casefold())
        for path in thumbnails:
            if not delete:
                relative = path.relative_to(source) if under(path, source / "graphics") else Path("graphics/s_jacket01_ifs") / path.name
                target = destination / relative.with_name(vox_rename(path.name, old_id, ascii_name, new_id))
                if target.exists():
                    raise ValueError(f"目标已有同名缩略图：{target}")
                plan.builds.append({"target_file": str(target), "source_file": str(path)})
                plan.watch(path)
                plan.watch(target)
            remove_files.add(path)
    for directory in sorted(remove_folders):
        plan.trash(directory)
    for path in sorted(remove_files):
        if not any(under(path, directory) for directory in remove_folders):
            plan.trash(path)
    for db in source_dbs.values():
        for entry in list(db.document.findall("music")):
            if int(entry.get("id", "-1")) in selected_ids:
                db.document.remove(entry)
    for path, db in {**source_dbs, **destination_dbs}.items():
        text_changes = []
        plan.write(path, encode_db(db, text_changes))
        for change in text_changes:
            plan.warnings.append(f"歌曲 {change['song_id']} 的 {change['field']} 需要数据库兼容处理："
                                 f"{change['original']} → {change['replacement']}（保留记录于本次操作日志）。")
    if native_games:
        for build in plan.builds:
            targets = [Path(build["target"]) / relative for _, relative in build.get("files", [])] if "target" in build else []
            if "target_file" in build:
                targets.append(Path(build["target_file"]))
            for target in targets:
                if under(target, destination):
                    relative = target.relative_to(destination).as_posix()
                    size = len(f"./data_mods/{destination.name}/{relative}".encode("utf-8"))
                    if size > MAX_NATIVE_PATH_BYTES:
                        raise ValueError(f"歌曲的原资源名过长，移入游戏后将无法读取（{size} 字节）：{relative}。"
                                         "请先使用新版转铺逻辑生成较短资源名。")
    plan.details.append(f"同步{'删除' if delete else '迁移'} {len(identities)} 首 VOX 歌曲的数据库登记、全难度铺面、2DX、曲绘与缩略图。")
    if not delete:
        plan.details.append(f"目标 Mod：{destination}")
        changed = [item for item in plan.mappings if item["old_id"] != item["new_id"]]
        plan.details.extend(f"编号冲突：{m['title']} · {m['old_id']} → {m['new_id']}（同步改名资源与 2DX 头）" for m in changed)


def make_plan(request):
    operation_id = request.get("operation_id") or uuid4().hex
    if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise ValueError("无效的管理操作编号。")
    if request.get("operation") == "undo":
        return undo_plan(request, operation_id)
    plan = Plan(request, operation_id, paths=normalize_paths(request["scan_paths"]))
    op, kind = request["operation"], request["kind"]
    if kind not in {"ksm", "vox"}:
        raise ValueError("无法识别歌曲分类类型。")
    source = scope(request["source"], plan.paths, whole=op in {"delete_collection", "merge_collection", "rename_collection"})
    if not source.is_dir():
        raise ValueError("源分类文件夹不存在。")
    destination = None
    if op in {"move_song", "merge_collection"}:
        destination = checked(request["destination"])
        if same(source, destination):
            raise ValueError("目标分类与源分类相同。")
        if under(destination, source):
            raise ValueError("目标分类不能位于源分类内部。")
        target_kind = "mod" if kind == "vox" else "ksm"
        plan.paths = normalize_paths([{**p, "Enabled": True} if p["Kind"] == target_kind and same(p["Path"], destination) else p for p in plan.paths] +
                                     [{"Path": str(destination), "Kind": target_kind, "Enabled": True}])
        scope(destination, plan.paths)
        if kind == "ksm" and read_dbs(destination):
            raise ValueError("目标是 VOX Mod；KSM 与 VOX 不能直接混合移动，请先使用转铺功能。")
        if kind == "vox" and not read_dbs(destination) and any(path.suffix.lower() in {".ksh", ".kson"} for path in files(destination)):
            raise ValueError("目标是 KSM 源曲库，请选择具体 VOX Mod 或空文件夹。")
        if kind == "vox" and under(source, destination):
            raise ValueError("两个 Mod 文件夹互相包含，请选择独立的目标 Mod。")
        plan.watch(destination)
    if op == "rename_collection":
        destination = source.with_name(valid_folder_name(request["name"]))
        if same(source, destination):
            raise ValueError("新名称与原名称相同。")
        if kind == "ksm":
            move_ksm_collection(plan, source, destination)
        else:
            plan.move(source, destination)
        rewrite_registry(plan, source, destination)
        if request.get("current_chart") and under(Path(request["current_chart"]), source):
            plan.selected_chart = str(destination / Path(request["current_chart"]).relative_to(source))
        plan.title = "重命名分类"
        plan.details += [f"文件夹：{source}", f"重命名为：{destination}", "同步更新扫描路径；Mod 数据库仍保持游戏要求的标准文件名。"]
    elif op == "delete_collection":
        plan.title = "删除分类"
        total = sum(1 for _ in files(source))
        plan.details += [f"整个分类文件夹：{source}", f"包含 {total} 个文件（包括分类中未显示的附加文件），移入管理回收区。", "同步移除指向该文件夹及其子目录的扫描路径。"]
        plan.trash(source)
        rewrite_registry(plan, source)
    elif op == "merge_collection":
        plan.title = "合并分类"
        if kind == "vox":
            if not request.get("selected_songs"):
                raise ValueError("源分类没有可管理歌曲。")
            add_vox_songs(plan, request["selected_songs"], source, destination)
            plan.paths = [p for p in plan.paths if not (p["Kind"] == "mod" and under(Path(p["Path"]), source))]
            plan.details.append("源分类数据库清空已迁移歌曲；非歌曲附加文件保留在原位置。")
        else:
            if under(source, destination):
                target = source
                plan.details.append("源文件已位于目标曲库中，合并其扫描分类归属，无需重复移动文件。")
            else:
                target = unique_folder(destination, source.name, plan.reserved)
                move_ksm_collection(plan, source, target)
            rewrite_registry(plan, source, target, folded=True)
            if request.get("current_chart") and under(Path(request["current_chart"]), source):
                plan.selected_chart = str(target / Path(request["current_chart"]).relative_to(source))
            plan.details += [f"源分类：{source}", f"并入：{destination}", "保留源歌曲包的内部目录结构、资源相对路径和原始谱面内容。"]
    elif op in {"delete_song", "move_song"}:
        plan.title = "删除歌曲" if op == "delete_song" else "移动歌曲"
        song = request["selected_songs"][0]
        if kind == "vox":
            add_vox_songs(plan, [song], source, destination, op == "delete_song")
        else:
            add_ksm_song(plan, song, destination, op == "delete_song")
    else:
        raise ValueError("未知的歌曲管理操作。")
    plan.paths = normalize_paths(plan.paths)
    plan.write(SETTINGS, json_bytes({"Version": 1, "Paths": plan.paths}))
    plan.details.append("可用“撤销管理”恢复本次文件和数据库改动；确认前不会修改文件。")
    return plan


def rewrite_strings(value, replacements):
    if isinstance(value, str):
        return replacements.get(value, value)
    if isinstance(value, list):
        return [rewrite_strings(item, replacements) for item in value]
    if isinstance(value, dict):
        return {replacements.get(key, key): rewrite_strings(item, replacements) for key, item in value.items()}
    return value


def prepare_build(build, directory):
    if "target_file" in build:
        target = directory / "file"
        shutil.copy2(build["source_file"], target)
        target.chmod(target.stat().st_mode | stat.S_IWRITE)
        return target, Path(build["target_file"])
    package = directory / "package"
    package.mkdir()
    for source, relative in build["files"]:
        relative = Path(relative)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("暂存资源路径无效。")
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise ValueError(f"资源改名后发生冲突：{relative}")
        shutil.copy2(source, path)
        path.chmod(path.stat().st_mode | stat.S_IWRITE)
        if build["audio_headers"] and path.suffix.lower() == ".2dx":
            with path.open("r+b") as stream:
                if path.stat().st_size < 16:
                    raise ValueError(f"2DX 文件头不完整：{source}")
                stream.write(path.name.encode("ascii")[:16].ljust(16, b"\0"))
    for relative, changes in build["rewrites"].items():
        path = package / relative
        if path.suffix.lower() == ".kson":
            original = path.read_bytes()
            data = json.loads(original.decode("utf-8-sig"))
            for key in ("audio", "audio_effect", "bg"):
                if key in data:
                    data[key] = rewrite_strings(data[key], changes)
            meta = data.setdefault("meta", {})
            meta["jacket_filename"] = changes.get(meta.get("jacket_filename"), meta.get("jacket_filename", ""))
            if relative in build.get("jackets", {}):
                data.setdefault("meta", {})["jacket_filename"] = build["jackets"][relative]
            path.write_bytes((b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b"") + json_bytes(data))
        else:
            original = path.read_bytes()
            try:
                text, encoding = original.decode("utf-8-sig"), "utf-8-sig" if original.startswith(b"\xef\xbb\xbf") else "utf-8"
            except UnicodeDecodeError:
                text, encoding = original.decode("cp932"), "cp932"
            protected = iter(re.findall(r"(?m)^(?:title|artist|effect|illustrator)=[^\r\n]*", text))
            for old, new in sorted(changes.items(), key=lambda pair: -len(pair[0])):
                text = text.replace(old, new)
            text = re.sub(r"(?m)^(?:title|artist|effect|illustrator)=[^\r\n]*", lambda match: next(protected), text)
            if relative in build.get("jackets", {}):
                line = "jacket=" + build["jackets"][relative]
                text = re.sub(r"(?m)^jacket=[^\r\n]*", lambda match: line, text) if re.search(r"(?m)^jacket=", text) else line + "\n" + text
            path.write_bytes(text.encode(encoding))
    return package, Path(build["target"])


class Transaction:
    def __init__(self, plan):
        self.plan = plan
        self.folder = HISTORY / plan.operation_id
        checked(self.folder, exists=False)
        self.folder.mkdir(parents=True, exist_ok=False)
        self.journal = {"operation_id": plan.operation_id, "timestamp": time.time(), "status": "running", "title": plan.title,
                        "operation": plan.request["operation"], "steps": [], "created": [], "details": plan.details,
                        "paths_before": plan.request.get("scan_paths", [])}
        self.save()

    def save(self):
        atomic_write(self.folder / "operation.json", json_bytes(self.journal))

    def parents(self, path):
        missing = []
        parent = path.parent
        while not parent.exists():
            missing.append(parent)
            parent = parent.parent
        checked(parent)
        for folder in reversed(missing):
            folder.mkdir()
            self.journal["created"].append(str(folder))
            self.save()

    def move(self, source, destination, *, created_asset=False):
        checked(source)
        checked(destination, exists=False)
        if destination.exists():
            raise FileExistsError(f"目标文件已存在，未覆盖：{destination}")
        self.parents(destination)
        source.rename(destination)
        self.journal["steps"].append({"type": "move", "source": str(source), "destination": str(destination), "created_asset": created_asset})
        self.save()

    def write(self, path, data):
        checked(path, exists=False)
        self.parents(path)
        backup = None
        if path.exists():
            backup = self.folder / f"before-{len(self.journal['steps']):04d}.bin"
            shutil.copy2(path, backup)
        atomic_write(path, data)
        self.journal["steps"].append({"type": "write", "path": str(path), "before": str(backup) if backup else None})
        self.save()

    def rollback(self):
        for step in reversed(self.journal["steps"]):
            if step["type"] == "move":
                source, destination = Path(step["source"]), Path(step["destination"])
                if destination.exists() and not source.exists():
                    source.parent.mkdir(parents=True, exist_ok=True)
                    destination.rename(source)
            else:
                path = Path(step["path"])
                if step["before"]:
                    atomic_write(path, Path(step["before"]).read_bytes())
                else:
                    path.unlink(missing_ok=True)
        for name in reversed(self.journal["created"]):
            path = Path(name)
            if path.exists() and not any(path.iterdir()):
                path.rmdir()
        self.journal["status"] = "rolled_back"
        self.save()


def journals():
    if HISTORY.exists():
        for path in HISTORY.glob("*/operation.json"):
            try:
                checked(path)
                data = json.loads(path.read_text("utf-8"))
                if data["status"] == "complete" and data["operation"] != "undo" and not data.get("undone_by"):
                    yield path, data
            except (OSError, ValueError, KeyError):
                continue


def latest():
    entries = sorted(journals(), key=lambda item: item[1]["timestamp"], reverse=True)
    return entries[0] if entries else None


def undo_plan(request, operation_id):
    entry = latest()
    if not entry:
        raise ValueError("没有可撤销的管理操作。")
    path, previous = entry
    for name, expected in previous["after"].items():
        if digest(Path(name)) != expected:
            raise ValueError(f"操作后文件或扫描设置已被其他操作修改，不能覆盖撤销，请先检查：{name}")
    plan = Plan(request, operation_id, title="撤销" + previous["title"])
    plan.details = ["将恢复上一次管理操作涉及的文件、数据库与扫描路径。", *previous["details"][:-1]]
    plan.request = {**request, "undo_of": previous["operation_id"]}
    plan.request["cleanup_empty"] = previous.get("created", [])
    for step in reversed(previous["steps"]):
        if step["type"] == "move":
            if step.get("created_asset"):
                plan.trash(Path(step["destination"]))
            else:
                plan.move(Path(step["destination"]), Path(step["source"]))
        elif step["before"]:
            plan.write(Path(step["path"]), Path(step["before"]).read_bytes())
        else:
            plan.trash(Path(step["path"]))
    if SETTINGS in plan.writes:
        plan.paths = json.loads(plan.writes[SETTINGS].decode("utf-8-sig"))["Paths"]
    else:
        plan.paths = previous["paths_before"]
    return plan


@contextmanager
def management_lock():
    checked(HERE)
    path = HERE / ".chart-manager-lock"
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_TEMPORARY", 0))
    except FileExistsError as error:
        raise ValueError("另一个软件窗口正在管理曲库，请稍后重试。") from error
    try:
        yield
    finally:
        os.close(descriptor)
        if not getattr(os, "O_TEMPORARY", 0):
            path.unlink(missing_ok=True)


def apply(plan, token):
    with management_lock():
        return apply_locked(plan, token)


def apply_locked(plan, token):
    response = plan.response()
    if response["token"] != token:
        raise ValueError("歌曲、数据库或扫描路径已变化，请重新打开管理操作预览。")
    tx = Transaction(plan)
    stages = []
    staged = []
    try:
        for index, build in enumerate(plan.builds):
            final = Path(build.get("target") or build["target_file"])
            ancestor = final.parent
            while not ancestor.exists():
                ancestor = ancestor.parent
            stage = ancestor / f".chart-manager-stage-{plan.operation_id}-{index}"
            checked(stage, exists=False)
            stage.mkdir()
            stages.append(stage)
            staged.append(prepare_build(build, stage))
        if plan.response()["token"] != token:
            raise ValueError("准备资源期间源文件或数据库发生变化，未执行移动，请重试。")
        for source, destination in staged:
            tx.move(source, destination, created_asset=True)
        for source, destination in plan.moves:
            tx.move(source, destination)
        for path, data in plan.writes.items():
            tx.write(path, data)
        if plan.request["operation"] == "undo":
            for name in reversed(plan.request.get("cleanup_empty", [])):
                directory = checked(name, exists=False)
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
        tx.journal["after"] = {str(path): digest(path) for path in plan.watched}
        tx.journal["status"] = "complete"
        tx.save()
        if plan.request["operation"] == "undo":
            original = HISTORY / plan.request["undo_of"] / "operation.json"
            data = json.loads(original.read_text("utf-8"))
            data["undone_by"] = plan.operation_id
            atomic_write(original, json_bytes(data))
    except Exception:
        try:
            tx.rollback()
        except Exception as recovery:
            tx.journal["status"] = "recovery_required"
            tx.journal["recovery_error"] = repr(recovery)
            tx.save()
            raise RuntimeError(f"管理操作失败且自动恢复未完成，请保留此记录：{tx.folder}") from recovery
        raise
    finally:
        for stage in stages:
            # Only temporary directories created by this call are removed recursively.
            if stage.exists():
                checked(stage)
                if not stage.name.startswith(".chart-manager-stage-" + plan.operation_id):
                    raise ValueError("暂存清理路径不一致。")
                shutil.rmtree(stage)
    response["can_undo"] = latest() is not None
    return response


def main():
    try:
        request = json.load(sys.stdin)
        if request.get("action") == "latest":
            entry = latest()
            result = {"can_undo": entry is not None, "title": entry[1]["title"] if entry else ""}
        else:
            plan = make_plan(request)
            result = apply(plan, request["token"]) if request.get("action") == "apply" else plan.response()
        print(json.dumps(result, ensure_ascii=True))
    except Exception as error:
        traceback.print_exc(file=sys.stderr)
        print(json.dumps({"error": str(error)}, ensure_ascii=True))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
