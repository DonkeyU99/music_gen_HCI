"""Prepare the shared editor's Stability connection. Default check is offline and read-only."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
MODEL = 'stable-audio-3/api'


def commands(python, music_port, study_port, out, enable_generation=False, public_url=None):
    music = [python, str(HERE / 'music_server.py'), '--engine', 'stability', '--port', str(music_port)]
    study = [python, str(HERE / 'serve.py'), '--upstream', f'http://127.0.0.1:{music_port}',
             '--port', str(study_port), '--expected-model', MODEL, '--out', str(out)]
    if not enable_generation:
        study.append('--connect-only')
    if public_url:
        study += ['--public-url', public_url]
    return music, study


def check():
    errors = []
    if importlib.util.find_spec('numpy') is None:
        errors.append('이 Python 환경에 numpy가 필요합니다.')
    for tool in ('ffmpeg', 'ffprobe'):
        if not shutil.which(tool):
            errors.append(f'{tool}가 필요합니다.')
    protocol = json.loads((HERE / 'protocol.json').read_text())
    paths = [ROOT / 'index.html', ROOT / 'server.py', ROOT / 'samples/tigers_dancing.mp4']
    paths += [ROOT / 'samples/demo' / c['file'] for c in protocol['clips'].values() if c.get('file')]
    if any(not c.get('file') for c in protocol['clips'].values()):
        print('실제 수집 전 네 번째 영상(D) 지정이 필요합니다. 현재는 연결 확인만 가능합니다.')
    errors += [f'파일이 없습니다: {p}' for p in paths if not p.is_file()]
    if errors:
        raise ValueError('\n'.join(errors))
    print(f'Python: {sys.executable}')
    print(f'편집기: {ROOT / "index.html"}')
    print('편집기 SHA256: ' + hashlib.sha256((ROOT / 'index.html').read_bytes()).hexdigest())
    print('numpy · ffmpeg · ffprobe · 영상 파일 확인 완료. 외부 API는 호출하지 않았습니다.')
    for key in ('STABILITY_API_KEY', 'STUDY_SECRET'):
        print(f'{key}: {"설정됨" if os.environ.get(key) else "설정 필요"}')
    print('추천용 언어 모델: MUSIC_GEN_LLM 설정과 API 또는 CLI 연결을 음악 서버에서 확인해 주세요.')
    unfrozen = [clip_id for clip_id, c in protocol['clips'].items()
                if c.get('file') and not (ROOT / 'samples/demo' / c['file']).with_suffix('.analysis.json').is_file()]
    if unfrozen:
        print('분석 결과 확인·확정 필요 영상: ' + ', '.join(unfrozen))


def probe(port):
    # Only loopback GET /health and GET /; neither route calls Stability or a language model.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f'http://127.0.0.1:{port}'
    with opener.open(base + '/health', timeout=5) as r:
        health = json.load(r)
    if health.get('model') != MODEL:
        raise ValueError('음악 서버가 Stable Audio 3 / Stability API로 설정되지 않았습니다.')
    with opener.open(base + '/', timeout=5) as r:
        editor = r.read()
    if editor != (ROOT / 'index.html').read_bytes():
        raise ValueError('음악 서버와 스터디 서버의 편집기 버전이 다릅니다.')
    print('음악 서버 연결 · Stability 모델 설정 · 편집기 버전 일치 확인 완료.')
    print('추천용 언어 모델: ' + str(health.get('llm') or '꺼짐 — 실제 수집 전 추천 방식을 확인해 주세요.'))
    print('음악 생성·분석은 호출하지 않았으며, API 키의 유효성·크레딧은 검증하지 않았습니다.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', nargs='?', choices=['check', 'probe', 'music', 'study'], default='check')
    ap.add_argument('--music-port', type=int, default=8772)
    ap.add_argument('--study-port', type=int, default=8871)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--public-url', help='Public HTTPS origin for participant and listener links')
    ap.add_argument('--enable-generation', action='store_true', help='study only: enable real model requests')
    args = ap.parse_args()
    if not all(1 <= p <= 65535 for p in (args.music_port, args.study_port)) or args.music_port == args.study_port:
        ap.error('서로 다른 유효한 음악·스터디 포트를 지정해 주세요.')
    if args.enable_generation and args.action != 'study':
        ap.error('--enable-generation은 study 실행에서만 사용할 수 있습니다.')
    out = args.out or HERE / 'results' / ('stability' if args.enable_generation else 'connection-check')
    music, study = commands(sys.executable, args.music_port, args.study_port, out, args.enable_generation, args.public_url)
    try:
        if args.action == 'check':
            check()
            print('\n나중에 실행할 음악 서버 명령 (아직 실행하지 않음):\n' + shlex.join(music))
            print('\n나중에 실행할 스터디 연결 확인 명령 (아직 실행하지 않음):\n' + shlex.join(study))
        elif args.action == 'probe':
            probe(args.music_port)
        elif args.action == 'music':
            check()
            if not os.environ.get('STABILITY_API_KEY'):
                raise ValueError('STABILITY_API_KEY를 실행 환경에 등록해 주세요. 값을 파일이나 명령 인자로 넣지 마세요.')
            os.chdir(ROOT)
            os.execv(sys.executable, music)
        else:
            if len(os.environ.get('STUDY_SECRET', '')) < 32:
                raise ValueError('STUDY_SECRET(32자 이상)을 실행 환경에 등록해 주세요.')
            os.chdir(ROOT)
            os.execv(sys.executable, study)
    except (ValueError, OSError, urllib.error.URLError):
        # Never echo upstream errors or environment values.
        if args.action == 'probe':
            print('연결 확인 실패: 음악 서버 실행 상태·모델 설정·편집기 버전을 확인해 주세요.', file=sys.stderr)
        else:
            print('준비 확인 실패: 필요한 파일·도구 또는 실행 환경 설정을 확인해 주세요.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
