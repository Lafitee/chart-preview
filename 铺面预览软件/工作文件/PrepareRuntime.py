"""Build a pinned private Python runtime and all production components."""
from pathlib import Path
import hashlib
import io
import json
import os
import subprocess
from urllib.request import urlopen
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

APP = Path(__file__).resolve().parent
PROJECT = APP.parents[1]
BUILD = APP/'内置运行构建'
PYTHON_URL = 'https://www.python.org/ftp/python/3.14.3/python-3.14.3-embed-amd64.zip'
PYTHON_SHA = 'ad4961a479dedbeb7c7d113253f8db1b1935586b73c27488712beec4f2c894e6'
COMPONENTS = ['ExportSong.py', 'LibraryManager.py', 'ModTarget.py', 'SongAssets.py', 'SongNames.py',
              'LaserAudio.py', 'LaserGate.py', 'SongIds.py', 'SongMerge.py', 'SongReplace.py',
              'VisualEffects.py', 'SpatialEffects.py', 'CameraReadability.py', 'RuntimeCheck.py',
              'ksh2kson.exe', 'KSH组件许可.txt']
VENDORS = ['numpy', 'numpy.libs', 'PIL', 'imageio_ffmpeg', 'numpy-2.5.4.dist-info',
           'pillow-13.0.0.dist-info', 'imageio_ffmpeg-0.7.0.dist-info']


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare():
    BUILD.mkdir(exist_ok=True)
    embedded = BUILD/'python-3.14.3-embed-amd64.zip'
    if not embedded.is_file():
        temporary = embedded.with_suffix('.download')
        try:
            with urlopen(PYTHON_URL, timeout=120) as response:
                data = response.read()
            if sha(data) != PYTHON_SHA:
                raise ValueError('Official Python download checksum mismatch')
            temporary.write_bytes(data)
            temporary.replace(embedded)
        finally:
            temporary.unlink(missing_ok=True)
    if sha(embedded.read_bytes()) != PYTHON_SHA:
        raise ValueError('Embedded Python archive checksum mismatch')
    files = {}
    with ZipFile(embedded) as archive:
        for item in archive.infolist():
            if not item.is_dir() and not item.filename.endswith('._pth'):
                files['python/'+item.filename] = archive.read(item)
    # _pth isolates this interpreter from global Python, PATH and PYTHONPATH.
    files['python/python314._pth'] = ('python314.zip\n.\n../tools/vendor\n../romaji\n'
        '../铺面预览软件/工作文件\n../tools\nimport site\n').encode('utf-8')
    for name in COMPONENTS:
        files['铺面预览软件/工作文件/'+name] = (APP/name).read_bytes()
    for name in ['convert_latent.py', 'verify_conversion.py']:
        files['tools/'+name] = (PROJECT/'tools'/name).read_bytes()
    for name in VENDORS:
        root = PROJECT/'tools/vendor'/name
        if not root.is_dir():
            raise ValueError('Missing build dependency: '+name)
        for path in sorted(root.rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts and 'tests' not in path.relative_to(root).parts:
                files['tools/vendor/'+path.relative_to(PROJECT/'tools/vendor').as_posix()] = path.read_bytes()
    with ZipFile(PROJECT/'tools/reference/romaji-component.zip') as romaji:
        for item in romaji.infolist():
            if not item.is_dir() and '__pycache__' not in item.filename.split('/'):
                files['romaji/'+item.filename] = romaji.read(item)
        gpl = next(item for item in romaji.infolist() if item.filename.endswith('/COPYING') and 'pykakasi' in item.filename)
        files['licenses/FFmpeg-GPL-3.0.txt'] = romaji.read(gpl)
    files['licenses/KSH组件许可.txt'] = (APP/'KSH组件许可.txt').read_bytes()
    sdk = APP/'单文件构建/dotnet-sdk-10.0.404'
    for name in ['LICENSE.txt', 'ThirdPartyNotices.txt']:
        if (sdk/name).is_file():
            files['licenses/dotnet/'+name] = (sdk/name).read_bytes()
    ffmpeg = PROJECT/'tools/vendor/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v7.1.exe'
    license_result = subprocess.run([str(ffmpeg), '-L'], capture_output=True,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True)
    files['licenses/FFmpeg-build.txt'] = license_result.stdout+license_result.stderr
    files['licenses/组件说明.txt'] = '''内置组件：CPython 3.14.3、NumPy 2.5.4、Pillow 13.0.0、imageio-ffmpeg 0.7.0、FFmpeg 7.1、KSH 读取器，以及 pykakasi 等日语转写源码。
Python：https://www.python.org/downloads/release/python-3143/ 。原许可位于 python/LICENSE.txt。
NumPy、Pillow、imageio-ffmpeg 的许可在 tools/vendor 的对应 dist-info/licenses 中。
日语转写源码和原许可保留在 romaji 中；pykakasi 标注 GPL-3.0-or-later。
FFmpeg 为 gyan.dev 7.1 essentials 构建，配置及 GPLv3 原文随附；源码及构建来源：https://ffmpeg.org/ 、https://www.gyan.dev/ffmpeg/builds/ 。
KSH 读取器的 libkson、JSON 和 C++ 运行库原许可见 KSH组件许可.txt。
未替本软件整体指定新的开源许可证。所有组件均在本地运行，不会在启动时联网下载。
'''.encode('utf-8')
    entries = [{'path': name, 'bytes': len(data), 'sha256': sha(data)} for name, data in sorted(files.items())]
    content_id = sha(json.dumps(entries, ensure_ascii=True, sort_keys=True).encode())
    archive_path, manifest_path = BUILD/'runtime.zip', BUILD/'runtime-manifest.json'
    if archive_path.is_file() and manifest_path.is_file():
        old = json.loads(manifest_path.read_text('utf-8'))
        if old.get('content_id') == content_id and old.get('bundle_sha256') == sha(archive_path.read_bytes()):
            print(json.dumps({'cached': True, 'bundle': str(archive_path), 'files': len(entries), 'bytes': archive_path.stat().st_size}))
            return
    temporary = BUILD/'runtime.new.zip'
    with ZipFile(temporary, 'w', ZIP_DEFLATED, compresslevel=6) as output:
        for name, data in sorted(files.items()):
            item = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            item.compress_type = ZIP_DEFLATED
            output.writestr(item, data, compresslevel=6)
    manifest = {'version': 1, 'content_id': content_id, 'bundle_sha256': sha(temporary.read_bytes()),
                'python': '3.14.3', 'architecture': 'win-x64', 'files': entries}
    temporary.replace(archive_path)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=True, separators=(',', ':')), 'utf-8')
    print(json.dumps({'cached': False, 'bundle': str(archive_path), 'files': len(entries),
                      'bytes': archive_path.stat().st_size, 'unpacked_bytes': sum(e['bytes'] for e in entries)}))


if __name__ == '__main__':
    prepare()
