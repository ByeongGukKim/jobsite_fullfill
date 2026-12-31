"""스캔 결과를 규칙, 저장된 판단, AI 순서로 판정하고 리포트를 만든다."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from . import ai, incruit
from .catalog import BY_KEY, LIST_GROUPS, activity_context, groups_of
from .mapper import Mapping, assign_indexes, map_fields, normalize, signature, school_date_parts, confirms_email
from .master import Master
from .values import choose_option, same

READY, ASK, NO_DATA, KEEP, SKIP = "입력 가능", "확인 필요", "데이터 없음", "이미 입력됨", "대상 아님"
_SKIP_NOTES = {"essay": "자기소개서", "consent": "동의 항목은 직접 확인", "file": "첨부파일", "section": "마스터에 없는 종류", "dependent": "해당하지 않아 불필요"}
# 해당자만 채우는 부속 칸. 마스터에서 비대상이 확실하면 확인할 필요가 없다.
_DEPENDENT = (
    (re.compile(r"보훈.*(번호|종류|관계|비율|등급|증명)"), "person.veteran", {"비대상"}),
    (re.compile(r"장애.*(번호|종류|유형|정도|등급|년도|연도|증명)"), "person.disability", {"비대상"}),
    (re.compile(r"(면제|미필).*사유"), "military.status", {"군필"}),
)
_PII = (
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    re.compile(r"01\d[-.\s]?\d{3,4}[-.\s]?\d{4}"),
    re.compile(r"\d{6}\s*-\s*\d{7}"),
)


def _either_school(key):
    group, _, name = key.partition(".")
    return group in ("highschool", "univ") and all(f"{g}.{name}" in BY_KEY for g in ("highschool", "univ"))


def redact(scan: dict, master: Master) -> dict:
    """라벨이나 제목에 섞인 개인정보를 가린다. 저장과 AI 전송 전에 적용한다."""
    sensitive = sorted(master.sensitive_values(), key=len, reverse=True)

    def clean(value):
        if isinstance(value, dict):
            return {k: v if k == "selector" else clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, str):
            for secret in sensitive:
                value = value.replace(secret, "[개인정보]")
            for pattern in _PII:
                value = pattern.sub("[개인정보]", value)
        return value

    return {**clean({k: v for k, v in scan.items() if k != "url"}), "url": scan.get("url", "")}


def _not_needed(m: Mapping, master: Master) -> bool:
    if m.key in ("univ.double_major", "univ.minor") and master.value(m.key) == "없음":
        return True
    # 해당자만 'Y'를 고르는 칸은 비워 두는 것이 '비해당'이다
    if (m.key == "univ.transfer" and m.field["type"] == "select" and master.value(m.key) == "비해당"
            and [o for o in m.field["options"] if o != "선택"] == ["Y"]):
        return True
    text = re.sub(r"\s", "", m.field["label"] + m.field["placeholder"])
    return any(p.search(text) and master.value(key) in values for p, key, values in _DEPENDENT)


class Store:
    """AI 검증 결과(cache)와 직접 확정한 답(decisions)."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.cache = self._load("ai_cache.json")
        self.decisions = self._load("decisions.json")

    def _load(self, name: str) -> dict:
        path = self.folder / name
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        for name, data in (("ai_cache.json", self.cache), ("decisions.json", self.decisions)):
            (self.folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def cached(self, sig: str, m: Mapping) -> str | None:
        entry = self.cache.get(sig)
        # 규칙이 바뀌어 추정이 달라졌으면 다시 검증한다
        return entry["answer"] if entry and entry.get("v") == ai.PROMPT_VERSION and entry["rule"] == m.key and entry["sure"] == m.sure else None


def _add_context(m: Mapping, master: Master) -> None:
    """이름만으로 고를 수 없는 검색·목록에 함께 쓸 마스터 정보."""
    value = m.input_value(master) if m.key else None
    if not value:
        return
    group = m.key.split(".")[0]
    if m.key in ("highschool.name", "univ.name"):
        m.region = master.value(group + ".region")
    elif m.key in master.major_tracks:
        m.track = master.major_tracks[m.key]
    elif m.key.endswith("_track") and group == "univ":
        m.major = master.value(m.key.removesuffix("_track")) or ""
    elif m.key == "lang.test" and (language := master.value("lang.language", m.index)):
        m.aliases = (value, f"{value}({language})", f"{value}_{language}")
    elif m.key == "cert.name" and (match := re.fullmatch(r"(.+?)\s*\((.+)\)", value)):
        short, long = match.groups()
        m.aliases = (value, f"{long}({short})", short, long)


def _untouched(mappings: list[Mapping], n: int) -> bool:
    """활동 구분만 골라져 있고 그 행의 나머지 칸이 모두 빈 행. 처음부터 열려 있던 빈 행이다."""
    row = []
    for m in mappings[n + 1:]:
        if m.key == "activity.type" or m.field["sections"] != mappings[n].field["sections"]:
            break
        row.append(m)
    return bool(row) and not any(m.field["filled"] for m in row)


def _site_choices(mappings: list[Mapping], master: Master, shown: dict, opened: set) -> None:
    """사이트가 미리 골라 둔 값. 프로그램이 새로 연 행에서만, 마스터와 확실히 다를 때 바꿀 대상으로 삼는다."""
    blocked = {}
    for n, m in enumerate(mappings):
        place = (m.field.get("frame"), m.field.get("selector"))
        if not (m.key and m.sure and m.parts == 1 and m.field["filled"] and place in shown
                and m.field["type"] in ("select", "radio", "buttons")):
            continue
        value, options = m.input_value(master), m.field["options"]
        index = choose_option(m.key, value, options, m.aliases, m.major) if value else None
        if index is None or not shown[place] or normalize(options[index]) == normalize(shown[place]):
            continue
        if place in opened or (m.key == "activity.type" and _untouched(mappings, n)):
            m.field["filled"], m.field["site_default"] = False, True
        elif m.key == "activity.type":
            blocked[m.index] = True
    for m in mappings:
        if m.key and m.key.startswith("activity.") and m.key != "activity.type" and m.index in blocked and not m.field["filled"]:
            m.sure, m.status, m.note = False, ASK, "이 행의 활동 구분 기본값이 마스터와 달라 확인 필요"


def _same_choice(m: Mapping, master: Master, shown: dict) -> bool:
    """목록에 골라져 있는 값이 같은 순서의 마스터 항목과 같은지. 같으면 이어서 채워도 항목이 섞이지 않는다."""
    value, text = m.input_value(master), shown.get((m.field.get("frame"), m.field.get("selector")))
    if m.field["type"] != "select" or m.parts != 1 or not value or not text:
        return False
    index = choose_option(m.key, value, m.field["options"], m.aliases, m.major)
    return index is not None and normalize(m.field["options"][index]) == normalize(text)


def _same_rows(mappings: list[Mapping], master: Master, shown: dict) -> set[str]:
    """이미 적힌 행이 모두 마스터의 같은 순서 항목과 일치하는 목록. 빈칸을 이어서 채워도 항목이 섞이지 않는다."""
    rows: dict[tuple, list] = {}
    for m in mappings:
        group = (m.key or "").split(".")[0]
        if group in LIST_GROUPS and m.field.get("filled") and m.parts == 1 and m.field["type"] in (
                "text", "textarea", "date", "month", "number"):
            rows.setdefault((group, m.index), []).append((m.key, shown.get((m.field.get("frame"), m.field.get("selector")))))
    good, bad = set(), set()
    for (group, index), cells in rows.items():
        fits = [i for i in range(len(master.lists[group]))
                if all(text and (value := master.value(key, i)) and same(key, value, text) for key, text in cells)]
        (good if fits == [index] else bad).add(group)
    return good - bad


def _score_beside_grade(mappings: list[Mapping], master: Master) -> None:
    """등급 목록과 점수 칸이 함께 있는 시험. 등급으로 답하면 점수 칸은 필요 없다."""
    grade = None
    for m in mappings:
        if m.key in ("lang.language", "lang.test"):
            grade = None
        elif m.key == "lang.grade" and not m.skip:
            if grade and {grade.field["type"], m.field["type"]} == {"select", "text"} and "점수" in (
                    grade if grade.field["type"] == "text" else m).field["label"]:
                text = grade if grade.field["type"] == "text" else m
                if not re.search(r"\d", master.value("lang.grade", 0) or "0"):
                    text.skip, text.key = "dependent", None
            else:
                grade = m


def judge(scan: dict, master: Master, store: Store, config: dict, use_ai: bool, providers: list | None = None,
          *, suggestions: dict[str, str] | None = None, own_rows=None, shown=None, opened=(), links=None):
    mappings = map_fields(scan["fields"], own_rows=own_rows or ())
    if scan.get("incruit"):
        incruit.apply(mappings, scan["incruit"], master)
    if links:
        links.apply(mappings, master, store.decisions)
    for m in mappings:
        if not m.skip and _not_needed(m, master):
            m.skip, m.key = "dependent", None
    _score_beside_grade(mappings, master)
    active = [m for m in mappings if not m.skip]
    sigs = {id(m): signature(m.field) for m in active}

    result = ai.Result({}, [], [])
    pending = [m for m in active if sigs[id(m)] not in store.decisions and store.cached(sigs[id(m)], m) is None]
    if use_ai and pending:
        result = ai.verify(pending, config, providers)
        for m in pending:
            if (answer := result.verdicts.get(sigs[id(m)])) is not None:
                store.cache[sigs[id(m)]] = {"v": ai.PROMPT_VERSION, "rule": m.key, "sure": m.sure, "answer": answer}
        store.save()

    for m in mappings:
        if m.skip:
            m.status, m.note = SKIP, _SKIP_NOTES[m.skip]
            continue
        if m.hold:
            m.sure, m.status, m.note = True, ASK, m.hold
            continue
        sig = sigs[id(m)]
        decided, answer = store.decisions.get(sig), store.cached(sig, m)
        if suggestions is not None:
            answer = suggestions.get(sig)
        if decided == ai.UNKNOWN:
            m.key, m.status, m.note = None, SKIP, "직접 제외함"
        elif decided:
            m.key, m.status, m.note = decided, READY, "직접 확정"
        elif m.linked:
            m.status, m.note = READY, m.linked
        elif links and answer is None and not m.sure and m.rule[0] and not m.key:
            m.status, m.note = ASK, "AI도 맞는 항목을 찾지 못함"
        elif answer is None:
            m.status, m.note = (READY, "규칙 (AI 미검증)") if m.sure else (ASK, "규칙이 확신하지 못함")
        elif answer == ai.UNKNOWN:
            m.status, m.note = ASK, "AI도 맞는 항목을 찾지 못함"
        elif len(m.field["options"]) > 1 and len(set(m.field["options"])) == 1:
            m.key, m.sure, m.status, m.note = None, False, ASK, "선택지 이름이 모두 같아 어느 행인지 직접 골라야 함"
        elif m.key is None:
            m.key, m.status, m.note = answer, READY, "AI가 찾음"
        elif answer == m.key:
            m.status, m.note = READY, "규칙+AI 일치"
        else:
            m.status, m.note = ASK, f"AI 의견: {BY_KEY[answer].desc}"
        if (m.status == READY and m.field.get("edu_search") and m.field.get("school_group")
                and m.key and m.key.split(".")[0] == m.field["school_group"]):
            m.sure = True
        # 어느 학교의 칸인지 화면에서 확인되지 않으면 AI의 추측으로 넣지 않는다. 고교 칸에 대학 정보가 들어갈 수 있다.
        if (not decided and not m.sure and m.status == READY and m.key and _either_school(m.key)
                and not m.field.get("school_group") and len(groups_of(m.field["sections"]) & {"highschool", "univ"}) != 1):
            m.key, m.status, m.note = None, ASK, "고등학교인지 대학교인지 구별되지 않음"
        # AI도 제목이 불분명한 경력란을 활동란으로 오인할 수 있다.
        if not decided and m.key and m.key.startswith("activity.") and not activity_context(m.field):
            m.key, m.status, m.note = None, ASK, "개인 활동 구역인지 확인 필요"
    school_date_parts(mappings)
    assign_indexes(mappings)
    for m in mappings:
        _add_context(m, master)
    _site_choices(mappings, master, shown or {}, opened)

    # 직접 입력한 순서가 마스터와 다를 수 있다. 일부만 채워진 목록을 이어서 채우면 서로 다른 항목이 섞인다.
    # 자동 진행에서 방금 채운 같은 행은 재스캔해도 기존 사용자 입력으로 간주하지 않는다.
    # 활동 구분은 사이트가 미리 골라 두는 칸이고, 새로 연 행의 값도 사용자가 넣은 것이 아니다.
    started = {m.key.split(".")[0] for m in mappings if m.key and m.field.get("filled") and m.key != "activity.type"
               and (m.field.get("frame"), m.field.get("selector")) not in opened
               and not _same_choice(m, master, shown or {})
               and (m.field.get("frame"), m.field.get("selector"), m.key, m.index)
               not in (own_rows or ())} & set(LIST_GROUPS)
    started -= _same_rows(mappings, master, shown or {})
    seen: set[tuple] = set()
    for m in mappings:
        # 일부 사이트는 병역을 '비대상'으로 미리 골라 둔다. 군필자가 그대로 두면 잘못 제출된다.
        if (m.key in ("military.status", "military.subject") and m.field["type"] in ("buttons", "radio") and m.status == READY
                and master.value("military.status") == "군필" and normalize(m.field.get("selected", "")) == "비대상"):
            m.field["filled"], m.field["site_default"] = False, True
        # 첫 선택지가 '해당 없음'인 목록은 이미 맞는 값이 골라진 상태라 다시 고르지 않는다
        if (m.status == READY and m.field["type"] == "select" and not m.field.get("filled") and m.field.get("selected")
                and m.parts == 1 and (value := m.input_value(master))
                and choose_option(m.key, value, m.field["options"]) == m.field["options"].index(m.field["selected"])):
            m.field["filled"] = True
        if m.field.get("filled") and m.status in (READY, ASK):
            m.status = KEEP
        if m.status == READY and (m.field.get("disabled") or m.field.get("readonly")):
            m.status, m.note = ASK, ("소재지 검색창이 시·군·구까지 요구하는데 마스터에 없음"
                                     if m.key and m.key.endswith(".region") and m.field.get("lookup") else "직접 입력할 수 없는 칸")
        if m.status == READY and m.key == "person.address" and m.parts > 1:
            m.status, m.note = ASK, "기본주소와 상세주소 구분 필요"
        if m.key and m.status in (READY, KEEP):
            slot = (m.key, m.index, m.part)
            if m.key == "military.status" and {normalize(o) for o in m.field["options"]} == {"비대상", "대상"}:
                slot = (m.key, "대상 여부")  # 대상인지 고른 뒤 군필·미필을 따로 고르는 폼
            if m.status == READY and m.key.split(".")[0] in started:
                m.status, m.note = ASK, "이미 입력한 목록이라 순서를 확정할 수 없음"
            elif m.status == READY and slot in seen and not confirms_email(m):
                m.status, m.note = ASK, "같은 항목이 화면에 두 번 나옴"
            if m.sure:  # 뜻이 불확실한 기존 칸 때문에 제대로 알아본 칸을 비워 두지 않는다
                seen.add(slot)
        if m.status != READY:
            continue
        value = m.input_value(master)
        limit = m.field.get("max_length")
        if m.key == "person.name_ko" and m.parts > 1 and not value:
            m.status, m.note = ASK, "성·이름 분리 형식과 마스터의 한글 성을 확인하세요"
        elif value is None:
            m.status = NO_DATA
            group = m.key.split(".")[0]
            if group in LIST_GROUPS and m.index >= len(master.lists[group]):
                m.note = "마스터에 더 이상 항목이 없음"
        elif (m.parts == 1 or m.split_name) and limit and BY_KEY[m.key].kind != "date" and "phone" not in m.key and len(value) > limit:
            m.status, m.note = ASK, f"원문 {len(value)}자가 제한 {limit}자를 넘음"
    return mappings, result


def missing_rows(mappings: list[Mapping], master: Master) -> list[str]:
    """폼의 칸이 마스터 항목 수보다 적으면 '추가' 버튼이 필요하다."""
    out = []
    for group in LIST_GROUPS:
        shown = max((m.index + 1 for m in mappings if m.key and m.key.startswith(group + ".")), default=0)
        if 0 < shown < len(master.lists[group]):
            out.append(f"{group}: 마스터 {len(master.lists[group])}건, 화면 {shown}칸")
    return out


def summary(mappings: list[Mapping], result: ai.Result) -> str:
    counts = Counter(m.status for m in mappings)
    lines = ["  ".join(f"{s} {counts[s]}" for s in (READY, KEEP, ASK, NO_DATA, SKIP))]
    for u in result.usage:
        lines.append(f"AI 사용: {u.provider} 입력 {u.input_tokens:,} / 출력 {u.output_tokens:,} 토큰")
    if not result.usage:
        lines.append("AI 호출 없음")
    lines += [f"AI 오류: {e}" for e in result.errors]
    return "\n".join(lines)


def _cell(text: str, limit: int = 50) -> str:
    text = re.sub(r"\s+", " ", text).replace("|", "\\|")
    return text if len(text) <= limit else text[:limit] + "…"


def report(scan: dict, mappings: list[Mapping], result: ai.Result, master: Master) -> str:
    lines = [f"# 매핑 리포트: {scan.get('host', '')}", "", f"스캔 시각: {scan.get('scanned_at', '')}", ""]
    lines += [summary(mappings, result).replace("\n", "  \n"), ""]
    if scan.get("blind"):
        lines += ["> **블라인드 채용 문구가 있습니다.** 학교명 등이 든 내용을 넣어도 되는지 확인하세요.", ""]
    for status in (ASK, NO_DATA, READY, KEEP, SKIP):
        rows = [m for m in mappings if m.status == status]
        if not rows:
            continue
        lines += [f"## {status} ({len(rows)})", "", "| 섹션 | 라벨 | 종류 | 연결 항목 | 값 | 근거 |", "|---|---|---|---|---|---|"]
        for m in rows:
            f = m.field
            key = m.key or ""
            if key.split(".")[0] in LIST_GROUPS:
                key += f" #{m.index + 1}"
            if m.parts > 1:
                key += f" ({m.part + 1}/{m.parts})"
            value = (m.input_value(master) or "") if m.key and status == READY else ""
            label = (f["label"] or f["placeholder"] or f["name"] or "(라벨 없음)") + (" *" if f["required"] else "")
            cells = (" < ".join(f["sections"]), label, f["type"], key, value, m.note)
            lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
        lines.append("")
    if rows := missing_rows(mappings, master):
        lines += ["## 칸 추가 필요", "", *(f"- {r}" for r in rows), ""]
    if scan.get("orphan_labels"):
        lines += ["## 입력칸을 찾지 못한 라벨", "", "자체 제작 위젯일 수 있습니다.", "",
                  *(f"- {_cell(t)}" for t in scan["orphan_labels"]), ""]
    if widgets := [w for w in scan.get("widgets", []) if w["label"]]:
        lines += ["## 알아보지 못한 클릭 위젯", "", *(f"- {_cell(w['label'])}" for w in widgets), ""]
    return "\n".join(lines)
