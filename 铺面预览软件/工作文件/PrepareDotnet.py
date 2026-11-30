"""Get a hash-verified Microsoft SDK locally, without installing it in Windows."""
from pathlib import Path
import hashlib
import json
from urllib.parse import urlparse
from urllib.request import urlopen
from zipfile import ZipFile

APP = Path(__file__).resolve().parent
BUILD = APP/'单文件构建'
VERSION = '10.0.404'
INDEX = 'https://dotnetcli.blob.core.windows.net/dotnet/release-metadata/10.0/releases.json'

if __name__ == '__main__':
    BUILD.mkdir(exist_ok=True)
    target = BUILD/('dotnet-sdk-'+VERSION)
    if not (target/'dotnet.exe').is_file():
        with urlopen(INDEX, timeout=120) as source:
            index = json.load(source)
        sdks = [sdk for release in index['releases'] for sdk in release.get('sdks', [release.get('sdk', {})]) if sdk.get('version') == VERSION]
        if not sdks:
            raise ValueError('Pinned Microsoft SDK was not found in the official release index')
        artifact = next(f for f in sdks[0]['files'] if f['rid'] == 'win-x64' and f['name'].endswith('.zip'))
        if urlparse(artifact['url']).hostname not in {'builds.dotnet.microsoft.com','download.visualstudio.microsoft.com'}:
            raise ValueError('Unexpected SDK download host')
        archive = BUILD/('dotnet-sdk-'+VERSION+'.zip')
        if not archive.is_file():
            temporary = archive.with_suffix('.download')
            try:
                with urlopen(artifact['url'], timeout=180) as source, temporary.open('wb') as destination:
                    while data := source.read(1024*1024): destination.write(data)
                temporary.replace(archive)
            finally:
                temporary.unlink(missing_ok=True)
        if hashlib.sha512(archive.read_bytes()).hexdigest() != artifact['hash']:
            raise ValueError('Microsoft SDK SHA512 verification failed')
        target.mkdir(exist_ok=True)
        with ZipFile(archive) as source:
            for item in source.infolist():
                path = (target/item.filename).resolve()
                if not path.is_relative_to(target.resolve()): raise ValueError('SDK archive path is invalid')
            source.extractall(target)
        (BUILD/'sdk-source.json').write_text(json.dumps({'version':VERSION,'url':artifact['url'],'sha512':artifact['hash']},indent=2),'utf-8')
    print(target/'dotnet.exe')
