"""Inspect and extend an existing LayeredFS song mod."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import unicodedata
from uuid import uuid4
from xml.etree import ElementTree as ET


DB_PATHS = (
    Path("others/music_db.merged.xml"), Path("others/music_db.xml"),
    Path("music_db.merged.xml"), Path("music_db.xml"),
)
ORIGINAL_DATABASE = "shift-jis"
DEFAULT_SONG_ID = 2000
MAX_SONG_ID = 3071
MAX_NATIVE_PATH_BYTES = 127


def resource_slug_limit(song_id, mod_name="ksm_1"):
    # AVS supplies a 128-byte buffer to GetLongPathNameA. A song basename
    # appears twice in music/<basename>/<basename>_pre.2dx.
    prefix = len(f"./data_mods/{mod_name}/music/".encode("utf-8"))
    limit = min(32, (MAX_NATIVE_PATH_BYTES - prefix - 1 - len("_pre.2dx")) // 2 - len(f"{song_id:04d}_"))
    if limit < 8:
        raise ValueError("目标 Mod 文件夹名称过长，无法生成游戏可读取的资源路径，请使用较短的 Mod 文件夹名称。")
    return limit


def verify_native_paths(package, mod_name):
    for path in Path(package).rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(package).as_posix()
        size = len(f"./data_mods/{mod_name}/{relative}".encode("utf-8"))
        if size > MAX_NATIVE_PATH_BYTES:
            raise ValueError(f"游戏资源路径过长（{size} 字节，上限 {MAX_NATIVE_PATH_BYTES}）：{relative}")


def game_roots_for(path, roots=()):
    result = set()
    for item in (Path(path).resolve(), *(Path(p).resolve() for p in roots)):
        for parent in (item, *item.parents):
            if (parent / "modules/soundvoltex.dll").is_file() and (parent / "data/others/music_db.xml").is_file():
                result.add(parent)
                break
    return tuple(sorted(result, key=str))


def game_databases(roots, excluded=()):
    excluded = {Path(p).resolve() for p in excluded}
    for root in roots:
        for name in ("music_db.xml", "music_db.merged.xml"):
            path = root / "data/others" / name
            if path.is_file():
                yield path
        mods = root / "data_mods"
        if mods.is_dir():
            for mod in sorted(mods.iterdir()):
                if not mod.is_dir() or mod.name.startswith(("_", ".")) or mod.resolve() in excluded:
                    continue
                for relative in DB_PATHS:
                    path = mod / relative
                    if path.is_file():
                        yield path


def native_reservations(roots, excluded=()):
    ids, versions = set(), []
    for path in game_databases(roots, excluded):
        raw = path.read_bytes()
        versions.append((str(path), hashlib.sha256(raw).digest()))
        db = read_database(path, raw)
        for entry in db.document.findall("music"):
            value = entry.get("id", "")
            if value.isdigit() and 0 < int(value) <= MAX_SONG_ID:
                ids.add(int(value))
    return ids, versions


def next_song_id(state, count=1):
    first = (state.last_id + 1) if state.last_id is not None else DEFAULT_SONG_ID
    if first < 1 or first + max(0, count - 1) > MAX_SONG_ID:
        raise ValueError(f"原生兼容编号范围为 1–{MAX_SONG_ID}；目标现有编号或本批数量超出范围。"
                         "旧版 5000 起始的包须先迁移编号，不能继续追加后直接放入游戏。")
    return first


def compatible_text(text, encoding="cp932"):
    """Keep encodable text; never rely on numeric XML entities in LayeredFS.

    v2.2 parses with parse_no_utf8: &#40856; becomes byte 0x98, which
    corrupts the entire Shift-JIS database. Unknown glyphs use explicit
    codepoint labels rather than silently losing the original identity.
    """
    result = []
    latin = {"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D",
             "ð": "d", "Ð": "D", "þ": "th", "Þ": "Th", "æ": "ae", "Æ": "AE",
             "œ": "oe", "Œ": "OE", "ß": "ss"}
    for char in text:
        code = ord(char)
        if not (code in (9, 10, 13) or 0x20 <= code <= 0xD7FF or
                0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF):
            result.append(" ")
            continue
        try:
            char.encode(encoding, errors="strict")
            result.append(char)
        except UnicodeEncodeError:
            replacement = latin.get(char)
            if replacement is None:
                candidate = "".join(c for c in unicodedata.normalize("NFKD", char)
                                    if not unicodedata.combining(c))
                try:
                    candidate.encode(encoding, errors="strict")
                    replacement = candidate if candidate != char else None
                except UnicodeEncodeError:
                    pass
            result.append(replacement or f"[U+{code:04X}]")
    return "".join(result)


def encode_database(db, changes=None):
    """Serialize without unsafe character references; keep the caller's tree intact."""
    document = deepcopy(db.document)

    def clean(element, path, song_id):
        if not isinstance(element.tag, str):
            # Comments/PIs also need to be encodable, but are not song fields.
            element.text = compatible_text(element.text or "", db.encoding)
            return
        if element.tag == "music":
            song_id = element.get("id", "")
            info = element.find("info")
            if info is not None and song_id.isdigit():
                label = info.find("label")
                original = label.text if label is not None else None
                if original != song_id:
                    if label is None:
                        label = ET.Element("label")
                        info.insert(0, label)
                    label.text = song_id
                    if changes is not None:
                        changes.append({"song_id": song_id, "field": path + "/info/label",
                                        "original": original, "replacement": song_id})
        values = [(False, "text", element.text), (False, "tail", element.tail)]
        values.extend((True, name, value) for name, value in element.attrib.items())
        for attribute, field, value in values:
            if value is None:
                continue
            replacement = compatible_text(value, db.encoding)
            if replacement == value:
                continue
            if changes is not None:
                changes.append({"song_id": song_id, "field": path + ("/@" + field if attribute else ""),
                                "original": value, "replacement": replacement})
            if attribute:
                element.set(field, replacement)
            else:
                setattr(element, field, replacement)
        for child in element:
            clean(child, path + "/" + (child.tag if isinstance(child.tag, str) else "comment"), song_id)

    clean(document, "mdb", "")
    ET.indent(document)
    text = f'<?xml version="1.0" encoding="{db.declaration}"?>\n'
    text += ET.tostring(document, encoding="unicode") + "\n"
    data = text.encode(db.encoding, errors="strict")
    # A merge must never introduce non-ASCII numeric references. Literal
    # strings such as "&#40856;" are escaped as &amp;#40856; and remain safe.
    refs = re.findall(rb"&#([0-9]+|x[0-9a-fA-F]+);", data)
    if any((int(ref[1:], 16) if ref.startswith(b"x") else int(ref)) >= 128 for ref in refs):
        raise ValueError("数据库含不兼容的数字字符实体，已取消写入")
    return data


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def check_directory(path):
    if path.is_symlink() or path.is_junction() or not path.is_dir():
        raise ValueError(f"目标资源目录不可用：{path}")
    return list(path.iterdir())


def song_key(title, artist):
    def normalize(value):
        return " ".join(unicodedata.normalize("NFKC", compatible_text(value)).casefold().split())
    return normalize(title), normalize(artist)


@dataclass
class Database:
    document: ET.Element
    encoding: str
    declaration: str


def read_database(path, data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
        encoding = "utf-16"
        header = text[:250]
    else:
        header = data[:250].decode("ascii", errors="replace")
        encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
        declared = re.search(r"""encoding\s*=\s*['"]([^'"]+)""", header)
        if declared and encoding != "utf-8-sig":
            encoding = declared[1]
            if encoding.lower().replace("-", "_") in {"shift_jis", "shiftjis", "sjis", "windows_31j"}:
                encoding = "cp932"
        text = data.decode(encoding)
    declared = re.search(r"""encoding\s*=\s*['"]([^'"]+)""", header)
    declaration = declared[1] if declared else ("utf-16" if encoding == "utf-16" else "utf-8")
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    root = ET.fromstring(text, parser=parser)
    if root.tag != "mdb":
        raise ValueError(f"歌曲数据库根节点应为 mdb：{path}")
    return Database(root, encoding, declaration)


@dataclass
class TargetState:
    path: Path
    has_folder: bool
    database_path: Path
    database: Database
    last_id: int | None
    songs: dict
    token: str
    game_roots: tuple = ()
    audio_records: dict = field(default_factory=dict)


def scan_target(path, game_roots=()):
    root = Path(path).resolve()
    has_folder = exists(root)
    contents = check_directory(root) if has_folder else []
    digest = hashlib.sha256(b"existing" if has_folder else b"new")
    ids, identities = set(), {}
    game_roots = game_roots_for(root, game_roots)
    reserved, versions = native_reservations(game_roots, [root])
    ids.update(reserved)
    for path, version in versions:
        digest.update(path.encode("utf-8") + b"\0" + version)
    selected_path, selected = DB_PATHS[0], None
    others = root / "others"
    if exists(others):
        check_directory(others)
    for relative in DB_PATHS:
        path = root / relative
        if not exists(path):
            continue
        if path.is_symlink():
            raise ValueError(f"歌曲数据库是链接：{path}")
        raw = path.read_bytes()
        digest.update(relative.as_posix().encode("utf-8") + b"\0" + hashlib.sha256(raw).digest())
        database = read_database(path, raw)
        if selected is None:
            selected_path, selected = relative, database
        for music in database.document.findall("music"):
            song_id = music.get("id", "")
            if not song_id.isdigit():
                raise ValueError(f"数据库中有无效的歌曲编号：{path}")
            song_id = int(song_id)
            ids.add(song_id)
            title = music.findtext("info/title_name", "").strip()
            artist = music.findtext("info/artist_name", "").strip()
            if title:
                identities.setdefault(song_key(title, artist), set()).add(song_id)

    def find_ids(paths, pattern):
        for path in paths:
            match = re.match(pattern, path.name, re.IGNORECASE)
            if match:
                ids.add(int(match[1]))
                digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")

    music = root / "music"
    paths = sorted(check_directory(music), key=lambda p: p.name.casefold()) if exists(music) else []
    find_ids(paths, r"^(\d+)_")
    find_ids(sorted(contents, key=lambda p: p.name.casefold()), r"^(\d{4,})_")
    graphics = root / "graphics"
    if exists(graphics):
        for atlas in sorted(check_directory(graphics), key=lambda p: p.name.casefold()):
            if re.fullmatch(r"s_jacket\d+_ifs", atlas.name, re.IGNORECASE):
                find_ids(sorted(check_directory(atlas), key=lambda p: p.name.casefold()), r"^jk_(\d+)_")
    if selected is None:
        selected = Database(ET.Element("mdb"), "cp932", ORIGINAL_DATABASE)
    audio_records = {}
    candidates = [(folder / "歌曲识别.json", int(match[1])) for folder in paths if folder.is_dir()
                  and (match := re.match(r"^(\d+)_", folder.name))]
    own_ids = {int(m.get("id")) for m in selected.document.findall("music") if m.get("id", "").isdigit()}
    if len(own_ids) == 1:
        candidates.append((root / "歌曲识别.json", next(iter(own_ids))))
    for path, song_id in candidates:
        if not path.is_file(): continue
        raw = path.read_bytes()
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0" + hashlib.sha256(raw).digest())
        try:
            record = json.loads(raw.decode("utf-8-sig"))
            if (record.get("version") != 1 or not re.fullmatch(r"[0-9a-f]{64}", record.get("audio_sha256", "")) or
                    not isinstance(record.get("chart_signatures"), list) or
                    any(not isinstance(s, str) or not re.fullmatch(r"[0-9a-f]{64}", s) for s in record["chart_signatures"])):
                raise ValueError("音频或铺面指纹格式无效")
            if song_id in own_ids: audio_records[song_id] = record
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError(f"歌曲识别记录损坏：{path} · {error}") from error
    return TargetState(root, has_folder, selected_path, selected, max(ids, default=None), identities, digest.hexdigest(), game_roots, audio_records)


def duplicates(state, songs):
    result = []
    for i, song in enumerate(songs):
        if song.get("audio_sha256"):
            # Names alone cannot distinguish a long version or a new charter.
            # Only skip when every incoming authored chart is already known.
            matches = [(song_id, r) for song_id, r in state.audio_records.items()
                       if r["audio_sha256"] == song["audio_sha256"] and
                       song_key(r.get("title", ""), r.get("artist", "")) == song_key(song.get("base_title", song["title"]), song["artist"])]
            known = {signature for _, record in matches for signature in record["chart_signatures"]}
            ids = {song_id for song_id, record in matches if set(record["chart_signatures"]) & set(song["chart_signatures"])} if set(song["chart_signatures"]) <= known else set()
        else:
            ids = state.songs.get(song_key(song["title"], song["artist"]))
        if ids:
            result.append({"index": i, "title": song["title"], "artist": song["artist"], "ids": sorted(ids)})
    return result


@contextmanager
def staging_directory(parent, prefix):
    # Ordinary creation lets the directory inherit the target's Windows ACL.
    path = parent / (prefix + uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        # A failed rollback must retain the only remaining originals.
        if not (path / ".ksm-recovery-required").exists():
            shutil.rmtree(path)


def stage_database(package, state, entries, replace_ids=()):
    changes = []
    relatives = [state.database_path]
    if replace_ids:
        relatives.extend(rel for rel in DB_PATHS if rel not in relatives and exists(state.path / rel))
    for relative in relatives:
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        db = deepcopy(state.database) if relative == state.database_path else read_database(state.path / relative, (state.path / relative).read_bytes())
        for entry in list(db.document.findall("music")):
            if int(entry.get("id", "-1")) in replace_ids:
                db.document.remove(entry)
        db.document.extend(deepcopy(entries))
        local_changes = []
        path.write_bytes(encode_database(db, local_changes))
        for change in local_changes:
            if change not in changes:
                changes.append(change)
    return changes


@contextmanager
def append_lock(root):
    lock = root / ".ksm-append.lock"
    temporary = getattr(os, "O_TEMPORARY", 0)
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_RDWR | temporary)
    except FileExistsError as e:
        raise ValueError(f"目标文件夹正在进行另一批转铺：{root}") from e
    try:
        yield
    finally:
        os.close(descriptor)
        if not temporary:
            lock.unlink()


def publish_package(package, state, replace_ids=(), replace_token=None):
    root = state.path
    verify_native_paths(package, root.name)
    if not state.has_folder:
        if scan_target(root, state.game_roots).token != state.token:
            raise ValueError("目标目录已变化，请重新扫描后再转铺")
        package.rename(root)
        return

    with append_lock(root):
        if scan_target(root, state.game_roots).token != state.token:
            raise ValueError("目标数据库或资源已变化，请重新扫描后再转铺")
        replacements = []
        if replace_ids:
            from SongReplace import replacement_snapshot
            replacements, current = replacement_snapshot(state, replace_ids)
            if current != replace_token:
                raise ValueError("待替换的旧歌曲资源已变化，请重新扫描后再转铺")
        moved, saved, created = [], [], []
        backup = package.parent / "previous"

        def create_parents(target):
            missing = []
            parent = target.parent
            while parent != root and not exists(parent):
                missing.append(parent)
                parent = parent.parent
            if parent != root:
                # Also reject a junction in any intermediate component.
                for item in (parent, *parent.parents):
                    if item == root:
                        break
                    if item.is_junction() or item.is_symlink() or not item.is_dir():
                        raise ValueError(f"目标资源目录不可用：{item}")
            for directory in reversed(missing):
                directory.mkdir()
                created.append(directory)

        def move(relative):
            source, target = package / relative, root / relative
            create_parents(target)
            if exists(target):
                raise FileExistsError(f"目标已存在同名资源：{target}")
            source.rename(target)
            moved.append((target, source))

        def save(relative):
            source, target = root / relative, backup / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
            saved.append((source, target))

        try:
            # Keep originals on the same volume until every resource and every
            # database has been committed. These are moves, not whole-mod copies.
            for relative in replacements:
                save(relative)
            for source in (package / "music").iterdir():
                move(source.relative_to(package))
            for source in (package / "graphics").rglob("*.png"):
                move(source.relative_to(package))
            for source in package.glob("*.json"):
                move(source.relative_to(package))
            for relative in DB_PATHS:
                if not exists(package / relative):
                    continue
                if exists(root / relative):
                    save(relative)
                move(relative)
        except BaseException as error:
            failures = []
            for target, source in reversed(moved):
                try:
                    target.rename(source)
                except OSError as rollback_error:
                    failures.append(str(rollback_error))
            for target, source in reversed(saved):
                try:
                    source.rename(target)
                except OSError as rollback_error:
                    failures.append(str(rollback_error))
            for directory in reversed(created):
                try:
                    directory.rmdir()
                except OSError as rollback_error:
                    failures.append(str(rollback_error))
            if failures:
                (package.parent / ".ksm-recovery-required").write_text("\n".join(failures), encoding="utf-8")
                raise ValueError(f"写入失败且部分文件未能自动恢复；原文件保留在 {backup}。请关闭游戏后检查，勿删除该目录。原错误：{error}") from error
            raise
