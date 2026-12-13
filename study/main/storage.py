"""Study state only. The music editor and its backend remain independent."""
import copy
import hashlib
import json
import os
from pathlib import Path
import random
import re
import threading
import time
import uuid


class StudyError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def require(ok, message, status=400):
    if not ok:
        raise StudyError(message, status)


def rating(value, allow_na=False):
    return (type(value) is int and 1 <= value <= 7) or value == 'unknown' or (allow_na and value == 'na')


def short_text(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 2000


class Store:
    def __init__(self, root, protocol, editor_version, preview=False, testing=False):
        self.root = Path(root)
        self.protocol = copy.deepcopy(protocol)
        self.editor_version = editor_version
        self.preview = preview
        self.testing = testing
        self.transferred = lambda: {}
        self.lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest = self.root / 'study.json'
        if self.manifest.exists():
            saved = json.loads(self.manifest.read_text())
            require(saved['protocol'] == protocol and saved['editorVersion'] == editor_version
                    and saved['preview'] == preview and saved.get('testing', False) == testing,
                    '실험 설정 또는 편집기가 변경되었습니다. 기존 실험을 유지하거나 새 저장 폴더로 실행하세요.')
        else:
            self.write(self.manifest, {'protocol': protocol, 'editorVersion': editor_version,
                                       'preview': preview, 'createdAt': time.time(), **({'testing':True} if testing else {})})
        # Supplementary final questions are versioned without changing existing invitation signatures.
        self.final_survey = json.loads(Path(__file__).with_name('final-survey.json').read_text())
        survey_path = self.root / 'surveys' / (self.final_survey['version'] + '.json')
        if survey_path.exists():
            require(json.loads(survey_path.read_text()) == self.final_survey,
                    '추가 설문 문항이 변경되었습니다. 설문 버전을 갱신해 주세요.')
        else:
            self.write(survey_path, self.final_survey)

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        with tmp.open('w') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def path(self, role, ident):
        require(role in ('participant', 'listener') and re.fullmatch(r'[PL][0-9]{2,4}', ident), '잘못된 번호입니다.')
        return self.root / role / (ident + '.json')

    def get(self, role, ident):
        path = self.path(role, ident)
        require(path.exists(), '참여 링크를 확인해 주세요.', 404)
        return json.loads(path.read_text())

    def all(self, role, include_transferred=False):
        with self.lock:
            excluded = self.transferred() if role == 'participant' and not include_transferred else {}
            return [json.loads(p.read_text()) for p in sorted((self.root / role).glob('*.json')) if p.stem not in excluded]

    def audit(self, event, participant, **details):
        with self.lock:
            with (self.root / 'events.jsonl').open('a') as f:
                f.write(json.dumps({'at': time.time(), 'event': event, 'participant': participant, **details}, ensure_ascii=False) + '\n')
                f.flush()

    def monitor(self, role, ident, data=None):
        self.path(role, ident)
        path = self.root / 'monitor' / (ident + '.json')
        with self.lock:
            value = json.loads(path.read_text()) if path.exists() else {}
            if data is not None:
                value.update(data)
                self.write(path, value)
            return value

    def replay(self, s, body):
        request_id = body.get('requestId')
        if request_id is None:
            return False
        require(isinstance(request_id, str) and re.fullmatch(r'[a-f0-9-]{32,36}', request_id), '저장 요청을 확인해 주세요.')
        digest = hashlib.sha256(json.dumps([body.get('action'), body.get('data', {})], sort_keys=True).encode()).hexdigest()
        for receipt in s.get('receipts', []):
            if receipt['id'] == request_id:
                require(receipt['digest'] == digest, '다른 내용의 저장 요청입니다.', 409)
                return True
        return False

    def receipt(self, s, body):
        if body.get('requestId'):
            digest = hashlib.sha256(json.dumps([body.get('action'), body.get('data', {})], sort_keys=True).encode()).hexdigest()
            s['receipts'] = (s.get('receipts', []) + [{'id': body['requestId'], 'digest': digest}])[-24:]

    def recruitment_capacity(self, researcher):
        path = self.root / 'recruitment-capacity.json'
        settings = json.loads(path.read_text()) if path.exists() else {}
        require(isinstance(settings, dict), '추가 모집 설정을 확인해 주세요.')
        extra = settings.get('additionalPerResearcher', 0)
        require(type(extra) is int and extra >= 0, '추가 모집 인원을 확인해 주세요.')
        overrides = settings.get('additionalByResearcher', {})
        require(isinstance(overrides, dict) and all(
            key in {r['id'] for r in self.protocol.get('researchers', [])}
            and type(value) is int and value >= 0 for key, value in overrides.items()),
            '담당자별 추가 모집 인원을 확인해 주세요.')
        extra = overrides.get(researcher['id'], extra)
        return len(researcher['groups']) + extra

    def recruitment_stops(self):
        # Separate researcher decisions from participant progress and resumable state.
        with self.lock:
            return {p.stem: json.loads(p.read_text()) for p in (self.root / 'recruitment-stops').glob('P*.json')}

    def set_recruitment_stop(self, ident, confirmed):
        require(type(confirmed) is bool, '중단 확인 여부를 확인해 주세요.')
        require(not self.testing, '팀원 테스트에는 대체 모집 설정을 사용하지 않습니다.', 409)
        with self.lock:
            s = self.get('participant', ident)
            require(any(s['group'] in r['groups'] for r in self.protocol.get('researchers', [])),
                    '모집 담당자의 배정 칸을 확인해 주세요.')
            if confirmed:
                require(not any(p['group'] == s['group'] and p['step'] == 'done' for p in self.all('participant')),
                        '이미 완료자가 있는 배정 칸입니다. 대체 모집이 필요하지 않습니다.', 409)
            path = self.root / 'recruitment-stops' / (ident + '.json')
            previous = self.recruitment_stops().get(ident, {})
            if previous.get('confirmed', False) == confirmed:
                return previous
            value = {'participant': ident, 'group': s['group'], 'confirmed': confirmed, 'updatedAt': time.time()}
            self.write(path, value)
            self.audit('recruitment_stop_confirmed' if confirmed else 'recruitment_stop_retracted', ident, group=s['group'])
            return value

    def recruitment_available(self, researcher):
        with self.lock:
            participants = [p for p in self.all('participant') if p['group'] in researcher['groups']]
            if len(participants) >= self.recruitment_capacity(researcher):
                return []
            stops = self.recruitment_stops()
            eligible = []
            for slot in researcher['groups']:
                occupants = [p for p in participants if p['group'] == slot]
                # Empty slots are open. An occupied slot needs explicit confirmation
                # for EVERY occupant; a new replacement reserves it immediately.
                if all(p['step'] != 'done' and stops.get(p['id'], {}).get('confirmed') is True for p in occupants):
                    eligible.append(slot)
            return eligible

    def create_participant(self, ident, group, *, enrollment_key=None):
        with self.lock:
            require(re.fullmatch(r'P[0-9]{2,4}', ident), 'P01과 같은 번호를 입력해 주세요.')
            require(type(group) is int and 1 <= group <= len(self.protocol['groups']), '그룹을 확인해 주세요.')
            require(not self.path('participant', ident).exists(), '이미 발급된 번호입니다.', 409)
            owner = next((r for r in self.protocol.get('researchers', []) if group in r['groups']), None)
            if not self.preview and not self.testing:
                participants = self.all('participant')
                if enrollment_key and owner:
                    require(sum(p['group'] in owner['groups'] for p in participants) < self.recruitment_capacity(owner),
                            '이 초대의 모집이 마감되었습니다. 초대해 준 연구자에게 알려 주세요.', 409)
                    require(not any(p['group'] == group and p['step'] == 'done' for p in participants),
                            '이미 완료자가 있는 배정 칸입니다. 모집 링크에서 다시 시작해 주세요.', 409)
                    require(group in self.recruitment_available(owner),
                            '이 배정 칸은 참여 중이거나 중단 확인을 기다리고 있습니다.', 409)
                else:
                    require(not any(p['group'] == group for p in participants), '이미 사용한 배정 칸입니다. 빈 배정 칸을 선택해 주세요.', 409)
            trials = []
            for condition, clip in self.protocol['groups'][group - 1]:
                trials.append({'condition': condition, 'clip': clip, 'features': copy.deepcopy(self.protocol['conditions'][condition]['features']), 'upstreamCondition': self.protocol['conditions'][condition]['upstreamCondition'], 'versions': [], 'snapshot': {},
                               'startedAt': None, 'guideStartedAt': None, 'guideCompletedAt': None,
                               'revisionStartedAt': None, 'deadline': None, 'final': None,
                               'intentions': {}, 'ratings': {}, 'draft': {}, 'initialHeard': False})
            s = {'id': ident, 'group': group, 'step': 'consent', 'trialIndex': 0, 'trials': trials,
                 'revision': 0, 'createdAt': time.time(), 'updatedAt': time.time(),
                 'preview': self.preview, 'editorVersion': self.editor_version,
                 'protocolVersion': self.protocol['version'], 'finalSurvey': {},
                 'guide': {'startedAt': None, 'completedAt': None}}
            if owner:
                s.update(researcher=owner['id'], researcherName=owner['name'])
            if enrollment_key:
                s['enrollmentKey'] = enrollment_key
            self.write(self.path('participant', ident), s)
            return s

    def artifact(self, ident, trial, version):
        require(re.fullmatch(r'P[0-9]{2,4}', ident) and type(trial) is int and 0 <= trial < len(self.protocol['conditions'])
                and re.fullmatch(r'v[1-9][0-9]{0,3}', version), '잘못된 결과물입니다.')
        return self.root / 'audio' / ident / str(trial) / (version + '.f32')

    def save_audio(self, ident, trial, version, body):
        with self.lock:
            s = self.get('participant', ident)
            require(s['step'] == 'task' and s['trialIndex'] == trial, '현재 과제에만 저장할 수 있습니다.', 409)
            expected = self.protocol['clips'][s['trials'][trial]['clip']]['seconds'] * 44100 * 4
            require(len(body) == expected, '음원 길이가 영상과 다릅니다.')
            p = self.artifact(ident, trial, version)
            if p.exists():
                require(hashlib.sha256(p.read_bytes()).digest() == hashlib.sha256(body).digest(),
                        '이미 저장한 음악 버전을 덮어쓸 수 없습니다.', 409)
                return
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix('.tmp')
            with tmp.open('wb') as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)

    def update_participant(self, ident, body):
        with self.lock:
            s = self.get('participant', ident)
            if self.replay(s, body):
                return s
            require(body.get('revision') == s['revision'], '다른 창에서 진행 상태가 바뀌었습니다. 새로고침해 주세요.', 409)
            action, data = body.get('action'), body.get('data', {})
            require(isinstance(data, dict), '응답 형식을 확인해 주세요.')
            t = s['trials'][s['trialIndex']]
            step = s['step']
            if action == 'consent':
                require(step == 'consent' and data.get('agree') is True, '참여 동의를 확인해 주세요.')
                s.update(step='guide', consentAt=time.time())
                s['guide']['startedAt'] = time.time()
            elif action == 'guide_done':
                require(step == 'guide' and data.get('acknowledged') is True, '사용법 안내를 확인해 주세요.', 409)
                s['guide']['completedAt'] = time.time()
                s['step'] = 'intro'
            elif action == 'condition_guide':
                require(step == 'intro' and s['guide']['completedAt'] is not None
                        and t['condition'] in self.protocol.get('conditionGuides', {}), '과제 안내를 확인해 주세요.', 409)
                t['guideStartedAt'] = time.time()
                s['step'] = 'condition_guide'
            elif action == 'start':
                guided = bool(self.protocol.get('conditionGuides'))
                require(step == ('condition_guide' if guided else 'intro') and s['guide']['completedAt'] is not None,
                        '과제 안내를 확인해 주세요.', 409)
                if guided:
                    require(data.get('acknowledged') is True and t.get('guideStartedAt') is not None,
                            '이번 과제의 사용법을 확인해 주세요.', 409)
                    t['guideCompletedAt'] = time.time()
                s['step'] = 'task'
            elif action == 'task_ready':
                require(step == 'task', '현재 과제를 확인해 주세요.', 409)
                if t['startedAt'] is None:
                    t['startedAt'] = time.time()
                    if t['condition'] != 'C1':
                        t['revisionStartedAt'] = t['startedAt']
                        t['deadline'] = t['startedAt'] + self.protocol['revisionSeconds']
            elif action == 'checkpoint':
                require(step == 'task', '진행 중인 과제가 아닙니다.', 409)
                versions = data.get('versions', [])
                require(isinstance(versions, list) and len(versions) <= 500, '버전 기록을 확인해 주세요.')
                old_ids = [v['id'] for v in t['versions']]
                require([v.get('id') for v in versions[:len(old_ids)]] == old_ids,
                        '저장된 버전이 누락되었습니다. 새로고침해 주세요.', 409)
                require(versions[:len(old_ids)] == t['versions'], '저장된 버전 기록은 변경할 수 없습니다.', 409)
                require(isinstance(data.get('snapshot', {}), dict), '작업 상태를 확인해 주세요.')
                for i, v in enumerate(versions):
                    require(v.get('id') == 'v' + str(i + 1), '버전 순서를 확인해 주세요.')
                    require(v.get('parent') is None or (type(v['parent']) is int and 0 <= v['parent'] < i),
                            '버전 연결을 확인해 주세요.')
                    require(self.artifact(ident, s['trialIndex'], v['id']).exists(), '음원을 먼저 저장해 주세요.')
                require(t['condition'] != 'C1' or len(versions) <= 1, '한 번 생성 조건에서는 결과가 하나입니다.')
                t['versions'] = versions
                t['snapshot'] = data.get('snapshot', {})
                t['initialHeard'] = t['initialHeard'] or bool(data.get('initialHeard'))
                t['lastSavedAt'] = time.time()
            elif action == 'finish':
                require(step == 'task', '진행 중인 과제가 아닙니다.', 409)
                chosen = data.get('version')
                require(chosen in [v['id'] for v in t['versions']], '저장된 음악 버전을 선택해 주세요.')
                require(not t['snapshot'].get('busy'), '진행 중인 작업이 끝난 뒤 선택해 주세요.')
                t.update(final=chosen, endedAt=time.time(), resultId=uuid.uuid4().hex,
                         overrunSeconds=max(0, time.time() - t['deadline']) if t['deadline'] else 0)
                s['step'] = 'intent'
            elif action == 'finish_empty':
                require(step == 'task' and t['deadline'] and time.time() >= t['deadline']
                        and not t['versions'] and not t['snapshot'].get('busy'),
                        '생성 중인 작업과 저장된 음악을 먼저 확인해 주세요.', 409)
                t.update(noOutput=True, noOutputReason='no_completed_music_by_deadline', endedAt=time.time())
                s['step'] = 'intent'
            elif action == 'draft':
                require(step in ('intent', 'ratings', 'final'), '현재 화면에서는 응답을 저장할 수 없습니다.')
                if step == 'final':
                    s['finalDraft'] = data
                    s['finalDraftSavedAt'] = time.time()
                else:
                    t['draft'][step] = data
                    t.setdefault('draftSavedAt', {})[step] = time.time()
            elif action == 'intent':
                require(step == 'intent' and all(short_text(data.get(k)) for k in ('I1', 'I2')),
                        '두 문항에 간략히 적어 주세요.')
                t['intentions'] = {k: data[k].strip() for k in ('I1', 'I2')}
                require(type(data.get('hasTimingIntent')) is bool, '특정 장면·순간 의도 여부를 확인해 주세요.')
                t['hasTimingIntent'] = data['hasTimingIntent']
                s['step'] = 'ratings'
            elif action == 'ratings':
                require(step == 'ratings' and all(rating(data.get('P' + str(i)), i == 2) for i in range(1, 7)),
                        '여섯 문항에 응답해 주세요.')
                t['ratings'] = {k: data[k] for k, _ in self.protocol['ratings']}
                if s['trialIndex'] < len(s['trials']) - 1:
                    s['trialIndex'] += 1
                    s['step'] = 'intro'
                else:
                    s['step'] = 'final'
            elif action == 'final':
                require(step == 'final' and data.get('F1') in dict(self.protocol['preference'])
                        and short_text(data.get('F2')), '선호 방식과 이유를 적어 주세요.')
                require(all(rating(data.get(k)) or data.get(k) == 'unused' for k, _ in self.protocol['featureRatings']), '두 기능의 경험에 응답해 주세요.')
                extra = {}
                survey_version = data.get('finalSurveyVersion')
                keys = [q['id'] for q in self.final_survey['questions']]
                if survey_version is not None or any(k in data for k in keys + ['F5_noTimingAttempt']):
                    require(survey_version == self.final_survey['version'], '설문 화면을 새로 불러와 주세요.', 409)
                    no_timing = data.get('F5_noTimingAttempt')
                    require(type(no_timing) is bool, '장면에 맞춰 본 경험을 확인해 주세요.')
                    for question in self.final_survey['questions']:
                        key, value = question['id'], data.get(question['id'], '')
                        require(isinstance(value, str) and len(value.strip()) <= 2000, '경험 응답은 각 2,000자 이내로 적어 주세요.')
                        require(not question['required'] or (key == 'F5_timingExperience' and no_timing) or short_text(value),
                                '처음 요청을 정리한 경험과 장면에 맞춰 본 경험에 응답해 주세요.')
                        extra[key] = '' if key == 'F5_timingExperience' and no_timing else value.strip()
                    extra['F5_noTimingAttempt'] = no_timing
                # A form opened before this update may still submit the original final questions.
                s.update(finalSurvey={'F1': data['F1'], 'F2': data['F2'].strip(), **{k: data[k] for k, _ in self.protocol['featureRatings']}, **extra},
                         finalSurveyVersion=survey_version or 'legacy', step='done', completedAt=time.time())
            else:
                raise StudyError('지원하지 않는 동작입니다.')
            s.update(revision=s['revision'] + 1, updatedAt=time.time())
            self.receipt(s, body)
            self.write(self.path('participant', ident), s)
            self.audit(action, ident, step=s['step'], trial=s['trialIndex'], revision=s['revision'], versions=len(t['versions']))
            return s

    def results(self, complete_only=False):
        rows = []
        for s in self.all('participant'):
            if complete_only and s['step'] != 'done':
                continue
            for i, t in enumerate(s['trials']):
                if t['final']:
                    rows.append({'participant': s['id'], 'group': s['group'], 'trial': i, **t})
        return rows

    def result(self, result_id):
        result = next((r for r in self.results() if r['resultId'] == result_id), None)
        require(result is not None, '결과물을 찾을 수 없습니다.', 404)
        return result

    def create_listener(self, ident):
        with self.lock:
            require(re.fullmatch(r'L[0-9]{2,4}', ident), 'L01과 같은 번호를 입력해 주세요.')
            require(not self.path('listener', ident).exists(), '이미 발급된 번호입니다.', 409)
            if not self.preview:
                require(len([p for p in self.all('participant') if p['step'] == 'done']) == self.protocol['creatorCount'], '제작 참가자 12명이 완료한 뒤 청취자 링크를 발급해 주세요.')
                require(len(self.results(complete_only=True)) == self.protocol['creatorCount'] * len(self.protocol['conditions']),
                        '음악이 없는 과제가 있습니다. 누락 사유와 청취 평가 대상을 먼저 확인해 주세요.')
                require(len(self.all('listener')) < self.protocol['listenerCount'], '계획한 청취자 4명의 링크가 이미 발급되었습니다.')
            order = [r['resultId'] for r in self.results(complete_only=True)]
            require(order, '제작을 모두 마친 참가자의 결과물이 필요합니다.')
            random.SystemRandom().shuffle(order)
            s = {'id': ident, 'order': order, 'index': 0, 'step': 'consent', 'ratings': {},
                 'createdAt': time.time(), 'updatedAt': time.time(), 'revision': 0,
                 'preview': self.preview, 'protocolVersion': self.protocol['version']}
            self.write(self.path('listener', ident), s)
            return s

    def listener_view(self, s):
        # Do not send maker/condition/intent or the other results before E1 is locked.
        out = {k: s[k] for k in ('id', 'index', 'step', 'revision', 'preview')}
        out['count'] = len(s['order'])
        if s['step'] in ('e1', 'e2'):
            result_id = s['order'][s['index']]
            out['resultId'] = result_id
            if s['step'] == 'e2':
                result = self.result(result_id)
                out['intentions'] = result['intentions']
                out['hasTimingIntent'] = result['hasTimingIntent']
        return out

    def update_listener(self, ident, body):
        with self.lock:
            s = self.get('listener', ident)
            if self.replay(s, body):
                return self.listener_view(s)
            require(body.get('revision') == s['revision'], '다른 창에서 응답이 바뀌었습니다. 새로고침해 주세요.', 409)
            action, data = body.get('action'), body.get('data', {})
            if action == 'consent':
                require(s['step'] == 'consent' and data.get('agree') is True, '참여 동의를 확인해 주세요.')
                s.update(step='e1', consentAt=time.time())
            elif action in ('e1', 'e2'):
                require(s['step'] == action and rating(data.get('value')), '응답 순서와 점수를 확인해 주세요.', 409)
                result_id = s['order'][s['index']]
                entry = s['ratings'].setdefault(result_id, {})
                if action == 'e1':
                    require('E1' not in entry, '확정한 E1 응답은 변경할 수 없습니다.', 409)
                    watched = data.get('watchedSeconds', 0)
                    duration = self.protocol['clips'][self.result(result_id)['clip']]['seconds']
                    require(type(watched) in (int, float) and 0 <= watched <= duration + 1, '시청 기록을 확인해 주세요.')
                    entry.update(E1=data['value'], E1At=time.time(), playbackError=bool(data.get('playbackError')),
                                 heard=data.get('heard') is True, watchedSeconds=watched)
                    s['step'] = 'e2'
                else:
                    has_timing = self.result(result_id)['hasTimingIntent']
                    require(not has_timing or rating(data.get('E3')), '장면·순간의 타이밍 일치를 평가해 주세요.')
                    entry.update(E2=data['value'], E2At=time.time(), E3=data['E3'] if has_timing else 'na', E3At=time.time() if has_timing else None)
                    s['index'] += 1
                    s['step'] = ('done' if s['index'] == len(s['order']) else
                                 'break' if s['index'] % self.protocol['listenerBlockSize'] == 0 else 'e1')
            elif action == 'continue':
                require(s['step'] == 'break', '진행 순서를 확인해 주세요.')
                s['step'] = 'e1'
            else:
                raise StudyError('지원하지 않는 동작입니다.')
            s.update(revision=s['revision'] + 1, updatedAt=time.time())
            self.receipt(s, body)
            self.write(self.path('listener', ident), s)
            self.audit(action, ident, step=s['step'], index=s['index'], revision=s['revision'])
            return self.listener_view(s)
