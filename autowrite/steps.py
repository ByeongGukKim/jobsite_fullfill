"""사용자가 한 번 확인한 '다음' 버튼으로 단계를 넘긴다. 최종 제출로 보이는 버튼은 후보로도 삼지 않는다."""

from __future__ import annotations

import json
import re
from collections import Counter

from playwright.sync_api import Error

from .browser import scan_page
from .guard import _FINAL_PATH, NEXT_LABEL, Stop, move_question, save_question, saved_notice

_BUTTONS = "button:visible,input:is([type=submit],[type=button]):visible,a:visible,[role=button]:visible"
_NEXT = re.compile(NEXT_LABEL, re.I)
_ESSAY_TITLE = re.compile(r"자기\s?소개|지원\s?동기|성장\s?과정|포부")
_SAVE = re.compile(r"(?:임시)?저장(?:하기|(?:후|하고)(?:다음|이동|계속)(?:단계)?(?:으로|로)?(?:이동|진행)?(?:하기)?)?")
_YES = re.compile(r"확인|예|네")
_GO = re.compile(r"이동|계속|이동하기|" + NEXT_LABEL, re.I)
_DIALOG = "[role=dialog]:visible,dialog:visible,[aria-modal=true]:visible"


def candidates(page):
    """([(글자, 버튼)], 같은 화면에 제출 버튼이 있는지)."""
    buttons = page.locator(_BUTTONS)
    rows = buttons.evaluate_all(r"""els => els.map(e => ({
      text: (e.tagName === 'INPUT' ? e.value : e.innerText || '').replace(/\s/g, ''),
      extra: [e.getAttribute('aria-label'), e.title, e.id, e.name, e.getAttribute('onclick'), e.getAttribute('href'),
              e.getAttribute('formaction'), e.getAttribute('data-action')].filter(Boolean).map(t => t.replace(/\s/g, '')),
      off: !!e.disabled || !!e.closest('[aria-disabled=true]'),
      other: !!e.closest('[role=dialog],dialog,[class*=calendar i],[class*=datepicker i],[class*=swiper i],[class*=slick i],'
        + '[class*=carousel i],[class*=paging i],[class*=pagination i]'),
    }))""")
    found = {}
    for i, row in enumerate(rows):
        if (_NEXT.fullmatch(row["text"]) and not row["off"] and not row["other"]
                and not any(_FINAL_PATH.search(t) for t in [row["text"], *row["extra"]])):
            found[row["text"]] = buttons.nth(i)  # 위아래에 같은 버튼이 있으면 아래 것
    return list(found.items()), any(_FINAL_PATH.search(row["text"]) for row in rows)


def approved(page, folder, confirm):
    """눌러도 된다고 확인받은 버튼. 후보가 없으면 None. 사이트마다 처음 한 번만 묻는다."""
    found, beside_final = candidates(page)
    path = folder / "next.json"
    known = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    # 제출 버튼이 없는 화면에서 받은 확인을 제출 버튼이 있는 화면에 쓰지 않는다
    for label, button in found:
        if label in known and (known[label] or not beside_final):
            return button
    for label, button in found:
        if confirm(label, beside_final):
            known[label] = beside_final
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
            return button
    if found:
        raise Stop("다음 버튼을 누르지 않았습니다")
    return None


def essay_step(stage):
    """자기소개서를 쓰는 화면인지. 경력 칸의 '기술해 주세요' 하나 때문에 멈추지는 않는다."""
    fields = [stage.fields[key] for key in stage.current]
    essays = [m for m in fields if m.skip == "essay" and not m.field["filled"]]
    return bool(essays) and (len(essays) * 2 >= len(fields) or any(
        _ESSAY_TITLE.search(" ".join([m.field["label"], *m.field["sections"]])) for m in essays))


def _names(scan):
    return Counter((f["type"], f["label"], f["placeholder"]) for f in scan["fields"])


def _moved(before, after, changed_url):
    """다른 단계의 화면인지. 오류 문구 때문에 라벨 몇 개만 달라진 것은 같은 화면으로 본다."""
    old, new = _names(before), _names(after)
    if not new or old == new:
        return False
    stayed = (old & new).total()
    return changed_url or stayed * 2 < old.total() or new.total() - old.total() >= 3


def _answer_modal(page, answered):
    """저장·이동을 묻거나 알리는 사이트 자체 창의 확인 버튼을 한 번만 누른다."""
    box = page.locator(_DIALOG)
    if not box.count():
        return
    box = box.first
    text = " ".join(box.inner_text().split())
    if not text or text in answered:
        return  # 불러오는 중 표시이거나 이미 답한 창
    buttons = box.locator("button:visible,a:visible,[role=button]:visible")
    names = [re.sub(r"\s", "", t) for t in buttons.all_inner_texts()]
    index = None
    if (saved_notice(text) or move_question(text)) and not box.locator("input:visible,select:visible,textarea:visible").count():
        # 저장을 묻는 창의 '이동'은 저장하지 않고 넘어간다는 뜻일 수 있어 누르지 않는다
        for words in (_SAVE, _YES) if save_question(text) else (_SAVE, _YES, _GO):
            found = [i for i, name in enumerate(names) if words.fullmatch(name)]
            if found:
                index = found[0] if len(found) == 1 else None
                break
    if index is None:
        shown = " / ".join(name[:20] for name in names if name)[:80]
        raise Stop(f"다음 단계로 넘어가지 못했습니다 · 사이트 안내: {text[:200]}" + (f" [버튼: {shown}]" if shown else ""))
    answered.add(text)
    buttons.nth(index).click(timeout=2000)


def press(page, guard, button):
    """버튼을 누르고 다음 단계의 스캔을 돌려준다."""
    before, url, answered = scan_page(page), page.url, set()
    guard.check()
    with guard.step():
        button.scroll_into_view_if_needed(timeout=2000)
        button.click(timeout=3000)
        for _ in range(48):
            page.wait_for_timeout(250)
            guard.check()
            try:
                _answer_modal(page, answered)
                after = scan_page(page)
                if not _moved(before, after, page.url != url):
                    continue
                try:
                    page.wait_for_load_state("networkidle", timeout=5000)
                except Error:
                    pass
                page.wait_for_timeout(500)  # 저장된 내용이 그려질 때까지
                guard.check()
                after = scan_page(page)
                if _moved(before, after, page.url != url):
                    return after
            except Error:
                continue  # 화면이 바뀌는 중
    if page.url != url or not scan_page(page)["fields"]:
        raise Stop("다음 화면에서 입력란을 찾지 못했습니다")
    raise Stop("사이트가 다음 단계로 보내지 않았습니다. 화면에 표시된 필수 칸을 채운 뒤 이어서 진행하세요")
