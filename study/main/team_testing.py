"""Private, repeatable team trials kept outside the main recruitment/results store."""
import hashlib
import hmac
from http.cookies import SimpleCookie
import json
import re
import time

try:
    from .storage import require
except ImportError:
    from storage import require


class TeamTesting:
    def __init__(self, app):
        self.app, self.store = app, app.store

    def signature(self, tag):
        return hmac.new(self.app.secret, (tag+':'+self.app.study_id).encode(), hashlib.sha256).hexdigest()

    def url(self):
        return self.app.public_url+self.app.base_path+'/#access='+self.signature('team-entry')

    def authorized(self, headers):
        try:
            value = SimpleCookie(headers.get('Cookie', ''))['study_team_access'].value
            expiry, sig = value.split('.')
            return int(expiry) > time.time() and hmac.compare_digest(sig, self.signature('team-session:'+expiry))
        except (KeyError, ValueError):
            return False

    def claim(self, body):
        request, group, tester = body.get('requestId'), body.get('group'), body.get('tester')
        require(isinstance(request, str) and re.fullmatch('[a-f0-9-]{32,36}', request), '테스트 시작 요청을 확인해 주세요.')
        require(type(group) is int and 1 <= group <= len(self.app.protocol['groups']), '배정 칸을 확인해 주세요.')
        owner = next((r for r in self.app.protocol['researchers'] if r['id'] == tester), None)
        require(owner, '테스트 담당자를 선택해 주세요.')
        with self.store.lock:
            rows = self.store.all('participant', include_transferred=True)
            old = next((s for s in rows if s.get('testRequest') == request), None)
            if old:
                require(old['group'] == group and old['tester'] == tester, '같은 시작 요청의 내용이 다릅니다.', 409)
                return old
            used = {s['id'] for s in rows}
            ident = next(('P'+str(i) for i in range(900, 10000) if 'P'+str(i) not in used), None)
            require(ident, '테스트 기록 한도에 도달했습니다.', 409)
            s = self.store.create_participant(ident, group)
            s.update(testing=True, tester=tester, testerName=owner['name'], testRequest=request)
            self.store.write(self.store.path('participant', ident), s)
            self.store.audit('team_test_created', ident, group=group, tester=tester)
            return s

    def feedback(self):
        path = self.store.root / 'feedback.json'
        return json.loads(path.read_text()) if path.exists() else []

    def handle(self, handler, method, path):
        if method == 'POST' and path == '/study/api/testing/access':
            body = json.loads(handler.body(2000))
            token = body.get('token')
            require(isinstance(token, str) and hmac.compare_digest(token, self.signature('team-entry')), '팀원 테스트 링크로 접속해 주세요.', 401)
            expiry = str(int(time.time())+12*3600)
            cookie = 'study_team_access='+expiry+'.'+self.signature('team-session:'+expiry)
            cookie += '; HttpOnly; SameSite=Strict; Path='+self.app.base_path+'/; Max-Age=43200'
            if self.app.public_url: cookie += '; Secure'
            handler.json({'ok': True}, headers={'Set-Cookie': cookie})
        elif path == '/study/api/testing' and method in ('GET', 'POST'):
            require(self.authorized(handler.headers), '팀원 테스트 링크로 접속해 주세요.', 401)
            if method == 'GET':
                handler.json({'ok': True})
            else:
                s = self.claim(json.loads(handler.body(2000)))
                handler.json({'url': self.app.invite_url('participant', s['id']), 'id': s['id']})
        elif path == '/study/api/testing/feedback' and method == 'POST':
            role, ident = handler.auth()
            require(role == 'participant', '테스트 참가 링크에서 의견을 남겨 주세요.', 403)
            body = json.loads(handler.body(12000)); message = body.get('message'); request = body.get('requestId')
            require(isinstance(message, str) and 0 < len(message.strip()) <= 2000, '의견을 2000자 이내로 적어 주세요.')
            require(isinstance(request, str) and re.fullmatch('[a-f0-9-]{32,36}', request), '저장 요청을 확인해 주세요.')
            with self.store.lock:
                rows = self.feedback()
                previous = next((f for f in rows if f['participant'] == ident and f['requestId'] == request), None)
                if previous:
                    require(previous['message'] == message.strip(), '저장 요청의 내용이 다릅니다.', 409)
                else:
                    s = self.store.get(role, ident); trial = s['trials'][s['trialIndex']]
                    rows.append({'requestId':request, 'participant':ident, 'testerName':s.get('testerName', ''), 'at':time.time(),
                                 'step':s['step'], 'trial':s['trialIndex'], 'condition':trial['condition'], 'clip':trial['clip'],
                                 'guidePage':body.get('guidePage') if type(body.get('guidePage')) is int else None,
                                 'message':message.strip(), 'wrapperVersion':self.app.wrapper_version})
                    self.store.write(self.store.root/'feedback.json', rows)
                    self.store.audit('team_feedback', ident, trial=s['trialIndex'])
            handler.json({'ok':True})
        else:
            return False
        return True
