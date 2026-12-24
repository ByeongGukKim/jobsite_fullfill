"""자동 진행에서 지원하는 검색, 달력, 자격증 행 추가."""

from __future__ import annotations

import re

from .catalog import BY_KEY, groups_of
from .guard import Stop, click_button
from .review import ASK, READY
from .schools import MAJORS, SCHOOLS, lookup
from .values import same


def special(m):
    f = m.field
    if not m.key or not m.sure or f["filled"] or f["disabled"] or m.parts != 1:
        return None
    if (m.key in SCHOOLS | MAJORS and not f["searchable"] and
            (f["readonly"] or f.get("edu_search")) and m.status in (ASK, READY)):
        return "school"
    if f["readonly"] and m.status == ASK:
        if BY_KEY[m.key].kind == "date":
            return "date"
        if m.key == "person.address":
            return "lookup"
    if f["searchable"] and m.status == READY and m.key in (
        *SCHOOLS, *MAJORS, "person.address", "cert.name"
    ):
        return "lookup"
    return None


def _single_option(scope, value):
    if not value.isprintable() or not value.strip():
        raise Stop("검색값을 확인해야 합니다")
    items = scope.locator('[role=option]:visible, button[type=button]:visible').filter(
        has_text=re.compile(r"^\s*" + re.escape(value) + r"\s*$"))
    items.first.wait_for(timeout=2000)
    if items.count() != 1 or items.first.evaluate("e=>!!e.closest('a,button:not([type=button]),[aria-disabled=true]')"):
        raise Stop("검색 결과가 하나로 확정되지 않았습니다")
    items.first.click(timeout=2000)


def fill_widget(frame, m, value, kind):
    if kind == "school":
        return lookup(frame, m, value)
    el = frame.locator(m.field["selector"])
    if el.count() != 1 or not el.evaluate("e=>e.tagName==='INPUT' && !e.value"):
        raise Stop("검색 또는 달력 칸의 상태가 변경됐습니다")
    if kind == "date":
        iso = value.replace(".", "-")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso):
            raise Stop("달력 날짜가 불명확합니다")
        el.click(timeout=2000)
        cell = frame.locator(f'[data-date="{iso}"]:visible, [role=gridcell][aria-label="{iso}"]:visible')
        cell.first.wait_for(timeout=1800)
        if cell.count() != 1 or not cell.evaluate("""e =>
          e.matches('button[type=button]:enabled,[role=gridcell]') &&
          !e.closest('a,button:not([type=button]),[aria-disabled=true]')"""):
            raise Stop("달력에서 날짜를 직접 확인하세요")
        cell.click(timeout=2000)
    elif m.field["searchable"]:
        el.fill(value, timeout=2000)
        options = frame.locator('[role=listbox]:visible')
        options.first.wait_for(timeout=1800)
        if options.count() != 1:
            raise Stop("검색 목록이 여러 개입니다")
        _single_option(options, value)
    else:
        group = el.locator("xpath=ancestor::*[self::td or self::div or self::dd][.//button][1]")
        button = group.locator("button[type=button]:visible").filter(has_text=re.compile(r"검색|찾기"))
        pattern = r"(주소|우편번호)?(검색|찾기)" if m.key == "person.address" else r"(학교|대학교|고등학교)?(검색|찾기)"
        click_button(button, pattern)
        dialog = frame.locator('[role=dialog]:visible,dialog:visible')
        dialog.first.wait_for(timeout=2000)
        if dialog.count() != 1:
            raise Stop("검색창이 여러 개입니다")
        query = dialog.locator('input:is([type=text],[type=search],:not([type])):visible')
        if query.count() != 1 or query.input_value():
            raise Stop("검색어 칸을 확인하세요")
        query.fill(value, timeout=2000)
        search = dialog.get_by_role("button", name="검색", exact=True)
        if search.count():
            click_button(search, "검색")
        _single_option(dialog, value)
    frame.page.wait_for_timeout(250)
    if not same(m.key, value, el.input_value(timeout=1500)) or el.evaluate("e=>e.getAttribute('aria-invalid')==='true'"):
        raise Stop("검색 또는 달력 선택값이 유지되지 않았습니다")


def expand_certificates(page, scan, mappings, master):
    """기입된 행이 없는 경우에만 한 행을 늘리고 호출자가 다시 스캔한다."""
    certs = [m for m in mappings if m.key and m.key.startswith("cert.")]
    count = sum(m.key == "cert.name" for m in certs)
    if count >= len(master.lists.get("cert", [])) or any(m.field["filled"] for m in certs):
        return False
    buttons = [b for b in scan["add_buttons"] if b["frame"] == 0 and (
        re.fullmatch(r"\+?자격(증|사항|면허)?추가", re.sub(r"\s", "", b["text"]))
        or (groups_of(b["sections"]) == {"cert"} and re.fullmatch(r"\+?\s*추가", b["text"])))]
    if len(buttons) != 1:
        return False
    click_button(page.locator(buttons[0]["selector"]), r"\+?(자격(증|사항|면허)?)?추가")
    return True
