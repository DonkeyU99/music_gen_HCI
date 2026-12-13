"""Adopt explicitly approved real-API team records; run with the study server stopped.

Original test files remain as an archive. The main record becomes authoritative,
including requests sent through the participant's original /try link.
"""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

try:
    from .storage import require
except ImportError:
    from storage import require


def digest(data):
    return hashlib.sha256(data).hexdigest()


def adopt(main_root, test_root, participants, researcher):
    main, source = Path(main_root).resolve(), Path(test_root).resolve()
    require(main != source and participants and len(participants) == len(set(participants)), '서로 다른 저장 공간과 참가자 번호를 확인해 주세요.')
    require(all(re.fullmatch(r'P[0-9]{2,4}', p) for p in participants), '참가자 번호를 확인해 주세요.')
    with ExitStack() as stack:
        for root in sorted([main, source]):
            lease = stack.enter_context((root / '.server.lock').open('a'))
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('스터디 서버를 안전하게 중지한 뒤 반영해 주세요.')
        manifests = [json.loads((root / 'study.json').read_text()) for root in [main, source]]
        target, original = manifests
        require(not target.get('preview') and not target.get('testing') and original.get('testing') and not original.get('preview'), '실제 API 테스트 기록만 본실험에 반영할 수 있습니다.')
        require(all(target[k] == original[k] for k in ['protocol', 'editorVersion']), '영상·조건·편집기 설정이 다릅니다.')
        registry_path = main / 'participant-imports.json'
        registry = json.loads(registry_path.read_text()) if registry_path.exists() else {}
        pending = main / 'participant-import.pending.json'
        require(not pending.exists(), '미완료 반영 기록을 먼저 복구해 주세요.')
        if all(p in registry for p in participants):
            require(all(registry[p]['researcher'] == researcher and registry[p]['sourceStudyHash'] == digest((source / 'study.json').read_bytes()) for p in participants), '기존 반영 기록과 요청이 다릅니다.')
            return {p: registry[p] for p in participants}
        require(not any(p in registry for p in participants), '일부만 이미 반영된 요청입니다. 남은 참가자만 지정해 주세요.')
        existing = [json.loads(p.read_text()) for p in (main / 'participant').glob('*.json')]
        source_events = (source / 'events.jsonl').read_bytes()
        events = [json.loads(line) for line in source_events.splitlines()]
        files, records, groups = {}, {}, set()
        at = time.time()
        for ident in participants:
            raw = (source / 'participant' / (ident + '.json')).read_bytes()
            s = json.loads(raw)
            require(s['id'] == ident and s.get('tester') == researcher and s.get('researcher') == researcher and not s.get('preview'), '담당자와 실제 참가자 기록을 확인해 주세요.')
            group = s['group']
            require(group not in groups and not any(p['group'] == group or p['id'] == ident for p in existing), '이미 사용 중인 본실험 번호 또는 배정 칸입니다.')
            groups.add(group)
            require([[t['condition'], t['clip']] for t in s['trials']] == target['protocol']['groups'][group - 1], '과제·영상 배정이 다릅니다.')
            paths = [source / 'participant' / (ident + '.json')]
            paths += list((source / 'audio' / ident).rglob('*.f32'))
            monitor = source / 'monitor' / (ident + '.json')
            if monitor.exists():
                paths.append(monitor)
            ops = []
            for path in (source / 'operations').glob('*.json'):
                op = json.loads(path.read_text())
                if op['participant'] != ident:
                    continue
                require(op['status'] in ('saved', 'failed', 'cancelled'), '미완료 생성 요청이 있어 반영하지 않았습니다.')
                ops.append(op)
                paths.append(path)
                require(op['status'] != 'saved' or path.with_suffix('.bin').is_file(), '저장된 생성 응답이 누락되었습니다.')
                if path.with_suffix('.bin').exists():
                    paths.append(path.with_suffix('.bin'))
            for i, trial in enumerate(s['trials']):
                for version in trial['versions']:
                    audio = source / 'audio' / ident / str(i) / (version['id'] + '.f32')
                    require(audio.is_file() and audio.stat().st_size > 0, '저장된 음원이 누락되었습니다.')
                    if version.get('operationId'):
                        require(any(o['id'] == version['operationId'] and o['status'] == 'saved' and o['trial'] == i and o['version'] == version['id'] for o in ops), '음원과 생성 로그가 일치하지 않습니다.')
            hashes = {}
            for path in paths:
                rel = path.relative_to(source)
                require(not (main / rel).exists(), '본실험 파일과 충돌합니다.')
                files[rel] = path.read_bytes()
                hashes[str(rel)] = digest(files[rel])
            archive = Path('imports') / ident
            selected_events = b''.join(json.dumps(e, ensure_ascii=False).encode() + b'\n' for e in events if e.get('participant') == ident or e.get('event') == 'server_started')
            files[archive / 'participant.json'] = raw
            files[archive / 'study.json'] = (source / 'study.json').read_bytes()
            files[archive / 'events.jsonl'] = selected_events
            records[ident] = {'source': 'team-test-v1', 'sourceStudyHash': digest((source / 'study.json').read_bytes()),
                              'sourceEventsHash': digest(source_events), 'researcher': researcher, 'group': group,
                              'importedAt': at, 'originalStep': s['step'], 'files': hashes}
        audit_path = main / 'events.jsonl'
        previous_audit = audit_path.read_bytes() if audit_path.exists() else b''
        imported_events = [dict(e, sourceStudy='team-test-v1', importedAt=at) for e in events if e.get('participant') in participants]
        imported_events += [{'at': at, 'event': 'participant_imported', 'participant': p, 'group': records[p]['group'], 'sourceStudy': 'team-test-v1'} for p in participants]
        files[Path('events.jsonl')] = previous_audit + b''.join(json.dumps(e, ensure_ascii=False).encode() + b'\n' for e in imported_events)
        files[Path('participant-imports.json')] = json.dumps({**registry, **records}, ensure_ascii=False, indent=2).encode()
        # Stage and verify everything before publishing. The journal blocks startup
        # after a process/power failure, so incomplete copies are never collected.
        with tempfile.TemporaryDirectory(dir=main.parent, prefix='study-import-') as folder:
            stage = Path(folder)
            for rel, data in files.items():
                dest = stage / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open('wb') as f:
                    f.write(data); f.flush(); os.fsync(f.fileno())
                require(digest(dest.read_bytes()) == digest(data), '복사 검증에 실패했습니다.')
            pending.write_text(json.dumps({'participants': participants, 'files': [str(p) for p in files], 'auditBytes': len(previous_audit)}))
            published = []
            try:
                for rel in files:
                    dest = main / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(stage / rel, dest)
                    published.append(rel)
                pending.unlink()
            except BaseException:
                for rel in published:
                    if str(rel) == 'events.jsonl':
                        audit_path.write_bytes(previous_audit)
                    elif str(rel) == 'participant-imports.json' and registry:
                        registry_path.write_text(json.dumps(registry))
                    else:
                        (main / rel).unlink(missing_ok=True)
                pending.unlink()
                raise
        return records


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--main', required=True)
    parser.add_argument('--test', required=True)
    parser.add_argument('--researcher', required=True)
    parser.add_argument('participants', nargs='+')
    args = parser.parse_args()
    result = adopt(args.main, args.test, args.participants, args.researcher)
    print(json.dumps({p: {'group': r['group'], 'step': r['originalStep']} for p, r in result.items()}, ensure_ascii=False))
