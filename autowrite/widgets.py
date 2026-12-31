"""자동 진행에서 지원하는 검색, 달력, 자격증 행 추가."""

from __future__ import annotations

import re

from playwright.sync_api import Error

from . import incruit
from .catalog import BY_KEY, LIST_GROUPS
from .guard import LOOKUPS, Stop, click_button, click_education
from .mapper import normalize
from .popups import calendar, postcode, search
from .review import ASK, READY
from .schools import MAJORS, SCHOOLS, lookup
from .values import same


def whole_date(m):
    """'복무기간' 라벨 하나에 시작일과 종료일 칸이 하나씩 있으면 칸마다 날짜 전체가 들어간다."""
    return m.parts == 1 or (m.parts == 2 and normalize(m.field["label"]).endswith("기간"))


def special(m):
    f = m.field
    if f.get("incruit") and m.key and not f["filled"] and not f["disabled"] and m.status in (ASK, READY):
        return "incruit"
    if m.key in ("person.zipcode", "person.address") and m.sure and not f["filled"] and f["type"] == "text" and (
            f["readonly"] or f["disabled"]) and not f["searchable"] and m.status in (ASK, READY):
        return "postcode"
    if f.get("pick") and m.key and m.status == READY and not f["filled"] and not f["disabled"] and m.parts == 1:
        return "pick"
    if not m.key or not m.sure or f["filled"] or f["disabled"]:
        return None
    if f["readonly"] and m.status == ASK and BY_KEY[m.key].kind == "date" and whole_date(m):
        return "date"
    if m.parts != 1:
        return None
    if f.get("lookup") and not f.get("edu_search") and m.status in (ASK, READY) and m.key in (
            *SCHOOLS, *MAJORS, "cert.name", "person.nationality"):
        return "search"
    if (m.key in SCHOOLS | MAJORS and not f["searchable"] and
            (f["readonly"] or f.get("edu_search")) and m.status in (ASK, READY)):
        return "school"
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
    # 화면 아래에 붙은 저장 막대가 목록을 가리지 않게 가운데로 올린다
    el.evaluate("e=>e.scrollIntoView({block:'center'})")
    items = frame.locator("li button[type=button]:visible, [role=option]:visible, ul.ui-autocomplete:visible li")
    before = items.element_handles()
    # 이미 떠 있던 목록은 세지 않는다
    texts = "(els,old)=>els.map(e=>old.includes(e)?null:e.innerText.trim())"

    def registered(name):
        if el.evaluate("e=>e.isConnected"):
            return el.input_value() == name and not any(items.evaluate_all(texts, before))
        box = next((a for a in around if a.evaluate("e=>e.isConnected")), None)
        if box and name in box.inner_text().split("\n"):
            m.picked = box  # 고르면 입력칸이 이름표로 바뀌는 사이트. 이후에는 이 상자의 글자로 확인한다
            return True
        return False

    LOOKUPS.add(page.context)
    try:
        wanted, index, rows = m.aliases or (value,), None, []
        for query in dict.fromkeys(re.sub(r"\(.*\)$|_.*$", "", q) if q != value else q for q in wanted):
            field.fill(query, timeout=2000)
            previous, rows = None, []
            for _ in range(14):
                page.wait_for_timeout(400)
                rows = items.evaluate_all(texts, before)
                if any(rows) and rows == previous:
                    break
                previous = rows
            if m.aliases:
                for name in wanted:
                    found = [i for i, t in enumerate(rows) if t and normalize(t) == normalize(name)]
                    if len(found) == 1:
                        index = found[0]
                        break
            else:
                named = [i for i, t in enumerate(rows) if t and re.fullmatch(re.escape(value) + r"(\s*[(\[].*)?", t)]
                exact = [i for i in named if rows[i] == value]
                # 학교는 '○○고(부산)'처럼 붙은 말이 다른 학교를 뜻하지만, 전공은 이름이 똑같은 것이 하나면 그것이다
                index = exact[0] if len(exact) == 1 and (len(named) == 1 or m.key in MAJORS) else None
            if index is not None:
                break
        if index is None:
            raise Stop("검색 결과에 같은 이름이 여러 건이거나 정확히 일치하는 것이 없습니다")
        chosen = rows[index]
        try:
            items.nth(index).click(timeout=2000)
        except Error:
            # 누르는 순간 목록이 사라져 클릭이 끝났다는 응답을 못 받는 사이트가 있다. 아래에서 실제로 등록됐는지 본다.
            if el.evaluate("e=>e.isConnected") and items.count() > index and items.nth(index).inner_text().strip() == chosen:
                items.nth(index).evaluate("e=>e.click()")
        for _ in range(20):
            page.wait_for_timeout(100)
            if registered(chosen):
                return chosen
        raise Stop("고른 검색 결과가 등록되지 않았습니다")
    except (Stop, Error):
        if el.evaluate("e=>e.isConnected"):
            field.fill("", timeout=1500)
            field.press("Escape")
        raise
    finally:
        LOOKUPS.discard(page.context)


def fill_widget(frame, m, value, kind, master=None):
    if kind == "postcode" and (m.key == "person.zipcode" or master.value("person.zipcode")):
        return incruit.postcode(frame, m, master) if incruit.is_incruit(frame.url) else postcode(frame, m, master)
    if kind == "incruit":
        return incruit.lookup(frame, m, value, master)
    if kind == "pick":
        return _pick(frame, m, value)
    if kind == "search":
        return search(frame, m, value)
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
        if shown := calendar(frame, m, value):
            return shown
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
        submit = dialog.get_by_role("button", name="검색", exact=True)
        if submit.count():
            click_button(submit, "검색")
        _single_option(dialog, value)
    frame.page.wait_for_timeout(250)
    if not same(m.key, value, el.input_value(timeout=1500)) or el.evaluate("e=>e.getAttribute('aria-invalid')==='true'"):
        raise Stop("검색 또는 달력 선택값이 유지되지 않았습니다")


_ROW_NAMES = {
    "highschool": r"고등학교|고교", "univ": r"대학교?|학사", "cert": r"자격(?:증|사항|면허|/면허)?(?:/국가고시/면허)?",
    "lang": r"(?:공인)?(?:외국어|어학)(?:시험|성적)?", "award": r"수상(?:경력|내역|사항)?", "edu": r"교육(?:이수)?(?:사항|내역|이력)?",
    "activity": r"(?:학내외|교내외|대외|학내/외)\s*활동|활동사항",
}


def _add_button(scan, group):
    """그 구역의 '추가' 버튼. 하나로 정해지지 않으면 누르지 않는다."""
    name, found = _ROW_NAMES[group], []
    tidy = lambda t: re.sub(r"[\s*]|^[-–·•]\s*", "", t or "")
    for b in scan["add_buttons"]:
        text = tidy(b["text"])
        titles = [tidy(b.get("label")), *(tidy(s) for s in b["sections"][:1])]
        if b["frame"] == 0 and (
                re.fullmatch(rf"\+?(?:{name})(?:학력)?(?:정보|사항)?(?:추가(?:하기)?)?\+?", text)
                or (re.fullmatch(r"\+?추가(?:하기)?\+?", text) and any(re.fullmatch(rf"(?:{name})(?:학력|정보|사항)?", t) for t in titles))):
            found.append(b)
    return found[0] if len(found) == 1 else None


def next_row(scan, mappings, master, clicks, opened=()):
    """더 필요한 행 하나. (구역, 버튼)을 돌려주고 누르지는 않는다."""
    for group in _ROW_NAMES:
        mine = [m for m in mappings if (m.key or "").startswith(group + ".")]
        if group in LIST_GROUPS:
            shown, wanted = max((m.index + 1 for m in mine), default=0), len(master.lists.get(group, []))
        else:
            shown = 1 if any(m.sure for m in mine) or any(m.field.get("school_group") == group for m in mappings) else 0
            wanted = 1 if master.value(group + ".name") else 0
        # 사용자가 이미 적은 목록에는 행을 더하지 않는다. 어느 항목이 빠졌는지 알 수 없다.
        if group in LIST_GROUPS and any(m.field["filled"] and m.key != "activity.type" and not clicks[group]
                                        and (m.field["frame"], m.field["selector"]) not in opened for m in mine):
            continue
        if shown < wanted and clicks[group] < wanted and (button := _add_button(scan, group)):
            return group, button
    if clicks["major"] < 2:
        kinds = [m for m in mappings if m.field.get("major_row") is not None and m.field["type"] == "buttons"]
        wanted = 1 + bool(master.value("univ.double_major_type"))
        found = [b for b in scan["add_buttons"] if b["frame"] == 0 and normalize(b.get("label", "")) == "전공"
                 and re.fullmatch(r"\+?\s*추가하기", b["text"])]
        if master.value("univ.major") and len(kinds) < wanted and len(found) == 1:
            return "major", found[0]
    return None


def press_add(page, button):
    box = page.locator(button["selector"])
    if box.count() == 1 and box.evaluate("e=>e.tagName==='DIV'"):
        # 글자가 정해진 구역 이름뿐일 때만 스캐너가 넘긴다. 누르기 직전에 한 번 더 확인한다
        if re.sub(r"[\s+]", "", box.inner_text()) not in ("학내외활동", "수상경력", "교육이수사항") or box.locator("a,button,input").count():
            raise Stop("행 추가 상자의 모양이 달라졌습니다")
        box.evaluate("e=>window.__awEducation(e)")
        return
    click_education(page.locator(button["selector"]), re.escape(re.sub(r"\s", "", button["text"])))
