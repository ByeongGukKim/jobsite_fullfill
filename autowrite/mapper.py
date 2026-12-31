"""규칙 매핑: 폼 입력칸을 표준 키에 연결한다. AI를 쓰지 않는다."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .catalog import BY_KEY, KEYS, LIST_GROUPS, PERIODS, career_context, groups_of, unsupported
from .master import Master
from .education import prepare_education

SURE_SCORE = 0.85
SURE_MARGIN = 0.1

_ESSAY = re.compile(r"자기소개|지원동기|성장과정|포부|기술해|서술|작성해|설명해|소개해")
_CONSENT = re.compile(r"동의|약관|확인합니다|확인하였")


@dataclass
class Mapping:
    field: dict
    key: str | None = None
    score: float = 0.0
    sure: bool = False
    skip: str | None = None  # essay | consent | file | section
    part: int = 0
    parts: int = 1
    index: int = 0  # 반복 항목에서 몇 번째인지
    status: str = ""
    note: str = ""
    split_name: bool = False
    region: str | None = None  # 동명 학교를 구별할 때 쓰는 마스터의 소재지
    picked: object = None  # 검색 목록에서 고른 뒤 입력칸 대신 이름표가 남는 상자
    track: str | None = None  # 전공 검색창에서 먼저 골라야 하는 계열
    aliases: tuple = ()  # 검색 목록에서 같은 것으로 볼 이름. 앞의 것부터 찾는다
    major: str = ""  # 계열을 세부 분야로 나눈 목록에서 쓸 전공 이름
    text: str | None = None  # 사이트가 정한 표기로 바꾼 값
    row: int | None = None  # 화면 순서와 상관없이 정해진 마스터 항목 번호
    hold: str = ""  # 자동으로 채우지 않는 이유
    fixed: bool = False  # 채용 시스템 전용 규칙으로 정한 연결. AI에 묻지 않는다
    linked: str = ""  # AI가 정했거나 확인한 연결의 근거
    rule: tuple = (None, False, None)  # AI의 답을 합치기 전 규칙의 판단(키, 확신, 제외 이유)
    conflict: tuple = ()  # 규칙과 AI의 의견이 갈렸을 때 (규칙의 키, AI의 키)
    pieces: bool = False  # 연·월·일이 따로 있는 칸이라고 AI가 확인함

    def input_value(self, master: Master) -> str | None:
        if self.text is not None:
            return self.text
        if self.key == "person.name_ko" and self.parts > 1:
            parts = master.korean_name_parts()
            return parts[self.part] if self.split_name and parts else None
        return master.value(self.key, self.index)


def normalize(label: str) -> str:
    text = re.sub(r"[(\[]?\s*(?:필수|선택)\s*(?:입력|항목|사항)?\s*[)\]]?", "", label)
    return re.sub(r"[^0-9a-z가-힣]", "", text.lower())


def variants(text: str) -> list[str]:
    """비교용 표기. "이름 Name"처럼 한글과 영문을 함께 쓰면 한글만 남긴 표기도 만든다."""
    text = re.sub(r"^\s*(?:Q?\d{1,2}\s*[.)]|[①-⑳])\s*(?=\D)", "", text)  # "1. 성명"
    text = re.sub(r"[\s*]+(?:필수\s*(?:항목|입력)?)?[\s*]*$", "", text)  # "학교명 1 * 필수항목"
    if not re.search(r"연락처|전화|휴대|핸드폰|이메일|주소", text):
        text = re.sub(r"(?<=[가-힣)])\s*\d{1,2}\s*$", "", text)  # "자격증명 2"처럼 뒤에 붙은 행 번호
    text = re.sub(r"\(\s*(?:ex|예)[.:)\s][^)]*\)", "", text, flags=re.I)
    full = normalize(text)
    hangul = re.sub(r"[a-z]", "", full)
    if hangul == full or len(hangul) < 2 or ("english" in full and "영" not in hangul):
        return [full]
    return [full, hangul]


def _hint(placeholder: str) -> list[str]:
    """안내 문구가 항목 이름 자체일 때("상세 주소를 입력해주세요") 그 이름."""
    names = [re.sub(r"(?:을|를)?(?:입력|검색)(?:해)?(?:주세요|하세요)$", "", v) for v in variants(placeholder)]
    # "1번째 대학교 학점"처럼 몇 번째 행인지 앞에 붙인 안내 문구
    return [re.sub(r"^\d+번째(?:고등학교|전문대학|대학교|대학원|외국어)?(?=.)", "", v) for v in names]


def signature(field: dict) -> str:
    """입력칸의 의미를 정하는 정보만으로 만든 지문. 같은 모양이면 사이트가 달라도 재사용한다."""
    basis = [
        field["sections"], normalize(field["label"]), normalize(field["placeholder"]),
        field["type"], field["options"], field.get("part", 0), field.get("parts", 1),
    ]
    if field.get("paired_given_name") or field.get("autocomplete"):
        basis.extend([bool(field.get("paired_given_name")), field.get("autocomplete", "")])
    if field.get("school_key") or field.get("major_row") is not None:
        basis.extend([field.get("school_key"), field.get("major_row")])
    if field.get("school_group") or field.get("edu_search"):
        basis.extend([field.get("school_group"), field.get("school_date"), field.get("edu_search")])
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False).encode()).hexdigest()[:20]


def _assign_parts(fields: list[dict]) -> None:
    """라벨 하나에 딸린 여러 칸(전화번호 3칸, 연/월/일)에 순번을 매긴다."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for field in fields:
        field["part"], field["parts"] = 0, 1
        if field["label_group"] and not field.get("pick") and field["type"] not in ("checkbox", "radio", "file", "textarea", "buttons", "menu"):
            groups[(field.get("frame", 0), field["label_group"])].append(field)
    for members in groups.values():
        for n, field in enumerate(members):
            field["part"], field["parts"] = n, len(members)


def _pair_periods(fields: list[dict]) -> None:
    """라벨 없이 안내 문구만 '이수기간'인 칸이 나란히 둘이면 시작일과 종료일이다."""
    for a, b in zip(fields, fields[1:]):
        hint = a["placeholder"].strip()
        if (hint.endswith("기간") and hint == b["placeholder"].strip() and a["sections"] == b["sections"] and a["type"] == b["type"] == "text"
                and a.get("frame") == b.get("frame") and a["parts"] == b["parts"] == 1 and a["label"] in ("", hint) and b["label"] in ("", hint)):
            for n, field in enumerate((a, b)):
                field["label"], field["part"], field["parts"] = hint, n, 2


def _split_by_hint(fields: list[dict]) -> None:
    """우편번호/주소/상세주소처럼 안내 문구가 서로 다른 항목을 가리키면 나뉜 값이 아니다."""
    synonyms = {s for k in KEYS for s in k.synonyms}
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for field in fields:
        if field["parts"] > 1:
            groups[(field.get("frame", 0), field["label_group"])].append(field)
    for members in groups.values():
        names = {next((h for h in _hint(f["placeholder"]) if h in synonyms), None) for f in members}
        if None not in names and len(names) == len(members):
            for field in members:
                field["part"], field["parts"] = 0, 1


def _similarity(label: str, synonym: str) -> float:
    if label == synonym:
        return 1.0
    if len(synonym) >= 2 and synonym in label:
        return 0.5 + 0.3 * len(synonym) / len(label)
    if len(label) >= 2 and label in synonym:
        return 0.5
    return 0.0


_MAJOR_GRADE = re.compile(r"(복수|이중|부)?전공(?:총|이수|취득|평균)*(?:학점|성적|평점)")


def _major_grade(field: dict) -> tuple[float, str | None] | None:
    """전공 성적을 묻는 칸의 (점수, 키). 마스터에 없는 성적이면 키가 None, 전공 성적 칸이 아니면 None.

    '전공학점' 구역의 칸은 라벨이 '평점', '이수학점'뿐이라 전체 성적과 구별되지 않는다.
    """
    found = _MAJOR_GRADE.search(normalize(field["label"]))
    text = normalize(field["placeholder"]) + " " + normalize(field["label"])
    if not found:
        if re.search("전체|총", text):
            return None
        # 성적을 다루는 가장 안쪽 제목이 전공인지 전체인지 정한다
        title = next((t for t in map(normalize, field["sections"]) if re.search("학점|성적|평점", t)), "")
        found = None if re.search("전체|총평점", title) else _MAJOR_GRADE.search(title)
    if not found:
        return None
    key = {"복수": "univ.double_major_gpa", "이중": "univ.double_major_gpa", "부": None}.get(found[1], "univ.major_gpa")
    if re.search("만점|기준", text):
        return 1.0, key and f"{key}_max"
    if re.search("이수|취득학점|학기|학년|과목", text):
        return 0.0, None  # 전공 이수학점과 학기별·과목별 성적은 마스터에 없다
    if re.search("평점|평균학점", text):
        return 1.0, key
    if re.search(r"(?<!전공)(?:학점|성적)", text):
        return 0.8, key  # 평점인지 이수학점인지 불분명하므로 확신하지 않는다
    return None


_EMERGENCY = re.compile("(?:비상|긴급)시?(?:연락|전화)")
_RELATIVES = set("부 모 부모 아버지 어머니 부친 모친 배우자 형제 자매 형제자매 자녀 가족 친척 친구 지인".split())


def _emergency(field: dict) -> str | None:
    """비상연락처 구역에서 묻는 것: phone, relation, other(연락처 주인의 이름 등 마스터에 없는 정보)."""
    if field["type"] in ("checkbox", "file", "textarea"):
        return None
    label = normalize(field["label"])
    if not _EMERGENCY.search(label):
        # 가장 안쪽에서 알아본 제목이 비상연락처일 때만 이 구역으로 본다
        title = next((t for t in map(normalize, field["sections"]) if _EMERGENCY.search(t) or groups_of([t])), "")
        if not _EMERGENCY.search(title):
            return None
    text = normalize(field["placeholder"]) + " " + label
    if re.search("성명|이름|메일|email|주소|우편번호|생년월일|성별|직업", text):
        return "other"
    if "관계" in text or len(_RELATIVES & {normalize(o) for o in field["options"]}) >= 2:
        return "relation"
    return "phone" if re.search("연락|전화|휴대|핸드폰|번호", text) else None


def _pair_emergency(mappings: list[Mapping]) -> None:
    """'비상연락처' 라벨 하나에 관계와 번호 칸이 섞여 있으면 번호 칸만 다시 센다."""
    groups: dict[tuple, list[Mapping]] = defaultdict(list)
    for m in mappings:
        if m.key == "person.emergency_phone" and m.parts > 1:
            groups[(m.field.get("frame", 0), m.field["label_group"])].append(m)
    for members in groups.values():
        for n, m in enumerate(members):
            m.part, m.parts = n, len(members)


def confirms_email(m: Mapping) -> bool:
    """앞에 쓴 이메일을 한 번 더 쓰는 칸인지."""
    return m.key == "person.email" and bool(re.search("확인|다시|재입력", m.field["placeholder"] + m.field["label"]))


def _full_emails(mappings: list[Mapping]) -> None:
    """이메일과 '이메일 확인' 칸을 아이디와 도메인으로 나누지 않는다."""
    groups: dict[tuple, list[Mapping]] = defaultdict(list)
    for m in mappings:
        if m.key == "person.email" and m.parts > 1:
            groups[(m.field.get("frame", 0), m.field["label_group"])].append(m)
    for members in groups.values():
        if any(m.field["type"] == "email" or confirms_email(m) for m in members):
            for m in members:
                m.part, m.parts = 0, 1


GPA = ("univ.gpa", "univ.major_gpa", "univ.double_major_gpa")
GPA_MAX = tuple(f"{k}_max" for k in GPA)


def _pair_gpa(a: Mapping, b: Mapping, members: int) -> None:
    """라벨 하나에 나란히 있는 두 칸을 취득 평점과 만점으로 나눈다."""
    if (a.skip or b.skip or not a.sure or a.key not in GPA + GPA_MAX or members != 2
            or not a.field["label_group"] or a.field["label_group"] != b.field["label_group"]
            or a.field["type"] not in ("text", "number") or b.field["type"] not in ("text", "number", "select", "combobox")):
        return
    label = normalize(a.field["label"])
    if a.key in GPA_MAX and not re.search("(?:평점|학점|성적).*만점", label):
        return  # 만점만 묻거나 만점이 앞에 오는 칸
    base = a.key.removesuffix("_max")
    if b.key not in (base, f"{base}_max"):
        return
    # "3" . "88"처럼 소수점으로 나눈 칸일 수 있으면 직접 확인하도록 둔다
    if any(m.field["type"] in ("text", "number") and (m.field.get("max_length") or 9) < 3 for m in (a, b)):
        return
    a.key, b.key, b.score, b.sure = base, f"{base}_max", a.score, True
    for m, role in ((a, "score"), (b, "max")):
        m.part, m.parts = 0, 1
        m.field["gpa_pair"] = role


_LANGUAGE = BY_KEY["lang.language"].synonyms


def _score(field: dict) -> list[tuple[float, str]]:
    groups = groups_of(field["sections"])
    group = field.get("school_group")
    if group in ("highschool", "univ"):
        groups = {group}
        if field.get("school_date"):
            return [(1.0, group + "." + field["school_date"])]
    if field["type"] in ("select", "radio", "buttons", "combobox"):
        choices = {normalize(o) for o in field["options"]}
        about = {normalize(field["label"])} & set(BY_KEY["military.status"].synonyms)
        # "대상 분류"처럼 이름만으로는 모를 칸도 선택지가 군필·미필이면 병역구분이다
        if about and "현역병" in choices and "군필" not in choices:
            return [(1.0, "military.service_type")]  # 군필을 고른 뒤 이어서 묻는 복무 형태
        if about and {"비대상", "대상"} == choices:
            return [(1.0, "military.subject")]
        if {"군필", "미필"} <= choices:
            return [(1.0, "military.status")]
        # 군별과 계급을 '구분'이라는 이름 하나로 나란히 묻는 사이트가 있다. 선택지로 구별한다
        for words, key in (({"육군", "해군", "공군"}, "military.branch"), ({"일병", "상병", "병장"}, "military.rank")):
            if words <= choices:
                field["part"], field["parts"] = 0, 1
                return [(1.0, key)]
    hints = _hint(field["placeholder"])
    named = [k.key for k in KEYS if (not groups or k.group in groups) and any(h in k.synonyms for h in hints)]
    labels = [v for v in variants(field["label"]) if v]
    if field["type"] in ("select", "radio", "combobox", "menu", "buttons") and "최종학력" in labels:
        return [(1.0, "person.education_level")]
    if (field.get("readonly") or field.get("disabled")) and field["type"] == "text" and any("주소" in t or "우편" in t for t in [*labels, *hints]):
        name = re.sub(r"[^a-z]", "", field.get("name", "").lower())
        key = "person.zipcode" if re.search(r"zip|post", name) else "person.address" if re.search(r"addr", name) else None
        if key and not any("상세" in t or "해외" in t for t in [*labels, *hints]):
            field["part"], field["parts"] = 0, 1
            return [(1.0, key)]
    if field.get("major_row") is not None and field["type"] in ("text", "buttons", "menu"):
        row = ("univ.major", "univ.double_major")[field["major_row"]] if field["major_row"] < 2 else None
        return [(1.0, row + {"text": "", "buttons": "_type", "menu": "_track"}[field["type"]])] if row else []
    if groups == {"lang"} and field["type"] == "text" and "시험" in hints:
        return [(1.0, "lang.test")]
    if len(groups) == 1 and field["type"] == "textarea" and groups & {"award", "edu", "activity"} and re.search(
            r"내용|내역|과정|상세", " ".join([*labels, *hints])):
        return [(1.0, next(iter(groups)) + ".body")]
    school = groups & {"highschool", "univ"}
    if len(school) == 1 and field.get("school_key"):
        return [(1.0, f"{next(iter(school))}.{field['school_key']}")]
    if len(school) == 1 and field["type"] in ("text", "tel", "number", "select", "combobox", "month", "date"):
        group = next(iter(school))
        # "고등학교 학교명", "대학교 재학 상태"처럼 학교 구분을 앞에 붙인 이름
        labels += [t for v in labels if len(t := re.sub(r"^(고등학교|대학교|대학)(?=학교|재학|시작|종료|전공|졸업|입학|평균|기준)", "", v)) >= 2 and t != v]
        for tag in [*hints, *labels]:
            if re.fullmatch(r"(고등학교|고교|대학교|대학)?(?:시작년월|종료년월)?(입학|졸업)(예정)?(등|일자?|년월?|연월|년도|월|연도|yyyy|mm)", tag):
                suffix = "enter_date" if "입학" in tag else "graduate_date"
                return [(1.0, f"{group}.{suffix}")]
            if (field["type"] in ("text", "combobox") and
                    re.fullmatch(r"(학교명?|출신학교|학교이름|고등학교명?|고교명?|대학명|대학교명?)(검색|찾기|입력)?", tag)):
                if ("고등" in tag or "고교" in tag) and group != "highschool":
                    continue
                if "대학" in tag and group != "univ":
                    continue
                return [(1.0, f"{group}.name")]
        if group == "univ" and any("학점만점" in t for t in labels):
            field["part"], field["parts"] = 0, 1
            return [(1.0, "univ.gpa_max" if field["type"] in ("select", "combobox") else "univ.gpa")]
        if group == "univ" and "만점기준" in hints and any("전공" in t for t in labels):
            field["part"], field["parts"] = 0, 1
            return [(1.0, "univ.major_gpa_max")]
        if group == "univ" and "전공계열" in {re.sub(r"^대학교?", "", t) for t in labels} and field["type"] != "text":
            return [(1.0, "univ.major_track")]
        for tag in labels:
            bare = re.sub(r"^(?:고등학교|고교|대학교|대학)(?=..)", "", tag)
            exact = [k.key for k in KEYS if k.group == group and bare in k.synonyms]
            if bare != tag and len(exact) == 1:
                return [(1.0, exact[0])]
            if group == "highschool" and re.search(r"^(고등학교|고교)(학업과정|전공|학과)$", tag):
                return []  # 고교에는 마스터에 대응하는 값이 없다. 학교 이름으로 오인하지 않게 한다
    if field["type"] == "text":
        hint = normalize(field["placeholder"])
        autocomplete = field.get("autocomplete")
        if autocomplete == "address-line2" or re.match(r"^(상세주소|나머지주소|주소상세)", hint):
            field["part"], field["parts"] = 0, 1
            return [(1.0, "person.address_detail")]
        if autocomplete == "given-name" and "영문이름" in labels:
            return [(1.0, "person.name_en_first")]
    if emergency := _emergency(field):
        if emergency == "relation":
            field["part"], field["parts"] = 0, 1
        return [(1.0, f"person.emergency_{emergency}")]
    major = _major_grade(field)
    if major and major[1]:
        if re.search("평점|평균학점|만점", normalize(field["placeholder"])):
            field["part"], field["parts"] = 0, 1  # 평점/만점처럼 안내 문구로 구별되는 별개의 칸
        return [major]
    if field["placeholder"].strip() and set(labels) & set(_LANGUAGE) and not set(hints) & set(_LANGUAGE) and not re.search("입력|선택|검색|예시", field["placeholder"]):
        # '언어' 줄에 시험명·점수·주최기관 칸이 나란히 있으면 안내 문구가 가리키는 어학 항목만 쓴다
        own = [k.key for k in KEYS if k.group == "lang" and any(h in k.synonyms for h in hints)]
        field["part"], field["parts"] = 0, 1
        return [(1.0, own[0])] if len(own) == 1 else []
    if len(named) == 1 and named[0] not in {k.key for k in KEYS if any(v in k.synonyms for v in labels)}:
        field["part"], field["parts"] = 0, 1  # 라벨은 같아도 안내 문구로 구별되는 별개의 칸
        return [(1.0, named[0])]

    weight = 1.0
    if not labels:
        labels, weight = [h for h in hints if h], 0.9
    if not labels:
        return []
    label = labels[-1]

    if label.endswith("기간") and field["parts"] % 2 == 0:
        candidates = (groups or groups_of([label])) & PERIODS.keys()
        if not candidates and "복무" in label:
            candidates = {"military"}  # 병역을 인적사항 안에 두는 사이트
        half = 0 if field["part"] < field["parts"] // 2 else 1
        return [(1.0, PERIODS[g][half]) for g in sorted(candidates)]

    scored = []
    for spec in KEYS:
        if spec.key == "military.specialty" and "military" not in groups and "특기" in labels:
            continue  # 취미 옆의 특기 칸에 군 병과를 넣지 않는다
        score = max(_similarity(v, s) for v in labels for s in spec.synonyms) * weight
        # 병역을 따로 떼지 않고 인적사항 안에 두는 사이트가 많다
        if groups and spec.group not in groups and not (spec.group == "military" and "person" in groups):
            score *= 0.6
        if (field["type"] == "textarea") != (spec.kind == "body"):
            # 수상내역 등을 한 줄 칸으로 받는 폼이 있어 본문 키는 약하게만 깎는다
            score *= 0.7 if spec.kind == "body" else 0.5 if field["type"] == "textarea" else 1.0
        if field["type"] == "checkbox" and spec.kind != "choice":
            score *= 0.5
        if score >= 0.4:
            scored.append((score, spec.key))
    return sorted(scored, reverse=True)


def _skip_reason(field: dict) -> str | None:
    if field.get("school_group") in ("grad", "junior"):
        return "section"
    if career_context(field) or unsupported(field["sections"], field["label"]):
        return "section"
    if field["type"] == "file":
        return "file"
    if re.search(r"한문|한자", field["label"]):
        return "section"  # 한글 이름을 한자 이름 칸에 넣지 않는다
    if _emergency(field) == "other":
        return "section"  # 비상연락처 주인의 정보 자리에 본인 정보를 넣지 않는다
    if (major := _major_grade(field)) and major[1] is None:
        return "section"  # 전체 성적을 대신 넣지 않는다
    if field["type"] == "checkbox" and _CONSENT.search(field["label"]):
        return "consent"
    if field["type"] == "textarea" and _ESSAY.search(" ".join([field["label"], *field["sections"]])):
        return "essay"
    return None


def assign_indexes(mappings: list[Mapping]) -> None:
    """자격증·수상처럼 반복되는 항목에 몇 번째 데이터인지 매긴다."""
    seen: dict[tuple, int] = defaultdict(int)
    row = -1
    for m in mappings:
        m.index = m.row or 0
        if m.row is not None:
            continue
        if m.key == "activity.type":
            row += 1
        if row >= 0 and m.key and m.key.startswith("activity."):
            m.index = row  # 활동 구분에 따라 행마다 칸 구성이 달라, 칸별로 세면 서로 다른 활동이 섞인다
        elif m.key and m.key.split(".")[0] in LIST_GROUPS:
            slot = (m.key, m.part)
            # 고르고 나면 입력칸이 이름표로 바뀌는 사이트에서는, 앞에서 이미 고른 행 수만큼 뒤의 항목이다
            m.index = seen[slot] + m.field.get("picked_before", {}).get(m.key, 0)
            seen[slot] += 1


def school_date_parts(mappings: list[Mapping]) -> None:
    """연·월이 각기 다른 라벨이나 AI 응답에서 같은 날짜로 연결된 경우를 구별한다."""
    for m in mappings:
        f = m.field
        if not m.key or not re.fullmatch(r"(highschool|univ)\.(enter|graduate)_date", m.key):
            continue
        if f["type"] in ("date", "month") or m.parts > 2:
            continue
        unit = None
        for raw in [f["placeholder"], f["label"], f.get("name", "")]:
            t = normalize(raw)
            if re.search(r"(년월|연월|yyyymm)$", t):
                continue
            if re.search(r"(년도?|연도|year|yyyy|yy)$", t):
                unit = 0
                break
            if re.search(r"(월|month|mm)$", t):
                unit = 1
                break
        if unit is None and f["type"] == "select":
            opts = [re.sub(r"\s*[년월]$", "", x) for x in f["options"]]
            numbers = [int(x) for x in opts if re.fullmatch(r"[0-9]+", x)]
            if numbers and all(1900 <= n <= 2200 for n in numbers):
                unit = 0
            elif numbers and all(1 <= n <= 12 for n in numbers):
                unit = 1
        if unit is not None:
            m.part, m.parts = unit, 2


def map_fields(fields: list[dict], *, own_rows=()) -> list[Mapping]:
    _assign_parts(fields)
    _split_by_hint(fields)
    _pair_periods(fields)
    prepare_education(fields)
    result = []
    for field in fields:
        field.pop("paired_given_name", None)
        field.pop("gpa_pair", None)
        mapping = Mapping(field, skip=_skip_reason(field))
        scored = [] if mapping.skip else _score(field)
        mapping.part, mapping.parts = field["part"], field["parts"]
        if scored:
            mapping.score, mapping.key = scored[0]
            runner_up = scored[1][0] if len(scored) > 1 else 0.0
            mapping.sure = mapping.score >= SURE_SCORE and mapping.score - runner_up >= SURE_MARGIN
        result.append(mapping)
    members = Counter((f.get("frame", 0), f["label_group"]) for f in fields)
    for a, b in zip(result, result[1:]):
        if (a.field.get("frame") != b.field.get("frame")
                or a.field.get("form_group") != b.field.get("form_group")):
            continue
        _pair_gpa(a, b, members[(a.field.get("frame", 0), a.field["label_group"])])
        if ({a.key, b.key} == {"person.name_en", "person.name_en_last"}
                and a.field["sections"] == b.field["sections"]
                and all(m.sure and m.field["type"] == "text" for m in (a, b))):
            given = a if a.key == "person.name_en" else b
            given.key = "person.name_en_first"
            given.field["paired_given_name"] = True
            for m in (a, b):
                m.part, m.parts = 0, 1
                m.field["part"], m.field["parts"] = 0, 1
        if (a.parts == b.parts == 2 and (a.part, b.part) == (0, 1)
                and a.field["label_group"] == b.field["label_group"]
                and [m.field["placeholder"].strip() for m in (a, b)] == ["성", "이름"]
                and all(m.key == "person.name_ko" and m.field["type"] == "text"
                        and not m.field.get("disabled") and not m.field.get("readonly")
                        and (not m.field.get("filled") or
                             (m.field.get("frame"), m.field["selector"], m.key, 0) in own_rows)
                        for m in (a, b))):
            a.split_name = b.split_name = True
    _pair_emergency(result)
    _full_emails(result)
    for m in result:
        options = {normalize(o) for o in m.field["options"]}
        if m.key and m.key.startswith("military.") and options == {"대상", "비대상"}:
            m.key, m.sure = "military.subject", True
        elif not m.skip and m.field["type"] in ("select", "radio") and {"군필", "미필"} <= options:
            m.key, m.sure = "military.status", True
        elif not m.skip and m.key == "military.status" and options & {"현역", "현역병"} and not options & {"군필", "미필", "필"}:
            m.key, m.sure = "military.service_type", True
    major = None
    for m in result:
        if m.key in ("univ.major", "univ.double_major") and m.field["type"] == "text":
            major = m.key
        elif major and not m.skip and m.field["type"] == "select" and normalize(m.field["label"]) == "전공군":
            m.key, m.sure = major + "_track", True
    school_date_parts(result)
    assign_indexes(result)
    return result


def valid_key(key: str) -> bool:
    return key in BY_KEY
