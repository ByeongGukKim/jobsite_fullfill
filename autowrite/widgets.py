"""자동 진행에서 지원하는 검색, 달력, 자격증 행 추가."""

from __future__ import annotations

import re

from playwright.sync_api import Error

from .catalog import BY_KEY, groups_of
from .guard import LOOKUPS, Stop, click_button
from .review import ASK, READY
from .schools import MAJORS, SCHOOLS, lookup
from .values import same


_CERT_ADD = r"\+?자격(증|사항|/?면허)?추가(하기)?"
_LANG_ADD = r"\+?(공인)?(외국어|어학)(시험|성적|사항)?추가(하기)?"


def special(m):
    f = m.field
    if f.get("pick") and m.key and m.status == READY and not f["filled"] and not f["disabled"] and m.parts == 1:
        return "pick"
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


def _pick(frame, m, value):
    """검색어를 치면 뜨는 목록에서 고른다. 고르지 못한 글자는 등록되지 않으므로 지운다."""
    field = frame.locator(m.field["selector"])
    if field.count() != 1 or field.input_value() or not value.isprintable():
        raise Stop("검색 칸의 상태가 달라졌습니다")
    page, el = frame.page, field.element_handle()
    around = [el.evaluate_handle("(e,n)=>{while(n--&&e.parentElement)e=e.parentElement;return e}", n).as_element()
              for n in range(1, 10)]
    items = frame.locator("li button[type=button]:visible, [role=option]:visible, .ui-autocomplete .ui-menu-item:visible")
    before = items.element_handles()
    # 이미 떠 있던 목록은 세지 않는다
    texts = "(els,old)=>els.map(e=>old.includes(e)?null:e.innerText.trim())"
    LOOKUPS.add(page.context)
    try:
        field.fill(value, timeout=2000)
        previous, rows = None, []
        for _ in range(14):
            page.wait_for_timeout(400)
            rows = items.evaluate_all(texts, before)
            if any(rows) and rows == previous:
                break
            previous = rows
        named = [i for i, t in enumerate(rows) if t and re.fullmatch(re.escape(value) + r"(\s*[(\[].*)?", t)]
        if m.key == "lang.test" and m.language:
            # "OPIc(영어)"처럼 시험 이름 뒤에 언어가 붙은 목록
            full = [i for i, t in enumerate(rows) if t and "".join(t.split()) in (value, f"{value}({m.language})")]
            if len(full) == 1:
                named, value = full, rows[full[0]]
        if len(named) != 1 or rows[named[0]] != value:
            raise Stop("검색 결과에 같은 이름이 여러 건이거나 정확히 일치하는 것이 없습니다")
        items.nth(named[0]).click(timeout=2000)
        for _ in range(15):
            page.wait_for_timeout(100)
            if el.evaluate("e=>e.isConnected"):
                if el.input_value() == value and not any(items.evaluate_all(texts, before)):
                    return value
                continue
            box = next((a for a in around if a.evaluate("e=>e.isConnected")), None)
            if box and value in box.inner_text().split("\n"):
                m.picked = box  # 고르면 입력칸이 이름표로 바뀌는 사이트. 이후에는 이 상자의 글자로 확인한다
                return value
        raise Stop("고른 검색 결과가 등록되지 않았습니다")
    except (Stop, Error):
        if el.evaluate("e=>e.isConnected"):
            field.fill("", timeout=1500)
            field.press("Escape")
        raise
    finally:
        LOOKUPS.discard(page.context)


def fill_widget(frame, m, value, kind):
    if kind == "pick":
        return _pick(frame, m, value)
    if kind == "school":
        return lookup(frame, m, value)  # 캠퍼스가 붙은 이름을 고를 수 있어 실제로 고른 이름을 돌려준다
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
        re.fullmatch(_CERT_ADD, re.sub(r"\s", "", b["text"]))
        or (groups_of(b["sections"]) == {"cert"} and re.fullmatch(r"\+?\s*추가(하기)?", b["text"])))]
    if len(buttons) != 1:
        return False
    click_button(page.locator(buttons[0]["selector"]), _CERT_ADD + r"|\+?추가(하기)?")
    return True


def expand_language(page, scan, mappings, master):
    """어학 시험 칸이 하나도 없을 때만 한 행을 늘린다. 회화 수준을 적는 '외국어 능력' 행은 대상이 아니다."""
    if not master.value("lang.test") or any((m.key or "").startswith("lang.") for m in mappings):
        return False
    buttons = [b for b in scan["add_buttons"] if b["frame"] == 0 and (
        re.fullmatch(_LANG_ADD, re.sub(r"\s", "", b["text"]))
        or (groups_of(b["sections"]) == {"lang"} and re.fullmatch(r"\+?\s*추가(하기)?", b["text"])))]
    if len(buttons) != 1:
        return False
    click_button(page.locator(buttons[0]["selector"]), _LANG_ADD + r"|\+?추가(하기)?")
    return True
