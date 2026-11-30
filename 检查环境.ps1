$ErrorActionPreference = 'Stop'
$pythonCommand = Get-Command python.exe -ErrorAction Stop
$checkCode = @'
import json, struct, sys
from pathlib import Path
root=Path(sys.argv[1]).resolve()
assert sys.version_info[:2] == (3,14) and struct.calcsize('P') == 8, 'Python 3.14 x64 is required'
sys.path.insert(0,str(root/'tools/vendor'))
sys.path.insert(0,str(root/'tools'))
app=root/'铺面预览软件/工作文件'
sys.path.insert(0,str(app))
import numpy, PIL, imageio_ffmpeg
import ExportSong, LibraryManager
assert (app/'ksh2kson.exe').is_file(), 'Missing ksh2kson.exe'
assert Path(imageio_ffmpeg.get_ffmpeg_exe()).is_file(), 'Missing FFmpeg'
from SongNames import song_basename
name,notes=song_basename('愛、遠く',2000)
assert name.startswith('2000_') and all(ord(c)<128 for c in name), name
print(json.dumps({'passed':True,'python':sys.version.split()[0],'numpy':numpy.__version__,'pillow':PIL.__version__,'japanese_name':name},ensure_ascii=False))
'@
$checkCode | & $pythonCommand.Source -X utf8 -B - $PSScriptRoot
if ($LASTEXITCODE -ne 0) { throw '检查未通过。请先运行安装依赖.ps1；源码版还需先运行构建软件.ps1。' }
