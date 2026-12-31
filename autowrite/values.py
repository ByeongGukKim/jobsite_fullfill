"""마스터 값을 입력칸 모양에 맞게 바꾼다. 맞출 수 없으면 None을 돌려주고 추측하지 않는다."""

from __future__ import annotations

import re

from .catalog import BY_KEY
from .mapper import GPA_MAX, Mapping, normalize, variants

_NEGATIVE = "비대상 비해당 해당없음 해당사항없음 대상아님 아니오 아니요 미대상 없음 no n"
_OPTIONS: dict[str, dict[str, str]] = {
    "person.gender": {"남성": "남 남자 남성 male m", "여성": "여 여자 여성 female f"},
    "person.calendar": {"양력": "양 양력", "음력": "음 음력"},
    "person.nationality": {"대한민국": "대한민국 한국 내국인 korea southkorea republicofkorea"},
    "person.emergency_relation": {"모": "모 어머니 모친", "부": "부 아버지 부친"},
    "person.veteran": {"비대상": _NEGATIVE},
    "person.residence": {"대한민국": "대한민국 한국 korea southkorea republicofkorea"},
    "person.education_level": {"학사": "학사 대학학사 대학교학사 대학교졸업 대학교4년제 4년제대학교"},
    "person.disability": {"비대상": _NEGATIVE + " 비장애 비장애인"},
    "military.status": {"군필": "군필 필 병역필 복무필 군필자 이행"},
    "military.service_type": {"현역병": "현역 현역병"},
    "military.discharge_type": {"만기제대": "만기 만기제대 만기전역"},
    "highschool.region": {"서울특별시": "서울 서울시 서울특별시"},
    "highschool.track": {"인문계": "인문 인문계 인문계열 문과 인문사회 인문사회계열"},
    "highschool.ged": {"비해당": _NEGATIVE},
    "univ.region": {"경기도": "경기 경기도"},
    "univ.degree": {"학사": "학사 학사과정 대학학사 대학교학사"},
    "univ.transfer": {"비해당": _NEGATIVE + " 편입안함 입학 신입 신입학"},
    "lang.grade": {"IH": "ih intermediatehigh"},
}


_TRACKS = {"자연과학계열": "자연 자연계 자연계열 자연과학 자연과학계열", "공학계열": "공학 공학계 공학계열"}


def track_base(value: str) -> str:
    return re.sub(r"\s*\(.*\)\s*$", "", value)


def _track(value: str, major: str, options: list[str]) -> int | None:
    """전공 계열. '자연계열ㅣ수학/물리', '자연계열(수학·물리)'처럼 나뉜 목록은 전공 이름까지 맞는 하나만 고른다."""
    # 마스터에 '공학계열(산업)'처럼 세부까지 적었으면 같은 선택지를 먼저 찾고, 없으면 큰 계열로 고른다
    exact = [i for i, o in enumerate(options) if normalize(o) == normalize(value)]
    if len(exact) == 1:
        return exact[0]
    value = track_base(value)
    words = {normalize(value), *_TRACKS.get(value, "").split()}
    parts = [[normalize(p) for p in re.split(r"[ㅣ|>(]", o, maxsplit=1)] for o in options]
    plain = [i for i, p in enumerate(parts) if len(p) == 1 and p[0] in words]
    if not plain and value == "공학계열":  # 공학을 따로 두지 않고 '이공계열'로 묶은 사이트
        plain = [i for i, p in enumerate(parts) if p == ["이공계열"]]
    stem = re.sub(r"(학과|학부|전공|과)$", "", major or "")
    stem = stem if stem.endswith("학") else stem + "학"
    fine = [i for i, o in enumerate(options) if len(parts[i]) == 2 and parts[i][0] in words
            and stem in re.split(r"[ㅣ|>/,·.()\s]+", o)[1:]]
    found = plain or fine
    return found[0] if len(found) == 1 else None


def choose_option(key: str, value: str, options: list[str], aliases=(), major: str = "") -> int | None:
    """값과 같은 뜻인 선택지의 번호. 정확히 하나일 때만 고른다."""
    if key.endswith("_track"):
        return _track(value, major, options)
    wanted = {normalize(value), *map(normalize, aliases)}
    for canonical, words in _OPTIONS.get(key, {}).items():
        if normalize(canonical) == normalize(value):
            wanted |= set(words.split())
    number = _number(value)
    matched = []
    for i, option in enumerate(options):
        if BY_KEY[key].kind == "date" and number is not None:
            option = re.sub(r"\s*[년월일]\s*$", "", option)
        if key in GPA_MAX:
            option = re.sub(r"\s*(?:점\s*)?(?:만점|점)\s*$", "", option)  # "4.5 만점"
        latin = re.sub(r"[^a-z]", "", option.lower())
        forms = {*variants(option), normalize(re.sub(r"\(.*?\)", "", option)), latin} - {""}
        if forms & wanted or (number is not None and _number(option) == number):
            matched.append(i)
    if len(matched) > 1:  # '졸업'과 '졸업(예)'처럼 괄호만 다른 선택지
        matched = [i for i in matched if normalize(options[i]) == normalize(value)] or matched
    return matched[0] if len(matched) == 1 else None


def _number(text: str) -> float | None:
    return float(text) if re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", text) else None


def date_formats(field: dict, page_formats: list[str]) -> list[str]:
    """시도할 날짜 형식. 안내 문구, 같은 화면의 기존 날짜, 글자 수 제한 순으로 판단한다."""
    if field.get("date_unit"):
        return [field["date_unit"]]
    hint = re.sub(r"\s", "", field["placeholder"].upper())
    if match := re.search(r"YYYY([.\-/]?)MM(?:\1DD)?", hint):
        return [match.group(0)]
    limit = field.get("max_length")
    month_only = limit in (6, 7) or (limit is None and bool(re.search(r"(?:년월|연월)(?!일)", field["label"])))
    if limit == 4:
        return ["YYYY"]
    if limit in (6, 8):
        return ["YYYYMM" if limit == 6 else "YYYYMMDD"]
    separators = [f[4] for f in page_formats if len(f) > 4] + [".", "-"]
    tail = "{0}MM" if month_only else "{0}MM{0}DD"
    return list(dict.fromkeys("YYYY" + tail.format(s) for s in separators))


def _date(value: str, fmt: str) -> str:
    year, month, day = value.split(".")
    return fmt.replace("YYYY", year).replace("MM", month).replace("DD", day)


def candidates(m: Mapping, value: str, page_formats: list[str]) -> list[str]:
    """텍스트 칸에 시도할 값 목록. 앞의 것부터 시도한다. 비어 있으면 직접 입력 대상이다."""
    field, spec = m.field, BY_KEY[m.key]
    part, parts = m.part, m.parts
    if m.key == "person.name_ko" and m.split_name:
        return [value]  # input_value에서 이미 분리된 값
    if not field.get("school_date") and not m.pieces and any(v.endswith("기간") for v in variants(field["label"])) and parts % 2 == 0:
        parts //= 2
        part %= parts

    if spec.kind == "date":
        if parts == 1:
            if field["type"] in ("date", "month"):
                return [value.replace(".", "-")[: 10 if field["type"] == "date" else 7]]
            return [_date(value, f) for f in date_formats(field, page_formats)]
        return [value.split(".")[part]] if parts in (2, 3) else []
    if m.key in ("person.phone", "person.emergency_phone"):
        pieces = value.split("-")
        if parts == len(pieces):
            return [pieces[part]]
        digits = "".join(pieces)
        if parts == 1:
            tight = field.get("max_length") is not None and field["max_length"] < len(value)
            plain = re.search(r"(?:-|하이픈).{0,4}(?:없이|제외|빼고)|숫자만", field["placeholder"])
            return [digits] if tight or plain or field["type"] == "number" else [value, digits]
        return []
    if m.key == "person.email" and parts == 2:
        return [value.split("@")[part]]
    return [value] if parts == 1 else []


def kept(key: str, typed: str, shown: str) -> bool:
    """입력 뒤 사이트가 날짜에서 일(日)만 떼어 연월로 줄인 것은 값이 유지된 것으로 본다."""
    if BY_KEY[key].kind == "date" and re.fullmatch(r"\d{4}\D?\d{2}", shown.strip()):
        return re.sub(r"\D", "", typed).startswith(re.sub(r"\D", "", shown))
    return same(key, typed, shown)


_SIDO = {"특별자치시": "", "특별자치도": "", "특별시": "", "광역시": "", "충청북도": "충북", "충청남도": "충남", "전라북도": "전북",
         "전라남도": "전남", "경상북도": "경북", "경상남도": "경남", "경기도": "경기", "강원도": "강원", "제주도": "제주"}


def address_key(text: str) -> str:
    """'서울특별시 강남구 A로 1 (B동, C아파트)'와 '서울 강남구 A로 1'을 같게 본다."""
    head, _, rest = re.sub(r"\s*\([^()]*\)\s*$", "", (text or "").strip()).partition(" ")
    for long, short in _SIDO.items():
        head = head.replace(long, short)
    return re.sub(r"\s+", " ", f"{head} {rest}").strip()


def same(key: str, typed: str, shown: str) -> bool:
    """사이트가 구분 기호를 바꾸는 것은 허용하고, 내용이 바뀌면 다르다고 본다."""
    if BY_KEY[key].kind == "date" or key in ("person.phone", "person.emergency_phone"):
        a, b = re.sub(r"\D", "", typed), re.sub(r"\D", "", shown)
        # 연·월만 받는 칸은 날짜의 앞 여섯 자리만 보여준다
        return b != "" and (a == b or (BY_KEY[key].kind == "date" and len(a) == 8 and len(b) == 6 and a.startswith(b)))
    if key == "person.address":
        return address_key(typed) == address_key(shown) != ""
    if key == "edu.hours":
        return typed.replace(",", "") == shown.replace(",", "") != ""
    return re.sub(r"\r\n?", "\n", typed).strip() == re.sub(r"\r\n?", "\n", shown).strip()
