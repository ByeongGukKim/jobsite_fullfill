"""따로 열리는 창: 검색창, 우편번호 창, 달력. 결과가 하나로 정해질 때만 고른다."""

from __future__ import annotations

import re

from playwright.sync_api import Error

from .guard import LOOKUPS, POSTCODE, Stop, origin
from .mapper import normalize
from .schools import MAJORS, SCHOOLS, _region
from .values import address_key, choose_option, same

_VISIBLE = "const vis=e=>e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden';"
_BOXES = "[role=dialog],dialog,[class*=modal i],[class*=popup i],[class*=layer i]"


def _press(el):
    """가려진 요소도 누를 수 있게 사이트의 클릭 처리기를 직접 부른다. 저장·제출 문구가 있으면 화면 쪽 보호 장치가 막는다."""
    el.evaluate("e => window.__awEducation ? window.__awEducation(e) : e.click()")


def _remember(frame):
    frame.evaluate(f"() => {{{_VISIBLE} for (const e of document.querySelectorAll('*')) e.__awSeen = vis(e);}}")


def _new_box(frame):
    """방금 열린 검색창. 글자를 칠 칸이 있는 가장 바깥 상자."""
    return frame.evaluate_handle(f"""() => {{{_VISIBLE}
      return [...document.querySelectorAll('{_BOXES}')].find(e => vis(e) && !e.__awSeen
        && [...e.querySelectorAll('input')].some(i => vis(i) && !i.disabled && !i.readOnly && ['text','search'].includes(i.type))) || null;
    }}""").as_element()


def _opener(field, kind, words):
    if kind == "click":
        return field.element_handle()
    return field.evaluate_handle(f"""(e, a) => {{{_VISIBLE}
      const text = b => (b.innerText || '').replace(/\\s/g, '');
      for (let n = e.parentElement, i = 0; n && i < 7 && !n.matches('body,form,table'); n = n.parentElement, i++) {{
        const bs = [...n.querySelectorAll('button[type=button],input[type=button]')].filter(b => vis(b) && !b.disabled);
        const named = bs.filter(b => new RegExp(a.words).test(text(b) || b.value || ''));
        if (named.length) return named.length === 1 ? named[0] : null;
        if (a.icon && i < 3 && bs.length === 1 && !text(bs[0]) && bs[0].querySelector('img,svg')) return bs[0];
      }}
      return null;
    }}""", {"words": words, "icon": kind == "icon"}).as_element()


def _close(frame, box):
    try:
        if not box.evaluate("e=>e.isConnected && e.getClientRects().length>0"):
            return
        button = box.evaluate_handle(f"""e => {{{_VISIBLE}
          const bs = [...e.querySelectorAll('button[type=button],a[class*=close i]')].filter(vis);
          const t = b => ((b.innerText || '') + (b.getAttribute('aria-label') || '')).trim();
          return bs.find(b => /^(닫기|취소|close)$/i.test(t(b)) || /(^|[\\s_-])close/i.test(b.className)) || (bs.length && !t(bs[bs.length-1]) ? bs[bs.length-1] : null);
        }}""").as_element()
        if button:
            _press(button)
        frame.page.wait_for_timeout(500)
        if box.evaluate("e=>e.isConnected && e.getClientRects().length>0"):
            frame.page.keyboard.press("Escape")
            frame.page.wait_for_timeout(400)
    except Error:
        pass


_ROWS = f"""e => {{{_VISIBLE}
  const tidy = t => (t || '').replace(/\\s+/g, ' ').trim();
  let rows = [...e.querySelectorAll('[class*=grid_row]')].filter(r => vis(r) && /(^|\\s)\\S*grid_row(\\s|$)/.test(r.className));
  if (!rows.length) rows = [...e.querySelectorAll('li button,li a,[role=option]')].filter(vis);
  if (!rows.length) rows = [...e.querySelectorAll('tbody tr')].filter(r => vis(r) && r.querySelector('td') && r.querySelector('button,a'));
  if (!rows.length) rows = [...e.querySelectorAll('li')].filter(r => vis(r) && getComputedStyle(r).cursor === 'pointer');
  e.__awRows = rows;
  return rows.map(r => {{
    const cells = [...r.querySelectorAll('[class*=row_cell],td')].map(c => tidy(c.innerText));
    if (!cells.length && r.matches('li') && !r.querySelector('button,a'))
      cells.push(...[...r.querySelectorAll('p,span')].filter(c => !c.children.length).map(c => tidy(c.innerText)));
    const place = tidy(r.querySelector('i,small')?.innerText), full = tidy(r.innerText);
    return {{cells: cells.length ? cells : [full], name: place && full.endsWith(place) ? tidy(full.slice(0, -place.length)) : cells[0] ?? full, place}};
  }});
}}"""


def _results(frame, box, query):
    """검색어를 넣고 결과가 더 바뀌지 않을 때까지 기다린다."""
    field = box.evaluate_handle(f"""e => {{{_VISIBLE}
      return [...e.querySelectorAll('input')].find(i => vis(i) && !i.disabled && !i.readOnly && ['text','search'].includes(i.type)) || null}}""").as_element()
    if field is None:
        raise Stop("검색창의 입력란을 찾지 못했습니다")
    before = box.evaluate(_ROWS)
    field.fill(query, timeout=2000)
    button = field.evaluate_handle(f"""(i, box) => {{{_VISIBLE}
      for (let n = i.parentElement; n && box.contains(n); n = n.parentElement) {{
        const b = [...n.querySelectorAll('button[type=button]')].find(b => vis(b) && (i.compareDocumentPosition(b) & 4));
        if (b) {{ const t = b.innerText.replace(/\\s/g, ''); return /^(검색|조회|찾기)$/.test(t) || (!t && b.querySelector('img,svg')) ? b : null; }}
      }}
      return null}}""", box).as_element()
    if button is None:
        raise Stop("검색창의 검색 버튼을 찾지 못했습니다")
    _press(button)
    previous, calm = None, 0
    for n in range(16):
        frame.page.wait_for_timeout(300)
        rows = box.evaluate(_ROWS)
        calm = calm + 1 if rows == previous else 0
        previous = rows
        # 앞선 검색 결과가 잠깐 남아 있을 수 있어, 그대로면 더 오래 기다린다
        if calm >= 2 and ((rows and rows != before) or n >= 7):
            break
    return previous or []


def _school_index(rows, value, region):
    """'○○대학교 자연과학캠퍼스 / 경기'처럼 소재지가 함께 나오면 마스터의 소재지와 맞는 캠퍼스를 고른다."""
    named = [i for i, r in enumerate(rows) if re.fullmatch(re.escape(value) + r"(\s*\([^)]*\)|\s*\S*캠퍼스)?", r["name"])]
    if any(rows[i]["place"] for i in named):
        wanted = _region(region)
        if not wanted:
            raise Stop("동명 학교를 구별할 소재지가 마스터에 없습니다")
        named = [i for i in named if _region(rows[i]["place"]) == wanted]
    exact = [i for i in named if rows[i]["name"] == value]
    found = exact if exact else named if any(r["place"] for r in rows) else []
    if len(found) != 1:
        raise Stop("이름과 소재지가 모두 맞는 학교를 하나로 정하지 못했습니다")
    return found[0]


def _major_index(rows, value):
    found = []
    for i, r in enumerate(rows):
        match = re.fullmatch(r"(.*?)\s*(?:\[(.*)\])?", r["name"])
        if match.group(1) == value and not re.search(r"대학원|전문|상업|고등", match.group(2) or ""):
            found.append(i)
    if len(found) != 1:
        raise Stop("정확히 일치하는 전공이 없거나 여러 건입니다")
    return found[0]


def search(frame, m, value):
    field = frame.locator(m.field["selector"])
    if field.count() != 1 or field.input_value():
        raise Stop("검색 칸의 상태가 달라졌습니다")
    opener = _opener(field, m.field["lookup"], r"^(검색|찾기)$")
    if opener is None:
        raise Stop("검색창을 여는 버튼을 찾지 못했습니다")
    context, page = frame.page.context, frame.page
    LOOKUPS.add(context)
    box = None
    try:
        _remember(frame)
        _press(opener)
        for _ in range(25):
            page.wait_for_timeout(200)
            if box := _new_box(frame):
                break
        else:
            raise Stop("검색창이 열리지 않았습니다")
        page.wait_for_timeout(400)
        index = None
        for query in (m.aliases or (value,)):
            rows = _results(frame, box, query)
            if m.key in SCHOOLS:
                index = _school_index(rows, value, m.region)
            elif m.key in MAJORS:
                index = _major_index(rows, value)
            elif m.key == "person.nationality":
                index = choose_option(m.key, value, [r["name"] for r in rows])
            else:
                for name in (m.aliases or (value,)):
                    same_name = [i for i, r in enumerate(rows) if normalize(r["name"]) == normalize(name)]
                    if len(same_name) == 1:
                        index = same_name[0]
                        break
            if index is not None:
                break
        if index is None:
            raise Stop("검색 결과에서 정확히 일치하는 항목을 하나로 정하지 못했습니다")
        name = rows[index]["name"]
        _press(box.evaluate_handle("(e,i)=>{const r=e.__awRows[i];return r.querySelector('[class*=row_cell]')||r}", index).as_element())
        for _ in range(20):
            page.wait_for_timeout(150)
            shown = field.input_value(timeout=1500).strip()
            if shown and not box.evaluate("e=>e.isConnected && e.getClientRects().length>0"):
                plain = re.sub(r"\s*\[.*\]$", "", name)
                if normalize(shown) not in (normalize(name), normalize(plain), normalize(value)):
                    raise Stop("고른 결과와 다른 값이 들어갔습니다")
                return shown
        raise Stop("고른 검색 결과가 등록되지 않았습니다")
    finally:
        if box:
            _close(frame, box)
        LOOKUPS.discard(context)


def _kakao(page, before):
    for p in page.context.pages:
        if p == page or p not in before:
            for f in p.frames:
                host = origin(f.url)[1] or ""
                if POSTCODE.fullmatch(host):
                    return f
    return None


def postcode(frame, m, master):
    """우편번호와 기본주소를 함께 채운다. 우편번호와 도로명주소가 모두 마스터와 같을 때만 고른다."""
    zipcode, address = master.value("person.zipcode"), master.value("person.address")
    road = re.search(r"\S+(?:로|길)\s*\d+(?:-\d+)?$", address or "")
    if not zipcode or not road:
        raise Stop("마스터의 우편번호 또는 도로명주소를 확인하세요")
    field = frame.locator(m.field["selector"])
    if field.count() != 1 or field.input_value():
        raise Stop("주소 칸의 상태가 달라졌습니다")
    opener = _opener(field, "icon", r"^(우편번호|주소)?(찾기|검색|조회)$|^(우편번호|주소)(입력|찾기|검색)$")
    if opener is None:
        raise Stop("주소 검색 버튼을 찾지 못했습니다")
    page, context = frame.page, frame.page.context
    before, box, found = set(context.pages), None, None
    LOOKUPS.add(context)
    try:
        _remember(frame)
        _press(opener)
        for _ in range(30):
            page.wait_for_timeout(200)
            if (found := _kakao(page, before)) or (box := _new_box(frame)):
                break
        else:
            raise Stop("주소 검색창이 열리지 않았습니다")
        if found is None:  # 상자가 먼저 그려지고 안쪽의 우편번호 서비스가 늦게 뜨는 사이트
            page.wait_for_timeout(700)
            found = _kakao(page, before)
        if found:
            _pick_kakao(page, before, found, zipcode, address, road.group())
        else:
            rows = _results(frame, box, road.group())
            # 우편번호를 보여주지 않는 목록은 주소만 비교하고, 들어간 뒤 우편번호까지 확인한다
            coded = any(re.fullmatch(r"\d{5}", c) for r in rows for c in r["cells"])
            hits = [i for i, r in enumerate(rows) if (zipcode in r["cells"] or not coded)
                    and any(address_key(c) == address_key(address) for c in r["cells"])]
            if len(hits) != 1:
                raise Stop("마스터의 주소와 정확히 같은 검색 결과가 없습니다")
            _press(box.evaluate_handle("(e,i)=>{const r=e.__awRows[i];return r.querySelector('[class*=row_cell]')||r}", hits[0]).as_element())
            _agree(frame, box, field)
        for _ in range(25):
            page.wait_for_timeout(200)
            shown = field.input_value(timeout=1500)
            if shown and set(context.pages) <= before:
                break
        else:
            raise Stop("고른 주소가 지원서에 들어가지 않았습니다")
        if not same(m.key, zipcode if m.key == "person.zipcode" else address, shown):
            raise Stop("들어간 주소가 마스터와 다릅니다")
        return shown
    except Stop:
        for p in set(context.pages) - before:
            p.close()
        raise
    finally:
        if box is None and found and found.page == page and not found.is_detached():
            # 지원서 안에 겹쳐 띄운 우편번호 창. 새 창으로 뜬 것은 고르면 스스로 닫힌다
            try:
                while found.parent_frame not in (None, frame):
                    found = found.parent_frame
                box = found.frame_element().evaluate_handle(
                    f"e => e.closest('{_BOXES}') || e.parentElement?.parentElement").as_element()
            except Error:
                pass
        if box:
            _close(frame, box)
        LOOKUPS.discard(context)


def _agree(frame, box, field):
    """고른 뒤 '확인'을 한 번 더 눌러야 하는 주소창."""
    frame.page.wait_for_timeout(700)
    if field.input_value(timeout=1500) or not box.evaluate("e=>e.isConnected && e.getClientRects().length>0"):
        return
    button = box.evaluate_handle(f"""e => {{{_VISIBLE}
      const bs = [...e.querySelectorAll('button[type=button]')].filter(b => vis(b) && !b.disabled && b.innerText.trim() === '확인');
      return bs.length === 1 ? bs[0] : null}}""").as_element()
    if button:
        _press(button)


def _pick_kakao(page, before, found, zipcode, address, road):
    query = found.locator("#region_name")
    query.wait_for(timeout=5000)
    query.focus()
    query.press_sequentially(road, delay=30)
    page.wait_for_timeout(300)
    query.press("Enter")
    for _ in range(25):
        page.wait_for_timeout(200)
        try:
            found = _kakao(page, before) or found
            rows = found.evaluate("""() => [...document.querySelectorAll('li.list_post_item')].map(e =>
              [e.dataset.zonecode, e.querySelector('.main_road .txt_address')?.dataset.addr || ''])""")
        except Error:
            continue  # 결과 화면으로 넘어가는 중
        if rows:
            break
    else:
        raise Stop("주소 검색 결과가 나오지 않았습니다")
    hits = [i for i, (code, text) in enumerate(rows) if code == zipcode and address_key(text) == address_key(address)]
    if len(hits) != 1:
        raise Stop("마스터의 주소와 정확히 같은 검색 결과가 없습니다")
    found.locator("li.list_post_item").nth(hits[0]).locator(".main_road button.link_post").first.click(timeout=3000)


def calendar(frame, m, value):
    """jQuery UI와 react-datepicker 달력. 두 달력이 아니면 False."""
    year, month, day = map(int, value.split("."))
    field, page = frame.locator(m.field["selector"]), frame.page
    ui, react = frame.locator(".ui-datepicker:visible"), frame.locator(".react-datepicker:visible")
    for _ in range(8):
        if ui.count() or react.count():
            break
        page.wait_for_timeout(100)
    try:
        if ui.count() == 1:
            years, months = ui.locator("select.ui-datepicker-year"), ui.locator("select.ui-datepicker-month")
            if years.count() and months.count():
                years.select_option(value=str(year), timeout=2000)
                ui.locator("select.ui-datepicker-month").select_option(value=str(month - 1), timeout=2000)
            else:
                _turn(page, ui, ".ui-datepicker-title", ".ui-datepicker-prev", ".ui-datepicker-next", year, month)
            cell = ui.locator(f"td[data-month='{month - 1}'][data-year='{year}'] a").filter(has_text=re.compile(rf"^\s*{day}\s*$"))
        elif react.count() == 1:
            picks_month = react.locator(".react-datepicker__month-text").count() > 0
            _turn(page, react, ".react-datepicker__current-month,.react-datepicker__header", ".react-datepicker__navigation--previous",
                  ".react-datepicker__navigation--next", year, None if picks_month else month)
            cell = (react.locator(f".react-datepicker__month-text.react-datepicker__month-{month - 1}") if picks_month else
                    react.locator(f".react-datepicker__day--{day:03d}:not(.react-datepicker__day--outside-month)"))
        else:
            return False
        if cell.count() != 1:
            raise Stop("달력에서 날짜를 하나로 정하지 못했습니다")
        _press(cell.element_handle())
        page.wait_for_timeout(300)
        shown = field.input_value(timeout=1500)
        if not same(m.key, value, shown):
            raise Stop("달력에서 고른 날짜가 칸에 들어가지 않았습니다")
        return shown
    finally:
        if ui.count() or react.count():
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)


def _turn(page, box, title, back, forward, year, month):
    """제목의 연(월)이 목표와 같아질 때까지 앞뒤로 넘긴다."""
    for _ in range(600):
        numbers = [int(x) for x in re.findall(r"\d+", box.locator(title).first.inner_text())]
        shown_year = next((n for n in numbers if n > 1900), None)
        shown_month = next((n for n in numbers if 1 <= n <= 12), None) if month else None
        if shown_year is None or (month and shown_month is None):
            raise Stop("달력의 연도와 월을 읽지 못했습니다")
        gap = (year - shown_year) * 12 + ((month - shown_month) if month else 0)
        if not gap:
            return
        button = box.locator(back if gap < 0 else forward)
        if button.count() != 1:
            raise Stop("달력을 원하는 연도로 넘기지 못했습니다")
        _press(button.element_handle())
        page.wait_for_timeout(40)
    raise Stop("달력을 원하는 연도로 넘기지 못했습니다")
