"""규칙 매핑: 폼 입력칸을 표준 키에 연결한다. AI를 쓰지 않는다."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass

from .catalog import BY_KEY, KEYS, LIST_GROUPS, PERIODS, groups_of, unsupported
from .master import Master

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
    full = normalize(text)
    hangul = re.sub(r"[a-z]", "", full)
    if hangul == full or len(hangul) < 2 or ("english" in full and "영" not in hangul):
        return [full]
    return [full, hangul]


def _hint(placeholder: str) -> list[str]:
    """안내 문구가 항목 이름 자체일 때("상세 주소를 입력해주세요") 그 이름."""
    return [re.sub(r"(?:을|를)?입력(?:해)?(?:주세요|하세요)$", "", v) for v in variants(placeholder)]


def signature(field: dict) -> str:
    """입력칸의 의미를 정하는 정보만으로 만든 지문. 같은 모양이면 사이트가 달라도 재사용한다."""
    basis = [
        field["sections"], normalize(field["label"]), normalize(field["placeholder"]),
        field["type"], field["options"], field.get("part", 0), field.get("parts", 1),
    ]
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False).encode()).hexdigest()[:20]


def _assign_parts(fields: list[dict]) -> None:
    """라벨 하나에 딸린 여러 칸(전화번호 3칸, 연/월/일)에 순번을 매긴다."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for field in fields:
        field["part"], field["parts"] = 0, 1
        if field["label_group"] and field["type"] not in ("checkbox", "radio", "file", "textarea"):
            groups[(field.get("frame", 0), field["label_group"])].append(field)
    for members in groups.values():
        for n, field in enumerate(members):
            field["part"], field["parts"] = n, len(members)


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
    hints = _hint(field["placeholder"])
    named = [k.key for k in KEYS if (not groups or k.group in groups) and any(h in k.synonyms for h in hints)]
    labels = [v for v in variants(field["label"]) if v]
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
        if groups and spec.group not in groups:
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
    if unsupported(field["sections"], field["label"]):
        return "section"
    if field["type"] == "file":
        return "file"
    if field["type"] == "checkbox" and _CONSENT.search(field["label"]):
        return "consent"
    if field["type"] == "textarea" and _ESSAY.search(" ".join([field["label"], *field["sections"]])):
        return "essay"
    return None


def assign_indexes(mappings: list[Mapping]) -> None:
    """자격증·수상처럼 반복되는 항목에 몇 번째 데이터인지 매긴다."""
    seen: dict[tuple, int] = defaultdict(int)
    for m in mappings:
        m.index = 0
        if m.key and m.key.split(".")[0] in LIST_GROUPS:
            slot = (m.key, m.part)
            m.index = seen[slot]
            seen[slot] += 1


def map_fields(fields: list[dict]) -> list[Mapping]:
    _assign_parts(fields)
    _split_by_hint(fields)
    result = []
    for field in fields:
        mapping = Mapping(field, skip=_skip_reason(field))
        scored = [] if mapping.skip else _score(field)
        mapping.part, mapping.parts = field["part"], field["parts"]
        if scored:
            mapping.score, mapping.key = scored[0]
            runner_up = scored[1][0] if len(scored) > 1 else 0.0
            mapping.sure = mapping.score >= SURE_SCORE and mapping.score - runner_up >= SURE_MARGIN
        result.append(mapping)
    for a, b in zip(result, result[1:]):
        if (a.parts == b.parts == 2 and (a.part, b.part) == (0, 1)
                and a.field["label_group"] == b.field["label_group"]
                and a.field.get("frame") == b.field.get("frame")
                and [m.field["placeholder"].strip() for m in (a, b)] == ["성", "이름"]
                and all(m.key == "person.name_ko" and m.field["type"] == "text"
                        and not any(m.field.get(k) for k in ("filled", "disabled", "readonly")) for m in (a, b))):
            a.split_name = b.split_name = True
    assign_indexes(result)
    return result


def valid_key(key: str) -> bool:
    return key in BY_KEY
