"""학교·전공 검색과 학력 행 추가. 같은 사이트에서 정확히 한 건만 고른다."""

import re

from playwright.sync_api import Error

from .guard import LOOKUPS, Guard, Stop, click_education, origin

SCHOOLS = {"highschool.name", "univ.name"}
MAJORS = {"univ.major", "univ.double_major", "univ.minor"}
_REGIONS = {"서울특별": "서울", "부산광역": "부산", "대구광역": "대구", "인천광역": "인천", "광주광역": "광주",
            "대전광역": "대전", "울산광역": "울산", "세종특별자치": "세종", "경기": "경기", "강원특별자치": "강원", "강원": "강원",
            "충청북": "충북", "충청남": "충남", "전라북": "전북", "전북특별자치": "전북", "전라남": "전남",
            "경상북": "경북", "경상남": "경남", "제주특별자치": "제주", "제주": "제주"}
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
        subject = r"(?:대학교|대학)?(?:주|복수(?:\(이중\))?|이중|부)?(?:전공|학과)"
    pattern = rf"(?:{subject}명?)?(?:검색|찾기|조회)(?:레이어|팝업|새창|열기)*"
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
        if not query.evaluate(r"""e=>/학교|학과|전공|검색|sch|major|mjr|query|keyword/i.test(
          [e.id,e.name,e.title,e.placeholder,e.getAttribute('aria-label')].join(' '))"""):
            continue
        layer = None  # 확인 버튼까지 포함하도록 가장 바깥 레이어를 쓴다
        for n in range(1, 10):
            group = query.locator(f"xpath=ancestor::*[{n}]")
            if not group.count() or group.evaluate("e=>e.matches('html,body')") or group.locator(QUERY).count() > 1:
                break
            if group.evaluate("e=>e.matches('[class*=pop i],[class*=layer i],[id*=pop i],[id*=layer i]')"):
                layer = group
            elif layer is None and group.locator("table,ul,[role=listbox]").count() and _matching(group, "검색|조회"):
                return group, query, None
        if layer:
            return layer, query, None
    raise Stop("학교 검색창의 입력란을 식별하지 못했습니다")


def _region(text):
    """'서울특별시', '경기도', '서울'을 같은 짧은 이름으로 맞춘다."""
    short = re.sub(r"(시|도)$", "", re.sub(r"\s", "", text or ""))
    return _REGIONS.get(short) or (short if short in _REGIONS.values() else None)


def _candidates(scope):
    return scope.locator(CONTROL).evaluate_all(
        "els=>els.map(e=>({text:e.innerText.trim(), data:Object.values(e.dataset)}))")


def _settled(scope):
    """검색 전 목록이 남아 있을 수 있어, 목록이 더 바뀌지 않을 때까지 기다린다."""
    page = scope if hasattr(scope, "context") else scope.page
    previous = None
    for _ in range(12):
        page.wait_for_timeout(500)
        current = _candidates(scope)
        if current == previous:
            return current
        previous = current
    raise Stop("검색 결과가 계속 바뀌어 고르지 않았습니다")


def _campus(rows, value, region):
    """소재지가 함께 나오는 결과에서 고를 번호. 소재지 정보가 없으면 None."""
    named = [i for i, r in enumerate(rows) if re.fullmatch(re.escape(value) + r"(\s*\([^)]*\))?", r["text"])]
    places = {i: {p for d in rows[i]["data"] if (p := _region(d))} for i in named}
    if not any(places.values()):
        return None
    wanted = _region(region)
    if not wanted:
        raise Stop("동명 학교를 구별할 소재지가 마스터에 없습니다")
    match = [i for i in named if wanted in places[i]]
    exact = [i for i in match if rows[i]["text"] == value]
    if len(match) != 1 and len(exact) != 1:
        raise Stop("이름과 소재지가 모두 맞는 학교를 하나로 정하지 못했습니다")
    return (match if len(match) == 1 else exact)[0]


def _select_result(scope, value, region=None, *, school=False):
    """고른 항목의 이름을 돌려준다."""
    if school:
        rows = _settled(scope)
        index = _campus(rows, value, region)
        if index is not None:
            name = rows[index]["text"]
            click_education(scope.locator(CONTROL).nth(index), re.escape(re.sub(r"\s", "", name)))
            return name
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
    return value


def _confirm(scope):
    """목록에서 고른 뒤 확인을 한 번 더 눌러야 하는 검색창."""
    buttons = _matching(scope, "확인|선택완료|적용") if scope.is_visible() else []
    if len(buttons) == 1:
        click_education(buttons[0], "확인|선택완료|적용")


def _close(scope):
    """실패한 검색창이 화면을 가려 다른 칸까지 막지 않게 닫는다."""
    try:
        if scope.is_visible():
            buttons = scope.locator('a[class*="close" i]:visible,button[type=button][class*="close" i]:visible')
            if buttons.count() == 1:
                buttons.evaluate("e => window.__awEducation ? window.__awEducation(e) : e.click()")
                scope.page.wait_for_timeout(500)  # 닫히는 동안 검색창 안의 칸이 지원서 칸으로 읽히지 않게 한다
    except Error:
        pass


def lookup(frame, m, value):
    context = frame.page.context
    LOOKUPS.add(context)
    try:
        return _lookup(frame, m, value)
    finally:
        LOOKUPS.discard(context)


def _lookup(frame, m, value):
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
    try:
        # 재시도할 때는 앞서 넣은 검색어가 남아 있을 수 있다
        if query.input_value() not in ("", value) or not value.isprintable():
            raise Stop("학교·전공 검색어를 직접 확인하세요")
        return _search(frame, m, value, field, scope, query, popup)
    except (Stop, Error):
        if not popup:
            _close(scope)
        raise


def _choose_track(scope, m):
    """전공계열을 먼저 고르게 하는 검색창. 어느 계열인지는 마스터에 적힌 값만 쓴다."""
    selects = scope.locator("select:visible")
    if m.key not in MAJORS or selects.count() != 1:
        return
    options = selects.evaluate("s=>[...s.options].map(o=>o.text.trim())")
    if not any("계열" in o for o in options):
        return
    if not m.track:
        raise Stop("전공계열이 마스터에 없어 직접 선택해야 합니다")
    # '공학계열'을 따로 두지 않고 '이공계열'로 묶은 사이트가 있다
    track = "이공계열" if m.track == "공학계열" and m.track not in options else m.track
    if options.count(track) != 1:
        raise Stop("마스터의 전공계열과 같은 선택지가 없습니다")
    selects.select_option(label=track, timeout=2000)


def _search(frame, m, value, field, scope, query, popup):
    _choose_track(scope, m)
    query.fill(value, timeout=2000)
    buttons = _matching(scope, r"(?:학교|고등학교|대학교|전공|학과)?(?:검색|조회|찾기)")
    if len(buttons) > 1:
        raise Stop("검색 버튼이 여러 개입니다")
    if buttons:
        click_education(buttons[0], r"(?:학교|고등학교|대학교|전공|학과)?(?:검색|조회|찾기)")
    chosen = value
    try:
        chosen = _select_result(scope, value, m.region, school=m.key in SCHOOLS and not popup)
        if not popup:
            _confirm(scope)
    except Error:
        if not popup or not popup.is_closed():
            raise Stop("일치하는 검색 결과를 확인하지 못했습니다")
    for _ in range(15):
        frame.page.wait_for_timeout(100)
        if field.input_value(timeout=1500).strip() == chosen.strip():
            if not popup:
                # 닫히는 동안 검색창 안의 칸이 지원서 칸으로 읽히지 않게 한다
                try:
                    scope.wait_for(state="hidden", timeout=2500)
                except Error:
                    raise Stop("학교·전공을 고른 뒤에도 검색창이 닫히지 않았습니다")
                return chosen
            if popup.is_closed():
                return chosen
    raise Stop("선택한 학교·전공이 원래 입력란에 반영되지 않았습니다")


def expand_school(page, scan, mappings, master):
    for group, title in (("highschool", "고등학교"), ("univ", "대학교?")):
        if not master.value(group + ".name"):
            continue
        if any(m.field.get("school_group") == group or (m.sure and (m.key or "").startswith(group+".") and m.key != "univ.degree") for m in mappings):
            continue
        buttons = []
        for item in scan["add_buttons"]:
            if item["frame"]:
                continue
            name = re.sub(r"\s", "", item["text"])
            if re.fullmatch(rf"\+?{title}(?:학력|정보|학력정보)?추가(?:하기)?", name):
                buttons.append(item)
            elif re.fullmatch(rf"\+?{title}\*?", name):  # 스캐너가 학력 구역의 추가 버튼으로 확인한 것
                buttons.append(item)
            elif re.fullmatch(r"\+?추가(?:하기)?", name) and item["sections"] and re.fullmatch(title, item["sections"][0]):
                buttons.append(item)
        if len(buttons) == 1:
            click_education(page.locator(buttons[0]["selector"]), rf"\+?(?:(?:{title}(?:학력|정보|학력정보)?)?추가(?:하기)?|{title}\*?)")
            return group
    return None
