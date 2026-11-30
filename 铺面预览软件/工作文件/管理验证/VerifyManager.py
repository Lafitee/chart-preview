"""Isolated physical file/database management regression; never edits user music."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from uuid import uuid4
import xml.etree.ElementTree as ET

TEST = Path(__file__).resolve().parent
WORK = TEST.parent
sys.path.insert(0, str(WORK))
spec = importlib.util.spec_from_file_location("management_test_backend", WORK / "LibraryManager.py")
manager = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = manager
spec.loader.exec_module(manager)
CASES = TEST / ("Cases-" + uuid4().hex)
CASES.mkdir()
report = []


def bind(case):
    case.mkdir(parents=True, exist_ok=True)
    app = case / "App"
    app.mkdir(exist_ok=True)
    shutil.copy2(WORK / "ksh2kson.exe", app / "ksh2kson.exe")
    manager.HERE = app
    manager.HISTORY = app / "曲库管理记录"
    manager.SETTINGS = app / "歌曲扫描路径.json"
    return app


def paths(*entries):
    return [{"Path": str(p), "Kind": k, "Enabled": True} for p, k in entries]


def save_paths(entries):
    manager.SETTINGS.write_bytes(manager.json_bytes({"Version": 1, "Paths": entries}))


def kson(title, audio="audio.wav", jacket="cover.png", level=5):
    return {"format_version": 1, "meta": {"title": title, "artist": "Test", "difficulty": 0, "level": level, "jacket_filename": jacket},
            "beat": {"bpm": [[0, 120]], "time_sig": [[0, [4, 4]]]}, "audio": {"bgm": {"filename": audio}},
            "note": {"bt": [[0, [240, 240]], [], [], []], "fx": [[], []], "laser": [[], []]}}


def make_ksm(root, name="Alpha", shared=False, ksh=False):
    song = root / name
    song.mkdir(parents=True)
    assets = root / "shared" if shared else song
    assets.mkdir(exist_ok=True)
    (assets / "audio.wav").write_bytes(b"RIFF" + bytes(100))
    (assets / "cover.png").write_bytes(bytes.fromhex("89504e470d0a1a0a"))
    prefix = "../shared/" if shared else ""
    chart = song / "nov.kson"
    chart.write_bytes(manager.json_bytes(kson(name, prefix + "audio.wav", prefix + "cover.png")))
    if ksh:
        (song / "nov.ksh").write_text("title=" + name + "\nartist=Test\ndifficulty=light\nlevel=5\nt=120\nm=" + prefix + "audio.wav\njacket=" + prefix + "cover.png\n--\n1000|00|--\n0000|00|--\n--\n", "utf-8")
    return {"title": name, "artist": "Test", "collection": str(root), "jacket": str(assets / "cover.png"), "charts": [str(chart)], "chart_jackets": {str(chart): str(assets / "cover.png")}}


def vox_text():
    result = "#FORMAT VERSION\n12\n#END\n#BEAT INFO\n001,01,00 4 4\n#END\n#BPM INFO\n001,01,00 120 4\n#END\n#END POSITION\n002,01,00\n#END\n"
    for track in range(1, 9):
        result += "#TRACK" + str(track) + "\n"
        if track == 1:
            result += "001,01,00 0.123456789 1 0 0 1 0\n001,02,00 0.987654321 2 0 0 1 0\n"
        if track == 3:
            result += "001,01,00 24 0\n"
        result += "#END\n"
    return result


def make_mod(root, entries):
    root.mkdir(parents=True, exist_ok=True)
    db = ET.Element("mdb", {"test_attribute": "keep"})
    db.append(ET.Comment("preserve this comment"))
    songs = []
    for song_id, name in entries:
        resource = f"{song_id:04d}_{name}"
        folder = root / "music" / resource
        folder.mkdir(parents=True)
        charts = []
        for slot in ("1n", "3e"):
            chart = folder / (resource + "_" + slot + ".vox")
            chart.write_text(vox_text(), "ascii")
            charts.append(str(chart))
        for suffix in ("", "_pre"):
            audio = folder / (resource + suffix + ".2dx")
            audio.write_bytes(audio.name.encode("ascii")[:16].ljust(16, b"\0") + struct.pack("<II", 76, 1) + bytes(range(100)))
        for slot in (1, 3):
            (folder / f"jk_{song_id:04d}_{slot}_b.png").write_bytes(bytes(range(90)))
            thumb = root / "graphics/s_jacket01_ifs" / f"jk_{song_id:04d}_{slot}_t.png"
            thumb.parent.mkdir(parents=True, exist_ok=True)
            thumb.write_bytes(bytes(range(80)))
        entry = ET.SubElement(db, "music", {"id": str(song_id)})
        info = ET.SubElement(entry, "info")
        for tag, value in (("ascii", name), ("title_name", "テスト " + name), ("artist_name", "Test")):
            ET.SubElement(info, tag).text = value
        difficulties = ET.SubElement(entry, "difficulty")
        for difficulty, level in (("novice", "50"), ("exhaust", "150")):
            fields = ET.SubElement(difficulties, difficulty)
            ET.SubElement(fields, "difnum", {"__type": "u8"}).text = level
            ET.SubElement(fields, "effected_by").text = "Test"
        songs.append({"title": "テスト " + name, "artist": "Test", "collection": str(root), "jacket": str(folder / f"jk_{song_id:04d}_3_b.png"), "charts": charts})
    for relative, encoding in (("others/music_db.merged.xml", "cp932"), ("music_db.xml", "utf-8")):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        database = manager.Database(deepcopy(db), encoding, "shift-jis" if encoding == "cp932" else encoding)
        target.write_bytes(manager.encode_db(database))
    return songs


def request(op, source, kind, roots, selected=(), all_songs=None, destination=None, **extra):
    return {"operation": op, "source": str(source), "kind": kind, "scan_paths": roots,
            "selected_songs": list(selected), "songs": list(all_songs if all_songs is not None else selected),
            "mod_collections": [str(source)] + ([str(destination)] if destination else []),
            "destination": str(destination) if destination else None, "current_chart": selected[0]["charts"][0] if selected else None, **extra}


def perform(req):
    plan = manager.make_plan(req)
    preview = plan.response()
    applied = manager.make_plan({**req, "operation_id": preview["operation_id"]})
    return manager.apply(applied, preview["token"])


def undo():
    return perform({"operation": "undo"})


def tree_bytes(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file() and not any(manager.managed_name(part) for part in p.relative_to(root).parts)}


try:
    # Shared audio, suppressed KSH sibling, all difficulties, relative paths, undo.
    case = CASES / "ksm-move"; bind(case)
    a, b = case / "KsmA", case / "KsmB"; b.mkdir()
    alpha = make_ksm(a, "Alpha", shared=True, ksh=True)
    beta = make_ksm(a, "Beta", shared=True)
    roots = paths((a, "ksm"), (b, "ksm")); roots[1]["Enabled"] = False; save_paths(roots)
    original = tree_bytes(a)
    req = request("move_song", a, "ksm", roots, [alpha], [alpha, beta], b)
    preview = manager.make_plan(req).response()
    assert tree_bytes(a) == original and not list(b.iterdir())
    result = perform(req)
    assert any(manager.same(p["Path"], b) and p["Enabled"] for p in result["paths"])
    moved = b / "Alpha"
    assert not (a / "Alpha").exists() and (moved / "nov.kson").is_file() and (moved / "nov.ksh").is_file()
    data = json.loads((moved / "nov.kson").read_text("utf-8"))
    assert (moved / data["audio"]["bgm"]["filename"]).resolve().is_file()
    assert (moved / data["meta"]["jacket_filename"]).resolve().is_file()
    assert (a / "shared/audio.wav").is_file() and (a / "Beta/nov.kson").read_bytes() == original["Beta/nov.kson"]
    assert data["note"] == json.loads(original["Alpha/nov.kson"])["note"]
    undo(); assert tree_bytes(a) == original and not [p for p in b.rglob("*") if p.is_file()]
    report.append("KSM: all formats, shared assets, relative references, byte-exact undo")

    # Shared directory: delete only one song; preserve the other song/audio and unreferenced notes.
    case = CASES / "ksm-shared-directory"; bind(case)
    root = case / "Shared"; root.mkdir()
    (root / "audio.wav").write_bytes(b"audio"); (root / "cover.png").write_bytes(b"cover")
    songs = []
    for name in ("Alpha", "Beta"):
        chart = root / (name + ".kson"); chart.write_bytes(manager.json_bytes(kson(name)))
        songs.append({"title": name, "artist": "Test", "collection": str(root), "jacket": str(root / "cover.png"), "charts": [str(chart)]})
    roots = paths((root, "ksm")); save_paths(roots); original = tree_bytes(root)
    perform(request("delete_song", root, "ksm", roots, [songs[0]], songs))
    assert not (root / "Alpha.kson").exists() and (root / "Beta.kson").exists() and (root / "audio.wav").exists()
    undo(); assert tree_bytes(root) == original
    report.append("KSM: shared-directory deletion preserves other songs and shared files")

    # Folder merge/rename/delete must update enabled/disabled path entries and restore them.
    case = CASES / "categories"; bind(case)
    a, b = case / "PackA", case / "PackB"; b.mkdir()
    song = make_ksm(a)
    roots = paths((a, "ksm"), (a / "Alpha", "ksm"), (b, "ksm")); roots[1]["Enabled"] = False; save_paths(roots)
    original, settings = tree_bytes(a), manager.SETTINGS.read_bytes()
    perform(request("merge_collection", a, "ksm", roots, [song], destination=b))
    assert not a.exists() and (b / "PackA/Alpha/nov.kson").exists()
    assert all(not manager.under(Path(p["Path"]), a) for p in json.loads(manager.SETTINGS.read_bytes())["Paths"])
    undo(); assert tree_bytes(a) == original and manager.SETTINGS.read_bytes() == settings
    renamed = a.with_name("日本語の分類")
    perform(request("rename_collection", a, "ksm", roots, name=renamed.name))
    assert renamed.exists() and not a.exists()
    assert any(manager.same(p["Path"], renamed / "Alpha") and not p["Enabled"] for p in json.loads(manager.SETTINGS.read_bytes())["Paths"])
    undo(); assert tree_bytes(a) == original
    perform(request("delete_collection", a, "ksm", roots)); assert not a.exists()
    undo(); assert tree_bytes(a) == original and manager.SETTINGS.read_bytes() == settings
    report.append("Categories: merge, Unicode rename, delete, path remapping, exact undo")

    case = CASES / "absolute-paths"; bind(case)
    a, b = case / "Absolute", case / "Target"; b.mkdir()
    song = make_ksm(a)
    chart = Path(song["charts"][0]); data = json.loads(chart.read_bytes())
    data["audio"]["bgm"]["filename"] = str(a / "Alpha/audio.wav")
    data["meta"]["jacket_filename"] = str(a / "Alpha/cover.png")
    chart.write_bytes(manager.json_bytes(data)); original = tree_bytes(a)
    roots = paths((a, "ksm"), (b, "ksm")); save_paths(roots)
    renamed = a.with_name("Renamed")
    perform(request("rename_collection", a, "ksm", roots, [song], name=renamed.name))
    changed = json.loads((renamed / "Alpha/nov.kson").read_bytes())
    assert not Path(changed["audio"]["bgm"]["filename"]).is_absolute()
    assert (renamed / "Alpha" / changed["audio"]["bgm"]["filename"]).is_file()
    assert changed["meta"]["title"] == data["meta"]["title"] and changed["note"] == data["note"]
    undo(); assert tree_bytes(a) == original
    actual_same_volume = manager.same_volume
    manager.same_volume = lambda source, target: False
    try:
        perform(request("merge_collection", a, "ksm", roots, [song], destination=b))
    finally:
        manager.same_volume = actual_same_volume
    assert not a.exists() and (b / "Absolute/Alpha/audio.wav").is_file()
    undo(); assert tree_bytes(a) == original
    report.append("KSM: absolute paths rewritten, cross-volume copy/stash branch, disabled destination enabled")

    # VOX metadata in multiple encodings, ID collision against a third mod, resources and 2DX header.
    case = CASES / "vox"; bind(case)
    a, b, other = case / "ModA", case / "ModB", case / "ModOther"
    songs = make_mod(a, [(5000, "source"), (5001, "second")]); make_mod(b, [(5000, "target"), (7000, "unrelated")]); make_mod(other, [(8000, "third")])
    roots = paths((a, "mod"), (b, "mod"), (other, "mod")); save_paths(roots)
    old_a, old_b = tree_bytes(a), tree_bytes(b)
    req = request("move_song", a, "vox", roots, [songs[0]], songs, b)
    req["mod_collections"].append(str(other))
    result = perform(req)
    assert result["mappings"][0]["new_id"] == 8001
    target = b / "music/8001_source"
    assert (target / "8001_source_1n.vox").read_bytes() == old_a["music/5000_source/5000_source_1n.vox"]
    assert (target / "8001_source.2dx").read_bytes()[16:] == old_a["music/5000_source/5000_source.2dx"][16:]
    assert (target / "8001_source.2dx").read_bytes()[:16] == b"8001_source.2dx".ljust(16, b"\0")
    assert (b / "graphics/s_jacket01_ifs/jk_8001_3_t.png").is_file()
    assert all(5000 not in {int(e.get("id")) for e in db.document.findall("music")} for db in manager.read_dbs(a).values())
    assert old_b["music/5000_target/5000_target.2dx"] == (b / "music/5000_target/5000_target.2dx").read_bytes()
    assert b"preserve this comment" in (b / "others/music_db.merged.xml").read_bytes()
    undo(); assert tree_bytes(a) == old_a and tree_bytes(b) == old_b
    perform(request("delete_song", a, "vox", roots, [songs[0]], songs))
    assert not (a / "music/5000_source").exists() and (a / "music/5001_second").exists()
    assert not (a / "graphics/s_jacket01_ifs/jk_5000_1_t.png").exists()
    undo(); assert tree_bytes(a) == old_a
    perform(request("merge_collection", a, "vox", roots, songs, songs, b))
    assert not list((a / "music").iterdir())
    assert not next(iter(manager.read_dbs(a).values())).document.findall("music")
    assert len(next(iter(manager.read_dbs(b).values())).document.findall("music")) == 4
    undo(); assert tree_bytes(a) == old_a and tree_bytes(b) == old_b
    report.append("VOX: move/delete/merge, cross-mod ID conflicts, all DBs, encoding/comments, thumbnails, 2DX names, unchanged chart/audio payload")

    case = CASES / "single-export"; bind(case)
    temporary = case / "Factory"; packaged = make_mod(temporary, [(5100, "single")])[0]
    a, b = case / "SingleExport", case / "TargetMod"; a.mkdir(); b.mkdir()
    for item in (temporary / "music/5100_single").iterdir():
        shutil.copy2(item, a / item.name)
    for item in (temporary / "graphics/s_jacket01_ifs").iterdir():
        shutil.copy2(item, a / item.name)
    shutil.copy2(temporary / "music_db.xml", a / "music_db.xml")
    song = {**packaged, "collection": str(a), "charts": [str(a / Path(p).name) for p in packaged["charts"]]}
    roots = paths((a, "mod"), (b, "mod")); save_paths(roots)
    original = tree_bytes(a)
    perform(request("move_song", a, "vox", roots, [song], destination=b))
    assert (b / "others/music_db.merged.xml").is_file() and (b / "music/5100_single/5100_single_1n.vox").is_file()
    assert (b / "graphics/s_jacket01_ifs/jk_5100_3_t.png").is_file()
    undo(); assert tree_bytes(a) == original
    report.append("VOX: standalone export imports into standard mod with promoted thumbnails and merged database")

    # Stale review must refuse execution, and a write failure after moves must roll back all assets.
    case = CASES / "failure"; bind(case)
    a, b = case / "A", case / "B"; b.mkdir()
    song = make_ksm(a)
    roots = paths((a, "ksm"), (b, "ksm")); save_paths(roots)
    req = request("move_song", a, "ksm", roots, [song], destination=b)
    plan = manager.make_plan(req); token = plan.response()["token"]
    (a / "Alpha/nov.kson").write_text(json.dumps(kson("Changed")), "utf-8")
    try:
        manager.apply(manager.make_plan({**req, "operation_id": plan.operation_id}), token)
        raise AssertionError("stale plan accepted")
    except ValueError as error:
        assert "变化" in str(error)
    assert not list(b.iterdir())
    before = tree_bytes(a)
    original_write = manager.Transaction.write
    def fail_write(self, path, data):
        raise OSError("injected failure")
    manager.Transaction.write = fail_write
    try:
        try:
            perform(req)
            raise AssertionError("failure not raised")
        except OSError:
            pass
    finally:
        manager.Transaction.write = original_write
    assert tree_bytes(a) == before and not [p for p in b.rglob("*") if p.is_file()]
    assert not list(b.glob(".chart-manager-stage-*"))
    report.append("Transactions: no writes during review, stale plan rejection, rollback after failed database/settings write")

    # A folder link must never redirect management outside the registered library.
    try:
        manager.checked(manager.PROTECTED, exists=False)
        raise AssertionError("protected game path accepted")
    except ValueError:
        pass
    try:
        perform(request("delete_collection", case, "ksm", paths((case, "ksm"))))
        raise AssertionError("folder containing app accepted")
    except ValueError:
        pass
    report.append("Boundaries: original game remains read-only; application/ancestor deletion rejected")
    (TEST / "文件管理验证.json").write_text(json.dumps({"passed": True, "checks": report}, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps({"passed": True, "checks": report}, ensure_ascii=False))
finally:
    # Every recursive cleanup target is a unique test-created directory within this test workspace.
    resolved = CASES.resolve()
    assert resolved.parent == TEST.resolve() and resolved.name.startswith("Cases-")
    if resolved.exists():
        shutil.rmtree(resolved)

if "--prepare-ui" in sys.argv:
    for name in ("UIData", "曲库管理记录"):
        target = (TEST / name).resolve()
        assert target.parent == TEST.resolve()
        if target.exists():
            shutil.rmtree(target)
    data = TEST / "UIData"
    mod_a, mod_b, ksm_a, ksm_b = (data / name for name in ("ModA", "ModB", "KsmA", "KsmB"))
    make_mod(mod_a, [(5000, "alpha"), (5001, "beta")])
    make_mod(mod_b, [(5000, "target")])
    make_ksm(ksm_a, "Alpha", shared=True, ksh=True)
    make_ksm(ksm_a, "Beta", shared=True)
    ksm_b.mkdir()
    sys.path.insert(0, str(WORK.parents[1] / "tools/vendor"))
    from PIL import Image
    for path in data.rglob("*.png"):
        Image.new("RGB", (32, 32), (45, 112, 150)).save(path)
    for name in ("LibraryManager.py", "ModTarget.py", "ksh2kson.exe"):
        shutil.copy2(WORK / name, TEST / name)
    manager.HERE = TEST
    manager.HISTORY = TEST / "曲库管理记录"
    manager.SETTINGS = TEST / "歌曲扫描路径.json"
    save_paths(paths((mod_a, "mod"), (mod_b, "mod"), (ksm_a, "ksm"), (ksm_b, "ksm")))
    print("Prepared isolated GUI dataset")
