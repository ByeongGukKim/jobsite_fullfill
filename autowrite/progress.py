"""자동입력 결과. 입력값과 브라우저 예외 원문은 보고서에 포함하지 않는다."""

from collections import Counter
from datetime import datetime
from html import escape

from .mapper import signature
from .review import NO_DATA, READY, SKIP, _cell, missing_rows


def control_id(m):
    f = m.field
    # 선행 입력에 따라 선택지가 바뀌어도 같은 칸의 재시도 횟수를 유지한다.
    return f["frame"], f["selector"], signature({**f, "options": []})


class Stage:
    def __init__(self):
        self.fields = {}
        self.current = set()
        self.attempts = Counter()
        self.failures = {}
        self.verified = set()
        self.preserved = set()
        self.notes = {}
        self.extra = []
        self.warnings = []
        self.info = []  # 막거나 취소하고 계속 진행한 일
        self.opened = set()  # 프로그램이 "추가"로 새로 연 칸의 (프레임, 선택자)
        self.clicks = Counter()
        self.defaults = set()  # 사이트 기본값을 마스터 값으로 바꾸는 칸
        self.differs = set()  # 사용자가 넣었거나 저장한 값이 마스터와 다른 칸

    def observe(self, scan, mappings, master):
        self.current = set()
        for m in mappings:
            key = control_id(m)
            self.current.add(key)
            self.fields[key] = m
            if m.field.get("site_default"):
                self.defaults.add(key)
            # 새로 연 행에 미리 들어 있는 값은 사용자가 넣은 것이 아니다
            if m.field["filled"] and not self.attempts[key] and key[:2] not in self.opened:
                self.preserved.add(key)
        self.extra = (missing_rows(mappings, master)
                      + ["입력칸 미식별 · " + t for t in scan["orphan_labels"]]
                      + ["위젯 미식별 · " + w["label"] for w in scan["widgets"] if w["label"]])

    def status(self, key, m):
        f = m.field
        if key in self.verified:
            if key in self.defaults:
                return "입력 확인", "사이트 기본값을 마스터 값으로 바꿈"
            return "입력 확인", ("재시도 성공 · " + self.failures[key] if self.attempts[key] > 1 else "값 유지 확인")
        if key in self.failures:
            return "직접 확인", " · ".join(filter(None, (self.failures[key], self.notes.get(key))))
        if key not in self.current:
            return "직접 확인", "화면에서 사라짐"
        if self.attempts[key]:
            return "직접 확인", "중단되어 검증하지 못함"
        if key in self.differs and f["filled"]:
            return "직접 확인", "기존 값이 마스터와 다름 · 덮어쓰지 않음"
        if key in self.preserved:
            return ("기존 입력", "덮어쓰기 제외") if f["filled"] else ("직접 확인", "기존 값 사라짐")
        if f["filled"] and key[:2] in self.opened:
            return "기존 입력", "사이트가 미리 채운 값"
        if m.status == SKIP:
            return "제외", m.note
        if f["disabled"]:
            return "제외", "비활성화"
        if f["type"] == "checkbox":
            return "직접 확인", "체크박스는 직접 선택"
        if key in self.notes:
            return "직접 확인", self.notes[key]
        if m.status == NO_DATA:
            return "미입력", "마스터 정보 없음"
        return "직접 확인", m.note if m.status != READY else "입력 전 중단"

    def left(self):
        """사용자가 직접 볼 칸. (구역, 라벨, 필수, 사유)별 개수."""
        rows, unknown = Counter(), {}
        for key, m in self.fields.items():
            f = m.field
            if key not in self.current:
                continue
            result, note = self.status(key, m)
            if m.skip == "section" and f["required"] and not f["filled"] and not f["disabled"]:
                unknown.setdefault((f["sections"] or [""])[0], []).append(f["label"] or f["placeholder"] or "(라벨 없음)")
            if result in ("직접 확인", "미입력") or (m.skip in ("essay", "file", "consent") and not f["filled"]):
                rows[(f["sections"] or [""])[0], f["label"] or f["placeholder"] or "(라벨 없음)", f["required"], note] += 1
        # 경력처럼 구역 전체가 마스터에 없으면 한 줄로 줄인다
        for section, labels in unknown.items():
            rows[section, labels[0] + (f" 외 {len(labels) - 1}개" if len(labels) > 1 else ""), True, "마스터에 없는 종류"] += 1
        return rows

    def render(self, n):
        rows = []
        shown = {key[:2] for key in self.current}
        for key, m in self.fields.items():
            if key not in self.current and not self.attempts[key] and key not in self.preserved and key[:2] in shown:
                continue  # 행이 늘어 제목이나 라벨만 바뀐 같은 칸
            f = m.field
            label = f["label"] or f["placeholder"] or "(라벨 없음)"
            result, note = self.status(key, m)
            rows.append((" / ".join(f["sections"]), label, f["type"], "필수" if f["required"] else "",
                         str(self.attempts[key]), result, note))
        recovered = sum(self.attempts[k] > 1 for k in self.verified)
        summary = (f"{n}단계 · 확인한 입력란 {len(rows)}개 · 시도 {len(self.attempts)}개 · "
                   f"입력 확인 {len(self.verified)}개 (재시도 성공 {recovered}개)")
        print(summary)
        lines = ["## " + summary, "", "| 구역 | 항목 | 종류 | 필수 | 시도 | 처리 | 사유 |", "|---|---|---|---|---|---|---|"]
        for row in rows:
            lines.append("| " + " | ".join(escape(_cell(x, 120)) for x in row) + " |")
        lines.extend(["", *("- " + escape(_cell(t, 120)) for t in self.warnings + self.info + self.extra), ""])
        return "\n".join(lines)


def _left_table(stages):
    """단계별로 남은 칸을 한곳에 모은다."""
    rows = [(n, *row, count) for n, s in enumerate(stages, 1) for row, count in s.left().items()]
    if not rows:
        return []
    print(f"남은 칸 {sum(r[-1] for r in rows)}개")
    lines = ["## 남은 칸", "", "| 단계 | 구역 | 항목 | 필수 | 사유 |", "|---|---|---|---|---|"]
    for n, section, label, required, note, count in rows:
        name = _cell(label, 60) + (f" ×{count}" if count > 1 else "")
        print(f"  {n}단계 · {name}{' (필수)' if required else ''} · {note}")
        lines.append("| " + " | ".join(escape(x) for x in (str(n), _cell(section, 60), name, "필수" if required else "", _cell(note, 120))) + " |")
    return ["\n".join(lines)]


def write_report(folder, stages, result):
    path = folder / "reports" / datetime.now().strftime("auto-%Y%m%d-%H%M%S-%f.md")
    details = [s.render(i) for i, s in enumerate(stages, 1)]
    body = ["# 지원서 자동입력 결과", result, *_left_table(stages), *details]
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("\n\n".join(body), encoding="utf-8")
        print(f"단계별 결과 · {path}")
    except OSError:
        print("보고서 파일을 저장하지 못했습니다.\n" + "\n\n".join(body))
