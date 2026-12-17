"""Only one EXE in the application folder, no Python/tools on PATH."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import time
from uuid import uuid4
import wave
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
APP = HERE.parent
CASE = HERE/('Case-'+uuid4().hex)
CASE.mkdir()
portable = CASE/'独立软件 中文路径'
portable.mkdir()
exe = portable/'可任意改名.exe'
shutil.copy2(HERE/'KSM to SDVX.exe', exe)
cache = CASE/'内置组件'
env = {**os.environ, 'PATH': os.environ['SystemRoot']+'\\System32;'+os.environ['SystemRoot'],
       'PYTHONHOME': str(CASE/'invalid-python'), 'PYTHONPATH': str(CASE/'invalid-package'),
       'DOTNET_ROOT': str(CASE/'invalid-dotnet'), 'DOTNET_ROOT_X64': str(CASE/'invalid-dotnet'),
       'DOTNET_BUNDLE_EXTRACT_BASE_DIR': str(CASE/'dotnet-cache'),
       'CHART_PREVIEW_CACHE_ROOT': str(cache)}
result = {}


def call(flag, request=None, fail=False):
    start = time.perf_counter()
    completed = subprocess.run([str(exe), flag], input=json.dumps(request).encode('utf-8') if request is not None else b'',
        capture_output=True, env=env, timeout=120, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    output = completed.stdout.decode('utf-8').strip()
    if bool(completed.returncode) != fail:
        raise AssertionError(completed.stderr.decode('utf-8',errors='replace')+'\n'+output)
    if fail:
        return output
    return json.loads(output.splitlines()[-1]), time.perf_counter()-start


def audio(path):
    with wave.open(str(path), 'wb') as writer:
        writer.setparams((2,2,44100,0,'NONE','not compressed'))
        writer.writeframes(b''.join(struct.pack('<hh', int(5000*math.sin(i*2*math.pi*330/44100)),
            int(5000*math.sin(i*2*math.pi*330/44100))) for i in range(44100*3)))


try:
    # The host test interpreter is not available to the application under test.
    assert len(list(portable.iterdir())) == 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        checks = list(pool.map(lambda _: call('--runtime-check'), range(2)))
    cold = checks[0][0]
    assert all(check[0]['passed'] and check[0]['isolated'] == 1 for check in checks)
    assert len([p for p in cache.iterdir() if p.is_dir()]) == 1
    runtime = Path(cold['executable']).parent.parent
    assert runtime.is_relative_to(cache)
    assert all(Path(path).is_relative_to(runtime) for path in cold['sys_path'])
    marker = runtime/'.ready'; original_marker = marker.stat().st_mtime_ns
    warm, warm_seconds = call('--runtime-check')
    assert warm['passed'] and marker.stat().st_mtime_ns == original_marker
    assert warm['japanese_name'] == '2000_ai_comma_tooku'
    assert Path(warm['ffmpeg']).is_relative_to(runtime)
    result.update(single_renamed_exe=True, system_python_and_path_ignored=True, private_modules_only=True,
        concurrent_cold_start=True, warm_cache_reused=True, cold_seconds=round(max(t for _,t in checks),3),
        warm_seconds=round(warm_seconds,3))
    sources = CASE/'曲库'; sources.mkdir()
    request_songs = []
    for i, kind in enumerate(['kson','ksh']):
        root=sources/kind; root.mkdir(); audio(root/'main.wav')
        chart=root/('chart.'+kind)
        if kind == 'kson':
            body={'format_version':1,'meta':{'title':'愛、遠く','artist':'Portable Test','difficulty':0,'level':7.5,'chart_author':'A'},
                  'audio':{'bgm':{'filename':'main.wav','offset':-100}},
                  'beat':{'bpm':[[0,150]],'time_sig':[[0,[4,4]]]},
                  'note':{'bt':[[240,[480,240]],[],[],[]],'fx':[[],[]],'laser':[[],[]]}}
            chart.write_text(json.dumps(body,ensure_ascii=False),'utf-8')
        else:
            chart.write_text('title=愛、遠く\nartist=Portable Test\neffect=B\ndifficulty=extended\nlevel=18.7\nt=150\no=250\nm=main.wav\n--\n0000|00|--\n1000|00|--\n--\n','utf-8')
        request_songs.append({'root':str(root),'title':'愛、遠く','artist':'Portable Test','charts':[{'path':str(chart)}]})
    source_hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources.rglob('*') if p.is_file()}
    target=CASE/'portable_mod'
    payload={'root':str(sources),'target':str(target),'songs':request_songs,'start_id':2200}
    plan,_=call('--backend-export',{**payload,'action':'plan'})
    assert plan['planned_songs']==1 and not plan['duplicates']
    converted,_=call('--backend-export',{**payload,'token':plan['token'],'id_token':plan['id_token'],'merge_token':plan['merge_token']})
    assert converted['songs']==1 and converted['charts']==2
    def levels(folder):
        xml=next(folder.rglob('music_db*.xml'))
        song=ET.fromstring(xml.read_text('cp932')).find('music')
        return {slot.tag:int(slot.findtext('difnum')) for slot in song.find('difficulty')}
    assert levels(target)=={'novice':75,'advanced':0,'exhaust':187,'infinite':0}
    music=next((target/'music').iterdir())
    assert music.name.startswith('2200_ai_comma_tooku')
    assert len(list(music.glob('*.vox')))==2 and len(list(music.glob('*.2dx')))>=2
    report=json.loads((target/'转铺报告.json').read_text('utf-8'))['songs'][0]
    assert len(report['charts'])==2 and all(c['lead_in']['audio_samples']>0 for c in report['charts'])
    assert len({c['source_bgm_offset_ms'] for c in report['charts']})==2
    # Simulate a pre-upgrade Mod whose parser kept only the KSH integer.
    ksh=sources/'ksh/chart.ksh'
    original=ksh.read_bytes()
    ksh.write_bytes(original.replace(b'level=18.7',b'level=18'))
    legacy,_=call('--backend-export',{**payload,'action':'plan'})
    assert legacy['duplicates'] and not legacy.get('replace_error')
    ksh.write_bytes(original)
    repeated,_=call('--backend-export',{**payload,'action':'plan'})
    before={p.name:hashlib.sha256(p.read_bytes()).digest() for p in music.glob('*.vox')}
    replaced,_=call('--backend-export',{**payload,'difficulty_generation':6,'duplicate_policy':'replace','token':repeated['token'],
        'id_token':repeated['id_token'],'merge_token':repeated['merge_token'],'replace_token':repeated['replace_token']})
    assert replaced['replaced']==1 and replaced['added']==0
    assert levels(target)=={'novice':7,'advanced':0,'exhaust':18,'infinite':0}
    assert {p.name:hashlib.sha256(p.read_bytes()).digest() for p in music.glob('*.vox')}==before
    assert json.loads((music/'歌曲识别.json').read_text('utf-8'))['difficulty_generation']==6
    for generation,expected in [(6,18),(7,187)]:
        single,_=call('--backend-export',{'root':request_songs[1]['root'],'song':request_songs[1],
                        'start_id':2300+generation,'difficulty_generation':generation})
        assert levels(Path(single['path']))['exhaust']==expected
    result.update(single_and_batch_vi_vii=True,decimal_ksh_and_kson=True,vox_unchanged_by_format=True)
    result.update(ksh_kson_all_difficulties_exported=True, japanese_name=True, audio_and_jackets_generated=True,
        per_chart_offsets_and_empty_lead_in=True, duplicate_replacement=True)
    # Management uses the EXE's real data directory, never the component cache.
    managed=CASE/'待改名曲库'; managed.mkdir(); (managed/'readme.txt').write_text('fixture')
    shutil.copy2(sources/'ksh/chart.ksh',managed/'chart.ksh')
    shutil.copy2(sources/'ksh/main.wav',managed/'main.wav')
    entries=[{'Path':str(managed),'Kind':'ksm','Enabled':True}]
    (portable/'歌曲扫描路径.json').write_text(json.dumps({'Version':1,'Paths':entries}),'utf-8')
    operation={'operation':'rename_collection','source':str(managed),'kind':'ksm','name':'已改名曲库',
               'scan_paths':entries,'selected_songs':[],'songs':[],'mod_collections':[]}
    review,_=call('--backend-manage',operation)
    applied,_=call('--backend-manage',{**operation,'action':'apply','token':review['token'],'operation_id':review['operation_id']})
    renamed=CASE/'已改名曲库'; assert renamed.is_dir() and not managed.exists()
    assert list((portable/'曲库管理记录').glob('*/operation.json'))
    assert not (runtime/'铺面预览软件/工作文件/曲库管理记录').exists()
    undo_review,_=call('--backend-manage',{'operation':'undo'})
    call('--backend-manage',{'operation':'undo','action':'apply','token':undo_review['token'],'operation_id':undo_review['operation_id']})
    assert managed.is_dir() and not renamed.exists()
    result['management_data_stays_with_exe_and_undo_works']=True
    result['management_ksh_reader_is_embedded']=True
    # A damaged private script is detected and rebuilt from the EXE.
    component=runtime/'铺面预览软件/工作文件/RuntimeCheck.py'
    expected_hash=hashlib.sha256(component.read_bytes()).hexdigest()
    component.write_text('this is a corrupted cache file','utf-8')
    repaired,_=call('--runtime-check')
    assert repaired['passed'] and hashlib.sha256(component.read_bytes()).hexdigest()==expected_hash
    assert len(list(cache.glob('*.invalid-*')))==1
    result['corrupt_cache_repaired']=True
    assert all(hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest for path,digest in source_hashes.items())
    assert not [p for p in portable.iterdir() if p.suffix in {'.py','.dll'} or p.name in {'tools','ksh2kson.exe'}]
    result.update(source_files_unchanged=True, no_external_scripts_or_dlls_beside_exe=True, passed=True)
    (HERE/'单文件验证结果.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(result,ensure_ascii=False))
finally:
    resolved=CASE.resolve()
    assert resolved.parent==HERE.resolve() and resolved.name.startswith('Case-')
    shutil.rmtree(resolved)
