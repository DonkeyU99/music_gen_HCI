"""Build a question-labelled, offline review bundle without changing study records.

Usage: python scripts/export_study_review.py --source study/main/results/live-four \
    --output reports/main-study-2026-12-13
Only completed participants and their final results enter this bundle. Operational
logs, incomplete attempts, credentials and invitation URLs are omitted.
"""
import argparse
import collections
import csv
import datetime as dt
import hashlib
import html
import json
from pathlib import Path
import re
import statistics
import subprocess


SCALE = '1 전혀 그렇지 않다 — 7 매우 그렇다'
FEATURE_SCALE = '1 매우 방해됨 — 4 영향 없음 — 7 매우 도움됨'
SPECIAL = {'na': '해당 없음', 'unknown': '판단 불가', 'unused': '사용하지 않음'}
def read(path):
    return json.loads(path.read_text())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def scrub(value, counts):
    """Keep study prose; remove credentials and contact details from shared copies."""
    if isinstance(value, dict):
        return {k: scrub(v, counts) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v, counts) for v in value]
    if not isinstance(value, str):
        return value
    patterns = {
        'private_link': r'https?://[^\s<>"\']*(?:access=|/study/join/|/study/recruit/|/listen/)[^\s<>"\']*',
        'api_key': r'\bsk-[A-Za-z0-9_-]{16,}',
        'email': r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',
        'phone': r'(?<!\d)(?:\+82[- .]?10|01[016789])[- .]?\d{3,4}[- .]?\d{4}(?!\d)',
    }
    for name, pattern in patterns.items():
        value, n = re.subn(pattern, '[공유본에서 가림]', value)
        counts[name] += n
    return value


def definitions(protocol, survey):
    out = []
    def add(key, scope, question, scale='', options=None):
        out.append(dict(id=key, scope=scope, question=question, scale=scale, options=options or {}))
    for key, question in protocol['intentions']:
        add(key, 'trial', question)
    add('hasTimingIntent', 'trial', '특정 시점에 맞출 의도 여부 (I2의 체크 응답에서 구분)', options={'true': '있음', 'false': '없음'})
    for key, question in protocol['ratings']:
        add(key, 'trial', question, SCALE)
    add('F1', 'final', '비슷한 영상을 다시 작업한다면 어떤 방식을 가장 쓰고 싶나요?', options=dict(protocol['preference']))
    add('F2', 'final', '그렇게 답한 가장 큰 이유를 간략히 적어 주세요.')
    for key, question in protocol['featureRatings']:
        add(key, 'final', '각 기능은 원하는 음악을 만드는 데 어떤 영향을 주었나요? · ' + question, FEATURE_SCALE)
    for question in survey['questions']:
        add(question['id'], 'final', question['text'])
    add('F5_noTimingAttempt', 'final', survey['noTimingLabel'], options={'true': '선택함', 'false': '선택하지 않음'})
    return out


def answer_text(question, value, answers):
    if question['id'] == 'F5_timingExperience' and answers.get('F5_noTimingAttempt') is True and value == '':
        return '시도하지 않음으로 표시하여 서술 생략'
    if value is None or value == '':
        return '응답 없음'
    if isinstance(value, str) and value in SPECIAL:
        return SPECIAL[value]
    key = str(value).lower() if isinstance(value, bool) else str(value)
    if key in question['options']:
        return question['options'][key]
    return f'{value} / 7' if question['scale'] and type(value) is int else str(value)


def answer_rows(participants, questions):
    rows = []
    for p in participants:
        base = dict(participant=p['id'], researcher=p['researcher'], group=p['group'])
        for trial in p['trials']:
            values = {**trial['intentions'], **trial['ratings'], 'hasTimingIntent': trial['hasTimingIntent']}
            for q in (q for q in questions if q['scope'] == 'trial'):
                value = values.get(q['id'])
                rows.append({**base, 'scope': 'trial', 'order': trial['order'], 'condition': trial['condition'],
                             'clip': trial['clip'], 'questionId': q['id'], 'question': q['question'],
                             'answer': value, 'answerText': answer_text(q, value, values), 'scale': q['scale']})
        for q in (q for q in questions if q['scope'] == 'final'):
            value = p['finalSurvey'].get(q['id'])
            rows.append({**base, 'scope': 'final', 'order': '', 'condition': '', 'clip': '',
                         'questionId': q['id'], 'question': q['question'], 'answer': value,
                         'answerText': answer_text(q, value, p['finalSurvey']), 'scale': q['scale']})
    return rows


def numeric(trial, key):
    value = trial['ratings'].get(key)
    return value if type(value) is int and 1 <= value <= 7 and (key != 'P2' or trial['hasTimingIntent']) else None


def stats(values):
    if not values:
        return dict(n=0, mean=None, median=None, minimum=None, maximum=None)
    return dict(n=len(values), mean=round(statistics.mean(values), 3), median=statistics.median(values),
                minimum=min(values), maximum=max(values))


def summaries(participants):
    trials = [t for p in participants for t in p['trials']]
    ratings, paired = [], []
    for condition in ('C1', 'C2', 'C3', 'C4'):
        group = [t for t in trials if t['condition'] == condition]
        for key in ('P1', 'P2', 'P3', 'P4', 'P5', 'P6'):
            ratings.append({'condition': condition, 'questionId': key,
                **stats([numeric(t, key) for t in group if numeric(t, key) is not None]),
                'noTimingIntent': sum(not t['hasTimingIntent'] for t in group) if key == 'P2' else 0,
                'na': sum(t['ratings'].get(key) == 'na' for t in group),
                'unknown': sum(t['ratings'].get(key) == 'unknown' for t in group)})
    for other in ('C2', 'C3'):
        for key in ('P1', 'P2', 'P3', 'P4', 'P5', 'P6'):
            diffs = []
            for p in participants:
                by = {t['condition']: t for t in p['trials']}
                a, b = numeric(by['C4'], key), numeric(by[other], key)
                if a is not None and b is not None:
                    diffs.append(a - b)
            paired.append({'comparison': 'C4-' + other, 'questionId': key, **stats(diffs),
                           'higher': sum(x > 0 for x in diffs), 'equal': diffs.count(0), 'lower': sum(x < 0 for x in diffs)})
    return ratings, paired


def build(source):
    manifest_bytes = (source / 'study.json').read_bytes()
    manifest = json.loads(manifest_bytes); protocol = manifest['protocol']
    survey = read(source / 'surveys/final-experience-1.json')
    imports = read(source / 'participant-imports.json') if (source / 'participant-imports.json').exists() else {}
    operations = [read(p) for p in (source / 'operations').glob('*.json')]
    log_bytes = (source / 'events.jsonl').read_bytes()
    logs = [json.loads(line) for line in log_bytes.splitlines() if line.strip()]
    final_audits = {e.get('participant') for e in logs if e.get('event') == 'final' and e.get('step') == 'done'}
    participants = []
    for path in sorted((source / 'participant').glob('*.json')):
        raw = path.read_bytes(); p = json.loads(raw)
        if p['step'] != 'done':
            continue
        assert p['id'] in final_audits and p['finalSurvey'], f"Completion records missing: {p['id']}"
        assert [[t['condition'], t['clip']] for t in p['trials']] == protocol['groups'][p['group'] - 1]
        entry = {k: p.get(k) for k in ('id', 'researcher', 'researcherName', 'group', 'finalSurvey', 'finalSurveyVersion')}
        entry.update(sourceSHA256=digest(raw), importedFromTeamTest=p['id'] in imports, trials=[])
        for i, t in enumerate(p['trials']):
            assert t.get('final') and len(t['ratings']) == 6 and len(t['intentions']) == 2
            assert t['final'] in [v['id'] for v in t['versions']]
            for version in t['versions']:
                audio = source / 'audio' / p['id'] / str(i) / (version['id'] + '.f32')
                assert audio.stat().st_size == round(protocol['clips'][t['clip']]['seconds'] * 44100) * 4
                op = next(o for o in operations if o['id'] == version['operationId'])
                assert (op['participant'], op['trial'], op['status']) == (p['id'], i, 'saved')
            row = {k: t.get(k) for k in ('condition', 'clip', 'final', 'resultId', 'intentions', 'ratings', 'hasTimingIntent')}
            final = next(v for v in t['versions'] if v['id'] == t['final'])
            row.update(order=i + 1, finalPrompt=final.get('prompt', ''),
                       audio=f"audio/{p['id']}_T{i+1}_{t['condition']}_{t['clip']}_{t['final']}.mp3",
                       video='../../samples/demo/' + protocol['clips'][t['clip']]['file'])
            entry['trials'].append(row)
        participants.append(entry)
    assert len(participants) == protocol['creatorCount'] and len({p['group'] for p in participants}) == protocol['creatorCount']
    data = dict(schemaVersion=1, generatedAt=dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(),
                sourceStudySHA256=digest(manifest_bytes), conditions=protocol['conditions'], clips=protocol['clips'],
                questions=definitions(protocol, survey), participants=participants)
    redactions = collections.Counter()
    data = scrub(data, redactions)
    data['redactions'] = dict(redactions)
    data['ratingSummary'], data['pairedComparisons'] = summaries(data['participants'])
    data['answers'] = answer_rows(data['participants'], data['questions'])
    return data


def write_csv(path, rows):
    if not rows:
        return
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n'); writer.writeheader()
        for row in rows:
            writer.writerow({k: ("'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@', '\t', '\r')) else v) for k, v in row.items()})


def plots(data, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    questions = dict(P1='Video fit', P2='Timing alignment', P3='Expression ease', P4='Musical continuity', P5='Control', P6='Process satisfaction')
    fig, axes = plt.subplots(2, 3, figsize=(12, 7), sharey=True)
    colors = ['#64748b', '#0f766e', '#a16207', '#2563eb']
    for ax, (key, title) in zip(axes.flat, questions.items()):
        for x, (condition, color) in enumerate(zip(data['conditions'], colors)):
            values = [numeric(t, key) for p in data['participants'] for t in p['trials'] if t['condition'] == condition]
            values = [v for v in values if v is not None]
            offsets = [(i - (len(values)-1)/2) * .025 for i in range(len(values))]
            ax.scatter([x+j for j in offsets], values, color=color, alpha=.65, s=24)
            ax.plot([x-.22, x+.22], [statistics.median(values)]*2, color=color, lw=3)
            ax.text(x, .25, f'n={len(values)}', ha='center', fontsize=9)
        ax.set(title=f'{key}: {title}', xticks=range(4), xticklabels=list(data['conditions']), ylim=(0, 7.5), yticks=range(1, 8))
        ax.grid(axis='y', alpha=.2)
    fig.suptitle('Creator self-reports: points = responses, bars = medians\nP2 includes only trials with a declared timing intention', fontsize=12)
    fig.tight_layout(); fig.savefig(output / 'ratings.png', dpi=170); plt.close(fig)


def report(data):
    ps = data['participants']; trials = [t for p in ps for t in p['trials']]
    prefs = collections.Counter(p['finalSurvey']['F1'] for p in ps)
    medians = {(r['condition'], r['questionId']): r for r in data['ratingSummary']}
    table = '\n'.join('| '+key+' | '+' | '.join(f"{medians[c,key]['median']} (n={medians[c,key]['n']})" for c in data['conditions'])+' |' for key in ('P1','P2','P3','P4','P5','P6'))
    timing_conflicts = sum(not t['hasTimingIntent'] and type(t['ratings'].get('P2')) is int for t in trials)
    return f'''# 제작 실험 최종 결과 — 2026-12-13

완료자 **{len(ps)}명 · 최종 음악 {len(trials)}개**의 결과, 과제별 평가, 마지막 설문과 선호를 모았습니다. 질문 원문과 답변을 함께 볼 수 있습니다. 중단·접속·오류 등 운영 기록은 이 공유본에서 제외했습니다.

기준 시각: {data['generatedAt']}

## 바로 보기

**다운로드 없이 보기:** 연구자에게 받은 결과 전용 공유 링크를 열면 영상·음악·질문·답변을 볼 수 있습니다. 기존 관리자 인증이 있는 브라우저에서는 [웹 결과 화면](https://hci-music-study.ngrok.app/results/)으로 들어갈 수 있습니다. 공유 링크는 조회 권한만 제공하고 인증값은 Git에 저장하지 않습니다.

**GitHub에서 바로 읽기:** [마지막 설문·선호 답변](final_survey_answers.md) · [과제별 질문·답변](task_answers.md). 질문별로 모든 참가자의 답변을 묶었습니다.

1. 이 저장소의 `study/user-study-plan` 브랜치를 내려받습니다.
2. **[index.html](index.html)을 브라우저로 엽니다.** 참가자별 음악·질문·답변, 문항별 답변, 전체 요약을 볼 수 있습니다. 설치, 서버 실행, API 키가 필요하지 않습니다. GitHub에서 HTML을 클릭하면 소스가 보이므로 저장소를 내려받아 여세요.
3. 영상과 최종 음악을 함께 재생하려면 저장소 폴더 구조를 유지하세요. 영상은 기존 `samples/demo/`, 음악은 이 폴더의 `audio/`를 사용합니다.

```sh
git fetch origin
git switch study/user-study-plan
git pull --ff-only
# reports/main-study-2026-12-13/index.html을 브라우저로 열기
```

| 파일 | 내용 |
|---|---|
| [질문·답변 CSV](question_answers.csv) | 모든 질문 원문, 저장된 응답값, 읽기 쉬운 응답 뜻. 마지막 설문은 참가자당 한 번만 포함 |
| [과제별 최종 결과 CSV](final_results.csv) | 48개 결과의 참가자·과제·조건·영상·최종 버전·의도·P1~P6·음원 경로 |
| [마지막 설문 CSV](final_survey.csv) | 12명의 선호 방식, 이유, 기능 평정, 구체적 경험과 개선 의견 |
| [설문 요약 CSV](ratings_summary.csv) | 조건별 문항의 유효 응답 수, 평균, 중앙값, 범위 |
| [개인별 대응 비교 CSV](paired_comparisons.csv) | 동일 참가자의 C4−C2, C4−C3 점수 차이를 요약 |
| [전체 결과 JSON](results.json) | 위 자료를 다시 분석하거나 뷰어로 읽을 수 있는 구조화된 자료 |
| [자료 사전](data_dictionary.md) | 연결 키, 문항, 척도, 결측값, 과제·조건·영상의 의미 |
| [분석용 표와 재현 코드 안내](analysis/README.md) | 개인별 대응 비교, 과제 평정, 기능 평정, 선호와 요약표 |
| [최종 음원 폴더](audio/) | 선택된 최종 음악 48개, 검토용 MP3 |

MP3는 공유·재생용 압축 사본입니다. 원본 float32 음원은 서버에 그대로 보존되어 있고, [관리자 페이지](https://hci-music-study.ngrok.app/admin/)에서 기존 연구자 인증으로 WAV·ZIP을 받을 수 있습니다. 새 음악을 생성하지 않았습니다.

## 조건과 질문

| 조건 | 제공 기능 |
|---|---|
| C1 | 직접 입력 후 한 번 생성; 시간 제한 없음 |
| C2 | 추천 없이 구간 수정; 7분 |
| C3 | 추천과 전체 재생성; 7분 |
| C4 | 추천과 구간 수정; 7분 |

- **과제별:** I1 원하는 음악, I2 맞추려던 장면·순간, P1 영상 어울림, P2 타이밍 일치, P3 표현 용이성, P4 자연스러움, P5 통제감, P6 과정 만족도.
- **마지막 설문:** F1 다시 쓰고 싶은 방식, F2 이유, F3 추천·타임라인 기능 평정, F4 처음 요청을 정리한 경험, F5 특정 순간에 맞춘 경험, F6 불편·개선 의견.
- [질문지 원문](../../docs/user_study_questionnaire(KOR).md) · [실험 계획](../../docs/user_study_plan(KOR).md) · [웹페이지 운영 코드](../../study/main/README.md).

## 선호와 자기 평가 요약

재사용 선호: **C4 {prefs['C4']}명**, C3 {prefs['C3']}명, C1 {prefs['C1']}명, C2 {prefs['C2']}명, 비슷함 {prefs['similar']}명, 상황에 따라 다름 {prefs['depends']}명.

아래는 중앙값(유효 응답 수)입니다. 평균과 범위는 CSV에 있습니다. 여섯 문항을 하나의 종합 점수로 합치지 않았습니다.

| 문항 | C1 | C2 | C3 | C4 |
|---|---|---|---|---|
{table}

![참가자별 설문 점수와 중앙값](ratings.png)

이 자료는 참가자의 자기 평가이며, 별도 청취 평가 결과는 아직 포함하지 않습니다. 서술 답변은 뷰어의 **문항별 답변**에서 F2·F4·F5·F6를 선택해 함께 읽을 수 있습니다. 이 표는 기초 기술통계입니다. 이후 수행한 조건별 대응 비교·민감도 검토·서술 응답 1차 분류는 [2026-12-14 분석 보고서](<../../docs/user_study_results(KOR).md>)에 정리했습니다.

## 분석 기준

- 12명이 네 조건을 모두 경험한 반복 측정입니다. 비교 단위는 참가자 12명이며 48명의 독립 응답으로 세지 않습니다. 조건×영상 조합은 각각 3개이고 배정 칸 1~12를 한 명씩 포함합니다.
- C4↔C2는 초기·구간 추천 제공 여부, C4↔C3는 수정 방식과 관련 도움 기능 차이를 비교합니다. C1은 반복 기회·시간이 달라 보조 비교입니다. 모집 담당자와 조건 순서의 영향은 분리할 수 없습니다.
- `na`=해당 없음, `unknown`=판단 불가, `unused`=사용하지 않음. 0점으로 대체하지 않았습니다. 질문·답변 CSV에는 원래 값과 해석을 함께 제공합니다.
- P2 요약은 `hasTimingIntent=true`이며 숫자 점수가 있는 경우만 포함합니다. 의도 없음인데 숫자를 준 {timing_conflicts}건도 개별 응답에서는 원래 값을 보존했습니다. 대응 비교는 두 조건 모두 유효한 참가자만 사용하며, 양수는 C4가 더 높다는 뜻입니다.
- P909·P910·P911은 연구자가 승인하여 본실험에 포함한 참가자입니다. 조건·영상 배정과 응답을 유지했고, 테스트 안내에 노출된 출처는 JSON의 `importedFromTeamTest`에 남겨 두었습니다.

## 공유본 재생성

팀원이 Git 자료만으로 분석표를 다시 만들려면 다음 명령을 사용합니다. Python 표준 라이브러리만 필요하며 서버·API 연결 없이 실행됩니다.

```sh
python scripts/analyze_study_results.py --input reports/main-study-2026-12-13/results.json
```

아래는 운영자가 서버 원본으로 공유본을 다시 만들 때만 쓰는 명령입니다.

```sh
python scripts/export_study_review.py --source study/main/results/live-four --output reports/main-study-2026-12-13
```

그림에는 matplotlib, MP3 변환에는 ffmpeg가 필요합니다. 이미 만들어진 결과를 보는 데에는 필요하지 않습니다. 원본 데이터를 읽기만 하며, 원본 참가자·음원·설문·진행 상태는 바꾸지 않습니다. 이 공유본에는 인증값, 개인 초대 링크, 운영 로그를 넣지 않았습니다. 인증 링크·키·이메일·전화번호 패턴 자동 가림 건수: `{data['redactions']}`.

이 폴더는 기준 시각의 고정 공유본입니다. 이후 청취 평가 자료는 별도 갱신해야 합니다.
'''


def render_html(data):
    template = Path(__file__).with_name('study_review.html').read_text()
    embedded = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    return template.replace('__STUDY_DATA__', embedded)


def markdown_answers(data, scope):
    def cell(value):
        value = html.escape(str(value), quote=False).replace('\\', '\\\\')
        for char in '|`*_[~':
            value = value.replace(char, '\\' + char)
        return value.replace('\r', '').replace('\n', '<br>')
    title = '마지막 설문·선호 답변' if scope == 'final' else '과제별 질문·답변'
    lines = ['# ' + title, '', '[결과 요약으로 돌아가기](README.md)', '',
             '완료한 12명의 원래 답변입니다. 질문별로 묶었으며, 해당 없음·판단 불가는 점수로 바꾸지 않았습니다.', '']
    for q in data['questions']:
        if q['scope'] != scope:
            continue
        lines += [f"## {q['id']} · {q['question']}", '', q['scale'], '', '| 참가자 | 과제·조건·영상 | 답변 |', '|---|---|---|']
        for row in data['answers']:
            if row['questionId'] != q['id']:
                continue
            context = f"{row['order']} · {row['condition']} · {data['clips'][row['clip']]['title']}" if scope == 'trial' else '전체 경험'
            lines.append(f"| {row['participant']} | {cell(context)} | {cell(row['answerText'])} |")
        lines.append('')
    return '\n'.join(lines)


def export_audio(source, output, data):
    (output / 'audio').mkdir(exist_ok=True)
    for p in data['participants']:
        for t in p['trials']:
            original = source / 'audio' / p['id'] / str(t['order'] - 1) / (t['final'] + '.f32')
            t['originalAudioSHA256'] = digest(original.read_bytes())
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'f32le', '-ar', '44100',
                            '-ac', '1', '-i', str(original), '-map_metadata', '-1', '-c:a', 'libmp3lame',
                            '-b:a', '128k', str(output / t['audio'])], check=True, capture_output=True)
            t['sharedAudioSHA256'] = digest((output / t['audio']).read_bytes())


def export(source, output):
    source, output = source.resolve(), output.resolve()
    if output == source or source in output.parents:
        raise ValueError('Output must be outside the study data directory.')
    data = build(source)
    output.mkdir(parents=True, exist_ok=True)
    export_audio(source, output, data)
    (output / 'results.json').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    write_csv(output / 'question_answers.csv', data['answers'])
    write_csv(output / 'ratings_summary.csv', data['ratingSummary'])
    write_csv(output / 'paired_comparisons.csv', data['pairedComparisons'])
    results, finals = [], []
    for p in data['participants']:
        base = {k: p[k] for k in ('id', 'researcher', 'group')}
        finals.append({**base, **p['finalSurvey']})
        for t in p['trials']:
            results.append({**base, **{k: t[k] for k in ('order', 'condition', 'clip', 'resultId', 'final', 'audio', 'video', 'finalPrompt', 'hasTimingIntent')},
                            **t['intentions'], **t['ratings']})
    write_csv(output / 'final_results.csv', results)
    write_csv(output / 'final_survey.csv', finals)
    (output / 'README.md').write_text(report(data))
    (output / 'task_answers.md').write_text(markdown_answers(data, 'trial'))
    (output / 'final_survey_answers.md').write_text(markdown_answers(data, 'final'))
    (output / 'index.html').write_text(render_html(data))
    plots(data, output)
    print(json.dumps({'participants': len(data['participants']), 'finals': len(results), 'answerRows': len(data['answers']), 'redactions': data['redactions']}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    export(args.source, args.output)
