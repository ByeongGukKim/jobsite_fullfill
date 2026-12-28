"""입사지원_마스터.md를 표준 키로 읽는다. 값은 모두 문자열이고, 없는 값은 None이다."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .catalog import BY_KEY, KEYS, LIST_GROUPS

_TABLES: dict[str, dict[str, str]] = {
    "인적사항": {
        "한글 이름": "person.name_ko", "영문 이름": "person.name_en", "성별": "person.gender",
        "생년월일": "person.birth_date", "양력/음력": "person.calendar", "국적": "person.nationality",
        "휴대폰": "person.phone", "이메일": "person.email", "우편번호": "person.zipcode",
        "기본주소": "person.address", "상세주소": "person.address_detail",
        "긴급연락처": "person.emergency_phone", "긴급연락처 관계": "person.emergency_relation",
        "보훈 여부": "person.veteran", "장애 여부": "person.disability",
    },
    "병역사항": {
        "병역구분": "military.status", "복무구분": "military.service_type", "군별": "military.branch",
        "계급": "military.rank", "병과": "military.specialty", "전역사유": "military.discharge_type",
        "입대일": "military.enlist_date", "전역일": "military.discharge_date",
    },
    "고등학교": {
        "학교": "highschool.name", "지역": "highschool.region", "계열": "highschool.track",
        "주야구분": "highschool.day_night", "입학일": "highschool.enter_date",
        "졸업일": "highschool.graduate_date", "졸업구분": "highschool.graduate_status",
        "검정고시": "highschool.ged",
    },
    "대학교": {
        "학교": "univ.name", "지역": "univ.region", "학위": "univ.degree",
        "졸업구분": "univ.graduate_status", "입학 연월": "univ.enter_date",
        "졸업 연월": "univ.graduate_date", "주야구분": "univ.day_night", "주전공": "univ.major",
        "복수전공": "univ.double_major", "부전공": "univ.minor", "편입 여부": "univ.transfer",
        "전체 평점": "univ.gpa", "총 이수학점": "univ.credits", "주전공 평점": "univ.major_gpa",
        "복수전공 평점": "univ.double_major_gpa",
    },
    "외국어사항": {
        "언어": "lang.language", "시험명": "lang.test", "등급": "lang.grade",
        "취득일(시험일)": "lang.date", "자격번호": "lang.number",
    },
}
_CERT_COLUMNS = {"자격명": "cert.name", "발행기관": "cert.issuer", "취득일": "cert.date", "자격번호": "cert.number"}
_ENTRY_SECTIONS = {"수상경력": "award", "교육이수사항": "edu", "학내외활동": "activity"}
_UNKNOWN = {"", "미확인"}

# 외부로 나가면 안 되는 식별 정보. 폼 라벨에 섞여 있으면 가린다.
_SENSITIVE = (
    "person.name_ko", "person.name_en", "person.birth_date", "person.phone", "person.email",
    "person.address", "person.address_detail", "person.emergency_phone",
)


@dataclass
class Master:
    scalars: dict[str, str | None] = field(default_factory=dict)
    lists: dict[str, list[dict[str, str | None]]] = field(default_factory=dict)
    surname_ko: str | None = None
    major_tracks: dict[str, str | None] = field(default_factory=dict)  # 전공 검색창에서 고르는 계열

    def korean_name_parts(self) -> tuple[str, str] | None:
        full = self.value("person.name_ko") or ""
        surname = self.surname_ko
        if surname and full.startswith(surname) and re.fullmatch("[가-힣]+", full[len(surname):]):
            return surname, full[len(surname):]
        return None

    def value(self, key: str, index: int = 0) -> str | None:
        group = key.split(".")[0]
        if group in LIST_GROUPS:
            items = self.lists.get(group, [])
            return items[index].get(key) if index < len(items) else None
        return self.scalars.get(key)

    def sensitive_values(self) -> list[str]:
        values = [self.scalars.get(k) for k in _SENSITIVE]
        values += [item.get(f"{g}.number") for g in ("cert", "lang") for item in self.lists.get(g, [])]
        return [v for v in values if v]


def clean_markdown(text: str) -> str:
    """Notion 내보내기 흔적만 제거한다. 문장은 바꾸지 않는다."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"</?(?:p|b)\s*/?>", "", text)
    text = re.sub(r"\\([~*_\[\]()#+\-.!>])", r"\1", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _rows(block: str) -> list[list[str]]:
    rows = []
    for line in block.splitlines():
        line = line.strip()
        if line.startswith("|") and not re.fullmatch(r"[|\s:\-]+", line):
            rows.append([clean_markdown(c) for c in line.strip("|").split("|")])
    return rows


def _split(text: str, level: int) -> list[tuple[str, str]]:
    parts = re.split(rf"^{'#' * level} (?!#)(.+)$", text, flags=re.M)
    return [(clean_markdown(parts[i]), parts[i + 1]) for i in range(1, len(parts), 2)]


def _value(raw: str) -> str | None:
    return None if raw.strip() in _UNKNOWN else raw.strip()


def _entry(group: str, title: str, raw_body: str) -> dict[str, str | None]:
    title = re.sub(r"^\d+\.\s*", "", title)
    body = clean_markdown(raw_body)
    item: dict[str, str | None] = {k.key: None for k in KEYS if k.group == group}
    item[f"{group}.body"] = body or None
    if group == "award":
        match = re.match(r"상훈명:\s*(.+?)\s*/\s*주관기관:\s*(.+)", title)
        item["award.title"], item["award.org"] = match.groups() if match else (title, None)
        if found := re.search(r"수상일:\s*(\d{4}\.\d{2}\.\d{2})", body):
            item["award.date"] = found.group(1)
        return item
    item[f"{group}.name"] = title
    if group == "activity":
        item["activity.type"] = "학내외활동"
    if period := re.search(r"(\d{4}\.\d{2}\.\d{2})\s*~\s*(\d{4}\.\d{2}\.\d{2})", body):
        item[f"{group}.start"], item[f"{group}.end"] = period.groups()
    if group == "edu":
        if hours := re.search(r"교육이수시간:\s*([\d,]+)\s*시간", body):
            item["edu.hours"] = hours.group(1).replace(",", "")
        if org := re.search(r"교육기관:\s*(.+)", body):
            item["edu.org"] = org.group(1).strip()
    return item


def parse(text: str) -> Master:
    master = Master(
        scalars={k.key: None for k in KEYS if k.group not in LIST_GROUPS},
        lists={g: [] for g in LIST_GROUPS},
    )
    blocks: list[tuple[str, str]] = []
    for title, body in _split(text, 2):
        blocks += _split(body, 3) if title == "학력사항" else [(title, body)]

    for title, body in blocks:
        if title in _TABLES:
            rows = _rows(body)
            if title == "인적사항":
                master.surname_ko = next((_value(r[1]) for r in rows if len(r) > 1 and r[0] == "한글 성"), None)
            if title == "대학교":
                tracks = {"주전공 계열": "univ.major", "복수전공 계열": "univ.double_major"}
                master.major_tracks = {tracks[r[0]]: _value(r[1]) for r in rows if len(r) > 1 and r[0] in tracks}
            values = {
                _TABLES[title][row[0]]: _value(row[1])
                for row in rows if len(row) > 1 and row[0] in _TABLES[title]
            }
            if title == "외국어사항":
                master.lists["lang"].append({k.key: values.get(k.key) for k in KEYS if k.group == "lang"})
            else:
                master.scalars.update(values)
        elif title == "자격사항":
            rows = _rows(body)
            for row in rows[1:]:
                master.lists["cert"].append(
                    {_CERT_COLUMNS[h]: _value(v) for h, v in zip(rows[0], row) if h in _CERT_COLUMNS}
                )
        elif title in _ENTRY_SECTIONS:
            group = _ENTRY_SECTIONS[title]
            master.lists[group] = [_entry(group, t, b) for t, b in _split(body, 4)]

    _derive(master.scalars, master.major_tracks)
    return master


_SIDO = re.compile(r"(서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청|충북|충남|전라|전북|전남|경상|경북|경남|제주)")


def _derive(values: dict[str, str | None], tracks: dict[str, str | None] | None = None) -> None:
    """마스터에 적힌 값에서 바로 정해지는 항목. 새로운 사실을 추측하지 않는다."""
    if _SIDO.match(values.get("person.address") or ""):
        values["person.residence"] = "대한민국"
    if values.get("military.status") == "군필":
        values["military.subject"] = "대상"
    if values.get("univ.graduate_status") == "졸업":
        values["person.education_level"] = values.get("univ.degree")
    for key, kind in (("univ.major", "주전공"), ("univ.double_major", "복수전공")):
        if values.get(key) and values[key] != "없음":
            values[key + "_type"], values[key + "_track"] = kind, (tracks or {}).get(key)
    if (name := values.get("person.name_en")) and " " in name:
        values["person.name_en_last"], values["person.name_en_first"] = name.split(" ", 1)
    for key in ("univ.gpa", "univ.major_gpa", "univ.double_major_gpa"):
        if match := re.search(r"(\d\.\d+)\s*/\s*(\d\.\d+)", values.get(key) or ""):
            values[key] = match.group(1)
            if key != "univ.double_major_gpa":
                values[key + "_max"] = match.group(2)


def load(path: Path) -> Master:
    return parse(path.read_text(encoding="utf-8-sig"))


def _as_date(value: str) -> date | None:
    try:
        return date(*map(int, value.split(".")))
    except (ValueError, TypeError):
        return None


def check(master: Master) -> tuple[list[str], list[str]]:
    """(오류, 빠진 항목)"""
    errors: list[str] = []
    if master.surname_ko and not master.korean_name_parts():
        errors.append("한글 성과 한글 이름이 일치하는지 확인하세요")
    missing: list[str] = []
    entries = [("", master.scalars)]
    for group in LIST_GROUPS:
        if not master.lists[group]:
            errors.append(f"{group}: 마스터에서 읽은 항목이 없습니다")
        entries += [(f" {n}번째", item) for n, item in enumerate(master.lists[group], 1)]

    for where, values in entries:
        for key, value in values.items():
            spec = BY_KEY[key]
            if value is None:
                missing.append(f"{spec.desc}{where} ({key})")
            elif spec.kind == "date" and not _as_date(value):
                errors.append(f"{spec.desc}{where}: 날짜 형식이 아닙니다 ({key})")

    pairs = [(master.scalars, a, b) for g, (a, b) in (
        ("military", ("military.enlist_date", "military.discharge_date")),
        ("highschool", ("highschool.enter_date", "highschool.graduate_date")),
        ("univ", ("univ.enter_date", "univ.graduate_date")),
    )]
    pairs += [(item, f"{g}.start", f"{g}.end") for g in ("edu", "activity") for item in master.lists[g]]
    for values, start, end in pairs:
        first, last = _as_date(values.get(start) or ""), _as_date(values.get(end) or "")
        if first and last and first > last:
            errors.append(f"{BY_KEY[start].desc}이 {BY_KEY[end].desc}보다 늦습니다")

    address = master.scalars.get("person.address") or ""
    if address and not re.search(r"(?:로|길)\s*\d+", address):
        errors.append("기본 주소에 건물번호가 없습니다 (person.address)")
    return errors, missing
