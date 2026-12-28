"""규칙 매핑: 폼 입력칸을 표준 키에 연결한다. AI를 쓰지 않는다."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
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

    def input_value(self, master: Master) -> str | None:
        if self.key == "person.name_ko" and self.parts > 1:
            parts = master.korean_name_parts()
            return parts[self.part] if self.split_name and parts else None
        return master.value(self.key, self.index)


def normalize(label: str) -> str:
    text = re.sub(r"[(\[]?\s*(?:필수|선택)\s*(?:입력|항목|사항)?\s*[)\]]?", "", label)
    return re.sub(r"[^0-9a-z가-힣]", "", text.lower())


def variants(text: str) -> list[str]:
    """비교용 표기. "이름 Name"처럼 한글과 영문을 함께 쓰면 한글만 남긴 표기도 만든다."""
    text = re.sub(r"\(\s*(?:ex|예)[.:)\s][^)]*\)", "", text, flags=re.I)
    text = re.sub(r"(?<=[가-힣)])(?<!주소)\s+\d+\s*\*?\s*$", "", text)  # "대학 전공 1 *"처럼 행 번호가 붙은 라벨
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


def _score(field: dict) -> list[tuple[float, str]]:
    groups = groups_of(field["sections"])
    group = field.get("school_group")
    if group in ("highschool", "univ"):
        groups = {group}
        if field.get("school_date"):
            return [(1.0, group + "." + field["school_date"])]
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
        for tag in [*hints, *labels]:
            if re.fullmatch(r"(고등학교|고교|대학교|대학)?(입학|졸업)(예정)?(일자?|년월?|연월|년도|월|연도|yyyy|mm)", tag):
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
        half = 0 if field["part"] < field["parts"] // 2 else 1
        return [(1.0, PERIODS[g][half]) for g in sorted(candidates)]

    scored = []
    for spec in KEYS:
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
        m.index = 0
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
        mapping = Mapping(field, skip=_skip_reason(field))
        scored = [] if mapping.skip else _score(field)
        mapping.part, mapping.parts = field["part"], field["parts"]
        if scored:
            mapping.score, mapping.key = scored[0]
            runner_up = scored[1][0] if len(scored) > 1 else 0.0
            mapping.sure = mapping.score >= SURE_SCORE and mapping.score - runner_up >= SURE_MARGIN
        result.append(mapping)
    for a, b in zip(result, result[1:]):
        if (a.field.get("frame") != b.field.get("frame")
                or a.field.get("form_group") != b.field.get("form_group")):
            continue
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
