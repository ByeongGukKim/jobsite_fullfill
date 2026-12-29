"""'입력 가능'으로 판정된 빈칸에 값을 넣고, 넣은 값을 다시 읽어 확인한다.

지키는 것:
- 이미 값이 있는 칸은 건드리지 않는다. 입력 직전에 한 번 더 확인한다.
- 입력칸, 선택지 외에는 누르지 않는다. 저장, 다음, 제출, 추가, 삭제 버튼을 다루는 코드는 없다.
- 확인에 실패하면 넣은 값을 지우고 직접 입력하도록 알린다.
"""

from __future__ import annotations

from dataclasses import dataclass

from playwright.sync_api import Error, Frame, Locator, Page

from .catalog import BY_KEY
from .mapper import Mapping
from .master import Master
from .values import candidates, choose_option, same

DONE, MANUAL = "입력함", "직접 입력 필요"
TIMEOUT = 4000

_INVALID = """el => {
  if (el.validity && !el.validity.valid) return true;
  if (el.getAttribute('aria-invalid') === 'true') return true;
  const box = el.closest('.v-input, .MuiFormControl-root, .ant-form-item');
  return !!box && (box.matches('.error--text, .v-input--has-state.error--text, .ant-form-item-has-error')
    || !!box.querySelector('.error--text, .Mui-error'));
}"""
_LOOK = """b => {
  const on = ['aria-pressed', 'aria-checked', 'aria-selected'].some(a => b.getAttribute(a) === 'true');
  const s = getComputedStyle(b), inner = b.firstElementChild ? getComputedStyle(b.firstElementChild) : s;
  return (on ? 'on|' : '') + [s.backgroundColor, s.borderTopColor, s.color, inner.color, inner.fontWeight].join('|');
}"""
_OPTION = '[role="option"]:visible, .v-menu__content.menuable__content__active .v-list-item:visible'
_CHOICE_TEXT = """el => {
  const copy = el.cloneNode(true);
  copy.querySelectorAll('label,[role="listbox"],svg,i,legend').forEach(n => n.remove());
  const input = el.tagName === 'INPUT' ? el : el.querySelector('input:not([type="hidden"])');
  return (copy.textContent + ' ' + (input ? input.value : '')).replace(/[\\u200b-\\u200d\\ufeff]/g, '').trim();
}"""


@dataclass
class Outcome:
    mapping: Mapping
    status: str
    note: str = ""


class Manual(Exception):
    """자동으로 넣지 않고 사람에게 넘기는 이유."""


def fill_all(page: Page, todo: list[Mapping], master: Master, on_page: list[Mapping]) -> list[Outcome]:
    """on_page는 화면의 모든 칸이다. 이미 입력된 날짜의 형식을 참고한다."""
    formats = [m.field["value_format"] for m in on_page if m.field.get("value_format")]
    outcomes = []
    for m in todo:
        value = m.input_value(master)
        try:
            if not value:
                raise Manual("입력할 값을 확정할 수 없음")
            outcomes.append(Outcome(m, DONE, _fill(_frame(page, m.field), m, value, formats)))
        except Manual as e:
            outcomes.append(Outcome(m, MANUAL, str(e)))
        except Error as e:
            outcomes.append(Outcome(m, MANUAL, f"화면이 반응하지 않음: {e.message.splitlines()[0][:80]}"))
    return outcomes


def _frame(page: Page, field: dict) -> Frame:
    number = field.get("frame", 0)
    if number >= len(page.frames) or (number and page.frames[number].url != field["frame_url"]):
        raise Manual("스캔한 뒤 화면 구조가 바뀜")
    return page.frames[number]


def _fill(frame: Frame, m: Mapping, value: str, formats: list[str]) -> str:
    field = m.field
    target = frame.locator(field["selector"])
    if target.count() != 1:
        raise Manual("스캔한 뒤 화면 구조가 바뀜")
    if field["type"] == "radio":
        return _radio(frame, target, m, value)
    if field["type"] == "buttons":
        return _buttons(frame, m, value)
    if field["type"] == "menu":
        return _menu(target, m, value)
    if field["type"] == "select":
        return _select(target, m, value)
    if field["type"] == "combobox":
        if m.key == "person.email" and m.parts == 1 and target.evaluate(
            "el => el.matches('input:not([readonly]):not(:disabled)')"
        ):
            return _text(target, m, value, formats)
        return _combobox(frame, target, m, value)
    if field["type"] == "checkbox":
        raise Manual("체크박스는 직접 선택")
    if field.get("readonly"):
        raise Manual("달력이나 검색창으로만 입력되는 칸")
    return _text(target, m, value, formats)


def _text(target: Locator, m: Mapping, value: str, formats: list[str], *, sequential=False) -> str:
    if target.input_value(timeout=TIMEOUT).strip():
        raise Manual("이미 값이 있어 건드리지 않음")
    tries = candidates(m, value, formats)
    if not tries:
        raise Manual("여러 칸으로 나뉜 형식을 알 수 없음")
    for text in tries:
        if sequential:
            if not text.isprintable():
                raise Manual("키 입력으로 재시도할 수 없는 문자")
            target.fill("", timeout=TIMEOUT)
            target.press_sequentially(text, delay=35, timeout=TIMEOUT + 50 * len(text))
        else:
            target.fill(text, timeout=TIMEOUT)
        target.blur(timeout=TIMEOUT)
        target.page.wait_for_timeout(150)  # 사이트의 형식 변환과 검사를 기다린다
        if same(m.key, text, target.input_value(timeout=TIMEOUT)) and not target.evaluate(_INVALID):
            if BY_KEY[m.key].kind == "date" and not text[4:5].isdigit() and len(text) > 4:
                formats.insert(0, f"YYYY{text[4]}MM")  # 받아들여진 구분 기호를 다음 날짜에 먼저 쓴다
            return ""
    target.fill("", timeout=TIMEOUT)
    target.blur(timeout=TIMEOUT)
    raise Manual("사이트가 값을 받아들이지 않아 비워 둠")


def _pick(m: Mapping, value: str, options: list[str]) -> int:
    index = choose_option(m.key, value, options, m.aliases, m.major)
    if index is None:
        raise Manual("맞는 선택지를 정하지 못함: " + ", ".join(o for o in options if o)[:80])
    return index


def _select(target: Locator, m: Mapping, value: str) -> str:
    if not m.field.get("site_default") and target.evaluate(r"""el => el.selectedIndex > 0 || (!!el.value &&
        !/^(-+|선택|선택하세요|선택해\s?주세요|select.*|YYYY|MM|(?:연도|년도?|월)(?:\s*선택)?|.{1,30}선택(?:\s?(?:하세요|하십시오|해\s?주세요))?\.?|.{1,30}\*)?$/i.test(
          el.selectedOptions[0]?.text.trim() || ''))"""):
        raise Manual("이미 값이 있어 건드리지 않음")
    options = target.evaluate("el => [...el.options].map(o => o.text.trim())")
    parts = candidates(m, value, []) if m.parts > 1 else [value]
    index = _pick(m, parts[0] if parts else value, options)
    target.select_option(index=index, timeout=TIMEOUT)
    if target.evaluate("el => el.selectedIndex") != index:
        raise Manual("선택이 유지되지 않음")
    return options[index]


def _radio_options(frame: Frame, field: dict) -> list[Locator]:
    group = [frame.locator(s) for s in field["option_selectors"]]
    if len(group) != len(field["options"]) or any(option.count() != 1 for option in group):
        raise Manual("선택지 구조를 알 수 없음")
    return group


def radio_index(frame: Frame, field: dict) -> int:
    """고른 선택지의 번호. 고른 것이 없으면 -1."""
    checked = "el => !!el.checked || el.getAttribute('aria-checked') === 'true'"
    return next((i for i, option in enumerate(_radio_options(frame, field)) if option.evaluate(checked)), -1)


def _radio(frame: Frame, first: Locator, m: Mapping, value: str) -> str:
    options = m.field["options"]
    index = _pick(m, value, options)
    group = _radio_options(frame, m.field)
    checked = "el => !!el.checked || el.getAttribute('aria-checked') === 'true'"
    if radio_index(frame, m.field) >= 0 and not m.field.get("site_default"):
        raise Manual("이미 값이 있어 건드리지 않음")
    choice = group[index]
    label = choice.locator("xpath=ancestor::label[1]")
    # 투명한 라디오 위에 글자나 그림을 덮어 둔 사이트에서는 라디오 대신 그 글자를 눌러야 한다
    covered = not choice.is_visible() or choice.evaluate("e => getComputedStyle(e).opacity === '0'")
    (label if covered and label.count() else choice).click(timeout=TIMEOUT)
    if not choice.evaluate(checked):
        raise Manual("선택이 유지되지 않음")
    return options[index]


def button_looks(frame: Frame, field: dict) -> list[str]:
    """버튼별 모양. 선택 속성이 없는 사이트에서는 모양이 혼자 다른 버튼을 선택된 것으로 본다."""
    looks = []
    for selector in field["button_selectors"]:
        button = frame.locator(selector)
        if button.count() != 1:
            raise Manual("스캔한 뒤 화면 구조가 바뀜")
        looks.append(button.evaluate(_LOOK))
    return looks


def _buttons(frame: Frame, m: Mapping, value: str) -> str:
    field = m.field
    before = button_looks(frame, field)
    if (len(set(before)) > 1 or before[0].startswith("on|")) and not field.get("site_default"):
        raise Manual("이미 값이 있어 건드리지 않음")
    index = _pick(m, value, field["options"])
    button = frame.locator(field["button_selectors"][index])
    if "".join(button.inner_text().split()) != "".join(field["options"][index].split()):
        raise Manual("스캔한 뒤 화면 구조가 바뀜")
    button.click(timeout=TIMEOUT)
    frame.page.mouse.move(0, 0)  # 마우스가 올라간 모양을 선택된 모양으로 오인하지 않게 한다
    frame.page.wait_for_timeout(300)
    after = button_looks(frame, field)
    if after[index] == before[index] or any(after[i] == after[index] for i in range(len(after)) if i != index):
        raise Manual("선택이 유지됐는지 확인하지 못함")
    return field["options"][index]


_MENU_OPTION = 'li button[type="button"], [role="option"], [role="menuitem"]'


def _menu(target: Locator, m: Mapping, value: str) -> str:
    """안내 문구가 적힌 버튼을 눌러 새로 나타난 목록에서만 고른다."""
    page = target.page
    text = "".join(target.inner_text().split())
    if not text.rstrip(".").endswith("선택해주세요") and text not in ("만점기준", "전공계열", "등급"):
        raise Manual("이미 값이 있어 건드리지 않음")
    target.evaluate("""(b, args) => {
      b.dataset.awMenu = args[0];
      const shown = e => e.offsetWidth > 0 && e.offsetHeight > 0;
      const old = [...document.querySelectorAll(args[1])].filter(shown);
      window.__awMenu = () => [...document.querySelectorAll(args[1])].filter(e => shown(e) && !old.includes(e));
    }""", [m.field["label"], _MENU_OPTION])
    target.click(timeout=TIMEOUT)
    try:
        options: list[str] = []
        for _ in range(15):
            page.wait_for_timeout(200)
            options = target.evaluate("() => window.__awMenu().map(e => e.innerText.trim())")
            if options:
                break
        else:
            raise Manual("선택지 목록을 읽지 못함")
        index = _pick(m, value, options)
        option = target.evaluate_handle("(b, i) => window.__awMenu()[i]", index).as_element()
        if option is None or option.inner_text().strip() != options[index]:
            raise Manual("선택지 목록이 바뀜")
        option.click(timeout=TIMEOUT)
        page.wait_for_timeout(300)
    except (Error, Manual):
        if target.evaluate("() => window.__awMenu().length"):
            target.click(timeout=TIMEOUT)  # 같은 버튼을 다시 눌러 목록을 닫는다
        raise
    if "".join(target.inner_text().split()) != "".join(options[index].split()):
        raise Manual("선택이 유지됐는지 확인하지 못함")
    return options[index]


def _combobox(frame: Frame, target: Locator, m: Mapping, value: str) -> str:
    if m.field.get("searchable"):
        raise Manual("검색해서 고르는 칸")
    before = target.evaluate(_CHOICE_TEXT)
    target.click(timeout=TIMEOUT)
    options = frame.locator(_OPTION)
    try:
        options.first.wait_for(state="visible", timeout=TIMEOUT)
        texts = [t.strip() for t in options.all_inner_texts()]
        index = _pick(m, value, texts)
        options.nth(index).click(timeout=TIMEOUT)
    except (Error, Manual) as e:
        frame.page.keyboard.press("Escape")
        raise e if isinstance(e, Manual) else Manual("선택지 목록을 읽지 못함") from e
    frame.page.wait_for_timeout(200)
    after = target.evaluate(_CHOICE_TEXT)
    if after == before or texts[index] not in after:
        raise Manual("선택이 유지됐는지 확인하지 못함")
    return texts[index]
