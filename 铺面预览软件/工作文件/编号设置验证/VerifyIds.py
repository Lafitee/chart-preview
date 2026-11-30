"""Isolated registry, full export, conflict and concurrent-change regression."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4
import wave
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
APP = HERE.parent
sys.path.insert(0, str(APP))
import ExportSong as e
from ModTarget import scan_target
from SongIds import allocate_ids, parse_reserved, scan_registry, SongIdConflict


def database(path, *ids):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('<mdb>' + ''.join(f'<music id="{i}"><info><title_name>Song {i}</title_name><artist_name>Test</artist_name></info></music>' for i in ids) + '</mdb>', 'utf-8')


def run(payload, fail=False):
    result = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(APP / 'ExportSong.py'), '--diagnostics'],
                            input=json.dumps(payload).encode(), capture_output=True, cwd=APP)
    data = json.loads(result.stdout.splitlines()[-1])
    assert bool(result.returncode) == fail, result.stderr.decode('utf-8') + str(data)
    return data


case = HERE / ('Case-' + uuid4().hex)
case.mkdir()
try:
    checks = []
    assert parse_reserved('1-3，5; 7 – 9\n11') == {1, 2, 3, 5, 7, 8, 9, 11}
    for text in ('0', '3072', '5-2', 'abc', '1-5000000'):
        try: parse_reserved(text); raise AssertionError(text)
        except ValueError: pass
    checks.append('manual ranges and invalid inputs')
    game = case / 'game'; (game / 'modules').mkdir(parents=True)
    (game / 'modules/soundvoltex.dll').write_bytes(b'fixture; never loaded')
    database(game / 'data/others/music_db.xml', 1, 1650)
    database(game / 'data/others/music_db.merged.xml', 1883, 1968)
    database(game / 'data_mods/another/others/music_db.merged.xml', 2010)
    external = case / 'external'
    db = external / 'others/music_db.merged.xml'; database(db, 2020, 2025)
    (external / 'music/2030_orphan').mkdir(parents=True)
    (external / 'music/2030_orphan/2030_orphan_1n.vox').write_text('// fixture', 'ascii')
    (external / 'music/2040_empty').mkdir()
    jackets = external / 'graphics/s_jacket01_ifs'; jackets.mkdir(parents=True)
    (jackets / 'jk_2035_1_t.png').write_bytes(b'fixture')
    source = case / 'source'; (source / 'music/0035_KSM_sequence').mkdir(parents=True)
    (source / 'music/0035_KSM_sequence/chart.kson').write_text('{}')
    samples = (e.np.sin(e.np.arange(e.RATE) * 2 * e.np.pi * 330 / e.RATE) * 3000).astype('<i2')
    with wave.open(str(source / 'audio.wav'), 'wb') as audio:
        audio.setparams((1, 2, e.RATE, 0, 'NONE', 'not compressed')); audio.writeframes(samples.tobytes())
    song = {'root': str(source), 'title': 'Id Alpha', 'artist': 'Test', 'charts': []}
    for difficulty in (0, 1):
        data = {'format_version': 1, 'meta': {'title': 'Id Alpha', 'artist': 'Test', 'difficulty': difficulty, 'level': 5},
                'beat': {'bpm': [[0, 120]]}, 'audio': {'bgm': {'filename': 'audio.wav'}},
                'note': {'bt': [[0, [120, 120]], [], [], []], 'fx': [[], []], 'laser': [[], []]}}
        path = source / f'chart{difficulty}.kson'; path.write_text(json.dumps(data), 'utf-8')
        song['charts'].append({'path': str(path)})
    beta = {**song, 'title': 'Id Beta'}
    target = case / 'target'
    common = {'root': str(source), 'target': str(target), 'game_roots': [str(game)],
              'scan_roots': [{'path': str(external), 'kind': 'mod'}, {'path': str(source), 'kind': 'ksm'}],
              'manual_reserved_text': '2-4,2100-2102'}
    planned = run({**common, 'action': 'plan', 'songs': [song, beta]})
    occupied = {r['id'] for r in planned['occupied']}
    assert {1, 2, 3, 4, 1650, 1883, 1968, 2010, 2020, 2025, 2030, 2035, 2040, 2100, 2101, 2102} <= occupied
    assert 35 not in occupied and planned['next_id'] == 2103 and not target.exists()
    checks.append('game base/extra/sibling mods, scan paths, orphan resources, manual reservations; KSM sequence ignored')
    # A free first ID must still fail when a later song in the batch collides.
    result = run({**common, 'songs': [song, beta], 'start_id': 2024}, True)
    assert result['error_code'] == 'id_conflict' and result['conflicts'][0]['id'] == 2025 and not target.exists()
    result = run({**common, 'song': song, 'start_id': 2010}, True)
    assert result['error_code'] == 'id_conflict' and not (source / '转铺').exists()
    result = run({**common, 'songs': [song], 'start_id': 2101}, True)
    assert result['error_code'] == 'id_conflict'
    for start in (0, -1, 3072, '2200', True):
        run({**common, 'songs': [song], 'start_id': start}, True)
    run({**common, 'songs': [song, beta], 'start_id': 3071}, True)
    checks.append('single and full batch-range conflicts before writes; bounds/types rejected')
    # A lower unused gap is deliberately selectable, despite higher occupied IDs.
    single_plan = run({**common, 'target': str(source / '转铺'), 'action': 'plan', 'songs': [song]})
    single = run({**common, 'song': song, 'start_id': 100, 'token': single_plan['token'], 'id_token': single_plan['id_token']})
    report = json.loads((Path(single['path']) / '转铺报告.json').read_text('utf-8'))
    assert report['song_id'] == 100 and len(report['charts']) == 2
    assert ET.fromstring((Path(single['path']) / 'music_db.xml').read_text('cp932')).find('music').get('id') == '100'
    planned = run({**common, 'action': 'plan', 'songs': [song, beta]})
    done = run({**common, 'songs': [song, beta], 'start_id': 2200, 'token': planned['token'], 'id_token': planned['id_token']})
    assert done['songs'] == 2 and done['charts'] == 4
    report = json.loads((target / '转铺报告.json').read_text('utf-8'))
    assert [v['song_id'] for v in report['songs']] == [2200, 2201]
    assert report['start_id'] == 2200 and report['end_id'] == 2201
    gamma = {**song, 'title': 'Id Gamma'}
    # After skipping one duplicate only one ID is needed; 2203 may be reserved.
    planned = run({**common, 'action': 'plan', 'songs': [song, gamma], 'manual_reserved_text': '2203'})
    added = run({**common, 'songs': [song, gamma], 'manual_reserved_text': '2203', 'start_id': 2202,
                 'token': planned['token'], 'id_token': planned['id_token'], 'duplicate_policy': 'skip'})
    assert added['songs'] == 1 and added['skipped'] == 1
    checks.append('custom lower gap, consecutive song IDs, all difficulties, duplicate skipping before allocation')
    planned = run({**common, 'action': 'plan', 'songs': [gamma]})
    database(db, 2020, 2025, 2250)
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in target.rglob('*') if p.is_file()}
    stale = run({**common, 'songs': [gamma], 'duplicate_policy': 'add', 'start_id': 2300,
                 'token': planned['token'], 'id_token': planned['id_token']}, True)
    assert '已变化' in stale['error']
    # Simulate an external library changing after audio rendering but before publication.
    original = e.convert_song
    def convert_and_change(*args, **kwargs):
        result = original(*args, **kwargs)
        database(db, 2020, 2025, 2250, 2251)
        return result
    e.convert_song = convert_and_change
    try:
        try:
            e.export_batch({**common, 'songs': [gamma], 'duplicate_policy': 'add', 'start_id': 2300})
            raise AssertionError('concurrent external change accepted')
        except ValueError as error:
            assert '未发布' in str(error)
    finally:
        e.convert_song = original
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in target.rglob('*') if p.is_file()} == before
    assert not list(target.glob('.ksm-*'))
    checks.append('stale registry rejected; concurrent external change aborts publication without changing target')
    database(db, 3071)
    planned = run({**common, 'action': 'plan', 'songs': [song]})
    assert planned['next_id'] == 3072  # UI may select a free lower gap.
    result = {'passed': True, 'checks': checks, 'real_single_charts': 2, 'real_batch_charts': 4,
              'game_files_modified': False, 'fixture_only': True}
    (HERE / '编号验证结果.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps(result, ensure_ascii=False))
finally:
    resolved = case.resolve(); assert resolved.parent == HERE.resolve() and resolved.name.startswith('Case-')
    shutil.rmtree(resolved)
