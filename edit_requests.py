"""Read what a creator asks for before anything is generated. Rule-based, Korean and English, no model call.

Built from formative study 1 (docs/formative_results_1.md). Participants asked for things the music model cannot
do, and some repeated the same request 2 to 5 times: mixing (a 120 Hz boost), silence, sound effects, screams,
music on every footstep, a new tempo or key. This module sorts a request so the page can

- **warn** before generating when the model cannot do it, and offer something it can do instead;
- **explain** when a request belongs to the whole track (tempo, key): a range edit keeps those, so its edges join.

`gloss` turns Korean music words into English when no language model is available (server.to_english).
"""
import re

HANGUL = re.compile(r"[가-힣]")


def has_korean(text):
    return bool(HANGUL.search(text or ""))


def _rx(*parts):
    return re.compile("|".join(parts), re.I)


# ---- requests the model cannot do: (kind, pattern, English, Korean, what it can do instead) ---------------------------
CANNOT = [
    ("voice", _rx(r"\b(vocals?|voice|sing(ing)?|lyrics?|scream(s|ing)?|shout(s|ing)?|rap|speech|narrat\w*|laugh(s|ing|ter)?|whisper)\b",
                  r"보컬", r"목소리", r"노래(를|해|하)", r"가사", r"비명", r"소리\s*지르", r"웃음\s*소리", r"내레이션", r"랩"),
     "The music model makes instrumental music only: no voices, singing, screams or laughter.",
     "음악 모델은 악기 음악만 만들어요. 목소리·노래·비명·웃음소리는 넣을 수 없어요.",
     "a sudden high string screech or a brass stab"),
    ("sfx", _rx(r"\b(sound effects?|sfx|footsteps?|explosion|car horn|siren|door slam|glass break|splash|whoosh|crowd noise)\b",
                r"효과음", r"발\s*소리", r"발걸음\s*소리", r"폭발", r"사이렌", r"문\s*소리", r"경적", r"물\s*소리"),
     "The model makes music, not sound effects. A short musical hit can stand in for one.",
     "음악 모델은 효과음을 만들지 못해요. 대신 짧은 음악적 타격(심벌, 팀파니)을 요청해 보세요.",
     "a short cymbal crash and timpani hit"),
    ("sync", _rx(r"\b(sync|match|lock|time)\w*\s+(it\s+|the music\s+)?(to|with|on)\s+(every|each|his|her|their|the)\s+(step|footstep|stride|beat of)",
                 r"\bon every (step|footstep|frame)\b", r"\bmickey.?mous", r"발걸음(에|마다|과)", r"걸음(에|마다)\s*맞", r"박자(를|에)?\s*(정확히\s*)?맞"),
     "The model cannot place notes on exact moments. It keeps a steady beat at the clip's tempo; for one moment, pick a short range around it.",
     "모델은 음을 정확한 순간에 맞춰 놓지 못해요. 영상 템포에 맞는 일정한 박자는 만들 수 있어요. 한 순간만 맞추려면 그 주변을 짧게 골라 요청하세요.",
     "a steady, light beat that follows the walking pace"),
    ("silence", _rx(r"\b(silence|silent|mute|no music|stop the music|cut the music|nothing plays?)\b",
                    r"무음", r"음악(을|이)?\s*(멈|끄|꺼|없|빼)", r"소리\s*없", r"정적"),
     "The model fills a range with new music; it cannot leave it silent.",
     "모델은 구간을 새 음악으로 채울 뿐, 완전한 무음은 만들지 못해요.",
     "very sparse and quiet, almost nothing playing"),
    ("mixing", _rx(r"\b\d{2,4}\s*hz\b", r"\beq\b", r"\b(boost|cut) (the )?(bass|lows|low end|highs|treble)\b", r"\b(more|raise|lower) (the )?volume\b",
                   r"\d{2,4}\s*hz", r"저음\s*(부스트|강조)", r"베이스\s*부스트", r"(볼륨|음량)(을|를)?\s*(키|줄|올|낮)"),
     "Mixing (EQ such as a 120 Hz boost, or volume) is not something the music model does.",
     "120Hz 부스트 같은 EQ나 볼륨 조절(믹싱)은 음악 모델이 하지 못해요.",
     "a deeper, heavier low end with bass and low drums"),
]

# ---- requests about the whole track (a range edit keeps them so its edges join) ------------------------------------
WHOLE = [
    ("tempo", _rx(r"\b(faster|slower|speed (it )?up|slow (it )?down|tempo|bpm|double[- ]time|half[- ]time)\b",
                  r"빠르게", r"느리게", r"템포", r"속도", r"bpm"),
     "A part keeps the track's tempo so its edges join. For this part, ask for a busier or calmer rhythm instead.",
     "구간을 고칠 때는 앞뒤와 이어지도록 곡의 템포가 유지돼요. 이 구간은 '리듬을 더 촘촘하게' 또는 '더 여유롭게'로 요청해 보세요.",
     "busier, more urgent rhythm at the same tempo"),
    ("key", _rx(r"\b(key change|change the key|modulat\w*|transpose|in a (major|minor) key)\b",
                r"조성", r"키를\s*(바|올|내)", r"장조", r"단조", r"전조"),
     "A part keeps the track's key so its edges join. For this part, ask for a darker or brighter harmony instead.",
     "구간을 고칠 때는 앞뒤와 이어지도록 곡의 조성이 유지돼요. '더 어두운 화음' 또는 '더 밝은 화음'으로 요청해 보세요.",
     "darker, more tense harmony in the same key"),
]


def classify(text):
    """{cannot, whole, korean} for a request: notes {kind, en, ko, instead}. A request can have both kinds."""
    t = (text or "").strip()
    low = t.lower()
    note = lambda kind, en, ko, instead: {"kind": kind, "en": en, "ko": ko, "instead": instead}
    return {"cannot": [note(k, en, ko, alt) for k, rx, en, ko, alt in CANNOT if rx.search(low)],
            "whole": [note(k, en, ko, alt) for k, rx, en, ko, alt in WHOLE if rx.search(low)],
            "korean": has_korean(t)}


# ---- Korean without a language model ---------------------------------------------------------------------------------
# Only the fallback of server.to_english: the common words of music requests, so a Korean feeling still reaches the
# music model (which reads English only) as its moods and instruments. Longest first; the rest of the Korean is dropped.
GLOSSARY = {
    "무성영화": "silent film", "무성 영화": "silent film", "톰과 제리": "Tom and Jerry cartoon", "톰과제리": "Tom and Jerry cartoon",
    "찰리 채플린": "Charlie Chaplin style", "채플린": "Charlie Chaplin style", "슬랩스틱": "slapstick", "코미디": "comedy",
    "코믹": "comic", "예능": "variety-show comedy", "만화": "cartoon", "예상치 못한": "unexpected", "반전": "twist",
    "장난": "playful", "귀엽": "cute", "귀여": "cute", "웃긴": "funny", "웃기": "funny", "익살": "humorous", "엉뚱": "quirky",
    "잔잔": "calm", "차분": "calm", "평화": "peaceful", "편안": "relaxed", "신나": "upbeat", "신난": "upbeat", "경쾌": "light and bouncy",
    "통통": "bouncy", "발랄": "cheerful", "긴장": "tense", "긴박": "urgent", "무서": "scary", "무섭": "scary", "어두": "dark", "어둡": "dark",
    "밝": "bright", "슬프": "sad", "슬픈": "sad", "우울": "melancholic", "감동": "moving", "따뜻": "warm", "웅장": "epic",
    "시네마틱": "cinematic", "영화 같": "cinematic", "몽환": "dreamy", "신비": "mysterious", "희망": "hopeful", "절박": "desperate",
    "필사": "desperate", "강렬": "intense", "부드럽": "soft", "부드러": "soft", "빠르게": "faster", "빠른": "fast", "느리게": "slower",
    "느린": "slow", "점점": "gradually", "고조": "building", "절정": "climax", "클라이맥스": "climax", "리듬": "rhythm", "박자": "beat",
    "피아노": "piano", "기타": "guitar", "드럼": "drums", "베이스": "bass", "현악": "strings", "바이올린": "violin", "첼로": "cello",
    "금관": "brass", "브라스": "brass", "관악": "winds", "트럼펫": "trumpet", "호른": "horn", "색소폰": "saxophone", "플루트": "flute",
    "클라리넷": "clarinet", "실로폰": "xylophone", "우쿨렐레": "ukulele", "휘파람": "whistling", "재즈": "jazz", "빅밴드": "big band",
    "오케스트라": "orchestra", "어쿠스틱": "acoustic", "분위기": "",
}
_GLOSS = sorted(GLOSSARY.items(), key=lambda kv: -len(kv[0]))
_NUM = r"(\d+(?:\.\d+)?)"


def gloss(text):
    """Korean music words in English by the glossary: "0-5초 잔잔하게, 드럼 빼고" -> "0-5 s calm, no drums". Text
    without Hangul comes back as it is."""
    t = text or ""
    if not has_korean(t):
        return t.strip()
    t = re.sub(_NUM + r"\s*초?\s*(?:~|-|–|부터)\s*" + _NUM + r"\s*초\s*(?:까지)?", r"\1-\2 s", t)
    t = re.sub(r"([가-힣]+?)(?:을|를|은|는)?\s*(?:빼고|빼줘|없이|말고)", r"no \1", t)
    for ko, en in _GLOSS:
        t = t.replace(ko, f" {en} " if en else " ")
    t = re.sub(r"[가-힣]+", " ", t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    t = re.sub(r"([,.])(\s*[,.])+", r"\1", t)
    return t.strip(" ,.")
