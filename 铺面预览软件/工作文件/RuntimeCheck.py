"""Private-runtime diagnostics; only runs when explicitly requested."""
from pathlib import Path
import json
import subprocess
import sys
import numpy as np
import PIL
import imageio_ffmpeg
from SongNames import song_basename

if __name__ == '__main__':
    name, _ = song_basename('愛、遠く', 2000)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    output = subprocess.run([ffmpeg, '-version'], capture_output=True, check=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.decode('utf-8', 'replace')
    print(json.dumps({'passed': True, 'python': sys.version.split()[0], 'executable': sys.executable,
        'isolated': sys.flags.isolated, 'sys_path': sys.path, 'numpy': np.__version__, 'pillow': PIL.__version__,
        'ffmpeg': ffmpeg, 'ffmpeg_version': output.splitlines()[0], 'japanese_name': name,
        'data_directory': __import__('os').environ.get('CHART_PREVIEW_DATA_DIR')}, ensure_ascii=True), flush=True)
