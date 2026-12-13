"""Durable music responses. A disconnected browser can recover without buying another generation."""
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

try:
    from .storage import require, StudyError
    from .policy import features, open_task
except ImportError:
    from storage import require, StudyError
    from policy import features, open_task


class Operations:
    def __init__(self, app):
        self.app, self.store = app, app.store
        self.root = self.store.root / 'operations'
        self.root.mkdir(exist_ok=True)
        # Never silently retry a potentially charged request after a process restart.
        for path in self.root.glob('*.json'):
            op = json.loads(path.read_text())
            if op['status'] == 'running':
                op['status'] = 'ready' if path.with_suffix('.bin').exists() else 'interrupted'
                op['error'] = '서버가 재시작되었습니다. 연구자가 처리 상태를 확인해야 합니다.'
                self.save(op)

    def path(self, ident):
        require(isinstance(ident, str) and re.fullmatch(r'[a-f0-9]{32}', ident), '생성 기록을 확인해 주세요.')
        return self.root / (ident + '.json')

    def get(self, ident, participant=None):
        path = self.path(ident)
        require(path.exists(), '생성 기록을 찾을 수 없습니다.', 404)
        op = json.loads(path.read_text())
        require(participant is None or op['participant'] == participant, '접근할 수 없습니다.', 403)
        return op

    def save(self, op):
        self.store.write(self.path(op['id']), op)

    def all(self, participant=None):
        with self.store.lock:
            ops = [json.loads(p.read_text()) for p in self.root.glob('*.json')]
            excluded = self.store.transferred()
            return sorted([o for o in ops if o['participant'] not in excluded and (participant is None or o['participant'] == participant)], key=lambda o:o['createdAt'])

    def pending(self, participant, trial):
        return next((o for o in reversed(self.all(participant)) if o['trial'] == trial and o['status'] in
                     ('new', 'running', 'ready', 'interrupted')), None)

    def create(self, participant, data):
        with self.store.lock:
            self.path(data.get('id'))
            existing = self.path(data['id'])
            if existing.exists():
                op = self.get(data['id'], participant)
                require(op['trial'] == data.get('trial') and op['kind'] == data.get('kind') and op['meta'] == data.get('meta'),
                        '다른 내용의 생성 요청입니다.', 409)
                return op
            s = self.store.get('participant', participant)
            t = s['trials'][s['trialIndex']]
            require(s['step'] == 'task' and data.get('trial') == s['trialIndex'], '현재 과제를 확인해 주세요.', 409)
            require(not self.pending(participant, s['trialIndex']), '이전 생성의 저장 또는 복구를 먼저 마쳐 주세요.', 409)
            kind, meta = data.get('kind'), data.get('meta')
            require(kind in ('generate', 'edit') and isinstance(meta, dict), '생성 정보를 확인해 주세요.')
            expected_kind = 'edit' if kind == 'edit' else ('regenerate' if t['versions'] else 'generate')
            require(meta.get('kind') == expected_kind, '음악 버전의 종류를 확인해 주세요.')
            require(len(json.dumps(meta)) < 20000, '설명이 너무 깁니다.')
            require(open_task(t), '과제 준비 상태와 남은 시간을 확인해 주세요.', 409)
            capability = features(self.app.protocol, t['condition'])
            require(kind != 'edit' or (capability['range'] and t['versions']), '구간 편집 조건을 확인해 주세요.')
            require(kind != 'generate' or not t['versions'] or capability['regen'], '한 번만 생성할 수 있습니다.')
            require(meta.get('parent') is None if not t['versions'] else type(meta.get('parent')) is int and 0 <= meta['parent'] < len(t['versions']), '기준 음악을 확인해 주세요.')
            if kind == 'edit':
                r = meta.get('range', [])
                require(len(r) == 2 and all(type(x) in (int, float) for x in r) and
                        0 <= r[0] < r[1] <= self.app.protocol['clips'][t['clip']]['seconds'], '수정 구간을 확인해 주세요.')
            op = {'id':data['id'], 'participant':participant, 'trial':s['trialIndex'], 'kind':kind,
                  'meta':meta, 'version':'v' + str(len(t['versions']) + 1), 'createdAt':time.time(), 'status':'new'}
            self.save(op)
            self.store.audit('operation_created', participant, operation=op['id'], trial=op['trial'], kind=kind)
            return op

    def submit(self, ident, participant, path, body, ctype):
        fingerprint = hashlib.sha256(path.encode() + b'\0' + body).hexdigest()
        with self.store.lock:
            op = self.get(ident, participant)
            require(path.split('?')[0] == '/' + op['kind'], '생성 요청이 기록과 다릅니다.', 409)
            if op['status'] != 'new':
                require(op.get('fingerprint') == fingerprint and op['status'] in ('running', 'ready', 'saved'),
                        '이미 처리된 생성입니다. 화면을 다시 불러와 주세요.', 409)
                return op
            with self.app.active_lock:
                require(participant not in self.app.active, '이 참가자의 이전 생성이 끝난 뒤 다시 시도해 주세요.', 409)
                self.app.active.add(participant)
            try:
                op.update(status='running', fingerprint=fingerprint, startedAt=time.time())
                self.save(op)
                threading.Thread(target=self.work, args=(op, path, body, ctype), daemon=True).start()
            except Exception:
                with self.app.active_lock:
                    self.app.active.discard(participant)
                op.update(status='failed', completedAt=time.time(), error='생성을 시작하지 못했습니다. 연구자에게 알려 주세요.')
                self.save(op)
                raise
            return op

    def work(self, op, path, body, ctype):
        ident, participant = op['id'], op['participant']
        try:
            if self.app.expected_model:
                self.app.music_health()
            request = urllib.request.Request(self.app.upstream + path, data=body,
                                              headers={'Content-Type':ctype}, method='POST')
            with urllib.request.urlopen(request, timeout=600) as r:
                result = r.read()
                require(result[:4] == b'RIFF', '음악 서버가 올바른 음원을 반환하지 않았습니다.', 502)
                model = r.headers.get('X-Model', '')
                queue_wait = max(0, float(r.headers.get('X-Music-Queue-Seconds', '0')))
            with self.store.lock:
                dest = self.path(ident).with_suffix('.bin')
                tmp = dest.with_suffix('.tmp')
                with tmp.open('wb') as f:
                    f.write(result); f.flush(); os.fsync(f.fileno())
                os.replace(tmp, dest)
                op = self.get(ident)
                trial = self.store.get('participant', participant)['trials'][op['trial']]
                op.update(status='ready', completedAt=time.time(), model=model, queueWaitSeconds=queue_wait,
                          deadlineOverrunSeconds=max(0, time.time() - trial['deadline']) if trial['deadline'] else 0)
                self.save(op)
                self.store.audit('operation_ready', participant, operation=ident, trial=op['trial'])
        except Exception:
            with self.store.lock:
                op = self.get(ident)
                op.update(status='failed', completedAt=time.time(), error='음악을 만들지 못했습니다. 연구자에게 알려 주세요. 자동으로 다시 요청하지 않았습니다.')
                self.save(op)
                self.store.audit('operation_failed', participant, operation=ident, trial=op['trial'])
        finally:
            with self.app.active_lock:
                self.app.active.discard(participant)

    def grounded(self, ident, participant, result):
        with self.store.lock:
            op = self.get(ident, participant)
            op['grounded'] = json.loads(result)
            self.save(op)

    def acknowledge(self, participant):
        with self.store.lock:
            s = self.store.get('participant', participant)
            for index, trial in enumerate(s['trials']):
                for version in trial['versions']:
                    if version.get('operationId'):
                        op = self.get(version['operationId'], participant)
                        if op['status'] == 'ready':
                            require(op['trial'] == index and op['version'] == version['id'], '생성 버전이 다릅니다.', 409)
                            op.update(status='saved', savedAt=time.time()); self.save(op)

    def cancel(self, ident, participant, reason='', admin=False):
        with self.store.lock:
            op = self.get(ident, participant)
            allowed = ('new', 'interrupted') if admin else ('new',)
            require(op['status'] in allowed, '처리 중이거나 복구할 음원이 있는 생성은 취소할 수 없습니다.', 409)
            op.update(status='cancelled', reason=reason[:1000], cancelledAt=time.time())
            self.save(op)
            self.store.audit('operation_cancelled', participant, operation=ident, reason=reason[:1000])
            return op
