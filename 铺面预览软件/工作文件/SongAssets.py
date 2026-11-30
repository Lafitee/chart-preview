"""Resolve, repair and render the media supplied with a song."""
import os
from pathlib import Path
import re
from textwrap import wrap

from PIL import Image, ImageDraw, ImageFont, ImageOps
from convert_latent import RATE, decode, np

AUDIO_TYPES = {".wav", ".ogg", ".mp3", ".flac", ".opus", ".m4a", ".aac", ".aif", ".aiff"}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
IMAGE_SUFFIX = re.compile(r"[_\-. ](?:b|s|t|preview|thumb(?:nail)?|\d{2,4}(?:x\d{2,4})?)$", re.I)
PREVIEW_NAME = re.compile(r"(?:^|[_\-. ])(?:pre|preview|demo|试听|试听音频)$", re.I)
COVER_NAME = re.compile(r"^(?:jk_|jkt(?:$|[_\-. ])|jak(?:$|[_\-. ])|jacket|cover|album(?:art)?|folder|曲绘|thumb|preview|预览)", re.I)


def safe_file(path, root):
    if path and path.is_file():
        actual = path.resolve()
        if actual.is_relative_to(root):
            return actual
    return None


def named_file(source, name, root, extensions):
    if not name:
        return None
    relative = Path(name)
    for folder in (source.parent, *source.parent.parents):
        if not folder.is_relative_to(root):
            break
        candidate = folder / relative
        if candidate.suffix.lower() in extensions:
            match = safe_file(candidate, root)
            if match:
                return match
        if candidate.parent.is_dir() and candidate.parent.resolve().is_relative_to(root):
            for item in sorted(candidate.parent.iterdir()):
                if item.stem.casefold() == candidate.stem.casefold() and item.suffix.lower() in extensions:
                    match = safe_file(item, root)
                    if match:
                        return match
    return None


def files_in(folders, root, extensions):
    found = []
    for folder in dict.fromkeys(folders):
        for item in sorted(folder.iterdir()):
            if item.suffix.lower() in extensions:
                match = safe_file(item, root)
                if match:
                    found.append(match)
    return list(dict.fromkeys(found))


class SongAudio:
    def __init__(self, root, charts):
        self.root = root
        self.cache = {}
        self.hashes = {}
        self.files = files_in((chart["source"].parent for chart in charts), root, AUDIO_TYPES)
        self.referenced_tracks = []
        self.excluded = set()
        for chart in charts:
            audio = chart["data"].get("audio", {})
            bgm = audio.get("bgm", {})
            main = self.find(chart["source"], bgm.get("filename"))
            if main:
                self.referenced_tracks.append(main)
            sounds = audio.get("key_sound", {})
            names = [
                *sounds.get("fx", {}).get("chip_event", {}),
                *sounds.get("laser", {}).get("slam_event", {}),
                *bgm.get("legacy", {}).get("fp_filenames", []),
                bgm.get("preview", {}).get("filename"), bgm.get("preview_filename"),
            ]
            self.excluded.update(Path(name).stem.casefold() for name in names if name)

    def find(self, source, name):
        return named_file(source, name, self.root, AUDIO_TYPES)

    def read(self, path):
        if not path:
            return None
        if path not in self.cache:
            try:
                audio = decode(path)
                self.cache[path] = audio if len(audio) and np.isfinite(audio).all() else None
            except (OSError, RuntimeError, ValueError):
                self.cache[path] = None
        return self.cache[path]

    def main(self, source, name, warnings, minimum_samples):
        direct = self.find(source, name)
        original = self.read(direct)
        if original is not None:
            if name and Path(name).suffix.lower() != direct.suffix.lower():
                warnings.add(f"主音频改用同名的 {direct.name}")
            return direct, original
        available = [(path, self.read(path)) for path in dict.fromkeys(self.referenced_tracks)
                     if path.stem.casefold() not in self.excluded]
        usable = [(path, audio) for path, audio in available if audio is not None and len(audio) >= minimum_samples]
        if len(usable) != 1:
            usable = []
            for path in self.files:
                stem = path.stem
                if (stem.casefold() in self.excluded or PREVIEW_NAME.search(stem) or
                        re.match(r"^(?:se|fx|sfx|keysound)[_\-. ]", stem, re.I)):
                    continue
                audio = self.read(path)
                if audio is not None and len(audio) >= minimum_samples:
                    usable.append((path, audio))
            usable.sort(key=lambda item: len(item[1]), reverse=True)
            # Prefer a single full track. Short effects must not become the soundtrack.
            if not usable or (len(usable) > 1 and len(usable[0][1]) < 2 * len(usable[1][1])):
                raise ValueError(f"无法确定主音频，请检查铺面引用或歌曲目录：{name or '未指定文件名'}")
        path, audio = usable[0]
        warnings.add(f"主音频缺失，改用同歌目录中的 {path.name}")
        return path, audio

    def preview(self, source, main_path, bgm, audio, shift, warnings):
        settings = bgm.get("preview", {})
        length_ms = settings.get("duration", 10000) or 10000
        length = max(1, min(round(length_ms * RATE / 1000), 10 * RATE))
        named = self.find(source, settings.get("filename") or bgm.get("preview_filename"))
        main_stem = main_path.stem.casefold()
        candidates = [p for p in self.files if p.parent in {main_path.parent, source.parent} and
                      (p.stem.casefold() in {main_stem + "_pre", main_stem + "_preview"} or
                       (p.stem.casefold() in {"pre", "preview", "demo", "试听", "试听音频"}))]
        for path in dict.fromkeys([named, *candidates]):
            if path == main_path:
                continue
            supplied = self.read(path)
            if supplied is not None:
                clip = supplied[:length].copy() * bgm.get("vol", 1.0)
                peak = float(np.max(np.abs(clip)))
                if peak > 0.99:
                    clip *= 0.99 / peak
                warnings.add(f"使用已有试听音频 {path.name}")
                return clip

        # Preview positions are measured in the original audio file, not in
        # chart time. Render independently of the chart's offset/cropped intro.
        original = self.read(main_path)
        preview_audio = original.copy() * bgm.get("vol", 1.0) if original is not None else audio
        peak = float(np.max(np.abs(preview_audio)))
        if peak > 0.99:
            preview_audio *= 0.99 / peak
        length = min(length, len(preview_audio))
        offset = settings.get("offset")
        start = (len(preview_audio) - length) // 3 if offset is None else round(offset * RATE / 1000)
        start = max(0, min(start, len(preview_audio) - length))
        clip = preview_audio[start:start + length].copy()
        if float(np.max(np.abs(clip))) < 0.001 and peak >= 0.001:
            candidates = range(0, max(1, len(preview_audio) - length + 1), max(1, length // 2))
            start = max(candidates, key=lambda i: float(np.mean(preview_audio[i:i+length] ** 2)))
            clip = preview_audio[start:start + length].copy()
            warnings.add("原试听区间接近静音，已改用主音频中的有声区间")
        fade = min(RATE, len(clip) // 2)
        if fade:
            clip[:fade] *= np.linspace(0, 1, fade)[:, None]
            clip[-fade:] *= np.linspace(1, 0, fade)[:, None]
        warnings.add(f"试听音频从主音频裁剪（{start / RATE:.1f} 秒起，{length / RATE:.1f} 秒）")
        return clip


def image_family(path):
    return IMAGE_SUFFIX.sub("", path.stem).casefold()


def declared_images(chart, root):
    source, metadata = chart["source"], chart["meta"]
    referenced = named_file(source, metadata.get("jacket_filename"), root, IMAGE_TYPES)
    selected = safe_file(Path(chart["jacket"]), root) if chart.get("jacket") else None
    return [path for path in (referenced, selected) if path]


def read_image(path, cache):
    if path not in cache:
        try:
            with Image.open(path) as image:
                cache[path] = ImageOps.exif_transpose(image).convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            cache[path] = None
    return cache[path]


def family_images(source, seeds, root, cache, anchor):
    parents = [source.parent, *(p.parent for p in seeds)]
    files = files_in(parents, root, IMAGE_TYPES)
    families = {image_family(p) for p in seeds}
    if anchor:
        families.add(image_family(Path(anchor)))
    exact = [p for p in files if image_family(p) in families]
    covers = [p for p in files if COVER_NAME.match(p.stem)]
    for candidate_group in (seeds + exact, covers, files if len(files) == 1 else []):
        for candidate in candidate_group:
            if read_image(candidate, cache) is not None:
                family = image_family(candidate)
                usable = [p for p in dict.fromkeys([candidate, *files]) if image_family(p) == family]
                return [image for p in usable if (image := read_image(p, cache)) is not None]
    return []


def title_jacket(title):
    image = Image.new("RGB", (676, 676), "#142536")
    painter = ImageDraw.Draw(image)
    painter.rectangle((42, 42, 634, 634), outline="#46667D", width=3)
    painter.line((268, 244, 408, 244), fill="#83E2D0", width=5)
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    font = ImageFont.truetype(str(font_path), 38) if font_path.exists() else ImageFont.load_default(size=38)
    lines = wrap(title, width=13, max_lines=4, placeholder="…")
    painter.multiline_text((338, 339), "\n".join(lines), font=font, fill="#E8F5F4",
                           anchor="mm", align="center", spacing=14)
    return image


def write_jackets(package, charts, root, fallback, title, song_id, thumbnails=None):
    cache, notes = {}, []
    sets = {}
    for chart in charts:
        own_root = chart.get("root", root)
        sets[chart["slot"]] = family_images(chart["source"], declared_images(chart, own_root), own_root,
                                            cache, chart["meta"].get("jacket_filename"))
    default = sets.get("1n") or next((images for images in sets.values() if images), [])
    if not default and fallback:
        source = safe_file(Path(fallback), root)
        if source and read_image(source, cache) is not None:
            default = [cache[source]]
    if not default:
        default = [title_jacket(title)]
        notes.append("缺少可用曲绘，已根据歌名生成占位图")

    slots = {"1n": default, **{slot: images or default for slot, images in sets.items()}}
    for slot, images in slots.items():
        best = max(images, key=lambda img: min(img.size))
        name = f"jk_{song_id:04d}_{slot[0]}"
        completed = []
        for suffix, size in (("", 300), ("_b", 676), ("_s", 108), ("_t", 128)):
            exact = next((img for img in images if img.size == (size, size)), None)
            if exact is None:
                exact = ImageOps.fit(best, (size, size), Image.Resampling.LANCZOS)
                completed.append(str(size))
            path = (thumbnails or package) if suffix == "_t" else package
            exact.save(path / f"{name}{suffix}.png")
        if completed:
            notes.append(f"曲绘 {slot[0]} 槽补齐 {'、'.join(completed)} 像素图片")
    return notes
