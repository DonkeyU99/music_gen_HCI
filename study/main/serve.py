"""Independent study server. No changes to the shared editor/server are needed.

Preview: python study/main/serve.py --preview --port 8871
Live: set STUDY_SECRET, then pass --upstream. Researchers enter via a signed private link.
"""
import argparse
import array
import csv
import fcntl
import hashlib
import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import tempfile
import urllib.error
import urllib.request
from urllib.parse import parse_qs, unquote, urlparse
import wave
import weakref
import zipfile

if __package__:
    from .admin_access import access_token, access_url
    from .storage import Store, StudyError, require
    from .operations import Operations
    from .policy import features, open_task, validate_live_clips
    from .recruitment import Recruitment
    from .team_testing import TeamTesting
    from .review import Review
else:
    from admin_access import access_token, access_url
    from storage import Store, StudyError, require
    from operations import Operations
    from policy import features, open_task, validate_live_clips
    from recruitment import Recruitment
    from team_testing import TeamTesting
    from review import Review

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
STATIC = {'team-testing.js', 'app.js', 'common.js', 'participant.js', 'listener.js', 'admin.js', 'recruit.js', 'admin-recruitment.js', 'admin-results.js',
          'editor-policy.js', 'four-condition-translations.js', 'editor-bridge.js', 'editor-bootstrap.js', 'editor-guide.js', 'editor-recovery.js', 'i18n.js', 'translations.js', 'style.css', 'index.html'}
PROXY_POST = {'/generate', '/edit', '/analyze', '/suggest', '/compose', '/suggest_edit', '/augment', '/classify_edit', '/chips'}


def wav_bytes(raw):
    samples = array.array('f')
    samples.frombytes(raw)
    if sys.byteorder != 'little':
        samples.byteswap()
    pcm = array.array('h', (max(-32768, min(32767, round(v * 32767))) for v in samples))
    if sys.byteorder != 'little':
        pcm.byteswap()
    out = io.BytesIO()
    with wave.open(out, 'wb') as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(44100)
        f.writeframes(pcm.tobytes())
    return out.getvalue()


class App:
    def __init__(self, out, preview=False, upstream=None, seconds=None, expected_model=None, connect_only=False, public_url=None, preview_templates=False, protocol_path=None, testing=False, recruitment_closed=False, review_dir=None):
        self.preview, self.upstream = preview, upstream.rstrip('/') if upstream else None
        self.expected_model, self.connect_only = expected_model, connect_only
        self.preview_templates = preview_templates
        self.testing, self.base_path = testing, '/try' if testing else ''
        self.recruitment_closed = recruitment_closed
        self.team_test = None
        self.main_study = None
        require(not testing or not preview, '팀원 테스트는 별도 실제 수집 공간에서 실행합니다.')
        require(not preview_templates or (preview and upstream and urlparse(upstream).hostname in ('localhost','127.0.0.1','::1')),
                '예시 추천은 로컬 미리보기 서버에서만 사용할 수 있습니다.')
        self.public_url = (public_url or '').rstrip('/')
        if self.public_url:
            require(not preview, '공개 수집 주소는 연구자 인증이 있는 실제 수집 모드에서만 설정해 주세요.')
            url = urlparse(self.public_url)
            require(url.scheme == 'https' and url.hostname and not url.username and not url.password
                    and not url.path and not url.query and not url.fragment,
                    '공개 주소는 경로·인증 정보가 없는 HTTPS 주소여야 합니다.')
        require(not preview or not (expected_model or connect_only), '연결 확인 설정은 실제 서버 연결 모드에서만 사용합니다.')
        secret = os.environ.get('STUDY_SECRET', '')
        require(preview or (len(secret) >= 32 and upstream),
                '실제 수집에는 STUDY_SECRET(32자 이상)과 --upstream이 필요합니다.')
        self.secret = secret.encode() if secret else secrets.token_bytes(32)
        if testing:
            self.secret = hmac.new(self.secret, b'team-testing', hashlib.sha256).digest()
        self.admin_cookie_name = 'study_test_admin' if testing else 'study_admin'
        self.protocol = json.loads((Path(protocol_path) if protocol_path else HERE / 'protocol.json').read_text())
        if not preview and not connect_only:
            validate_live_clips(self.protocol, ROOT)
        if preview:
            for clip in self.protocol['clips'].values():
                if not clip.get('file'):
                    clip.update(file=clip['previewFile'], placeholder=True)
        self.editor_source = json.loads((HERE / 'editor-source.json').read_text())
        if seconds is not None:
            require(preview and seconds > 0, '시간 단축은 미리보기에서만 가능합니다.')
            self.protocol['revisionSeconds'] = seconds
        self.editor = (ROOT / 'index.html').read_bytes()
        self.editor_hash = hashlib.sha256(self.editor).hexdigest()
        Path(out).mkdir(parents=True, exist_ok=True)
        require(not (Path(out) / 'participant-import.pending.json').exists(), '미완료 참가자 반영 기록을 먼저 복구해 주세요.', 503)
        self.lease = (Path(out) / '.server.lock').open('a')
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lease.close()
            raise StudyError('이 저장 폴더를 사용하는 스터디 서버가 이미 실행 중입니다.', 409)
        weakref.finalize(self, self.lease.close)
        self.store = Store(out, self.protocol, self.editor_hash, preview, testing)
        self.static = {name: (HERE / name).read_bytes() for name in STATIC}
        self.media_lock = threading.Lock()
        self.active = set()
        self.active_lock = threading.Lock()
        self.operations = Operations(self)
        self.study_id = hashlib.sha256(self.store.manifest.read_bytes()).hexdigest()[:20]
        require(not review_dir or (not preview and not testing), '결과 공유 화면은 본실험 서버에서만 연결합니다.')
        self.review = Review(review_dir, ROOT) if review_dir else None
        if preview and not secret:
            self.secret = hashlib.sha256(self.store.manifest.read_bytes() + b'local-preview').digest()
        self.recruitment = Recruitment(self)
        self.test_access = TeamTesting(self) if testing else None
        self.wrapper_version = hashlib.sha256(b''.join((HERE / name).read_bytes() for name in sorted(STATIC)) +
                                             (HERE / 'serve.py').read_bytes() + (HERE / 'storage.py').read_bytes() +
                                             (HERE / 'operations.py').read_bytes() + (HERE / 'recruitment.py').read_bytes() +
                                             (HERE / 'admin_access.py').read_bytes() + (HERE / 'team_testing.py').read_bytes() +
                                             (HERE / 'music_server.py').read_bytes() + (HERE / 'final-survey.json').read_bytes() +
                                             (HERE / 'review.py').read_bytes()).hexdigest()
        self.store.audit('server_started', None, preview=preview, editorVersion=self.editor_hash, wrapperVersion=self.wrapper_version)

    def music_health(self):
        """The existing server's health route reports configuration without calling a model."""
        try:
            with urllib.request.urlopen(self.upstream + '/health', timeout=5) as r:
                health = json.load(r)
        except (urllib.error.URLError, TimeoutError, ValueError):
            raise StudyError('음악 서버에 연결하지 못했습니다. 연구자에게 알려 주세요.', 503)
        model = health.get('model') if isinstance(health, dict) else None
        require(model and not str(model).lower().startswith(('fake', 'mock')),
                '실제 음악 모델이 준비되지 않았습니다. 연구자에게 알려 주세요.', 503)
        require(not self.expected_model or model == self.expected_model,
                '설정한 음악 모델과 연결된 서버의 모델이 다릅니다. 연구자에게 알려 주세요.', 503)
        return health

    def preview_health(self):
        with urllib.request.urlopen(self.upstream + '/health', timeout=5) as r:
            health = json.load(r)
        require(health.get('model') is None and not health.get('llm'), '미리보기 추천 서버는 음악·언어 모델 호출을 꺼야 합니다.', 503)
        return {'model':None, 'analyze':True, 'suggest':True, 'llm':None, 'studyPreview':True}

    def token(self, role, ident):
        tag = role + ':' + ident
        return ident + '.' + hmac.new(self.secret, tag.encode(), hashlib.sha256).hexdigest()

    def invite_url(self, role, ident):
        prefix = '/study/join/' if role == 'participant' else '/listen/'
        return self.public_url + self.base_path + prefix + self.token(role, ident)

    def resolve(self, token):
        ident = token.split('.')[0]
        role = 'participant' if ident.startswith('P') else 'listener'
        valid = hmac.compare_digest(token, self.token(role, ident))
        if role == 'participant' and self.team_test and ident in self.participant_imports():
            valid = valid or hmac.compare_digest(token, self.team_test.token(role, ident))
        require(re.fullmatch(r'[PL][0-9]{2,4}', ident) and valid, '참여 링크를 확인해 주세요.', 401)
        self.store.get(role, ident)
        return role, ident

    def participant_imports(self):
        path = self.store.root / 'participant-imports.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def attach_team_test(self, app):
        self.team_test, app.main_study = app, self
        app.store.transferred = self.participant_imports

    def admin_url(self):
        return access_url(self.public_url + self.base_path, self.secret, self.study_id)

    def check_admin_link(self, token):
        return (isinstance(token, str) and re.fullmatch(r'[a-f0-9]{64}', token) is not None
                and hmac.compare_digest(token, access_token(self.secret, self.study_id)))

    def admin_cookie(self, expiry):
        tag = 'admin-session:' + self.study_id + ':' + str(expiry)
        return str(expiry) + '.' + hmac.new(self.secret, tag.encode(), hashlib.sha256).hexdigest()

    def check_admin(self, cookie):
        if self.preview:
            return True
        try:
            c = SimpleCookie(cookie)
            value = c[self.admin_cookie_name].value
            expiry = int(value.split('.')[0])
            return expiry > time.time() and hmac.compare_digest(value, self.admin_cookie(expiry))
        except (KeyError, ValueError):
            return False

    def result_audio(self, result):
        return self.store.artifact(result['participant'], result['trial'], result['final']).read_bytes()

    def result_video(self, result):
        path = self.store.root / 'media' / (result['resultId'] + '.mp4')
        with self.media_lock:
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                clip = ROOT / 'samples' / 'demo' / self.protocol['clips'][result['clip']]['file']
                raw = self.store.artifact(result['participant'], result['trial'], result['final'])
                tmp = path.with_suffix('.tmp.mp4')
                try:
                    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(clip), '-f', 'f32le',
                                    '-ar', '44100', '-ac', '1', '-i', str(raw), '-map', '0:v:0', '-map', '1:a:0',
                                    '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-map_metadata', '-1',
                                    '-movflags', '+faststart', '-shortest', str(tmp)],
                                   check=True, capture_output=True, timeout=60)
                    os.replace(tmp, path)
                except (OSError, subprocess.SubprocessError):
                    tmp.unlink(missing_ok=True)
                    raise StudyError('청취용 영상 준비에 실패했습니다. 연구자에게 알려 주세요.', 503)
        return path


class Handler(BaseHTTPRequestHandler):
    app = None
    test_app = None

    def log_message(self, fmt, *args):
        # Invitation codes and credentials must never appear in access logs.
        pass

    def send(self, code, body, ctype='application/json; charset=utf-8', headers=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'SAMEORIGIN')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, obj, status=200, headers=None):
        self.send(status, json.dumps(obj, ensure_ascii=False).encode(), headers=headers)

    def body(self, limit=20_000_000):
        try:
            length = int(self.headers.get('Content-Length', 0))
        except ValueError:
            raise StudyError('잘못된 요청입니다.')
        require(0 <= length <= limit, '요청 크기가 너무 큽니다.', 413)
        return self.rfile.read(length)

    def auth(self):
        token = self.headers.get('Authorization', '').removeprefix('Bearer ')
        if not token:
            token = self.query.get('access', [''])[0]
        return self.app.resolve(token)

    def admin(self):
        require(self.app.check_admin(self.headers.get('Cookie', '')), '연구자 전용 링크로 접속해 주세요.', 401)

    def do_GET(self):
        self.dispatch('GET')

    def do_POST(self):
        self.dispatch('POST')

    def do_PUT(self):
        self.dispatch('PUT')

    def dispatch(self, method):
        parsed = urlparse(self.path)
        self.route, self.query = unquote(parsed.path), parse_qs(parsed.query)
        self.app = type(self).app
        if self.route == '/try' or self.route.startswith('/try/'):
            if type(self).test_app is None:
                return self.json({'error':'테스트 공간이 준비되지 않았습니다.'}, 404)
            self.app = type(self).test_app
            self.route = self.route[4:] or '/'
        try:
            if self.app.main_study:
                token = self.headers.get('Authorization', '').removeprefix('Bearer ') or self.query.get('access', [''])[0]
                if self.route.startswith('/study/join/'):
                    token = self.route.rsplit('/', 1)[-1]
                main = self.app.main_study
                if token.split('.')[0] in main.participant_imports():
                    main.resolve(token)
                    if method == 'GET' and self.route.startswith('/study/join/'):
                        return self.send(302, b'', headers={'Location':self.route})
                    # An already-open test tab also saves to the canonical main record.
                    self.app = main
                    self.path = self.path[4:]
            if method != 'GET':
                origin = self.headers.get('Origin')
                require(not origin or urlparse(origin).netloc == self.headers.get('Host'), '다른 사이트의 요청은 허용하지 않습니다.', 403)
            self.route_request(method)
        except StudyError as e:
            self.json({'error': str(e)}, e.status)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            self.json({'error': '요청 내용을 확인해 주세요.'}, 400)
        except Exception as e:
            print('study request failed:', type(e).__name__, file=sys.stderr, flush=True)
            self.json({'error': '저장 또는 연결에 문제가 생겼습니다. 잠시 후 다시 시도해 주세요.'}, 500)

    def route_request(self, method):
        app, store, p = self.app, self.app.store, self.route
        if p == '/results' or p.startswith('/results/'):
            require(app.review is not None, '결과 공유 화면이 연결되지 않았습니다.', 404)
            return app.review.handle(self, method, p)
        if app.test_access and app.test_access.handle(self, method, p):
            return
        if method == 'GET' and (p in ('/', '/study/', '/admin/', '/admin')
                                or p.startswith('/study/join/') or p.startswith('/study/recruit/') or p.startswith('/listen/')):
            return self.send(200, self.mounted_html(self.asset('index.html')), 'text/html; charset=utf-8')
        if method == 'GET' and p.startswith('/assets/'):
            name = p.removeprefix('/assets/')
            require(name in STATIC and name != 'index.html', '찾을 수 없습니다.', 404)
            return self.send(200, self.asset(name), mimetypes.guess_type(name)[0] or 'text/plain')
        if method == 'GET' and p == '/study/config':
            return self.json({'protocol': app.protocol, 'preview': app.preview, 'studyId': app.study_id,
                              'finalSurvey': store.final_survey,
                              'testing':app.testing, 'basePath':app.base_path, 'recruitmentClosed':app.recruitment_closed,
                              'connectOnly': app.connect_only, 'previewTemplates':app.preview_templates, 'serverTime': time.time()})
        if method == 'POST' and p == '/study/api/preview':
            require(app.preview, '미리보기에서만 사용할 수 있습니다.', 403)
            body = json.loads(self.body())
            with store.lock:
                used = {s['id'] for s in store.all('participant')}
                ident = next('P' + str(i) for i in range(900, 9999) if 'P' + str(i) not in used)
                store.create_participant(ident, int(body.get('group', 1)))
            return self.json({'url': '/study/join/' + app.token('participant', ident)})
        if p == '/study/api/recruit' and method in ('GET', 'POST'):
            token = self.headers.get('Authorization', '').removeprefix('Bearer ')
            if method == 'GET':
                return self.json(app.recruitment.info(token))
            require(not app.connect_only and not app.recruitment_closed, '실제 참여 접수 전입니다. 초대해 준 연구자에게 알려 주세요.', 503)
            body = json.loads(self.body(2000))
            session = app.recruitment.claim(token, body.get('requestId'))
            return self.json({'url': app.invite_url('participant', session['id'])})
        if method == 'POST' and p == '/study/api/admin/access':
            body = json.loads(self.body(2000))
            require(isinstance(body, dict) and app.check_admin_link(body.get('token')),
                    '연구자 링크를 확인해 주세요.', 401)
            expiry = int(time.time()) + 12 * 3600
            secure = '; Secure' if app.public_url.startswith('https://') or self.headers.get('X-Forwarded-Proto') == 'https' else ''
            return self.json({'ok': True}, headers={'Set-Cookie': app.admin_cookie_name + '=' + app.admin_cookie(expiry)
                             + '; HttpOnly; SameSite=Strict; Path=' + (app.base_path or '') + '/; Max-Age=43200' + secure})
        if method == 'POST' and p == '/study/api/admin/logout':
            return self.json({'ok': True}, headers={'Set-Cookie':app.admin_cookie_name+'=; HttpOnly; SameSite=Strict; Path='+app.base_path+'/; Max-Age=0'})
        if p.startswith('/study/api/admin/'):
            self.admin()
            return self.admin_route(method, p.removeprefix('/study/api/admin/'))
        if method == 'GET' and p == '/study/api/session':
            role, ident = self.auth()
            s = store.get(role, ident)
            view = s if role == 'participant' else store.listener_view(s)
            op = app.operations.pending(ident, s['trialIndex']) if role == 'participant' and s['step'] == 'task' else None
            return self.json({'session': view, 'role': role, 'serverTime': time.time(), 'pending': ident in app.active, 'operation': op})
        if method == 'POST' and p == '/study/api/presence':
            role, ident = self.auth()
            b = json.loads(self.body(4000))
            require(b.get('issue') in (None, 'save', 'editor', 'connection'), '접속 상태를 확인해 주세요.')
            update = {'lastSeen': time.time(), 'visible': b.get('visible') is True,
                      'issue': b.get('issue'), 'clientStep': str(b.get('step', ''))[:30]}
            if b.get('help') is True:
                update['helpRequestedAt'] = time.time()
                store.audit('help_requested', ident)
            store.monitor(role, ident, update)
            return self.json({'serverTime': time.time()})
        if method == 'POST' and p == '/study/api/operations':
            role, ident = self.auth()
            require(role == 'participant' and not app.preview and not app.connect_only, '음악 생성 연결을 확인해 주세요.', 403)
            return self.json(app.operations.create(ident, json.loads(self.body(30000))))
        m = re.fullmatch(r'/study/api/operations/([a-f0-9]{32})(/result|/cancel)?', p)
        if m:
            role, ident = self.auth()
            require(role == 'participant', '접근할 수 없습니다.', 403)
            op = app.operations.get(m[1], ident)
            if method == 'POST' and m[2] == '/cancel':
                return self.json(app.operations.cancel(m[1], ident, '생성 요청 전 화면 다시 열기'))
            require(method == 'GET', '지원하지 않는 요청입니다.', 405)
            if m[2] == '/result' and op['status'] in ('ready', 'saved'):
                return self.send(200, app.operations.path(m[1]).with_suffix('.bin').read_bytes(), 'audio/wav', {'X-Model': op.get('model', '')})
            return self.json(op, 202 if m[2] == '/result' else 200)
        if method == 'POST' and p == '/study/api/session':
            role, ident = self.auth()
            data = json.loads(self.body())
            if role == 'participant' and data.get('action') in ('finish', 'finish_empty'):
                require(ident not in app.active, '진행 중인 생성이 끝난 뒤 최종 선택해 주세요.', 409)
                s = store.get(role, ident)
                require(not app.operations.pending(ident, s['trialIndex']), '새 음악의 복구·저장을 마친 뒤 선택해 주세요.', 409)
            if role == 'participant' and data.get('action') == 'checkpoint':
                s = store.get(role, ident)
                for version in data.get('data', {}).get('versions', []):
                    if version.get('operationId'):
                        op = app.operations.get(version['operationId'], ident)
                        require(op['trial'] == s['trialIndex'] and op['version'] == version['id'] and op['status'] in ('ready','saved'),
                                '복구한 음악의 기록을 확인해 주세요.', 409)
            view = store.update_participant(ident, data) if role == 'participant' else store.update_listener(ident, data)
            if role == 'participant' and data.get('action') == 'checkpoint':
                app.operations.acknowledge(ident)
            return self.json({'session': view, 'serverTime': time.time()})
        m = re.fullmatch(r'/study/api/audio/(\d)/(v[1-9][0-9]{0,3})', p)
        if m:
            role, ident = self.auth()
            require(role == 'participant', '접근할 수 없습니다.', 403)
            trial, version = int(m[1]), m[2]
            if method == 'PUT':
                body = self.body(5_000_000)
                require(len(body) % 4 == 0, '음원 형식을 확인해 주세요.')
                samples = array.array('f')
                samples.frombytes(body)
                require(all(math.isfinite(x) for x in samples), '유효하지 않은 음원입니다.')
                store.save_audio(ident, trial, version, body)
                return self.json({'saved': version})
            if method == 'GET':
                f = store.artifact(ident, trial, version)
                require(f.exists(), '저장된 음원을 찾을 수 없습니다.', 404)
                return self.send(200, f.read_bytes(), 'application/octet-stream')
        if method == 'GET' and p == '/editor/':
            role, ident = self.auth()
            s = store.get(role, ident)
            require(role == 'participant' and s['step'] in ('task', 'guide', 'condition_guide'), '현재 편집기를 열 수 없습니다.', 409)
            require((self.query.get('guide') == ['1']) == (s['step'] in ('guide', 'condition_guide')), '현재 안내 또는 과제를 다시 열어 주세요.', 409)
            # Inject only when serving the study route; the shared index.html stays untouched.
            html = app.editor.decode()
            require('</head>' in html and '</body>' in html, '편집기 연결을 점검해야 합니다.', 503)
            html = html.replace('</head>', '<script src="/assets/editor-bootstrap.js"></script></head>', 1)
            html = html.replace('</body>', '<script src="/assets/editor-bridge.js"></script></body>', 1)
            return self.send(200, self.mounted_html(html.encode()), 'text/html; charset=utf-8')
        if method == 'GET' and p.startswith('/clips/'):
            name = p.removeprefix('/clips/')
            allowed = {c['file']: ROOT / 'samples' / 'demo' / c['file'] for c in app.protocol['clips'].values() if c.get('file')}
            allowed['guide.mp4'] = ROOT / 'samples' / 'tigers_dancing.mp4'
            require(name in allowed and allowed[name].is_file(), '영상을 찾을 수 없습니다.', 404)
            return self.file(allowed[name], 'video/mp4')
        if method == 'GET' and p == '/clips':
            return self.json({'clips': []})
        if method == 'GET' and p == '/health':
            role, ident = self.auth()
            if role == 'participant' and store.get(role, ident)['step'] in ('guide', 'condition_guide'):
                return self.json({'model': None, 'analyze': False, 'suggest': False, 'studyGuide': True})
            if app.preview:
                if app.preview_templates:
                    return self.json(app.preview_health())
                return self.json({'model': None, 'analyze': False, 'suggest': False, 'llm': None, 'studyPreview': True})
            return self.proxy('GET')
        if method == 'POST' and p in PROXY_POST:
            return self.proxy('POST')
        m = re.fullmatch(r'/study/media/([a-f0-9]{32})\.(mp4|wav)', p)
        if method == 'GET' and m:
            result = store.result(m[1])
            if not app.check_admin(self.headers.get('Cookie', '')):
                role, ident = self.auth()
                if role == 'participant':
                    require(result['participant'] == ident, '접근할 수 없습니다.', 403)
                else:
                    s = store.get(role, ident)
                    require(s['step'] in ('e1', 'e2') and s['order'][s['index']] == m[1], '현재 평가 결과물만 열 수 있습니다.', 403)
                    require(m[2] == 'mp4', '접근할 수 없습니다.', 403)
            if m[2] == 'wav':
                return self.send(200, wav_bytes(app.result_audio(result)), 'audio/wav')
            return self.file(app.result_video(result), 'video/mp4')
        raise StudyError('찾을 수 없습니다.', 404)

    def mounted_html(self, body):
        if not self.app.base_path:
            return body
        prefix = self.app.base_path
        html = body.decode().replace('<head>', '<head><meta name="study-base" content="'+prefix+'">', 1)
        html = html.replace('href="/assets/', 'href="'+prefix+'/assets/').replace('src="/assets/', 'src="'+prefix+'/assets/')
        html = html.replace('href="/" class="brand"', 'href="'+prefix+'/" class="brand"')
        return html.encode()

    def asset(self, name):
        return (HERE / name).read_bytes() if self.app.preview else self.app.static[name]

    def file(self, path, ctype):
        body = path.read_bytes()
        rng = self.headers.get('Range')
        if not rng:
            return self.send(200, body, ctype, {'Accept-Ranges': 'bytes'})
        match = re.fullmatch(r'bytes=(\d+)-(\d*)', rng)
        require(match is not None, '잘못된 재생 요청입니다.', 416)
        start = int(match[1])
        end = min(int(match[2]) if match[2] else len(body) - 1, len(body) - 1)
        require(0 <= start <= end, '잘못된 재생 요청입니다.', 416)
        return self.send(206, body[start:end + 1], ctype,
                         {'Accept-Ranges': 'bytes', 'Content-Range': f'bytes {start}-{end}/{len(body)}'})

    def proxy(self, method):
        app = self.app
        forward_path = self.path[len(app.base_path):] if app.base_path else self.path
        role, ident = self.auth()
        require(role == 'participant', '접근할 수 없습니다.', 403)
        require(app.upstream and (not app.preview or app.preview_templates), '미리보기에서는 실제 모델을 호출하지 않습니다.', 403)
        if app.preview:
            require(self.route not in ('/generate','/edit'), '미리보기에서는 실제 음악을 요청하지 않습니다.', 403)
            app.preview_health()
        require(method != 'POST' or not app.connect_only,
                '서버 연결 확인 중입니다. 음악 생성·분석·추천은 아직 사용할 수 없습니다.', 503)
        s = app.store.get(role, ident)
        require(s['step'] == 'task', '본 과제에서만 음악을 생성할 수 있습니다.', 409)
        if method == 'GET':
            health = app.music_health()
            if app.connect_only:
                health.update(analyze=False, suggest=False, studyConnectOnly=True)
            return self.json(health)
        t = s['trials'][s['trialIndex']]
        is_music = self.route in ('/generate', '/edit')
        operation = self.headers.get('X-Study-Operation')
        if method == 'POST':
            require(self.headers.get('X-Study-Trial') == str(s['trialIndex']), '과제가 바뀌었습니다. 새로고침해 주세요.', 409)
            require(self.headers.get('X-Study-Phase') == s['step'], '진행 단계가 바뀌었습니다. 새로고침해 주세요.', 409)
            capability = features(app.protocol, t['condition'])
            require(self.route not in ('/edit', '/augment', '/suggest_edit') or capability['range'], '현재 조건에서는 구간 편집을 사용할 수 없습니다.')
            require(self.route not in ('/suggest', '/suggest_edit', '/chips') or capability['suggest'], '현재 조건에서는 프롬프트 추천을 사용할 수 없습니다.', 403)
            if self.route not in ('/analyze', '/classify_edit') and not operation:
                require(open_task(t), '과제 준비 상태와 남은 시간을 확인해 주세요.', 409)
            if is_music and not operation:
                require(not t['deadline'] or time.time() < t['deadline'], '수정 시간이 끝났습니다.', 409)
                require(not t['versions'] or t['deadline'] is not None, '과제 준비 상태를 확인해 주세요.', 409)
                require(self.route != '/generate' or not t['versions'] or capability['regen'], '현재 조건에서는 다시 생성할 수 없습니다.')
        body = self.body() if method == 'POST' else None
        if operation:
            op = app.operations.get(operation, ident)
            require(op['trial'] == s['trialIndex'], '과제가 바뀌었습니다.', 409)
            if is_music:
                return self.json(app.operations.submit(operation, ident, forward_path, body, self.headers.get('Content-Type', 'application/json')), 202)
        acquired = False
        try:
            # Check again before forwarding: a restarted upstream must not silently switch models.
            if app.expected_model:
                app.music_health()
            if is_music:
                with app.store.lock, app.active_lock:
                    require(ident not in app.active and not app.operations.pending(ident, s['trialIndex']),
                            '이 참가자의 이전 생성·저장을 먼저 마쳐 주세요.', 409)
                    app.active.add(ident)
                    acquired = True
            req = urllib.request.Request(app.upstream + forward_path, data=body, method=method,
                                         headers={'Content-Type': self.headers.get('Content-Type', 'application/json')})
            with urllib.request.urlopen(req, timeout=600) as r:
                data = r.read()
                if operation and self.route == '/augment':
                    app.operations.grounded(operation, ident, data)
                self.send(r.status, data, r.headers.get('Content-Type', 'application/octet-stream'),
                          {'X-Model': r.headers['X-Model']} if r.headers.get('X-Model') else None)
        except urllib.error.HTTPError:
            raise StudyError('음악 서버가 요청을 처리하지 못했습니다. 다시 시도해 주세요.', 502)
        except (urllib.error.URLError, TimeoutError):
            raise StudyError('음악 서버에 연결하지 못했습니다. 연구자에게 알려 주세요.', 503)
        finally:
            if acquired:
                with app.active_lock:
                    app.active.discard(ident)

    def admin_route(self, method, path):
        app, store = self.app, self.app.store
        if method == 'GET' and path == 'access-link':
            return self.json({'url': app.admin_url()})
        if method == 'GET' and path == 'overview':
            participants = store.all('participant')
            listeners = store.all('listener')
            recruitment_stops = store.recruitment_stops()
            for s in participants:
                s['recruitmentStop'] = recruitment_stops.get(s['id'])
                s['url'] = app.invite_url('participant', s['id'])
                s['monitor'] = store.monitor('participant', s['id'])
                s['operations'] = [{k:o[k] for k in ('id','trial','kind','status','createdAt')} for o in app.operations.all(s['id'])]
                for t in s['trials']:
                    t['snapshot'] = {k:t['snapshot'].get(k) for k in ('busy','waitingMs')}
                    t['versions'] = [{'id':v['id']} for v in t['versions']]
                    t.pop('draft', None)
            for s in listeners:
                s['url'] = app.invite_url('listener', s['id'])
                s['monitor'] = store.monitor('listener', s['id'])
            results = [{k:r[k] for k in ('participant','trial','condition','clip','resultId','final','intentions','ratings')} for r in store.results()]
            return self.json({'participants': participants, 'listeners': listeners,
                              'researchers': app.recruitment.overview(),
                              'results': results, 'preview': app.preview,
                              'editorVersion': app.editor_hash, 'protocolVersion': app.protocol['version'],
                              'testing':app.testing, 'recruitmentClosed':app.recruitment_closed,
                              'teamTestUrl':app.team_test.test_access.url() if app.team_test else None,
                              'teamTestAdminUrl':app.team_test.admin_url() if app.team_test else None,
                              'feedback':app.test_access.feedback() if app.test_access else [],
                              'participantImports':app.participant_imports(),
                              'reviewUrl':app.review.share_url(app) if app.review else None,
                              'editorSource': app.editor_source, 'wrapperVersion': app.wrapper_version, 'publicUrl': app.public_url, 'connectOnly': app.connect_only})
        m = re.fullmatch(r'participants/(P[0-9]{2,4})(\.json|/note|/help-resolved|/recruitment-stop)', path)
        if m:
            s = store.get('participant', m[1])
            if method == 'GET' and m[2] == '.json':
                return self.json({'session':s, 'monitor':store.monitor('participant', m[1]), 'operations':app.operations.all(m[1]),
                                  'recruitmentStop':store.recruitment_stops().get(m[1])},
                                 headers={'Content-Disposition':f'attachment; filename="{m[1]}.json"'})
            require(method == 'POST', '지원하지 않는 요청입니다.', 405)
            if m[2] == '/recruitment-stop':
                b = json.loads(self.body(12000))
                return self.json({'recruitmentStop':store.set_recruitment_stop(m[1], b.get('confirmed'))})
            elif m[2] == '/note':
                b = json.loads(self.body(12000))
                require(isinstance(b.get('note'), str) and len(b['note']) <= 2000, '메모는 2000자 이내로 적어 주세요.')
                store.monitor('participant', m[1], {'note':b['note'], 'noteAt':time.time()})
                store.audit('researcher_note', m[1])
            elif m[2] == '/help-resolved':
                store.monitor('participant', m[1], {'helpResolvedAt':time.time()})
                store.audit('help_resolved', m[1])
            return self.json({'ok':True})
        m = re.fullmatch(r'operations/([a-f0-9]{32})/release', path)
        if method == 'POST' and m:
            b = json.loads(self.body(12000))
            require(isinstance(b.get('reason'), str) and b['reason'].strip(), '처리 상태를 확인한 내용을 메모해 주세요.')
            return self.json(app.operations.cancel(m[1], None, b['reason'], admin=True))
        if method == 'GET' and path == 'events.jsonl':
            source = store.root / 'events.jsonl'
            return self.send(200, source.read_bytes() if source.exists() else b'', 'application/x-ndjson',
                             {'Content-Disposition':'attachment; filename="events.jsonl"'})
        if method == 'GET' and path == 'backup.zip':
            # Atomic files and immutable audio can be hard-linked quickly, then zipped
            # outside the state lock so a large backup never blocks participant saves.
            with tempfile.TemporaryDirectory(dir=store.root.parent, prefix='study-backup-') as folder:
                snapshot = Path(folder)
                with store.lock:
                    for source in store.root.rglob('*'):
                        rel = source.relative_to(store.root)
                        if not source.is_file() or source.is_symlink() or 'media' in rel.parts or source.suffix == '.tmp' or source.name == '.server.lock':
                            continue
                        dest = snapshot / rel
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        if source.name == 'events.jsonl':
                            shutil.copyfile(source, dest)
                        else:
                            os.link(source, dest)
                with tempfile.TemporaryFile() as archive:
                    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                        for source in snapshot.rglob('*'):
                            if source.is_file():
                                z.write(source, source.relative_to(snapshot))
                    size = archive.tell(); archive.seek(0)
                    self.send_response(200)
                    for k,v in {'Content-Type':'application/zip', 'Content-Length':str(size), 'Cache-Control':'no-store',
                                'Content-Disposition':'attachment; filename="study-backup.zip"', 'X-Content-Type-Options':'nosniff'}.items():
                        self.send_header(k,v)
                    self.end_headers()
                    try:
                        shutil.copyfileobj(archive, self.wfile)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
            return
        if method == 'POST' and path in ('participants', 'listeners'):
            b = json.loads(self.body())
            role = 'participant' if path == 'participants' else 'listener'
            if role == 'participant':
                ident = b.get('id', '').strip().upper()
                if 'replacementOf' in b:
                    s = app.recruitment.invite_replacement(b['replacementOf'], ident)
                else:
                    s = store.create_participant(ident, int(b.get('group', 0)))
            else:
                s = store.create_listener(b.get('id', '').strip().upper())
            return self.json({'id': s['id'], 'url': app.invite_url(role, s['id'])})
        if method == 'GET' and path in ('export.json', 'participants.csv', 'listeners.csv', 'audio.zip'):
            participants, listeners = store.all('participant'), store.all('listener')
            headers = {'Content-Disposition': f'attachment; filename="{path}"'}
            if path == 'export.json':
                return self.json({'protocol': app.protocol, 'editorVersion': app.editor_hash,
                                  'finalSurveyDefinition': store.final_survey,
                                  'wrapperVersion': app.wrapper_version, 'preview': app.preview, 'participants': participants,
                                  'listeners': listeners, 'operations':app.operations.all(),
                                  'recruitmentStops':store.recruitment_stops(),
                                  'participantImports':app.participant_imports(),
                                  'monitor':{s['id']:store.monitor('participant', s['id']) for s in participants}}, headers=headers)
            if path == 'audio.zip':
                out = io.BytesIO()
                with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                    manifest = []
                    for r in store.results():
                        filename = r['resultId'] + '.wav'
                        z.writestr(filename, wav_bytes(app.result_audio(r)))
                        manifest.append({k: r[k] for k in ('resultId', 'participant', 'trial', 'condition', 'clip', 'final')})
                    z.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
                return self.send(200, out.getvalue(), 'application/zip', headers)
            if path == 'participants.csv':
                cols = ['participant', 'researcher', 'researcherName', 'group', 'order', 'condition', 'clip', 'resultId', 'final', 'guideStartedAt', 'guideCompletedAt', 'startedAt',
                        'revisionStartedAt', 'deadline', 'endedAt', 'overrunSeconds', 'noOutput', 'noOutputReason', 'versions', 'I1', 'I2', 'hasTimingIntent', 'upstreamCondition']
                cols += [x[0] for x in app.protocol['ratings']] + ['F1', 'F2', 'F3_prompt', 'F3_timeline', 'preview', 'editorVersion', 'protocolVersion']
                cols += ['finalSurveyVersion'] + [q['id'] for q in store.final_survey['questions']] + ['F5_noTimingAttempt']
                rows = []
                for s in participants:
                    for i, t in enumerate(s['trials']):
                        rows.append({**t, **t['intentions'], **t['ratings'], **s['finalSurvey'],
                                     'participant': s['id'], 'group': s['group'], 'order': i + 1,
                                     'researcher': s.get('researcher', ''), 'researcherName': s.get('researcherName', ''),
                                     'versions': len(t['versions']), 'preview': s['preview'],
                                     'finalSurveyVersion': s.get('finalSurveyVersion', 'legacy' if s['finalSurvey'] else ''),
                                     'editorVersion': s['editorVersion'], 'protocolVersion': s['protocolVersion']})
            else:
                cols = ['listener', 'order', 'resultId', 'participant', 'condition', 'clip', 'E1', 'E2', 'E3', 'E1At', 'E2At', 'E3At', 'heard', 'watchedSeconds', 'preview']
                rows = []
                for s in listeners:
                    for i, result_id in enumerate(s['order']):
                        r = store.result(result_id)
                        rows.append({**r, **s['ratings'].get(result_id, {}), 'listener': s['id'],
                                     'order': i + 1, 'preview': s['preview']})
            out = io.StringIO(newline='')
            writer = csv.writer(out)
            writer.writerow(cols)
            for row in rows:
                values = [row.get(k, '') for k in cols]
                writer.writerow(["'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@', '\t', '\r')) else v for v in values])
            return self.send(200, out.getvalue().encode('utf-8-sig'), 'text/csv; charset=utf-8', headers)
        raise StudyError('찾을 수 없습니다.', 404)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--preview', action='store_true')
    ap.add_argument('--preview-templates', action='store_true', help='Preview only: use an offline local --no-music server for prompt templates')
    ap.add_argument('--port', type=int, default=8871)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--protocol', type=Path, help='Study protocol including the final four video files')
    ap.add_argument('--upstream', help='Existing music server, for example http://127.0.0.1:8772')
    ap.add_argument('--expected-model', help='Require the upstream model name, e.g. stable-audio-3/api')
    ap.add_argument('--connect-only', action='store_true', help='Allow health checks but block all model POST requests')
    ap.add_argument('--public-url', help='Public HTTPS origin for invitation links, without a path')
    ap.add_argument('--test-out', type=Path, help='Separate real-API team testing store mounted at /try')
    ap.add_argument('--review-dir', type=Path, help='Read-only Git result snapshot to share at /results/')
    ap.add_argument('--recruitment-closed', action='store_true', help='Pause new main-study enrollment during team review')
    ap.add_argument('--revision-seconds', type=int, help='Preview tests only; normal duration is 420 seconds')
    args = ap.parse_args()
    out = args.out or HERE / 'results' / ('preview' if args.preview else 'live')
    Handler.app = App(out, args.preview, args.upstream, args.revision_seconds, args.expected_model, args.connect_only, args.public_url, args.preview_templates, args.protocol, recruitment_closed=args.recruitment_closed, review_dir=args.review_dir)
    if args.test_out:
        require(not args.preview and args.test_out.resolve() != out.resolve(), '팀원 테스트 기록은 본실험과 분리해 주세요.')
        Handler.test_app = App(args.test_out, upstream=args.upstream, expected_model=args.expected_model, public_url=args.public_url, protocol_path=args.protocol, testing=True)
        Handler.app.attach_team_test(Handler.test_app)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print(f'Study {"preview (mock music)" if args.preview else "live"}: http://localhost:{args.port}/', flush=True)
    print(f'Results: {out}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
