"""Read-only song ID registry shared by single-song and batch exports."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re

from ModTarget import DEFAULT_SONG_ID, MAX_SONG_ID, game_databases, read_database


class SongIdConflict(ValueError):
    def __init__(self, conflicts):
        self.conflicts = conflicts
        lines = [f"编号 {r['id']} · {r['title']}\n{r['source']}" for r in conflicts[:15]]
        more = f"\n另有 {len(conflicts) - 15} 个冲突编号。" if len(conflicts) > 15 else ""
        super().__init__("歌曲编号冲突，未写入转铺结果。请修改起始编号或手动预留范围：\n\n" + "\n\n".join(lines) + more)


def parse_reserved(text):
    if text is None:
        text = ""
    if not isinstance(text, str) or len(text) > 100000:
        raise ValueError("手动预留编号格式无效")
    values = set()
    normalized = re.sub(r"[–—~～至]", "-", text)
    normalized = re.sub(r"\s*-\s*", "-", normalized)
    for item in re.split(r"[,，;；、\s]+", normalized.strip()):
        if not item:
            continue
        match = re.fullmatch(r"([0-9]+)(?:-([0-9]+))?", item)
        if not match:
            raise ValueError(f"无法识别预留编号：{item}。示例：1-1650,1883-1968,2050")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= MAX_SONG_ID:
            raise ValueError(f"手动预留编号必须在 1–{MAX_SONG_ID}，范围须从小到大：{item}")
        values.update(range(first, last + 1))
    return values


@dataclass
class Registry:
    records: list
    token: str

    @property
    def ids(self):
        return {row["id"] for row in self.records}

    @property
    def next_id(self):
        return max(self.ids) + 1 if self.records else DEFAULT_SONG_ID


def scan_registry(state, request):
    records, versions, scanned = {}, {}, set()
    manual = parse_reserved(request.get("manual_reserved_text"))

    def add(song_id, title, source):
        if song_id <= 0:
            return
        records.setdefault(song_id, set()).add((title or "未登记歌名", source))

    def database(path):
        key = str(path.resolve()).casefold()
        if key in scanned:
            return
        scanned.add(key)
        raw = path.read_bytes()
        versions[key] = hashlib.sha256(raw).hexdigest()
        try:
            db = read_database(path, raw)
            for music in db.document.findall("music"):
                song_id = music.get("id", "")
                if not song_id.isdigit():
                    raise ValueError("存在无效的歌曲编号")
                add(int(song_id), music.findtext("info/title_name", "").strip(), str(path))
        except Exception as error:
            raise ValueError(f"无法读取编号数据库 {path}：{error}") from error

    walks = {str(state.path.resolve()).casefold(): state.path}
    native_roots = {state.path.resolve()}
    for entry in request.get("scan_roots", []):
        value = entry.get("path", entry.get("Path")) if isinstance(entry, dict) else entry
        if not isinstance(value, str) or not value.strip():
            raise ValueError("编号扫描路径无效")
        path = Path(value).resolve(strict=True)
        kind = entry.get("kind", entry.get("Kind", "auto")) if isinstance(entry, dict) else "auto"
        if kind == "mod": native_roots.add(path)
        if not path.is_dir():
            raise ValueError(f"编号扫描路径不是文件夹：{path}")
        # When a whole game is selected, the canonical databases and mods are
        # sufficient. Never traverse its large base audio/graphics directories.
        if (path / "modules/soundvoltex.dll").is_file() and (path / "data/others/music_db.xml").is_file():
            mods = path / "data_mods"
            if mods.is_dir():
                walks[str(mods).casefold()] = mods
                native_roots.add(mods.resolve())
            for db in game_databases((path,)): database(db)
        else:
            walks[str(path).casefold()] = path
    for db in game_databases(state.game_roots):
        database(db)
    for game in state.game_roots:
        path = game / "data_mods"
        if path.is_dir():
            walks[str(path.resolve()).casefold()] = path
            native_roots.add(path.resolve())

    visited = set()
    def on_error(error):
        raise ValueError(f"编号扫描未完成，无法读取：{error.filename} · {error.strerror}") from error

    for root in sorted(walks.values(), key=lambda p: (len(p.parts), str(p).casefold())):
        if not root.exists():
            continue  # A new export target may not exist yet.
        for folder, directories, files in os.walk(root, followlinks=False, onerror=on_error):
            path = Path(folder)
            key = str(path.resolve()).casefold()
            if key in visited:
                directories[:] = []
                continue
            visited.add(key)
            directories[:] = sorted(name for name in directories if not name.startswith((".", "_"))
                                    and not (path / name).is_symlink() and not (path / name).is_junction())
            for name in sorted(files):
                file = path / name
                lower = name.casefold()
                if lower in {"music_db.xml", "music_db.merged.xml"}:
                    database(file)
                elif file.suffix.casefold() in {".vox", ".2dx"}:
                    match = re.match(r"^(\d+)_", name)
                    if match:
                        add(int(match[1]), "资源：" + path.name, str(file))
                elif file.suffix.casefold() == ".png":
                    match = re.match(r"^jk_(\d+)_", name, re.IGNORECASE)
                    if match:
                        add(int(match[1]), "曲绘资源", str(file))
            # Empty/incomplete native music folders also reserve their IDs.
            native_music = path.name.casefold() == "music" and (
                any(path.resolve().is_relative_to(root) for root in native_roots) or
                (path.parent / "others/music_db.merged.xml").is_file() or (path.parent / "music_db.xml").is_file())
            if native_music or path.name.casefold() == "转铺" or path.resolve() == state.path.resolve():
                for name in directories:
                    match = re.match(r"^(\d{4,})_", name)
                    if match:
                        add(int(match[1]), "歌曲资源目录", str(path / name))
    for song_id in manual:
        add(song_id, "手动预留", "编号设置")
    # The existing target scanner also recognizes legacy/incomplete folders.
    # Their last ID must remain reserved even when there is no readable VOX.
    if state.last_id is not None and state.last_id not in records:
        add(state.last_id, "目标或游戏已占用编号", str(state.path))
    rows = []
    for song_id, sources in sorted(records.items()):
        ordered = sorted(sources, key=lambda p: (p[0].startswith(("资源：", "曲绘资源", "歌曲资源目录")), p))
        titles = list(dict.fromkeys(title for title, _ in ordered))
        paths = sorted({source for _, source in ordered})
        rows.append({"id": song_id, "title": " / ".join(titles[:3]), "source": "\n".join(paths)})
    evidence = {"rows": rows, "databases": sorted(versions.items()), "manual": sorted(manual),
                "scan_roots": sorted(walks), "target_token": state.token}
    token = hashlib.sha256(json.dumps(evidence, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    return Registry(rows, token)


def allocate_ids(registry, request, count):
    if request.get("id_token") and request["id_token"] != registry.token:
        raise ValueError("扫描路径下的编号占用情况已变化，请重新扫描并确认起始编号")
    start = request.get("start_id")
    if start is None:
        start = registry.next_id
    if type(start) is not int or not 1 <= start <= MAX_SONG_ID or start + count - 1 > MAX_SONG_ID:
        raise ValueError(f"原生兼容编号范围为 1–{MAX_SONG_ID}；当前起始编号或本批数量超出范围，请选择可用区间")
    conflicts = [row for row in registry.records if start <= row["id"] < start + count]
    if conflicts:
        raise SongIdConflict(conflicts)
    return start


def ensure_registry_unchanged(registry, state, request):
    current = scan_registry(state, request)
    if registry.token != current.token:
        raise ValueError("转铺期间扫描路径下的编号占用情况已变化，未发布结果；请重新扫描后重试")
