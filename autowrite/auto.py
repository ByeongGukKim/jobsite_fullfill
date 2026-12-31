"""로그인 이후의 단계별 자동입력. 브라우저 동작은 로컬 허용 목록으로 결정한다."""

from __future__ import annotations

import re
from pathlib import Path

from playwright.sync_api import Error, Page

from . import ai, incruit, steps
from .assist import retry_advice, retry_method
from .browser import ask, scan_page, sessions
from .connect import Links
from .fill import Manual, _fill, _frame, _text, _INVALID, button_looks, radio_index
from .guard import Guard, Stop, click_button, origin, protect_submission
from .mapper import signature
from .progress import Stage, control_id, write_report
from .review import ASK, READY, Store, judge, redact
from .values import candidates, choose_option, kept, same
from .catalog import BY_KEY, LIST_GROUPS
from .widgets import fill_widget, next_row, press_add, special

_EXPIRED = re.compile(r"(?:세션|로그인)(?:이|\s*시간이)?\s*만료\s*(?:되었|됐|되어)")
_NEXT = r"다음(?:단계|페이지|으로)?|next(?:step)?"
_FINAL = re.compile(r"최종제출|지원서제출|지원완료|제출하기|^제출$|접수완료|submit|finish|finalize", re.I)
_EXCLUDE = re.compile(r"동의|약관|비밀번호|본인인증|인증코드|인증번호|보안문자|로그인|주민등록|password|captcha|otp|consent|agree|termsOfUse", re.I)


def _controls(page):
    elements = page.locator("button:visible,input:is([type=submit],[type=button]):visible,a:visible,[role=button]:visible")
    labels = elements.evaluate_all(r"""els => els.map(e =>
        [e.tagName==='INPUT'? e.value:e.innerText, e.getAttribute('aria-label'), e.title]
        .map(t => (t||'').replace(/\s/g,'')))""")
    if any(_FINAL.search(t) for row in labels for t in row):
        return None
    options = [i for i, row in enumerate(labels) if re.fullmatch(_NEXT, row[0], re.I)]
    return elements.nth(options[0]) if len(options) == 1 else None


_BODY = re.compile("학교|학력|전공|병역|자격증|경력")
_AUTH = 'input[type=password]:visible, [autocomplete=one-time-code]:visible'
_ENTRY = ("접수·인증 화면이라 입력하지 않았습니다. 인증, 동의, 비밀번호와 '지원하기'까지 직접 마치고 "
          "학력·병역 칸이 있는 지원서 본문이 나오면 다시 시작하세요.")


class Popup(Stop):
    """사이트가 띄운 창이 화면을 가리고 있다. 닫거나 사용자에게 물은 뒤 이어서 할 수 있다."""


class Leftover(Stop):
    """이 화면에 사용자가 직접 볼 칸이 남았다. 단계 탭이 있는 사이트에서는 기록해 두고 넘어갈 수 있다."""


def _next_tab(page):
    """recruiter.co.kr과 포스코 지원서의 다음 단계 탭. 최종 점검 탭은 돌려주지 않는다."""
    if posco := re.search(r"/h22a01-front/H22A600([0-4])\.html\?", page.url):
        tab = page.locator(f'a[onclick^="goTab("][href="H22A600{int(posco.group(1)) + 1}.html"]:visible')
        return tab if tab.count() == 1 else None
    now = re.search(r"/applicant/resume-form/\d+\?(?:.*&)?step=(\d+)", page.url)
    if not now:
        return None
    tabs = page.locator('nav button[data-testid="resume-form-stepper-item"]')
    n = int(now.group(1))  # step=1이 첫 탭이라 다음 탭의 순번과 같다
    if n >= tabs.count():
        return None
    tab = tabs.nth(n)
    if not re.fullmatch(r"\d+", tab.get_attribute("data-step-sn") or "") or re.search(r"최종|제출", tab.inner_text()):
        return None
    return tab


def _move(page, guard, tab):
    """탭을 눌러 지금 단계를 임시저장하고 다음 단계로 간다."""
    before = page.url
    guard.check()
    guard.moving = True
    try:
        tab.evaluate("el => window.__awEducation(el)")
        for _ in range(40):
            page.wait_for_timeout(250)
            guard.check()
            if page.url != before:
                try:
                    page.wait_for_load_state("networkidle", timeout=6000)
                except Error:
                    pass
                page.wait_for_timeout(1200)  # 새 단계의 저장 내용이 그려질 때까지
                guard.check()
                return
        raise Stop("다음 단계로 넘어가지 못했습니다. 화면의 안내를 확인하세요")
    finally:
        guard.moving = False


_CONSENT = ("약관·개인정보 동의 화면이라 아무것도 누르지 않았습니다. 내용을 읽고 직접 동의한 뒤 "
            "지원서 본문이 나오면 다시 시작하세요.")


def _consent_screen(page):
    """적을 칸 없이 동의 여부만 묻는 화면인지."""
    return page.evaluate(r"""() => {
      const shown = [...document.querySelectorAll('input,select,textarea')].filter(e => e.type !== 'hidden' && e.getClientRects().length);
      const picks = shown.filter(e => e.type === 'radio' || e.type === 'checkbox');
      return picks.length > 0 && picks.length === shown.length && /개인정보/.test(document.body.innerText)
        && picks.some(e => /동의/.test([...(e.labels || [])].map(l => l.innerText).join(' ') || e.parentElement.innerText));
    }""")


def _asks_login(frame):
    """로그인이나 인증을 요구하는 칸이 보이는지. 본문 끝에 지원서 비밀번호 칸을 둔 사이트(인크루트)의 그 칸은 뺀다."""
    return frame.locator(_AUTH).evaluate_all(r"""els => {
      const many = root => [...root.querySelectorAll('input,select,textarea')]
        .filter(e => e.getClientRects().length && !/^(hidden|submit|button|image|reset)$/.test(e.type)).length > 15;
      const own = els.filter(e => !e.form && e.type === 'password');
      return els.some(e => e.type !== 'password' || !(e.form ? many(e.form) : own.length > 1 && many(document)));
    }""")


def _entry_screen(page):
    """본문에 앞서 지원자를 등록하는 화면인지. 여기서는 아무것도 입력하거나 막지 않는다."""
    if any(frame.locator(_AUTH).count() for frame in page.frames):
        if any(_asks_login(frame) for frame in page.frames):
            return True
        fields = scan_page(page)["fields"]  # 칸이 많아도 학력·병역 칸이 없으면 가입 화면이다
        return sum(bool(_BODY.search(f["label"] + "".join(f["sections"]))) for f in fields) < 3
    names = page.locator("button:visible,input[type=button]:visible,input[type=submit]:visible,a:visible,[role=button]:visible").evaluate_all(
        "els => els.map(e => ((e.tagName === 'INPUT' ? e.value : e.innerText) || '').replace(/\\s/g, ''))")
    if (any(_FINAL.search(n) for n in names) or not any(re.fullmatch(r"지원하기|지원서작성(하기)?", n) for n in names)
            or not any(re.fullmatch(r"(이메일|메일|휴대폰|휴대전화|본인)?인증(하기|요청)?", n) for n in names)):
        return False
    fields = scan_page(page)["fields"]
    return len(fields) <= 15 and not any(
        f["type"] == "file" or _BODY.search(f["label"] + "".join(f["sections"])) for f in fields)


_OPENED = "[role=dialog]:visible,dialog:visible,[aria-modal=true]:visible"


def _dialogs(page):
    return sum(frame.locator(_OPENED).count() for frame in page.frames)


def _many_fields(page):
    """로그인이나 접수 화면보다 칸이 많은지."""
    return len(scan_page(page)["fields"]) > 10


def _check_page(page, guard):
    guard.check()
    for frame in page.frames:
        if _asks_login(frame) and not (guard.body_ok and _many_fields(page)):
            raise Stop("로그인·인증 화면에서는 직접 진행하세요")
        if frame.get_by_text(_EXPIRED).locator("visible=true").count():
            raise Stop("로그인이 만료됐습니다. 다시 로그인한 뒤 실행하세요")
    if _dialogs(page) > guard.dialogs:
        raise Popup("열려 있는 팝업을 먼저 확인하세요")


def _blind_notice(page):
    """블라인드 채용을 알리는 줄과 바로 다음 줄."""
    lines = []
    for frame in page.frames:
        text = [t.strip() for t in frame.evaluate("document.body?.innerText || ''").splitlines() if t.strip()]
        for i, line in enumerate(text):
            if "블라인드" in line:
                lines += [t[:200] for t in text[i:i+2] if t[:200] not in lines]
    return lines[:6]


def _allowed(m, guard):
    f = m.field
    return (not m.skip and not f["filled"] and (not f["disabled"] or special(m) == "postcode") and _linkable(m, guard))


def _linkable(m, guard):
    """AI에게 무슨 칸인지 물어도 되는 칸. 비밀번호·동의·인증 칸은 묻지도 채우지도 않는다."""
    f = m.field
    return (f["type"] not in ("file", "checkbox")
            and not (guard.blind_ok and f["type"] == "textarea")  # 긴 글에는 학교명 등이 섞일 수 있다
            and not _EXCLUDE.search(" ".join([f["label"], f["placeholder"], f["name"], *f["options"]]))
            and (not f["frame"] or origin(f["frame_url"]) == guard.site))


_SHOWN = """selectors => selectors.map(s => {
  const el = document.querySelector(s);
  if (!el) return '';
  if (el.tagName === 'SELECT') return el.selectedOptions[0]?.text.trim() || '';
  if (el.type === 'radio') {
    const on = el.name ? [...document.getElementsByName(el.name)].findIndex(e => e.checked) : -1;
    return on < 0 ? '' : '#' + on;
  }
  return el.matches('input:not([type=checkbox],[type=file],[type=password]),textarea') ? el.value : '';
})"""


def _shown_values(page, scan):
    """이미 채워진 칸에 보이는 값. 마스터와 비교하는 데만 쓰고 저장하거나 보내지 않는다."""
    out, frames = {}, {}
    for f in scan["fields"]:
        if f["type"] == "buttons":
            out[f["frame"], f["selector"]] = f.get("selected", "")
        elif f["filled"]:
            frames.setdefault(f["frame"], []).append(f)
    for number, fields in frames.items():
        for f, text in zip(fields, page.frames[number].evaluate(_SHOWN, [f["selector"] for f in fields])):
            if f["type"] == "radio" and text.startswith("#"):
                n = int(text[1:])
                text = f["options"][n] if n < len(f["options"]) else ""
            out[f["frame"], f["selector"]] = text
    return out


def _differs(m, shown, master):
    """기존 값이 마스터와 확실히 다른지. 모양이 달라 비교할 수 없으면 다르다고 하지 않는다."""
    text = shown.get((m.field["frame"], m.field["selector"]))
    value = m.input_value(master) if m.key and m.sure and not m.skip else None
    if not text or not value or (m.key.split(".")[0] in LIST_GROUPS and m.key != "activity.type"):
        return False
    if m.field["type"] in ("select", "radio", "buttons"):
        if m.parts > 1:
            return False
        index = choose_option(m.key, value, m.field["options"], m.aliases, m.major)
        return index is not None and "".join(m.field["options"][index].split()) != "".join(text.split())
    if m.field["type"] not in ("text", "email", "tel", "number", "date", "month") or BY_KEY[m.key].kind == "choice" or special(m) or m.key in _FREE_TEXT:
        return False
    expected = candidates(m, value, [])
    return bool(expected) and not any(same(m.key, x, text) for x in expected)


# 사이트가 캠퍼스·영문 등을 붙여 보여 주어 글자만으로는 다르다고 할 수 없는 칸
_FREE_TEXT = {"highschool.name", "univ.name", "univ.major", "univ.double_major", "univ.minor", "person.address", "person.address_detail",
              "person.nationality", "person.name_en", "person.name_en_first", "person.name_en_last"}


def _snapshot(page, master, store, guard, own_rows=None, opened=(), picked=(), links=None):
    _check_page(page, guard)
    scan = redact(scan_page(page), master)
    if incruit.is_incruit(page.url):
        scan["incruit"] = guard.incruit = incruit.prepare(page, guard.incruit)
    if scan["failed_frames"]:
        guard.note("읽지 못한 프레임이 있어 그 안의 칸은 직접 확인해야 함")
    if scan["blind"] and not guard.blind_ok:
        raise Stop("블라인드 채용 안내가 있어 확인이 필요합니다")
    for f in scan["fields"]:
        if f["pick"] and not f["frame"]:
            counts = f["picked_before"] = {}
            for key, box in picked:
                if box.evaluate("(b,s)=>{const f=document.querySelector(s);return b.isConnected&&!!f&&!!(b.compareDocumentPosition(f)&4)}", f["selector"]):
                    counts[key] = counts.get(key, 0) + 1
    mappings, _ = judge(scan, master, store, {}, False, suggestions={}, links=links, own_rows=own_rows,
                        shown=(shown := _shown_values(page, scan)), opened=opened)
    return scan, mappings, shown


def _shape(scan):
    return tuple((f["frame"], f["type"], f["label"], f["placeholder"], tuple(f["sections"]))
                 for f in scan["fields"])


def _readback(target):
    return target.evaluate("""el => {
      if (el.tagName === 'SELECT') return el.selectedOptions[0]?.text.trim() || '';
      if (el.matches('input:not([type=radio]),textarea')) return el.value;
      return el.innerText;
    }""")


def _shown(frame, field, target):
    if field["type"] == "radio":
        return str(radio_index(frame, field))
    return "\n".join(button_looks(frame, field)) if field["type"] == "buttons" else _readback(target)


def _attempt(page, m, value, mappings, method, master):
    frame = _frame(page, m.field)
    target = frame.locator(m.field["selector"])
    kind = special(m)
    if target.count() != 1 or not (target.is_enabled() or kind == "postcode"):
        raise Manual("입력 대상이 변경됨")
    if m.field["type"] != "radio" and not target.is_visible():
        raise Manual("입력 대상이 보이지 않음")
    if target.evaluate("""e=>!!e.closest('a,button:not([type=button]),[role=dialog]')
          || e.matches('input:is([type=password],[type=file],[type=hidden],[type=submit])')"""):
        raise Manual("허용되지 않은 입력 대상")
    formats = [x.field["value_format"] for x in mappings if x.field.get("value_format")]
    if kind:
        value = fill_widget(frame, m, value, kind, master) or value
        if m.picked:
            return value
    elif method == "type":
        _text(target, m, value, formats, sequential=True)
    else:
        _fill(frame, m, value, formats)
    actual = _shown(frame, m.field, target)
    if m.field["type"] in ("text", "email", "tel", "number", "date", "month", "textarea"):
        expected = [value] if kind else candidates(m, value, formats)
        if not any(same(m.key, candidate, actual) for candidate in expected):
            raise Manual("입력 결과가 마스터 값과 다름")
    return actual


def _verify(page, stage, done):
    stage.verified.clear()
    for key, (master_key, value) in list(done.items()):
        m = stage.fields[key]
        reason = ""
        if m.picked:
            try:
                if not (m.picked.evaluate("e=>e.isConnected") and value in m.picked.inner_text().split("\n")):
                    reason = "골라 둔 검색 결과가 사라짐"
            except Error:
                reason = "입력 결과를 다시 읽지 못함"
        elif key not in stage.current:
            reason = "입력한 칸이 사라짐"
        elif not m.field["filled"] and m.field["type"] != "select":
            reason = "입력한 값이 지워짐"
        else:
            try:
                target = _frame(page, m.field).locator(m.field["selector"])
                shown = _shown(_frame(page, m.field), m.field, target)
                if value != shown and not kept(master_key, value, shown):
                    reason = "입력 후 값이 바뀜"
                elif target.evaluate(_INVALID):
                    reason = "사이트가 입력값을 거부함"
            except (Error, Manual):
                reason = "입력 결과를 다시 읽지 못함"
        if reason:
            stage.failures[key] = reason
            del done[key]
        else:
            stage.verified.add(key)


def _reason(exc):
    if isinstance(exc, Error):
        return "입력란 또는 검색 결과가 응답하지 않음"
    # 선택지 목록과 Playwright의 페이지 정보는 모델과 보고서에 전달하지 않는다.
    return str(exc).split(":")[0]


def _expand_rows(page, master, stage, observe, current=None):
    """마스터 항목 수만큼 행을 추가하고, 새로 생긴 칸을 기록한다."""
    scan, mappings = current or observe()
    while found := next_row(scan, mappings, master, stage.clicks, stage.opened):
        group, button = found
        stage.clicks[group] += 1
        before = {(f["frame"], f["selector"]) for f in scan["fields"]}
        try:
            page.evaluate("()=>document.querySelectorAll('input,select,textarea,button').forEach(e=>{e.__awOld=true})")
            press_add(page, button)
            new = _new_fields(page, before, len(scan["fields"]))
        except (Error, Stop) as exc:
            stage.warnings.append("행 추가 실패 · " + _reason(exc))
            stage.clicks[group] = 99
            scan, mappings = observe()
            continue
        if not new:
            stage.warnings.append("추가한 행을 확인하지 못했습니다")
            stage.clicks[group] = 99
        # 접혀 있던 저장 내용이 펼쳐진 것이면 글자가 이미 들어 있다. 그 칸은 사용자가 넣은 값으로 본다.
        elif not any(f["filled"] and f["type"] in ("text", "textarea", "tel", "email", "number", "date", "month") for f in new):
            stage.opened |= {(f["frame"], f["selector"]) for f in new}
        scan, mappings = observe()
    return scan, mappings


def _new_fields(page, before, count):
    previous = None
    for _ in range(15):
        page.wait_for_timeout(250)
        fields = scan_page(page)["fields"]
        if len(fields) > count and len(fields) == previous:
            old = page.evaluate("ss=>ss.map(s=>!!document.querySelector(s)?.__awOld)", [f["selector"] for f in fields])
            return [f for f, was in zip(fields, old) if f["frame"] == 0 and not was and (f["frame"], f["selector"]) not in before]
        previous = len(fields)
    return []


def _close_new_tabs(page, pages, guard):
    """지원서가 새로 연 창은 닫는다. 사용자가 직접 연 탭은 그대로 둔다."""
    for tab in set(page.context.pages) - pages:
        try:
            ours = tab.opener() == page
        except Error:
            continue
        if ours:
            guard.note("입력 중 새로 열린 창을 닫고 계속함")
            tab.close()
        else:
            pages.add(tab)


def _close_popup(page, guard):
    """입력하다 남은 창을 닫는다. 닫기·취소 말고 다른 버튼은 누르지 않는다."""
    if _dialogs(page) <= guard.dialogs:
        return
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    if _dialogs(page) <= guard.dialogs:
        return
    buttons = page.locator(_OPENED).last.locator("button[type=button]:visible,[role=button]:visible,a:visible")
    names = buttons.evaluate_all(r"""els => els.map(e => /^(|#|javascript:\s*(void\(0\))?;?)$/.test(e.getAttribute('href') || '')
      ? [e.innerText, e.getAttribute('aria-label'), e.title].map(t => (t || '').replace(/\s/g, '')).filter(Boolean) : [])""")
    found = [i for i, row in enumerate(names) if row and all(re.fullmatch(r"(?:창|팝업|레이어)?(?:닫기|취소)|close|cancel|[x×✕]", t, re.I) for t in row)]
    if len(found) == 1:
        try:
            buttons.nth(found[0]).evaluate("e => window.__awEducation ? window.__awEducation(e) : e.click()")
            page.wait_for_timeout(200)
        except Error:
            pass


def _stage(page, guard, master, store, config, provider, stage, links=None, yes=None, choose=None):
    done, own_rows, picked = {}, set(), []
    url = page.url.split("#")[0]
    pages = set(page.context.pages)

    def observe():
        _close_new_tabs(page, pages, guard)
        if page.url.split("#")[0] != url:
            raise Stop("입력 중 화면이 변경됐습니다")
        try:
            scan, mappings, shown = _snapshot(page, master, store, guard, own_rows, stage.opened, picked, links)
        except Popup:
            if not (yes and yes("지원서 위에 창이 떠 있습니다. 브라우저에서 확인하고 닫아 주세요. 계속할까요?")):
                raise
            guard.dialogs = _dialogs(page)  # 닫히지 않는 안내 상자라면 그대로 두고 계속한다
            scan, mappings, shown = _snapshot(page, master, store, guard, own_rows, stage.opened, picked, links)
        stage.observe(scan, mappings, master)
        stage.differs = {key for m in mappings if (key := control_id(m)) in stage.preserved and _differs(m, shown, master)}
        return scan, mappings

    unanswered = set()

    def connect(mappings):
        """아직 AI가 보지 않은 칸을 묻고, 규칙과 의견이 갈리면 사용자에게 묻는다. 달라진 것이 있으면 True."""
        if not links:
            return False
        changed = links.ask(mappings, master, lambda m: _linkable(m, guard))
        if changed:
            mappings = observe()[1]
        for group in links.conflicts(mappings) if choose else ():
            question = group[0].field["label"], group[0].conflict
            if question in unanswered:
                continue
            if key := choose(group[0], len(group)):
                links.decide(group, key)
                changed = True
            else:
                unanswered.add(question)
        return changed

    if incruit.is_incruit(url):
        observe()
        incruit.add_rows(page, master)
    scan, mappings = _expand_rows(page, master, stage, observe)
    if not mappings:
        raise Stop("지원서 입력란을 찾지 못했습니다")
    if connect(mappings):
        scan, mappings = observe()

    retries = {}
    settled = False
    ai_rounds = 0
    for _ in range(300):
        fresh, failed, retry_queue = [], [], []
        for m in mappings:
            key = control_id(m)
            if key in stage.preserved or key in done:
                continue
            if not _allowed(m, guard):
                if not m.field["filled"] and not m.skip and not stage.attempts[key]:
                    stage.notes[key] = "자동 조작 제외 항목"
                continue
            if m.status == READY or special(m):
                if not m.input_value(master):
                    stage.notes[key] = "마스터 정보 없음"
                elif not stage.attempts[key]:
                    fresh.append(m)
                elif stage.attempts[key] == 1:
                    if key not in retries:
                        failed.append(m)
                    elif retries[key] != "skip":
                        retry_queue.append(m)

        # 매번 최신 화면에서 한 칸만 골라 실행한다. 지연 검증이 끝나야 새로 나타난 칸의 연결과 재시도로 넘어간다.
        if not fresh and not settled:
            page.wait_for_timeout(400)
            scan, mappings = observe()
            _verify(page, stage, done)
            settled = True
            continue
        if not fresh and connect(mappings):  # 앞의 답을 고른 뒤 새로 나타난 칸
            scan, mappings = observe()
            settled = False
            continue
        if not fresh and failed:
            choices = {}
            if config is not None and ai_rounds < 8 and not (links and links.failed):
                choices = retry_advice(failed, {signature(m.field): stage.failures[control_id(m)] for m in failed}, provider)
                ai_rounds += 1
            for m in failed:
                key = control_id(m)
                retries[key] = choices.get(signature(m.field)) or retry_method(m)
                if retries[key] == "skip":
                    stage.notes[key] = "AI가 재시도 보류"
            scan, mappings = observe()
            _verify(page, stage, done)
            continue

        pending = fresh or retry_queue
        if not pending:
            # 최종학력을 고른 뒤에야 학교 칸이나 추가 버튼이 나오는 사이트가 있다
            clicks = stage.clicks.total()
            scan, mappings = _expand_rows(page, master, stage, observe, (scan, mappings))
            if stage.clicks.total() == clicks:
                break
            settled = False
            continue
        m = min(pending, key=lambda x: (special(x) != "postcode", bool(special(x)), special(x) in ("school", "search"),
                                        (x.key or "").endswith("major")))
        kind = special(m)
        key = control_id(m)
        stage.attempts[key] += 1
        settled = False
        guard.notice = ""
        try:
            actual = _attempt(page, m, m.input_value(master), mappings, retries.get(key), master)
            if guard.notice:
                raise Manual("사이트 알림 · " + guard.notice)
        except (Manual, Error, Stop) as exc:
            reason = _reason(exc)
            stage.failures[key] = reason
            guard.check()
            _close_new_tabs(page, pages, guard)
            _close_popup(page, guard)
            if not yes and _dialogs(page) > guard.dialogs:
                raise Stop(reason)  # 창을 닫지 못했고 물어볼 사람도 없다
        else:
            done[key] = (m.key, actual)
            own_rows.add((key[0], key[1], m.key, m.index))
            if m.picked:
                picked.append((m.key, m.picked))
            if kind in ("pick", "search", "school", "incruit"):
                # 고르면 사이트가 발급기관 등을 함께 채우기도 한다. 사용자가 넣은 값으로 세지 않는다
                before = {(x.field["frame"], x.field["selector"]) for x in mappings if x.field["filled"]}
                stage.opened |= {(f["frame"], f["selector"]) for f in scan_page(page)["fields"] if f["filled"]} - before - {key[:2]}
            if kind == "postcode":  # 주소 검색 한 번으로 우편번호와 기본주소가 함께 채워진다
                for pair in mappings:
                    other = control_id(pair)
                    if pair is not m and other not in done and special(pair) == "postcode":
                        if text := _readback(_frame(page, pair.field).locator(pair.field["selector"])):
                            stage.attempts[other] += 1
                            if same(pair.key, pair.input_value(master) or "", text):
                                done[other] = (pair.key, text)
                            else:
                                stage.failures[other] = "검색으로 들어간 주소가 마스터와 다름"
        scan, mappings = observe()
    else:
        stage.warnings.append("화면 내 반복 제한에 도달했습니다")

    if stage.preserved - {control_id(m) for m in mappings if m.field["filled"]}:
        raise Stop("기존 입력란이 사라졌거나 비어 있습니다")
    if stage.warnings:
        raise Leftover(stage.warnings[0])
    if unresolved := stage.failures.keys() - stage.verified:
        raise Leftover("입력 결과를 직접 확인하세요 · " + stage.failures[next(iter(unresolved))])
    if any(m.field["required"] and not m.field["filled"] and not m.field["disabled"]
           and control_id(m) not in stage.verified for m in mappings):
        raise Leftover("필수 입력란 또는 동의 항목을 직접 확인하세요")
    if page.locator(':invalid:is(input,select,textarea):visible, [aria-invalid=true]:visible').count():
        raise Leftover("화면에 유효성 오류가 있습니다")
    return scan


def run_auto(page: Page, master, folder: Path, config, *, provider=None, max_steps=12, review=None, confirm=None, confirm_blind=None,
             yes=None, choose=None):
    """confirm(버튼 글자, 제출 버튼이 함께 있는지)을 주면 확인받은 '다음'으로 끝까지 넘어간다. 없으면 안전한 버튼만 누른다.

    yes(물음)은 멈추는 대신 물어볼 때, choose(칸, 같은 칸의 수)는 규칙과 AI의 의견이 갈렸을 때 쓴다. 없으면 묻지 않고 멈추거나 비워 둔다."""
    stop, body_ok = _CONSENT if _consent_screen(page) else None, False
    if not stop and _entry_screen(page):
        body_ok = bool(yes and _many_fields(page) and yes(
            "비밀번호나 인증 칸이 있어 접수·로그인 화면일 수 있습니다. 학력·병역 등을 적는 지원서 본문이 맞나요?"))
        stop = None if body_ok else _ENTRY
    if stop:
        write_report(folder, [], stop)
        if review:
            review(stop)
        return stop
    page.bring_to_front()  # 뒤에 있는 탭은 화면을 그리지 않아 클릭이 끝나지 않는다
    host = page.evaluate("location.hostname")
    store = Store(folder / "auto" / host)
    store.decisions = Store(folder).decisions
    if provider is None and config is not None:
        provider = ai.Fallback.for_auto(config)  # 단계가 바뀌어도 실패한 CLI를 다시 부르지 않는다
    if review:
        protect_submission(page)
    links = Links(folder, page.url, provider) if config is not None else None
    with Guard(page) as guard:
        guard.body_ok = body_ok
        stages = []
        result = _advance(page, master, store, guard, config, provider, max_steps, stages, confirm, confirm_blind, links, yes, choose)
        write_report(folder, stages, result)
    if review:
        review(result)
    return result


def _advance(page, master, store, guard, config, provider, max_steps, stages, confirm=None, confirm_blind=None,
             links=None, yes=None, choose=None):
    visited, left, tabbed = set(), [], False
    if max_steps <= 0:
        raise ValueError('max_steps must be positive')
    try:
        for n in range(1, max_steps+1):
            print(f"\n{n}단계 확인 중")
            if n > 1 and _consent_screen(page):
                return _CONSENT
            stages.append(Stage())
            if confirm_blind and not guard.blind_ok and (notice := _blind_notice(page)):
                guard.blind_ok = confirm_blind(notice)
            tab = _next_tab(page)
            passed = len(guard.log)
            if links:
                links.start_stage()
            try:
                scan = _stage(page, guard, master, store, config, provider, stages[-1], links, yes, choose)
            except Leftover as e:
                if tab is None and not left and (tabbed or not confirm):
                    raise
                left.append(f"{n}단계: {e}")
            finally:
                stages[-1].info = guard.log[passed:]
            if tab is not None and n < max_steps:
                _move(page, guard, tab)
                tabbed = True
                continue
            if confirm and not tabbed and not page.locator('[data-testid="resume-form-stepper-item"]').count():
                if steps.essay_step(stages[-1]):
                    return "자기소개서 단계까지 왔습니다. 남은 칸과 자기소개서는 직접 확인하세요."
                button = steps.approved(page, store.folder, confirm)
                if button is None:
                    return "다음 단계로 가는 버튼이 없어 여기서 멈춥니다. 남은 칸을 직접 확인하세요."
                if n == max_steps:
                    return "단계 수 제한에 도달했습니다."
                visited.add(_shape(scan_page(page)))
                if _shape(steps.press(page, guard, button)) in visited:
                    raise Stop("이전 화면으로 돌아왔습니다")
                continue
            if left:
                return "마지막 작성 단계까지 채웠습니다. 직접 확인할 단계 · " + " / ".join(left)
            if page.locator('[data-testid="resume-form-stepper-item"]').count():
                return "마지막 작성 단계까지 채웠습니다. 최종 점검과 제출은 직접 하세요."  # '다음'을 누르면 최종 점검으로 간다
            button = _controls(page)
            if button is None:
                return "제출 단계이거나 안전한 다음 버튼이 없습니다. 여기서 멈춥니다."
            if n == max_steps:
                return "단계 수 제한에 도달했습니다."
            visited.add(_shape(scan))
            guard.check()
            passed = len(guard.log)
            click_button(button, _NEXT)
            for _ in range(20):
                page.wait_for_timeout(250)
                guard.check()
                if len(guard.log) > passed:
                    raise Stop(guard.log[-1].replace("막고 계속함", "차단했습니다").replace("취소하고 계속함", "취소했습니다"))
                new = scan_page(page)
                if new["fields"] and _shape(new) != _shape(scan):
                    page.wait_for_timeout(400)
                    stable = scan_page(page)
                    if _shape(stable) == _shape(new):
                        if _shape(stable) in visited:
                            raise Stop("이전 화면으로 돌아왔습니다")
                        break
            else:
                raise Stop("다음 화면으로 이동했는지 확인하지 못했습니다")
    except (Stop, Manual) as e:
        return str(e)
    except Error:
        return "브라우저에서 동작을 확인할 수 없어 멈췄습니다."


def cmd_auto(args, master, config, folder):
    for page in sessions(args.url, folder / "auto-profile", "자동입력", automated=True):
        print(f"대상 {page.evaluate('location.hostname')} · 자동입력 종료 후 직접 임시저장 가능 · 최종 제출 차단")
        if ask(page, "현재 지원서에서 시작할까요? [y/N]: ").lower() != "y":
            continue
        def confirm(label, beside_final):
            note = " (이 화면에는 제출 버튼도 있습니다. 제출 버튼은 누르지 않습니다)" if beside_final else ""
            return ask(page, f"다음 단계로 갈 때 '{label}' 버튼을 누를까요?{note}\n"
                             "  넘어갈 때 지금 단계가 임시저장될 수 있습니다. 이 사이트에서는 다시 묻지 않습니다 [y/N]: ").lower() == "y"
        def yes(question):
            return ask(page, f"{question} [y/N]: ").lower() == "y"
        def choose(m, count):
            rule, found = m.conflict
            title = " > ".join([*reversed(m.field["sections"][:1]), m.field["label"] or m.field["placeholder"] or m.field["name"]])
            other = "" if found == ai.UNKNOWN else f"   [2] {BY_KEY[found].desc}"
            answer = ask(page, f"\n'{title}' 칸{f' {count}개' if count > 1 else ''}에 무엇을 넣을까요? 규칙과 AI의 의견이 다릅니다.\n"
                               f"  [1] {BY_KEY[rule].desc}{other}   [Enter] 비워 두기: ")
            return rule if answer == "1" else found if answer == "2" and other else ""
        blind = False
        def confirm_blind(notice):
            nonlocal blind
            blind = blind or ask(page, "블라인드 채용 안내가 있습니다.\n" + "".join(f"  > {t}\n" for t in notice)
                                 + "  학교명 등 지원서가 묻는 칸을 채울까요? 자기소개서와 긴 글 칸은 비워 둡니다 [y/N]: ").lower() == "y"
            return blind
        again = True
        while again and not page.is_closed():
            again = False
            def review(result):
                nonlocal again
                print(result)
                while not page.is_closed():
                    answer = ask(page, "마지막 화면은 직접 임시저장하세요 · 최종 제출 차단 유지 · [c] 지금 화면부터 이어서 진행   "
                                       "[m] 화면 선택으로 돌아가기   [q] 종료: ").lower()
                    if answer in ("c", "m"):
                        again = answer == "c"
                        break
                    if answer == "q":
                        page.context.close()
                        break
            run_auto(page, master, folder, config["ai"] if args.ai else None, review=review, confirm=confirm,
                     confirm_blind=confirm_blind, yes=yes, choose=choose)
        if page.is_closed():
            return 0
    return 0
