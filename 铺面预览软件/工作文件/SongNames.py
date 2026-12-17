"""Build readable ASCII names for the resources referenced by music_db.xml."""

import atexit
from functools import cache
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unicodedata
from zipfile import BadZipFile, ZipFile, is_zipfile


KANA = r"\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff"
KANJI = r"\u3005-\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af"
JAPANESE = re.compile(f"[{KANA}{KANJI}]+")
KANA_READING = re.compile(f"[{KANA}]+")
PARTS = re.compile(rf"[{KANA}{KANJI}]+|[A-Za-z0-9]+|[\s_]+|.", re.DOTALL)
ASCII_WORDS = re.compile(r"[A-Za-z0-9]+")
WIDTH = {code: unicodedata.normalize("NFKC", chr(code)) for code in range(0xFF01, 0xFFA0)}
KANJI_VARIANTS = str.maketrans({"𠮷": "吉", "髙": "高", "﨑": "崎"})
SYMBOLS = {
    "&": "and", "@": "at", "#": "hash", "$": "dollar", "%": "percent", "+": "plus",
    "-": "hyphen", "−": "minus", "=": "equals", "×": "times", "÷": "divided_by",
    "*": "asterisk", "/": "slash", "\\": "backslash", "|": "pipe", ".": "dot",
    ",": "comma", "、": "comma", "。": "period", "・": "middle_dot", ":": "colon",
    ";": "semicolon", "!": "exclamation", "?": "question_mark", "'": "apostrophe",
    "\"": "quote", "~": "tilde", "〜": "tilde", "^": "caret", "`": "backtick",
    "<": "less_than", ">": "greater_than", "(": "left_parenthesis", ")": "right_parenthesis",
    "[": "left_bracket", "]": "right_bracket", "{": "left_brace", "}": "right_brace",
    "★": "star", "☆": "star", "♡": "heart", "♥": "heart", "❤": "heart", "∞": "infinity",
    "♪": "music_note", "♫": "music_notes", "†": "dagger", "‡": "double_dagger",
    "©": "copyright", "®": "registered", "™": "trademark", "…": "ellipsis",
}
MAX_SLUG_LENGTH = 32


def normalized(text):
    text = unicodedata.normalize("NFC", text.translate(WIDTH))
    return "".join(
        unicodedata.normalize("NFKD", char).encode("ascii", "ignore").decode("ascii") or char
        if unicodedata.name(char, "").startswith("LATIN ") else char
        for char in text if unicodedata.category(char) not in {"Cc", "Cf", "Mn"} or char.isspace()
    )


@cache
def romaji_dictionary():
    # The single-EXE runtime already carries the complete private component.
    # Keep the appended-ZIP fallback for source/development invocations.
    try:
        from pykakasi import kakasi
        return kakasi()
    except ImportError:
        pass
    executable = Path(__file__).with_name("KSM to SDVX.exe")
    if not is_zipfile(executable):
        executable = Path(__file__).resolve().parents[2] / "tools/reference/romaji-component.zip"
    component = TemporaryDirectory(prefix="sdvx-romaji-")
    try:
        with ZipFile(executable) as bundle:
            bundle.extractall(component.name)
        sys.path.insert(0, component.name)
        from pykakasi import kakasi
        dictionary = kakasi()
    except (FileNotFoundError, BadZipFile, ImportError) as error:
        component.cleanup()
        raise RuntimeError("无法读取内置日语转写组件，请使用完整的 KSM to SDVX.exe") from error
    atexit.register(component.cleanup)
    return dictionary


def romanize(text, notes):
    text = text.translate(KANJI_VARIANTS)
    words, offset, unread = [], 0, False
    for item in romaji_dictionary().convert(text):
        original = item["orig"]
        start = text.find(original, offset)
        if not original or start < 0:
            continue
        if start > offset:
            words.append("kanji")
            unread = True
        reading = ASCII_WORDS.findall(item["hepburn"].lower())
        words.extend(reading or ["kanji"])
        unread |= not reading
        offset = start + len(original)
    if offset < len(text):
        words.append("kanji")
        unread = True
    if unread:
        notes.add("歌名含词典未识别的日语字，资源名以 kanji 代替该字")
    return words


def symbol_name(char, notes):
    if char in SYMBOLS:
        return SYMBOLS[char]
    name = unicodedata.name(char, "")
    if name.startswith("GREEK ") and " LETTER " in name:
        name = name.split(" LETTER ", 1)[1].replace("LAMDA", "LAMBDA")
    if not name:
        notes.add("歌名含没有通用英文名的字符，资源名使用 symbol")
        return "symbol"
    return "_".join(ASCII_WORDS.findall(name.lower()))


def song_basename(title, song_id, readings=(), max_slug_length=MAX_SLUG_LENGTH):
    parts = PARTS.findall(normalized(title))
    japanese = [part for part in parts if JAPANESE.fullmatch(part)]
    kana = []
    for reading in readings:
        if not isinstance(reading, str) or not japanese:
            continue
        text = normalized(reading)
        groups = KANA_READING.findall(text)
        # Transliteration fields can contain translations. Only align explicit kana readings.
        if all(not char.isalnum() for char in KANA_READING.sub("", text)):
            if len(japanese) == 1 and groups:
                groups = [" ".join(groups)]
            if len(groups) == len(japanese):
                kana = groups
                break

    notes, words = set(), []
    kana = iter(kana or japanese)
    lower = bool(japanese)
    for part in parts:
        if JAPANESE.fullmatch(part):
            for text in next(kana).split():
                words.extend(romanize(text, notes))
        elif ASCII_WORDS.fullmatch(part):
            words.append(part)
        elif not part.replace("_", " ").isspace():
            words.append(symbol_name(part, notes))
            lower = True

    slug = "_".join(words) or "untitled"
    if len(slug) > max_slug_length:
        short = slug[:max_slug_length + 1].rsplit("_", 1)[0]
        slug = short if len(short) <= max_slug_length and short else slug[:max_slug_length]
        notes.add("资源名已缩短至文件名长度上限")
    return f"{song_id:04d}_{slug.lower() if lower else slug}", sorted(notes)
