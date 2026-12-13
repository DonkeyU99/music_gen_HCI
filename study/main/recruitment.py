"""Signed team invitations and atomic allocation of the existing study slots."""
import hashlib
import hmac
import random
import re

try:
    from .storage import require
except ImportError:
    from storage import require


class Recruitment:
    def __init__(self, app):
        self.app, self.store = app, app.store
        self.researchers = app.protocol.get('researchers', [])
        if not self.researchers:
            return
        ids = [r['id'] for r in self.researchers]
        slots = [slot for r in self.researchers for slot in r['groups']]
        require(len(set(ids)) == len(ids) and all(re.fullmatch('[a-z]+', i) for i in ids),
                '연구자 설정을 확인해 주세요.')
        require(sorted(slots) == list(range(1, len(app.protocol['groups']) + 1)),
                '연구자별 배정 칸이 중복되거나 빠져 있습니다.')
        for r in self.researchers:
            orders = {tuple(c for c, _ in app.protocol['groups'][slot - 1]) for slot in r['groups']}
            require(len(orders) == 1, '같은 연구자의 조건 순서가 일치해야 합니다.')

    def token(self, researcher):
        tag = f'recruit:{self.app.study_id}:{researcher}'.encode()
        return researcher + '.' + hmac.new(self.app.secret, tag, hashlib.sha256).hexdigest()

    def resolve(self, token):
        ident = token.split('.')[0]
        researcher = next((r for r in self.researchers if r['id'] == ident), None)
        require(researcher is not None and hmac.compare_digest(token, self.token(ident)),
                '초대 링크를 확인해 주세요.', 403)
        return researcher

    def available(self, researcher):
        participants = [p for p in self.store.all('participant') if p['group'] in researcher['groups']]
        eligible = self.store.recruitment_available(researcher)
        counts = {slot: sum(p['group'] == slot for p in participants)
                  for slot in eligible}
        if not counts:
            return []
        fewest = min(counts.values())
        return [slot for slot, count in counts.items() if count == fewest]

    def info(self, token):
        researcher = self.resolve(token)
        return {'id': researcher['id'], 'name': researcher['name'],
                'available': bool(self.available(researcher)), **({'pending':True} if self.app.recruitment_closed else {})}

    def claim(self, token, request_id):
        researcher = self.resolve(token)
        require(isinstance(request_id, str) and re.fullmatch('[a-f0-9-]{32,36}', request_id),
                '참여 요청을 확인해 주세요.')
        key = hashlib.sha256((researcher['id'] + ':' + request_id).encode()).hexdigest()
        with self.store.lock:
            participants = self.store.all('participant')
            existing = next((p for p in participants if p.get('enrollmentKey') == key), None)
            if existing:
                return existing
            slots = self.available(researcher)
            require(slots, '이 초대의 모집이 마감되었습니다. 초대해 준 연구자에게 알려 주세요.', 409)
            used = {p['id'] for p in participants}
            first = 900 if self.app.preview else 1
            ident = next('P' + str(i).zfill(2) for i in range(first, 10000) if 'P' + str(i).zfill(2) not in used)
            session = self.store.create_participant(ident, random.SystemRandom().choice(slots), enrollment_key=key)
            self.store.audit('recruited', ident, researcher=researcher['id'], group=session['group'])
            return session

    def overview(self):
        participants = self.store.all('participant')
        rows = []
        for r in self.researchers:
            completed = sorted({p['group'] for p in participants if p['group'] in r['groups'] and p['step'] == 'done'})
            target_reached = len(completed) == len(r['groups'])
            rows.append({**r, 'order': [c for c, _ in self.app.protocol['groups'][r['groups'][0] - 1]],
                 'url': self.app.public_url + self.app.base_path + '/study/recruit/' + self.token(r['id']),
                 'assigned': sum(p['group'] in r['groups'] for p in participants),
                 'completed': sum(p['group'] in r['groups'] and p['step'] == 'done' for p in participants),
                 'completedGroups': completed, 'targetReached': target_reached,
                 'availableGroups': self.store.recruitment_available(r),
                 'capacity': self.store.recruitment_capacity(r),
                 'remaining': 0 if target_reached else max(0, self.store.recruitment_capacity(r) - sum(p['group'] in r['groups'] for p in participants))})
        return rows

    def invite_replacement(self, original_id, ident):
        """Admin-only fixed-slot invitation; confirm and reserve under one lock."""
        require(isinstance(original_id, str) and re.fullmatch(r'P[0-9]{2,4}', original_id), '기존 참가자 번호를 확인해 주세요.')
        require(isinstance(ident, str) and re.fullmatch(r'P[0-9]{2,4}', ident), 'P01과 같은 번호를 입력해 주세요.')
        require(not self.app.testing, '팀원 테스트에는 대체 모집 설정을 사용하지 않습니다.', 409)
        key = hashlib.sha256(f'admin-replacement:{original_id}:{ident}'.encode()).hexdigest()
        with self.store.lock:
            original = self.store.get('participant', original_id)
            group = original['group']
            participants = self.store.all('participant')
            existing = next((p for p in participants if p['id'] == ident), None)
            if existing:
                require(existing.get('enrollmentKey') == key and existing['group'] == group,
                        '이미 발급된 번호입니다.', 409)
                return existing
            owner = next((r for r in self.researchers if group in r['groups']), None)
            require(owner is not None, '모집 담당자의 배정 칸을 확인해 주세요.')
            require(sum(p['group'] in owner['groups'] for p in participants) < self.store.recruitment_capacity(owner),
                    '이 초대의 모집이 마감되었습니다. 초대해 준 연구자에게 알려 주세요.', 409)
            occupants = [p for p in participants if p['group'] == group]
            require(not any(p['step'] == 'done' for p in occupants),
                    '이미 완료자가 있는 배정 칸입니다. 대체 모집이 필요하지 않습니다.', 409)
            stops = self.store.recruitment_stops()
            require(all(p['id'] == original_id or stops.get(p['id'], {}).get('confirmed') is True for p in occupants),
                    '이 배정 칸은 참여 중이거나 중단 확인을 기다리고 있습니다.', 409)
            self.store.set_recruitment_stop(original_id, True)
            session = self.store.create_participant(ident, group, enrollment_key=key)
            self.store.audit('replacement_invited', ident, researcher=owner['id'], group=group, replaces=original_id)
            return session
