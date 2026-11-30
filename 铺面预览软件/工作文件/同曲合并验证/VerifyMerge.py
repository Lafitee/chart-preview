"""Real multi-folder exports, audio markers and per-chart clock validation."""
from bisect import bisect_right
from copy import deepcopy
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from uuid import uuid4
import wave

HERE = Path(__file__).resolve().parent
APP = HERE.parent
sys.path.insert(0, str(APP))
import ExportSong as e
from convert_latent import FFMPEG, RATE, np
from verify_conversion import read_vox


def run(payload, fail=False):
    result = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(APP / 'ExportSong.py'), '--diagnostics'],
                            input=json.dumps(payload).encode(), capture_output=True, cwd=APP)
    output = json.loads(result.stdout.splitlines()[-1])
    assert bool(result.returncode) == fail, result.stderr.decode('utf-8') + str(output)
    return output


def decode(path):
    data = path.read_bytes(); offset = struct.unpack_from('<I', data, 72)[0]
    header, length = struct.unpack_from('<II', data, offset + 4)
    result = subprocess.run([FFMPEG, '-v', 'error', '-i', 'pipe:0', '-f', 'f32le', '-ac', '2', 'pipe:1'],
                            input=data[offset+header:offset+header+length], capture_output=True, check=True)
    return np.frombuffer(result.stdout, dtype='<f4').reshape(-1, 2)


def seconds(doc, stamp):
    signatures = {int(r.split()[0].split(',')[0]): tuple(map(int, r.split()[1:3])) for r in doc['BEAT INFO']}
    last = max(int(stamp.split(',')[0]), *(int(r.split(',')[0]) for r in doc['BPM INFO']))
    starts, units, sig = [Fraction(0)], [], signatures[1]
    for m in range(1, last + 1):
        sig = signatures.get(m, sig); unit = Fraction(192, sig[1]); units.append(unit); starts.append(starts[-1] + sig[0] * unit)
    def tick(s):
        m, b, t = map(int, s.split(',')); return starts[m-1] + (b-1) * units[m-1] + t
    bpms = sorted((tick(r.split()[0]), float(r.split()[1])) for r in doc['BPM INFO'])
    result, stop = 0.0, tick(stamp)
    for i, (start, bpm) in enumerate(bpms):
        end = min(stop, bpms[i+1][0]) if i+1 < len(bpms) else stop
        if end > start: result += float(end-start) * 60 / (48*bpm)
        if end >= stop: break
    return result


case = HERE / ('Case-' + uuid4().hex); case.mkdir()
try:
    samples = np.repeat((.02*np.sin(np.arange(RATE*6)*2*np.pi*220/RATE))[:, None], 2, axis=1).astype(np.float32)
    marker = round(2.194 * RATE); phase = np.arange(RATE//4)/RATE
    chirp = .3*np.sin(2*np.pi*(400*phase+1800*phase**2))
    samples[marker:marker+len(chirp)] = chirp[:, None]
    def wav(path, data):
        with wave.open(str(path), 'wb') as audio:
            audio.setparams((2, 2, RATE, 0, 'NONE', 'not compressed')); audio.writeframes((data*32767).round().astype('<i2').tobytes())
    requests, originals = [], {}
    def song(name, level, offset=0, bpm=150, sig=(4, 4), long=False, ksh=False):
        root = case/name; root.mkdir()
        filename = 'renamed.wav' if name == 'AuthorB' else 'track.wav'
        sound = np.pad(samples, ((0, RATE*2), (0, 0))) if long else samples
        wav(root/filename, sound)
        pulse = 1440 if name == 'AuthorA' else 1515 if name == 'AuthorB' else 960
        data = {'format_version': 1, 'meta': {'title': 'Same Song', 'artist': 'Test', 'difficulty': 3, 'level': level, 'chart_author': name},
                'audio': {'bgm': {'filename': filename, 'offset': offset, 'preview': {'offset': 1900, 'duration': 1000}}},
                'beat': {'bpm': [[0, bpm]], 'time_sig': [[0, list(sig)]]},
                'note': {'bt': [[pulse], [], [], []], 'fx': [[], []], 'laser': [[], []]}}
        if ksh:
            path = root/'chart.ksh'
            path.write_text(f'title=Same Song\nartist=Test\neffect={name}\ndifficulty=extended\nlevel={level}\nt={bpm}\no={offset}\nm={filename}\n--\n0000|00|--\n1000|00|--\n--\n', 'utf-8')
        else:
            path = root/'chart.kson'; path.write_text(json.dumps(data), 'utf-8')
        request = {'root': str(root), 'title': 'Same Song', 'artist': 'Test', 'charts': [{'path': str(path)}]}
        requests.append(request)
        return data, request
    a, ra = song('AuthorA', 7, -206)
    b, rb = song('AuthorB', 10, 300, 200, (3, 4))
    song('AuthorC', 12, ksh=True)
    for name, level in [('AuthorD', 14), ('AuthorE', 16), ('AuthorF', 18), ('AuthorG', 20)]: song(name, level)
    _, long_request = song('LongVersion', 17, long=True)
    copy_root = case/'ExactCopy'; shutil.copytree(case/'AuthorA', copy_root)
    requests.append({**ra, 'root': str(copy_root), 'charts': [{'path': str(copy_root/'chart.kson')}]})
    originals = {p: hashlib.sha256(p.read_bytes()).hexdigest() for r in requests for p in Path(r['root']).iterdir()}
    target = case/'mod'
    payload = {'root': str(case), 'target': str(target), 'songs': requests, 'start_id': 2200}
    plan = run({**payload, 'action': 'plan'})
    assert plan['planned_songs'] == 3 and not plan['duplicates'], plan
    assert '去除 1' in plan['merge_summary']
    result = run({**payload, 'token': plan['token'], 'id_token': plan['id_token'], 'merge_token': plan['merge_token']})
    assert result['songs'] == 3 and result['charts'] == 8
    report = json.loads((target/'转铺报告.json').read_text('utf-8'))
    groups = report['songs']
    assert [len(g['charts']) for g in groups] == [5, 2, 1]
    assert [[c['level'] for c in g['charts']] for g in groups[:2]] == [[7, 10, 12, 14, 16], [18, 20]]
    assert groups[0]['audio_sha256'] == groups[1]['audio_sha256'] != groups[2]['audio_sha256']
    assert {c['chart_author'] for g in groups for c in g['charts']} == {'AuthorA','AuthorB','AuthorC','AuthorD','AuthorE','AuthorF','AuthorG','LongVersion'}
    errors = []
    for group in groups:
        folder = target/'music'/group['game_folder']
        slots = [c['slot'] for c in group['charts']]; assert len(set(slots)) == len(slots)
        assert (folder/'歌曲识别.json').is_file()
        for chart in group['charts']:
            doc = read_vox(folder/chart['file'])
            assert all(int(row.split(',')[0]) >= 2 for t in range(1, 9) for row in doc[f'TRACK{t}'])
            if chart['chart_author'] not in {'AuthorA', 'AuthorB'}: continue
            full = folder/(group['game_folder']+'_'+chart['slot']+'.2dx')
            if not full.is_file(): full = folder/(group['game_folder']+'.2dx')
            audio = decode(full); template = samples[marker:marker+len(chirp), 0]
            n = 1 << (len(audio)+len(template)-1).bit_length()
            correlation = np.fft.irfft(np.fft.rfft(audio[:,0],n)*np.conj(np.fft.rfft(template,n)),n)
            found = int(np.argmax(correlation[:len(audio)-len(template)+1]))
            expected = marker + chart['total_audio_shift_samples']
            assert abs(found-expected) <= 1, (chart['chart_author'], found, expected)
            note_time = seconds(doc, doc['TRACK3'][0].split()[0])
            audio_time = found/RATE
            assert abs(note_time-audio_time) < .001, (chart['chart_author'], note_time, audio_time)
            errors.append({'author': chart['chart_author'], 'offset_ms': chart['source_bgm_offset_ms'],
                           'lead_samples': chart['lead_in']['audio_samples'], 'audio_marker_error_samples': found-expected,
                           'note_audio_error_ms': round((note_time-audio_time)*1000, 4)})
    assert len(errors) == 2 and errors[0]['lead_samples'] != errors[1]['lead_samples']
    repeated = run({**payload, 'action': 'plan'})
    assert len(repeated['duplicates']) == 3
    # Main-audio equality alone must never skip a newly authored chart.
    _, new_chart = song('NewCharter', 21)
    requests.pop()  # This extra charter is tested separately from the original selection.
    fresh = run({**payload, 'songs': [new_chart], 'action': 'plan'})
    assert fresh['planned_songs'] == 1 and not fresh['duplicates']
    # A same-name old package without fingerprints is not silently skipped.
    legacy = case/'legacy'; (legacy/'others').mkdir(parents=True)
    (legacy/'others/music_db.merged.xml').write_text('<mdb><music id="2000"><info><title_name>Same Song</title_name><artist_name>Test</artist_name></info></music></mdb>')
    uncertain = run({**payload, 'target': str(legacy), 'songs': [long_request], 'action': 'plan'})
    assert not uncertain['duplicates'] and '无音频指纹' in uncertain['merge_summary']
    # A chart/audio change after numbering must invalidate that plan.
    changed = Path(ra['charts'][0]['path']); body=json.loads(changed.read_text('utf-8')); body['meta']['chart_author']='Changed'
    changed.write_text(json.dumps(body), 'utf-8')
    failed = run({**payload, 'start_id': 2300, 'merge_token': plan['merge_token'], 'duplicate_policy': 'add'}, True)
    assert '已变化' in failed['error']
    changed.write_bytes(json.dumps(a).encode())
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value for p,value in originals.items())
    # A single-song request containing two files must use the same merge logic.
    single = run({'root': str(case), 'title': 'Same Song', 'artist': 'Test', 'charts': [
        {'path': ra['charts'][0]['path'], 'root': ra['root']}, {'path': rb['charts'][0]['path'], 'root': rb['root']}], 'start_id': 2300})
    single_report = json.loads((Path(single['path'])/'转铺报告.json').read_text('utf-8'))
    assert single['songs'] == 1 and single['charts'] == 2 and len({c['slot'] for c in single_report['charts']}) == 2
    many = run({'root': str(case), 'title': 'Same Song', 'artist': 'Test', 'charts': [
        {**entry, 'root': request['root']} for request in requests for entry in request['charts']], 'start_id': 2400})
    assert many['songs'] == 3 and many['charts'] == 8
    output = {'passed': True, 'input_sources': len(requests), 'merged_songs': 3, 'unique_charts': 8,
              'short_audio_groups': [5,2], 'extended_audio_independent': True, 'same_content_different_filenames_merged': True,
              'same_filename_different_audio_independent': True, 'authors_preserved': True, 'ksh_and_kson': True,
              'decoded_alignment': errors, 'duplicate_chart_copy_removed': True, 'new_charter_not_skipped': True,
              'legacy_unknown_audio_not_skipped': True, 'source_change_invalidates_plan': True,
              'single_export_same_logic': True, 'single_overflow_all_groups_exported': True, 'source_files_unchanged': True}
    (HERE/'合并验证结果.json').write_text(json.dumps(output, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps(output, ensure_ascii=False))
finally:
    resolved=case.resolve(); assert resolved.parent == HERE.resolve() and resolved.name.startswith('Case-')
    shutil.rmtree(resolved)
