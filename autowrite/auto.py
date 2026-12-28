"""로그인 이후의 단계별 자동입력. 브라우저 동작은 로컬 허용 목록으로 결정한다."""

from __future__ import annotations

import re
from pathlib import Path

from playwright.sync_api import Error, Page

from . import ai
from .assist import retry_method, suggest
from .browser import ask, scan_page, sessions
from .fill import Manual, _fill, _frame, _text, _INVALID, button_looks, radio_index
from .guard import Guard, Stop, click_button, origin, protect_submission
from .mapper import signature
from .progress import Stage, control_id, write_report
from .review import ASK, READY, Store, judge, redact
from .values import candidates, kept, same
from .widgets import expand_certificates, expand_language, fill_widget, special
from .schools import SCHOOLS, expand_school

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


_AUTH = 'input[type=password]:visible, [autocomplete=one-time-code]:visible'
_ENTRY = ("접수·인증 화면이라 입력하지 않았습니다. 인증, 동의, 비밀번호와 '지원하기'까지 직접 마치고 "
          "학력·병역 칸이 있는 지원서 본문이 나오면 다시 시작하세요.")


def _entry_screen(page):
    """본문에 앞서 지원자를 등록하는 화면인지. 여기서는 아무것도 입력하거나 막지 않는다."""
    if any(frame.locator(_AUTH).count() for frame in page.frames):
        return True
    names = page.locator("button:visible,input[type=button]:visible,input[type=submit]:visible,a:visible,[role=button]:visible").evaluate_all(
        "els => els.map(e => ((e.tagName === 'INPUT' ? e.value : e.innerText) || '').replace(/\\s/g, ''))")
    if (any(_FINAL.search(n) for n in names) or not any(re.fullmatch(r"지원하기|지원서작성(하기)?", n) for n in names)
            or not any(re.fullmatch(r"(이메일|메일|휴대폰|휴대전화|본인)?인증(하기|요청)?", n) for n in names)):
        return False
    fields = scan_page(page)["fields"]
    return len(fields) <= 15 and not any(
        f["type"] == "file" or re.search("학교|학력|전공|병역|자격증|경력", f["label"] + "".join(f["sections"])) for f in fields)


def _check_page(page, guard):
    guard.check()
    for frame in page.frames:
        if frame.locator(_AUTH).count():
            raise Stop("로그인·인증 화면에서는 직접 진행하세요")
        if frame.get_by_text(_EXPIRED).locator("visible=true").count():
            raise Stop("로그인이 만료됐습니다. 다시 로그인한 뒤 실행하세요")
        if frame.locator('[role=dialog]:visible,dialog:visible,[aria-modal=true]:visible').count():
            raise Stop("열려 있는 팝업을 먼저 확인하세요")


def _allowed(m, guard):
    f = m.field
    return (not m.skip and not f["filled"] and not f["disabled"]
            and f["type"] not in ("file", "checkbox")
            and not _EXCLUDE.search(" ".join([f["label"], f["placeholder"], f["name"], *f["options"]]))
            and (not f["frame"] or origin(f["frame_url"]) == guard.site))


def _snapshot(page, master, store, guard, suggestions=None, own_rows=None):
    _check_page(page, guard)
    scan = redact(scan_page(page), master)
    if scan["failed_frames"] or scan["blind"]:
        raise Stop("읽지 못한 프레임 또는 블라인드 채용 안내가 있어 확인이 필요합니다")
    mappings, _ = judge(scan, master, store, {}, False, suggestions=suggestions or {}, own_rows=own_rows)
    return scan, mappings


def _shape(scan):
    return tuple((f["frame"], f["type"], f["label"], f["placeholder"], tuple(f["sections"]))
                 for f in scan["fields"])


def _readback(target):
    return target.evaluate("""el => {
      if (el.matches('input:not([type=radio]),textarea,select')) return el.value;
      return el.innerText;
    }""")


def _shown(frame, field, target):
    if field["type"] == "radio":
        return str(radio_index(frame, field))
    return "\n".join(button_looks(frame, field)) if field["type"] == "buttons" else _readback(target)


def _attempt(page, m, value, mappings, method):
    frame = _frame(page, m.field)
    target = frame.locator(m.field["selector"])
    if target.count() != 1 or not target.is_enabled():
        raise Manual("입력 대상이 변경됨")
    if m.field["type"] != "radio" and not target.is_visible():
        raise Manual("입력 대상이 보이지 않음")
    if target.evaluate("""e=>!!e.closest('a,button:not([type=button]),[role=dialog]')
          || e.matches('input:is([type=password],[type=file],[type=hidden],[type=submit])')"""):
        raise Manual("허용되지 않은 입력 대상")
    kind = special(m)
    formats = [x.field["value_format"] for x in mappings if x.field.get("value_format")]
    if kind:
        value = fill_widget(frame, m, value, kind) or value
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
        elif not m.field["filled"]:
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


def _expand_rows(page, master, stage, observe):
    scan, mappings = observe()
    for _ in range(2):
        try:
            group = expand_school(page, scan, mappings, master)
        except (Error, Stop) as exc:
            stage.warnings.append("학력 추가 실패 · " + _reason(exc))
            scan, mappings = observe()
            break
        if not group:
            break
        for _ in range(10):
            page.wait_for_timeout(200)
            scan, mappings = observe()
            if any(m.field.get("school_group") == group or (m.key or "").startswith(group+".") for m in mappings):
                break
        else:
            stage.warnings.append("추가된 학력 행을 확인하지 못했습니다")
            break
    try:
        if expand_language(page, scan, mappings, master):
            page.wait_for_timeout(600)
            scan, mappings = observe()
            if not any((m.key or "").startswith("lang.") for m in mappings):
                stage.warnings.append("추가한 어학 행을 확인하지 못했습니다")
    except (Error, Stop) as exc:
        stage.warnings.append("어학 추가 실패 · " + _reason(exc))
        scan, mappings = observe()
    for _ in range(10):
        try:
            if not expand_certificates(page, scan, mappings, master):
                break
        except (Error, Stop) as exc:
            stage.warnings.append("자격증 추가 실패 · " + _reason(exc))
            scan, mappings = observe()
            break
        before = sum(m.key == "cert.name" for m in mappings)
        page.wait_for_timeout(500)
        scan, mappings = observe()
        if sum(m.key == "cert.name" for m in mappings) != before + 1:
            stage.warnings.append("추가한 자격증 행을 확인하지 못했습니다")
            break
    return scan, mappings


def _stage(page, guard, master, store, config, provider, stage):
    answers, done, own_rows = {}, {}, set()
    url = page.url
    pages = set(page.context.pages)

    def observe():
        if page.url != url or set(page.context.pages) != pages:
            raise Stop("입력 중 화면 또는 열린 탭이 변경됐습니다")
        scan, mappings = _snapshot(page, master, store, guard, answers, own_rows)
        stage.observe(scan, mappings, master)
        return scan, mappings

    scan, mappings = _expand_rows(page, master, stage, observe)
    if not mappings:
        raise Stop("지원서 입력란을 찾지 못했습니다")

    asked, retries = set(), {}
    settled = False
    ai_rounds = 0
    for _ in range(300):
        fresh, uncertain, failed, retry_queue = [], [], [], []
        for m in mappings:
            key = control_id(m)
            if key in stage.preserved or key in done:
                continue
            if not _allowed(m, guard):
                if not m.field["filled"] and not m.skip:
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
            elif m.status == ASK and not m.sure and signature(m.field) not in asked:
                uncertain.append(m)

        # 매번 최신 화면에서 한 칸만 골라 실행한다. 지연 검증이 끝나야 AI 검토와 재시도로 넘어간다.
        if not fresh and not settled:
            page.wait_for_timeout(400)
            scan, mappings = observe()
            _verify(page, stage, done)
            settled = True
            continue
        if not fresh and (failed or (uncertain and config is not None)):
            retrying = not uncertain or config is None
            batch = failed if retrying else uncertain
            errors, choices = set(), {}
            if config is not None and ai_rounds < 8:
                reasons = {signature(m.field): stage.failures[control_id(m)] for m in failed} if retrying else {}
                choices = suggest(batch, reasons, store, config, provider, errors=errors)
                ai_rounds += 1
            for m in batch:
                sig, key = signature(m.field), control_id(m)
                choice = choices.get(sig)
                if sig in errors:
                    stage.notes[key] = "AI 호출 실패"
                elif not choice and ai_rounds >= 8:
                    stage.notes[key] = "단계별 AI 검토 횟수 제한"
                if retrying:
                    retries[key] = choice[1] if choice else retry_method(m)
                    if retries[key] == "skip":
                        stage.notes[key] = "AI가 재시도 보류"
                else:
                    asked.add(sig)
                    if choice:
                        answers[sig] = choice[0]
            previous = _shape(scan)
            scan, mappings = observe()
            if _shape(scan) != previous:
                raise Stop("AI 검토 중 화면이 변경됐습니다")
            _verify(page, stage, done)
            continue

        pending = fresh or retry_queue
        if not pending:
            break
        m = min(pending, key=lambda x: (bool(special(x)), special(x) == "school", (x.key or "").endswith("major")))
        key = control_id(m)
        stage.attempts[key] += 1
        settled = False
        if m.key in SCHOOLS:
            m.region = master.value(m.key.split(".")[0] + ".region")
        m.track = master.major_tracks.get(m.key)
        m.language = master.value("lang.language") if m.key == "lang.test" else None
        try:
            actual = _attempt(page, m, m.input_value(master), mappings, retries.get(key))
        except (Manual, Error, Stop) as exc:
            reason = _reason(exc)
            stage.failures[key] = reason
            guard.check()
            if set(page.context.pages) != pages:
                raise Stop(reason)
            if special(m) and page.locator("dialog:modal").count() == 1:
                page.keyboard.press("Escape")
                page.wait_for_timeout(150)
            if page.locator("dialog:visible,[role=dialog]:visible,[aria-modal=true]:visible").count():
                raise Stop(reason)
        else:
            done[key] = (m.key, actual)
            own_rows.add((key[0], key[1], m.key, m.index))
        scan, mappings = observe()
    else:
        raise Stop("화면 내 반복 제한에 도달했습니다")

    if stage.warnings:
        raise Stop(stage.warnings[0])
    if stage.preserved - {control_id(m) for m in mappings if m.field["filled"]}:
        raise Stop("기존 입력란이 사라졌거나 비어 있습니다")
    if unresolved := stage.failures.keys() - stage.verified:
        raise Stop("입력 결과를 직접 확인하세요 · " + stage.failures[next(iter(unresolved))])
    if any(m.field["required"] and not m.field["filled"] and not m.field["disabled"] for m in mappings):
        raise Stop("필수 입력란 또는 동의 항목을 직접 확인하세요")
    if page.locator(':invalid:is(input,select,textarea):visible, [aria-invalid=true]:visible').count():
        raise Stop("화면에 유효성 오류가 있습니다")
    return scan


def run_auto(page: Page, master, folder: Path, config, *, provider=None, max_steps=12, review=None):
    if _entry_screen(page):
        write_report(folder, [], _ENTRY)
        if review:
            review(_ENTRY)
        return _ENTRY
    page.bring_to_front()  # 뒤에 있는 탭은 화면을 그리지 않아 클릭이 끝나지 않는다
    host = page.evaluate("location.hostname")
    store = Store(folder / "auto" / host)
    store.decisions = Store(folder).decisions
    if provider is None and config is not None:
        provider = ai.Fallback.for_auto(config)  # 단계가 바뀌어도 실패한 CLI를 다시 부르지 않는다
    if review:
        protect_submission(page)
    with Guard(page) as guard:
        stages = []
        result = _advance(page, master, store, guard, config, provider, max_steps, stages)
        write_report(folder, stages, result)
    if review:
        review(result)
    return result


def _advance(page, master, store, guard, config, provider, max_steps, stages):
    visited = set()
    if max_steps <= 0:
        raise ValueError('max_steps must be positive')
    try:
        for n in range(1, max_steps+1):
            print(f"\n{n}단계 확인 중")
            stages.append(Stage())
            scan = _stage(page, guard, master, store, config, provider, stages[-1])
            button = _controls(page)
            if button is None:
                return "제출 단계이거나 안전한 다음 버튼이 없습니다. 여기서 멈춥니다."
            if n == max_steps:
                return "단계 수 제한에 도달했습니다."
            visited.add(_shape(scan))
            guard.check()
            click_button(button, _NEXT)
            for _ in range(20):
                page.wait_for_timeout(250)
                guard.check()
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
        def review(result):
            print(result)
            while not page.is_closed():
                answer = ask(page, "지금 사이트에서 직접 임시저장하세요 · 최종 제출 차단 유지 · [m] 화면 선택으로 돌아가기   [q] 종료: ").lower()
                if answer == "m":
                    break
                if answer == "q":
                    page.context.close()
                    break
        run_auto(page, master, folder, config["ai"] if args.ai else None, review=review)
        if page.is_closed():
            return 0
    return 0
