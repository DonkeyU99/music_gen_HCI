"""Study labels and capabilities are independent of the shared editor's labels."""
try:
    from .storage import require
except ImportError:
    from storage import require


def features(protocol, condition):
    return protocol['conditions'][condition]['features']


def open_task(trial):
    import time
    return trial.get('startedAt') is not None and (trial['deadline'] is None or time.time() < trial['deadline'])


def validate_live_clips(protocol, root):
    clips = list(protocol['clips'].values())
    require(all(c.get('file') for c in clips), '실제 수집 전에 네 번째 영상(D)을 지정해 주세요.')
    require(len({c['file'] for c in clips}) == len(clips), '실제 수집에는 서로 다른 네 영상을 지정해 주세요.')
    require(all((root / 'samples' / 'demo' / c['file']).is_file() for c in clips), '실험 영상 파일을 확인해 주세요.')
