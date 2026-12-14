"""Rebuild analysis tables from the Git result JSON, without a server or API.

python scripts/analyze_study_results.py --input reports/main-study-2026-12-13/results.json
"""
import argparse
import collections
import json
from pathlib import Path

if __package__:
    from .export_study_review import numeric, stats, summaries, write_csv
else:
    from export_study_review import numeric, stats, summaries, write_csv


def missing_reason(trial, key):
    if key == 'P2' and not trial['hasTimingIntent']:
        return 'no_timing_intent'
    return '' if numeric(trial, key) is not None else trial['ratings'].get(key, 'missing')


def analyze(data, output):
    participants = data['participants']
    conditions = set(data['conditions'])
    if len({p['id'] for p in participants}) != len(participants):
        raise ValueError('Participant IDs must be unique.')
    for p in participants:
        if len(p['trials']) != len(conditions) or {t['condition'] for t in p['trials']} != conditions:
            raise ValueError('Each participant must have one final trial per condition.')
    questions = {q['id']: q for q in data['questions']}
    long_rows, pairs, features = [], [], []
    for p in participants:
        by_condition = {t['condition']: t for t in p['trials']}
        for t in p['trials']:
            for key in ('P1','P2','P3','P4','P5','P6'):
                long_rows.append(dict(participant=p['id'], researcher=p['researcher'], group=p['group'],
                    order=t['order'], condition=t['condition'], clip=t['clip'], clipTitle=data['clips'][t['clip']]['title'],
                    questionId=key, question=questions[key]['question'], rawScore=t['ratings'].get(key),
                    hasTimingIntent=t['hasTimingIntent'], score=numeric(t,key), excludedReason=missing_reason(t,key)))
        for other in ('C2','C3'):
            a,b = by_condition['C4'],by_condition[other]
            for key in ('P1','P2','P3','P4','P5','P6'):
                av,bv = numeric(a,key),numeric(b,key)
                pairs.append(dict(participant=p['id'], comparison='C4-'+other, questionId=key,
                    C4_raw=a['ratings'].get(key), other_raw=b['ratings'].get(key), C4_score=av, other_score=bv,
                    C4_excludedReason=missing_reason(a,key), other_excludedReason=missing_reason(b,key),
                    difference=av-bv if av is not None and bv is not None else None))
        for key in ('F3_prompt','F3_timeline'):
            value=p['finalSurvey'].get(key)
            number=value if type(value) is int and 1 <= value <= 7 else None
            features.append(dict(participant=p['id'], questionId=key, question=questions[key]['question'],
                                 rawScore=value, score=number, excludedReason='' if number is not None else value or 'missing'))
    ratings, paired_summary = summaries(participants)
    for row in ratings:
        row['question'] = questions[row['questionId']]['question']
    preferences = collections.Counter(p['finalSurvey'].get('F1') for p in participants)
    preference_rows = [dict(option=k, label=v, count=preferences[k], denominator=len(participants),
                           percent=round(preferences[k]/len(participants)*100,2))
                       for k,v in questions['F1']['options'].items()]
    feature_summary = []
    for key in ('F3_prompt','F3_timeline'):
        rows = [r for r in features if r['questionId']==key]
        feature_summary.append(dict(questionId=key, question=questions[key]['question'],
            **stats([r['score'] for r in rows if r['score'] is not None]),
            unused=sum(r['rawScore']=='unused' for r in rows), unknown=sum(r['rawScore']=='unknown' for r in rows)))
    tables = {'trial_ratings_long.csv':long_rows, 'paired_scores.csv':pairs,
              'condition_summary.csv':ratings, 'paired_summary.csv':paired_summary,
              'preference_summary.csv':preference_rows, 'feature_ratings.csv':features,
              'feature_summary.csv':feature_summary}
    output.mkdir(parents=True, exist_ok=True)
    for name,rows in tables.items():
        write_csv(output/name,rows)
    (output/'README.md').write_text('''# 분석용 표

Git의 `results.json`만으로 재생성한 기술통계와 분석용 표입니다. 원본 서버, API 키, 외부 Python 패키지가 필요하지 않습니다.

```sh
python scripts/analyze_study_results.py --input reports/main-study-2026-12-13/results.json
```

| 파일 | 한 행의 의미 |
|---|---|
| [trial_ratings_long.csv](trial_ratings_long.csv) | 참가자 × 조건 × 과제 평가 문항. 원래 점수와 분석용 숫자 점수, 제외 이유를 구분 |
| [paired_scores.csv](paired_scores.csv) | 참가자 × 비교 조건 × 문항. C4−C2 또는 C4−C3의 개인별 차이 |
| [condition_summary.csv](condition_summary.csv) | 조건 × 문항의 n·평균·중앙값·범위 |
| [paired_summary.csv](paired_summary.csv) | 비교 조건 × 문항의 개인별 차이 요약 |
| [preference_summary.csv](preference_summary.csv) | 마지막 선호의 선택지별 인원·비율 |
| [feature_ratings.csv](feature_ratings.csv) | 참가자 × 추천·타임라인 기능의 도움/방해 평정 |
| [feature_summary.csv](feature_summary.csv) | 기능 평정의 숫자 응답 요약, 사용하지 않음·판단 불가 인원 |

`rawScore`는 원래 응답이며 `score`는 분석할 수 있는 숫자만 담습니다. 제외값은 빈 칸이고, **0점이 아닙니다**. `no_timing_intent`는 타이밍 의도가 없는 과제의 P2를 요약에서 제외했다는 뜻입니다. 대응 차이는 두 점수가 모두 유효할 때만 계산합니다.

분석 단위는 12명의 참가자입니다. 각 사람이 네 조건을 경험했으므로 48개의 독립 관측으로 검정하지 마세요. 이 폴더는 기초 분석표입니다. 추가 대응 검정·민감도 검토·서술 응답 1차 분류는 [2026-12-14 분석 보고서](<../../../docs/user_study_results(KOR).md>)에 별도로 정리했습니다. [자료 사전](../data_dictionary.md), [질문과 답변](../question_answers.csv), [전체 결과 요약](../README.md)을 함께 확인하세요.
''')
    return {name:len(rows) for name,rows in tables.items()}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    print(json.dumps(analyze(json.loads(args.input.read_text()),args.output or args.input.parent/'analysis')))
