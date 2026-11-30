"""Isolated real exports, duplicate identities, resource ownership and rollback."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4
import wave

HERE = Path(__file__).resolve().parent
APP = HERE.parent
sys.path.insert(0, str(APP))
import ExportSong as e
import ModTarget as mt
from SongReplace import replacement_snapshot
from verify_conversion import read_vox
from convert_latent import RATE, np


def hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and not any(part.startswith('.ksm-') for part in p.relative_to(root).parts)}


case = HERE / ('Case-' + uuid4().hex)
case.mkdir()
results = {}
try:
    source = case/'source'; source.mkdir()
    audio = (.1*np.sin(np.arange(RATE*2)*2*np.pi*330/RATE)).astype(np.float32)
    requests = []
    def song(name, title, level, longer=False, ksh=False):
        folder = source/name; folder.mkdir()
        samples = np.pad(audio, (0, RATE)) if longer else audio
        with wave.open(str(folder/'main.wav'), 'wb') as writer:
            writer.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
            writer.writeframes(np.repeat((samples*32767).round().astype('<i2')[:, None], 2, axis=1).tobytes())
        data = {'format_version': 1, 'meta': {'title': title, 'artist': 'Test', 'difficulty': 3, 'level': level, 'chart_author': name},
                'audio': {'bgm': {'filename': 'main.wav', 'offset': level*5}},
                'beat': {'bpm': [[0, 150]], 'time_sig': [[0, [4,4]]]},
                'note': {'bt': [[240, [480, 240]], [], [], []], 'fx': [[], []], 'laser': [[], []]},
                'camera': {'cam': {'body': {'zoom_top': [[0, 0], [240, 1.5], [600, -1]]}}}}
        path = folder/('chart.ksh' if ksh else 'chart.kson')
        if ksh:
            path.write_text(f'title={title}\nartist=Test\neffect={name}\ndifficulty=extended\nlevel={level}\nt=150\no={level*5}\nm=main.wav\n--\nzoom_top=0\n0000|00|--\nzoom_top=150\n1000|00|--\n--\n', 'utf-8')
        else:
            path.write_text(json.dumps(data), 'utf-8')
        request = {'root': str(folder), 'title': title, 'artist': 'Test', 'charts': [{'path': str(path)}]}
        requests.append(request)
        return request
    for i in range(6): song(f'Charter{i}', 'Replace Song', 8+i, ksh=i==2)
    family = requests[:]
    other = song('Other', 'Other Song', 15)
    extended = song('Extended', 'Replace Song', 16, longer=True)
    originals = hashes(source)
    target = case/'mod'
    base = {'root': str(source), 'target': str(target), 'songs': requests[:], 'start_id': 2200,
            'camera_options': {'pitch_gain': 1, 'zoom_gain': 1, 'camera_comfort_limits': False}}
    first = e.export_batch(base)
    assert first['songs'] == 4 and first['charts'] == 8
    db_file = target/'others/music_db.merged.xml'
    (target/'others/music_db.xml').write_bytes(db_file.read_bytes())
    # An unrelated entry exists in only one database and must stay there.
    secondary = mt.read_database(db_file, db_file.read_bytes())
    from xml.etree import ElementTree as ET
    extra = ET.SubElement(secondary.document, 'unrelated_setting', {'value': 'preserve'})
    (target/'others/music_db.xml').write_bytes(mt.encode_database(secondary))
    folders = sorted((target/'music').iterdir())
    old_folder = next(p for p in folders if p.name.startswith('2200_'))
    old_note_rows = {p.name: {f'TRACK{i}': read_vox(p)[f'TRACK{i}'] for i in range(1,9)} for p in old_folder.glob('*.vox')}
    old_camera = {p.name: read_vox(p)['SPCONTROLER'] for p in old_folder.glob('*.vox')}
    old_audio = hashes(old_folder)
    old_audio = {k:v for k,v in old_audio.items() if k.endswith('.2dx')}
    unaffected = {p.name: hashes(p) for p in folders if p.name.startswith(('2202_', '2203_'))}
    payload = {**base, 'songs': family, 'duplicate_policy': 'replace', 'camera_options': {'pitch_gain': .25, 'zoom_gain': .25}}
    plan = e.batch_plan(payload)
    assert len(plan['duplicates']) == 2 and plan['replace_ids'] == [2200,2201] and not plan['replace_error'], plan
    partial = {**payload, 'songs': family[:1]}
    blocked = e.batch_plan(partial)
    assert len(blocked['duplicates']) == 1 and '未包含' in blocked['replace_error'] and not blocked['replace_count']
    before = hashes(target)
    try:
        e.export_batch(partial)
        raise AssertionError('partial replacement accepted')
    except ValueError as error:
        assert '未包含' in str(error)
    assert hashes(target) == before
    results['partial_difficulty_selection_blocked'] = True
    new_charter = song('NewCharter', 'Replace Song', 20)
    independent = e.batch_plan({**payload, 'songs': [new_charter, extended]})
    assert len(independent['duplicates']) == 1 and independent['duplicates'][0]['index'] == 1
    assert independent['replace_ids'] == [2203]
    results['different_audio_and_new_charters_not_misidentified'] = True
    before = hashes(target)
    skipped = e.export_batch({**payload, 'duplicate_policy': 'skip'})
    assert skipped['skipped'] == 2 and skipped['songs'] == 0 and hashes(target) == before
    # An explicitly added duplicate copy must also be updated by replacement.
    copy = e.export_batch({**payload, 'songs': family[:5], 'duplicate_policy': 'add', 'start_id': 2250})
    assert copy['added'] == 1 and copy['replaced'] == 0
    assert e.batch_plan(payload)['replace_ids'] == [2200,2201,2250]
    results['skip_and_add_options_preserved'] = True
    # Stale difficulty audio / thumbnail variants must be removed together.
    (old_folder/(old_folder.name+'_6u.2dx')).write_bytes(b'obsolete difficulty audio')
    extra_atlas = target/'graphics/s_jacket02_ifs'; extra_atlas.mkdir()
    (extra_atlas/'jk_2200_6_t.png').write_bytes(b'obsolete thumbnail')
    (extra_atlas/'jk_2999_1_t.png').write_bytes(b'unrelated thumbnail')
    # No vacant IDs above the highest ID is still fine for replacement only.
    at_limit = {**payload, 'manual_reserved_text': '3071', 'start_id': 3072}
    plan = e.batch_plan(at_limit)
    result = e.export_batch({**at_limit, 'token': plan['token'], 'id_token': plan['id_token'],
                             'merge_token': plan['merge_token'], 'replace_token': plan['replace_token']})
    assert result['added'] == 0 and result['replaced'] == 3 and result['charts'] == 11
    assert not (extra_atlas/'jk_2200_6_t.png').exists() and (extra_atlas/'jk_2999_1_t.png').read_bytes() == b'unrelated thumbnail'
    for p in old_folder.glob('*.vox'):
        doc = read_vox(p)
        assert old_note_rows[p.name] == {f'TRACK{i}': doc[f'TRACK{i}'] for i in range(1,9)}
    assert any(read_vox(p)['SPCONTROLER'] != old_camera[p.name] for p in old_folder.glob('*.vox'))
    assert {k:v for k,v in hashes(old_folder).items() if k.endswith('.2dx')} == old_audio
    results['replacement_only_at_id_limit_keeps_ids'] = True
    results['all_existing_copies_and_difficulties_replaced'] = True
    results['audio_and_note_timing_preserved_camera_updated'] = True
    results['obsolete_resources_removed'] = True
    fresh = song('Fresh', 'Fresh Song', 18)
    mixed = {**payload, 'songs': family+[fresh], 'start_id': 2300}
    plan = e.batch_plan(mixed)
    assert plan['planned_songs'] == 3 and len(plan['duplicates']) == 2 and plan['replace_count'] == 3
    mixed_result = e.export_batch({**mixed, 'token': plan['token'], 'replace_token': plan['replace_token'],
                                  'id_token': plan['id_token'], 'merge_token': plan['merge_token']})
    assert mixed_result['added'] == 1 and mixed_result['replaced'] == 3
    for name, snapshot in unaffected.items(): assert hashes(target/'music'/name) == snapshot
    for path in [db_file, target/'others/music_db.xml']:
        db = mt.read_database(path, path.read_bytes())
        ids = [int(m.get('id')) for m in db.document.findall('music')]
        assert sorted(ids) == [2200,2201,2202,2203,2250,2300] and len(ids) == len(set(ids))
    assert mt.read_database(db_file, (target/'others/music_db.xml').read_bytes()).document.find('unrelated_setting').get('value') == 'preserve'
    assert len(list(target.glob('替换转铺报告_*.json'))) == 2
    results['mixed_replacements_and_new_songs_numbered_separately'] = True
    results['all_database_copies_consistent_unrelated_songs_preserved'] = True
    # Manual and other scan-path ID reservations cannot be bypassed by replace.
    for conflict in [{'manual_reserved_text': '2200'}, {'scan_roots': [str(case/'outside')]}]:
        external = case/'outside'; external.mkdir(exist_ok=True)
        (external/'music_db.xml').write_text('<mdb><music id="2200"><info><title_name>External</title_name></info></music></mdb>')
        request = {**payload, **conflict}
        assert '编号' in e.batch_plan(request)['replace_error']
        before = hashes(target)
        try:
            e.export_batch(request)
            raise AssertionError('external conflict accepted')
        except e.SongIdConflict: pass
        assert hashes(target) == before
    results['manual_and_external_id_conflicts_blocked'] = True
    # An asset edit after the dialog's scan invalidates its replacement token.
    plan = e.batch_plan(payload)
    asset = next(old_folder.glob('*.vox')); original = asset.read_bytes(); stat = asset.stat()
    asset.write_bytes(original+b'\r\n// concurrent edit\r\n')
    try:
        e.export_batch({**payload, 'replace_token': plan['replace_token']})
        raise AssertionError('stale asset accepted')
    except ValueError as error: assert '已变化' in str(error)
    asset.write_bytes(original); os.utime(asset, ns=(stat.st_atime_ns,stat.st_mtime_ns))
    results['concurrent_asset_change_blocked'] = True
    # Fail after generating one song: nothing may have been published yet.
    original_convert = e.convert_song
    calls = [0]
    def conversion_failure(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2: raise ValueError('simulated conversion failure')
        return original_convert(*args, **kwargs)
    before = hashes(target)
    with patch.object(e, 'convert_song', conversion_failure):
        try: e.export_batch(payload); raise AssertionError('conversion failure ignored')
        except ValueError as error: assert 'simulated' in str(error)
    assert hashes(target) == before
    results['conversion_failure_keeps_old_export'] = True
    # Fail while publishing the SECOND database, after songs and DB1 changed.
    original_rename = Path.rename
    fired = [False]
    def publishing_failure(path, destination):
        if not fired[0] and path.name == 'music_db.xml' and 'package' in path.parts and Path(destination).parent == target/'others':
            fired[0] = True
            raise PermissionError('simulated locked database')
        return original_rename(path, destination)
    with patch.object(Path, 'rename', publishing_failure):
        try: e.export_batch(payload); raise AssertionError('publishing failure ignored')
        except PermissionError: pass
    assert fired[0] and hashes(target) == before and not list(target.glob('.ksm-*'))
    results['late_publish_failure_restores_all_databases_and_assets'] = True
    # Ownership checks reject another song accidentally stored in this folder.
    foreign = old_folder/'2998_foreign_3e.vox'; foreign.write_text('foreign')
    assert '其他歌曲' in e.batch_plan(payload)['replace_error']
    foreign.unlink()
    results['foreign_song_resources_not_deleted'] = True
    # Exercise the same JSON/stdin worker protocol used by the EXE.
    worker = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(APP/'ExportSong.py'), '--diagnostics'],
                            input=json.dumps({**payload, 'action': 'plan'}).encode(), capture_output=True, cwd=APP, check=True)
    worker_plan = json.loads(worker.stdout.splitlines()[-1])
    worker = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(APP/'ExportSong.py'), '--diagnostics'],
                            input=json.dumps({**payload, 'token': worker_plan['token'], 'id_token': worker_plan['id_token'],
                                              'merge_token': worker_plan['merge_token'], 'replace_token': worker_plan['replace_token']}).encode(),
                            capture_output=True, cwd=APP, check=True)
    assert json.loads(worker.stdout.splitlines()[-1])['replaced'] == 3
    results['exe_worker_json_protocol'] = True
    # If Windows also denies a rollback, retain the only original for recovery.
    recovery = case/'recovery'; toy = recovery/'music/2000_recovery'; toy.mkdir(parents=True)
    (toy/'歌曲识别.json').write_text(json.dumps({'version': 1, 'title': 'Recovery', 'artist': 'Test',
        'audio_sha256': 'a'*64, 'chart_signatures': ['b'*64]}), 'utf-8')
    (toy/'2000_recovery_3e.vox').write_bytes(b'original')
    (recovery/'others').mkdir()
    (recovery/'others/music_db.merged.xml').write_text('<mdb><music id="2000"><info><ascii>recovery</ascii><title_name>Recovery</title_name></info></music></mdb>')
    state = mt.scan_target(recovery)
    _, token = replacement_snapshot(state, [2000])
    with mt.staging_directory(recovery, '.ksm-append-') as scratch:
        package = scratch/'package'; (package/'music/2000_recovery').mkdir(parents=True); (package/'graphics').mkdir()
        (package/'music/2000_recovery/2000_recovery_3e.vox').write_bytes(b'replacement')
        mt.stage_database(package, state, list(state.database.document.findall('music')), [2000])
        def recovery_failure(path, destination):
            if path == package/state.database_path or path == scratch/'previous/music/2000_recovery':
                raise PermissionError('simulated recovery lock')
            return original_rename(path, destination)
        with patch.object(Path, 'rename', recovery_failure):
            try: mt.publish_package(package, state, [2000], token); raise AssertionError('rollback failure ignored')
            except ValueError as error: assert '未能自动恢复' in str(error)
        assert (scratch/'.ksm-recovery-required').exists()
    assert (scratch/'previous/music/2000_recovery/2000_recovery_3e.vox').read_bytes() == b'original'
    assert scratch.exists()
    results['rollback_failure_retains_recovery_originals'] = True
    # Verify source bytes from the initial inputs, including KSH, remain intact.
    current_sources = hashes(source)
    assert all(current_sources[name] == value for name,value in originals.items())
    results['source_ksm_files_unchanged'] = True
    results['passed'] = True
    (HERE/'替换转铺验证结果.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps(results, ensure_ascii=False))
finally:
    resolved = case.resolve()
    assert resolved.parent == HERE.resolve() and resolved.name.startswith('Case-')
    shutil.rmtree(resolved)
