"""학교·전공 검색과 학력 행 추가. 같은 사이트에서 정확히 한 건만 고른다."""

import re

from playwright.sync_api import Error

from .guard import Guard, Stop, click_education, origin

SCHOOLS = {"highschool.name", "univ.name"}
MAJORS = {"univ.major", "univ.double_major", "univ.minor"}
CONTROL = 'a:visible,button[type=button]:visible,input[type=button]:visible'
QUERY = 'input:is([type=text],[type=search],:not([type])):visible:enabled:not([readonly])'


def _matching(scope, pattern):
    controls = scope.locator(CONTROL)
    names = controls.evaluate_all("""els=>els.map(e=>[e.innerText,e.title,e.getAttribute('aria-label'),
      e.querySelector('img')?.alt,e.tagName==='INPUT'?e.value:''].filter(Boolean))""")
    return [controls.nth(i) for i, labels in enumerate(names)
            if any(re.fullmatch(pattern, re.sub(r"\s", "", s), re.I) for s in labels)]


def _opener(field, key):
    subject = r"(?:고등학교|고교|학교)" if key == "highschool.name" else r"(?:대학교|대학|학교)"
    if key in MAJORS:
        subject = r"(?:대학교|대학)?(?:주|복수|부)?(?:전공|학과)"
    pattern = rf"(?:{subject}명?)?(?:검색|찾기|조회)(?:팝업|새창|열기)*"
    for level in range(1, 6):
        box = field.locator(f"xpath=ancestor::*[{level}]")
        if not box.count() or box.evaluate("e=>e.matches('body,html,form,table,tbody')"):
            break
        buttons = _matching(box, pattern)
        if len(buttons) == 1:
            return buttons[0], pattern
        if len(buttons) > 1:
            break
    return None, pattern


def _search_scope(frame, pages, previous):
    page = frame.page
    for _ in range(25):
        page.wait_for_timeout(120)
        new = [p for p in page.context.pages if p not in pages]
        if len(new) > 1:
            break
        if new:
            popup = new[0]
            if popup.url == "about:blank":
                continue
            if origin(popup.url) != origin(page.url) or popup.opener() != page:
                raise Stop("다른 사이트의 학교 검색창은 직접 확인하세요")
            if popup.locator(QUERY).count() == 1:
                return popup, popup.locator(QUERY), popup
            continue
        dialog = frame.locator('dialog:visible,[role=dialog]:visible,[aria-modal=true]:visible')
        if dialog.count() == 1 and dialog.locator(QUERY).count() == 1:
            return dialog, dialog.locator(QUERY), None
        # 일반 div 레이어를 쓰는 채용 사이트에서는 새로 표시된 입력란만 사용한다.
        fields = frame.locator(QUERY)
        if fields.count() != len(previous) + 1:
            continue
        added = [i for i in range(fields.count()) if not fields.nth(i).evaluate(
            "(e,old)=>old.includes(e)", previous)]
        if len(added) != 1:
            continue
        query = fields.nth(added[0])
        if not query.evaluate(r"""e=>/학교|학과|전공|검색|sch|major|query|keyword/i.test(
          [e.id,e.name,e.title,e.placeholder,e.getAttribute('aria-label')].join(' '))"""):
            continue
        for n in range(1, 8):
            group = query.locator(f"xpath=ancestor::*[{n}]")
            if not group.count() or group.evaluate("e=>e.matches('html,body')") or group.locator(QUERY).count() > 1:
                break
            if group.evaluate("e=>e.matches('[class*=pop i],[class*=layer i],[id*=pop i],[id*=layer i]')"):
                return group, query, None
            if group.locator("table,ul,[role=listbox]").count() and _matching(group, "검색|조회"):
                return group, query, None
    raise Stop("학교 검색창의 입력란을 식별하지 못했습니다")


def _select_result(scope, value):
    exact = re.compile(r"^\s*" + re.escape(value) + r"\s*$")
    cells = scope.locator("td:visible,[role=cell]:visible").filter(has_text=exact)
    options = scope.locator(CONTROL + ",[role=option]:visible").filter(has_text=exact)
    cells.or_(options).first.wait_for(timeout=3500)
    if cells.count() > 1 or options.count() > 1:
        raise Stop("동명 학교·전공이 여러 건입니다. 캠퍼스와 소재지를 직접 확인하세요")
    if options.count() == 1:
        click_education(options, re.escape(re.sub(r"\s", "", value)))
    elif cells.count() == 1:
        row = cells.locator("xpath=ancestor::tr[1]")
        buttons = _matching(row, "선택")
        if len(buttons) != 1:
            raise Stop("검색 결과의 선택 버튼을 확인하세요")
        click_education(buttons[0], "선택")
    else:
        raise Stop("정확히 일치하는 학교·전공이 없습니다")


def lookup(frame, m, value):
    field = frame.locator(m.field["selector"])
    if field.count() != 1 or not field.evaluate("e=>e.tagName==='INPUT' && !e.value"):
        raise Stop("학교·전공 입력란 상태가 달라졌습니다")
    button, pattern = _opener(field, m.key)
    previous = frame.locator(QUERY).element_handles()
    pages = frame.page.context.pages
    if button:
        click_education(button, pattern)
    elif field.evaluate("e=>e.readOnly && (e.hasAttribute('onclick') || e.hasAttribute('aria-haspopup'))"):
        field.click(timeout=1500)
    else:
        raise Stop("학교·전공 검색 링크를 찾지 못했습니다")
    scope, query, popup = _search_scope(frame, pages, previous)
    if popup:
        Guard(popup).check()
    if query.input_value() or not value.isprintable():
        raise Stop("학교·전공 검색어를 직접 확인하세요")
    query.fill(value, timeout=2000)
    buttons = _matching(scope, r"(?:학교|고등학교|대학교|전공|학과)?(?:검색|조회|찾기)")
    if len(buttons) > 1:
        raise Stop("검색 버튼이 여러 개입니다")
    if buttons:
        click_education(buttons[0], r"(?:학교|고등학교|대학교|전공|학과)?(?:검색|조회|찾기)")
    try:
        _select_result(scope, value)
    except Error:
        if not popup or not popup.is_closed():
            raise Stop("일치하는 검색 결과를 확인하지 못했습니다")
    for _ in range(15):
        frame.page.wait_for_timeout(100)
        if field.input_value(timeout=1500).strip() == value.strip():
            if not popup or popup.is_closed():
                return
    raise Stop("선택한 학교·전공이 원래 입력란에 반영되지 않았습니다")


def expand_school(page, scan, mappings, master):
    for group, title in (("highschool", "고등학교"), ("univ", "대학교")):
        if not master.value(group + ".name"):
            continue
        if any(m.field.get("school_group") == group or (m.key or "").startswith(group+".") for m in mappings):
            continue
        buttons = []
        for item in scan["add_buttons"]:
            if item["frame"]:
                continue
            name = re.sub(r"\s", "", item["text"])
            if re.fullmatch(rf"\+?{title}(?:학력|정보)?추가", name):
                buttons.append(item)
            elif re.fullmatch(r"\+?추가", name) and item["sections"][:1] == [title]:
                buttons.append(item)
        if len(buttons) == 1:
            click_education(page.locator(buttons[0]["selector"]), rf"\+?(?:{title}(?:학력|정보)?)?추가")
            return group
    return None
