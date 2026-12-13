"""Authenticated, read-only hosting of the curated Git review snapshot."""
import hashlib
import hmac
from http.cookies import SimpleCookie
import json
import mimetypes
from pathlib import Path
import re
import time

if __package__:
    from .storage import require
else:
    from storage import require


class Review:
    COOKIE = 'study_results'
    DOCUMENTS = ('results.json', 'final_results.csv', 'final_survey.csv', 'question_answers.csv',
                 'ratings_summary.csv', 'paired_comparisons.csv', 'README.md', 'task_answers.md',
                 'final_survey_answers.md', 'ratings.png', 'data_dictionary.md')
    ANALYSIS = ('README.md', 'trial_ratings_long.csv', 'paired_scores.csv', 'condition_summary.csv',
                'paired_summary.csv', 'preference_summary.csv', 'feature_ratings.csv', 'feature_summary.csv')

    def __init__(self, directory, root):
        self.directory = Path(directory).resolve()
        raw = (self.directory / 'results.json').read_bytes()
        self.scope = 'results:' + hashlib.sha256(raw).hexdigest()
        self.html = (self.directory / 'index.html').read_bytes().replace(
            b'"video": "../../samples/demo/', b'"video": "clips/')
        data = json.loads(raw)
        self.files = {name: self.directory / name for name in self.DOCUMENTS if (self.directory / name).is_file()}
        self.files.update({'analysis/' + name: self.directory / 'analysis' / name for name in self.ANALYSIS
                           if (self.directory / 'analysis' / name).is_file()})
        clips = (Path(root) / 'samples/demo').resolve()
        for participant in data['participants']:
            for trial in participant['trials']:
                name = trial['audio']
                audio = (self.directory / name).resolve()
                require(name.startswith('audio/') and audio.is_relative_to(self.directory) and audio.suffix == '.mp3'
                        and audio.is_file(), '공유 음원 파일을 확인해 주세요.')
                video = (clips / Path(trial['video']).name).resolve()
                require(video.is_relative_to(clips) and video.suffix == '.mp4' and video.is_file(), '공유 영상을 확인해 주세요.')
                self.files[name] = audio
                self.files['clips/' + video.name] = video

    def signature(self, app, purpose):
        return hmac.new(app.secret, (self.scope + ':' + app.study_id + ':' + purpose).encode(), hashlib.sha256).hexdigest()

    def share_url(self, app):
        return app.public_url + '/results/#access=' + self.signature(app, 'link')

    def cookie(self, app, expiry):
        return str(expiry) + '.' + self.signature(app, 'session:' + str(expiry))

    def authorized(self, app, header):
        if app.check_admin(header):
            return True
        try:
            value = SimpleCookie(header)[self.COOKIE].value
            expiry = int(value.split('.')[0])
            return expiry > time.time() and hmac.compare_digest(value, self.cookie(app, expiry))
        except (KeyError, ValueError):
            return False

    def handle(self, handler, method, route):
        app = handler.app
        authorized = self.authorized(app, handler.headers.get('Cookie', ''))
        if method == 'GET' and route == '/results':
            return handler.send(302, b'', headers={'Location': '/results/'})
        if method == 'GET' and route == '/results/':
            gate = GATE.replace('__AUTHORIZED__', 'true' if authorized else 'false')
            return handler.send(200, gate.encode(), 'text/html; charset=utf-8')
        if method == 'POST' and route == '/results/access':
            body = json.loads(handler.body(2000))
            token = body.get('token') if isinstance(body, dict) else None
            require(isinstance(token, str) and re.fullmatch(r'[a-f0-9]{64}', token)
                    and hmac.compare_digest(token, self.signature(app, 'link')), '결과 공유 링크를 확인해 주세요.', 401)
            expiry = int(time.time()) + 12 * 3600
            secure = '; Secure' if app.public_url.startswith('https://') or handler.headers.get('X-Forwarded-Proto') == 'https' else ''
            return handler.json({'ok': True}, headers={'Set-Cookie': self.COOKIE + '=' + self.cookie(app, expiry)
                                + '; HttpOnly; SameSite=Strict; Path=/results/; Max-Age=43200' + secure})
        require(method == 'GET', '결과 화면은 조회만 할 수 있습니다.', 405)
        if route == '/results/view.html' and not authorized:
            return handler.send(302, b'', headers={'Location': '/results/'})
        require(authorized, '연구자에게 받은 결과 공유 링크로 접속해 주세요.', 401)
        if route == '/results/share-link':
            return handler.json({'url': self.share_url(app)})
        if route == '/results/view.html':
            return handler.send(200, self.html, 'text/html; charset=utf-8')
        name = route.removeprefix('/results/')
        require(name in self.files, '공유 결과 파일을 찾을 수 없습니다.', 404)
        return handler.file(self.files[name], mimetypes.guess_type(name)[0] or 'application/octet-stream')


GATE = '''<!doctype html>
<html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>제작 실험 결과</title>
<style>body{font:17px/1.7 system-ui,sans-serif;color:#172033;background:#f5f7fb;margin:0}main{max-width:640px;margin:12vh auto;padding:32px;background:white;border:1px solid #dce3ed;border-radius:12px}h1{font-size:26px}p{color:#596579}</style>
<main><h1>제작 실험 결과</h1><p id="status" role="status">결과 화면을 확인하고 있습니다.</p></main>
<script>
(async()=>{
  let token=new URLSearchParams(location.hash.slice(1)).get('access');
  if(location.hash)history.replaceState(null,'',location.pathname);
  try{
    if(token){
      const response=await fetch('/results/access',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})});
      if(!response.ok)throw Error('결과 공유 링크가 올바르지 않습니다. 연구자에게 받은 전체 링크로 다시 열어 주세요.');
    }else if(!__AUTHORIZED__){
      throw Error('연구자에게 받은 결과 공유 링크로 열어 주세요. 기존 관리자 화면에 로그인한 경우에는 이 페이지를 새로고침하면 됩니다.');
    }
    location.replace('/results/view.html');
  }catch(error){document.getElementById('status').textContent=error.message||'연결을 확인하고 다시 열어 주세요.';}
  finally{token=null;}
})();
</script></html>'''
