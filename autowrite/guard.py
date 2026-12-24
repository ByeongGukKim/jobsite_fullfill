"""자동 진행 중에는 입력 위젯과 명시적으로 허용한 버튼만 조작한다."""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, unquote, urlsplit
from weakref import WeakSet

from playwright.sync_api import Error, Locator, Page


class Stop(Exception):
    """현재 화면을 유지하고 사용자에게 제어를 돌려준다."""


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port


_WRITE = re.compile(r"submit|finali[sz]e|complete|confirm|register|delete|save|제출|최종|저장|접수|동의", re.I)

# 사용자가 검토하는 동안에는 일반 클릭과 임시저장 요청을 사이트에 맡긴다.
# 자동입력용 Guard보다 먼저 설치하므로 Guard 해제 후에도 제출 방지가 남는다.
_PROTECTED = WeakSet()
_FINAL = r"제출|최종접수|지원완료|접수완료|지원서접수|지원하기|submit|finali[sz]e|finalsubmit|completeapplication|applynow|finishapplication"
_FINAL_PATH = re.compile(_FINAL + r"|(?:^|[/_.-])(?:final|complete|finish)(?:[/_.-]|$)", re.I)
_FINAL_FLAG = re.compile(r"(?:is)?(?:final(?:submit)?|submit|complete|applycomplete)(?:yn|flag)?", re.I)
_FINAL_VALUE = re.compile(_FINAL + r"|^(?:final|complete|finish)$", re.I)


def _final_params(data):
    if isinstance(data, list):
        return any(_final_params(item) for item in data)
    if not isinstance(data, dict):
        return False
    for key, value in data.items():
        if isinstance(value, (dict, list)):
            if _final_params(value):
                return True
            continue
        name = re.sub(r"[-_.\s]", "", key).lower()
        val = re.sub(r"\s", "", str(value)).lower()
        if _FINAL_FLAG.fullmatch(name) and val in ("y", "yes", "true", "1", "on"):
            return True
        if name.endswith(("action", "mode", "status", "type", "operation", "cmd", "command", "submit")) and _FINAL_VALUE.search(val):
            return True
    return False


def _final_request(req):
    url = urlsplit(req.url)
    if _FINAL_PATH.search(unquote(url.path)) or any(_final_params({k: v}) for k, v in parse_qsl(url.query)):
        return True
    if req.method in ("GET", "HEAD", "OPTIONS"):
        return False
    content = req.headers.get("content-type", "").lower()
    if "multipart/form-data" in content:
        body = req.post_data_buffer or b""
        return any(_final_params({k.decode(): v.decode(errors="replace")}) for k, v in re.findall(
            rb'(?i)content-disposition: form-data; name="([\w.-]+)"\r\n\r\n([^\r\n]{1,80})\r\n', body))
    body = (req.post_data_buffer or b"").decode(errors="replace")
    if body.lstrip().startswith(("{", "[")):
        try:
            return _final_params(json.loads(body))
        except ValueError:
            return True
    return any(_final_params({k: v}) for k, v in parse_qsl(body))


def _manual_route(route):
    if _final_request(route.request):
        print("최종 제출로 판단한 요청을 차단했습니다.")
        route.abort()
    else:
        route.fallback()


_MANUAL = r"""() => {
  if (window.__awFinalGuard) return;
  window.__awFinalGuard = true;
  const final = /__FINAL__|^finish$|^complete$/i;
  const draft = /^(?:임시)?저장(?:하기)?$|^(?:save|savedraft|saveasdraft|draftsave|tempsave)$/i;
  const clean = s => (s || '').replace(/\s/g,'');
  const labels = el => [el.innerText, el.getAttribute('aria-label'), el.title,
    el.tagName === 'INPUT' ? el.value : '', el.querySelector('img')?.alt].map(clean);
  const unsafe = el => !!el && [...labels(el), el.id, el.name, el.getAttribute('data-action'),
    el.getAttribute('formaction'), el.getAttribute('href'), el.getAttribute('onclick')]
    .some(t => final.test(clean(t)));
  const save = el => !!el && !unsafe(el) && labels(el).some(t => draft.test(t));
  const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  const proto = HTMLFormElement.prototype;
  const nativeSubmit = proto.submit, nativeRequest = proto.requestSubmit;
  let saving = null;
  const permitted = (form, btn) => {
    const action = btn?.getAttribute('formaction') || form.getAttribute('action') || '';
    if (final.test(clean(action)) || unsafe(btn)) return false;
    return save(btn) || (!btn && (saving === form || /draft|tempsave|임시저장|\/save\b/i.test(action)));
  };
  window.addEventListener('click', e => {
    const b = e.target.closest('button,a,input[type=submit],input[type=button],input[type=image],[role=button],[data-action]');
    if (!b) return;
    if (unsafe(b) || (b.form && ['submit','image'].includes(b.type) && !permitted(b.form,b))) {
      stop(e);
    } else if (save(b)) {
      saving = b.form || b.closest('form');
      setTimeout(() => {saving = null}, 0);
    }
  }, true);
  window.addEventListener('submit', e => {if (!permitted(e.target,e.submitter)) stop(e)}, true);
  proto.submit = function() { if (permitted(this)) return nativeSubmit.call(this) };
  proto.requestSubmit = function(btn) {
    if (permitted(this, btn)) return nativeRequest.apply(this, arguments);
  };
}""".replace("__FINAL__", _FINAL)


def protect_submission(page):
    """수동 전환, 새로고침, 새 탭에서도 전용 브라우저를 닫을 때까지 유지한다."""
    context = page.context
    if context not in _PROTECTED:
        context.route("**/*", _manual_route)
        context.add_init_script(script=f"({_MANUAL})()")
        _PROTECTED.add(context)
    for tab in context.pages:
        for frame in tab.frames:
            if not frame.is_detached():
                frame.evaluate(_MANUAL)


_INSTALL = r"""() => {
  if (window.__awStop) return;
  const block = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  const click = e => {
    const b = e.target.closest('button,a,input,[role=button],[role=option],[role=radio]');
    if (!b) return;
    if ((b.closest('a[href]') && b !== educationLink) || b.matches('button:not([type=button]),input:is([type=submit],[type=image],[type=reset])')
        || b.hasAttribute('formaction') || /제출|저장|접수|동의|최종|submit|confirm|save|finalize/i.test(
          [b.innerText, b.title, b.getAttribute('aria-label'), b.getAttribute('onclick')].join(' ').replace(/\s/g,''))) {
      block(e);
    }
  };
  const proto = HTMLFormElement.prototype;
  let educationLink = null;
  window.__awEducation = el => {
    educationLink = el;
    try { el.click(); } finally { educationLink = null; }
  };
  const submit = proto.submit, request = proto.requestSubmit;
  proto.submit = proto.requestSubmit = () => {};
  window.addEventListener('submit', block, true);
  window.addEventListener('click', click, true);
  window.__awStop = () => {
    window.removeEventListener('submit', block, true);
    window.removeEventListener('click', click, true);
    proto.submit = submit;
    proto.requestSubmit = request;
    delete window.__awEducation;
    delete window.__awStop;
  };
}"""


class Guard:
    def __init__(self, page: Page):
        self.page = page
        self.site = origin(page.url)
        self.reason = ""

    def _route(self, route):
        req = route.request
        url = unquote(req.url)
        unsafe = (req.method not in ("GET", "HEAD") or _WRITE.search(url)
                  or (req.resource_type not in ("image", "stylesheet", "font", "script", "media")
                      and origin(req.url) != self.site))
        if unsafe:
            if req.is_navigation_request() or origin(req.url) == self.site:
                self.reason = "저장·전송 가능성이 있는 요청을 차단했습니다"
            route.abort()
        else:
            route.fallback()

    def _dialog(self, dialog):
        self.reason = "사이트 확인창이 나타나 취소했습니다"
        dialog.dismiss()

    def __enter__(self):
        self.page.context.route("**/*", self._route)
        self.page.on("dialog", self._dialog)
        return self

    def check(self):
        if self.reason:
            raise Stop(self.reason)
        if self.page.is_closed() or origin(self.page.url) != self.site:
            raise Stop("지원서 탭 또는 사이트가 변경됐습니다")
        for f in self.page.frames:
            if f == self.page.main_frame or origin(f.url) == self.site:
                f.evaluate(_INSTALL)

    def __exit__(self, *_):
        self.page.remove_listener("dialog", self._dialog)
        if self.page.is_closed() and not self.page.context.pages:
            return
        for f in self.page.frames:
            try:
                f.evaluate("() => window.__awStop?.()")
            except Error:
                pass
        self.page.context.unroute("**/*", self._route)


def click_button(btn: Locator, pattern: str):
    """최종 후보 하나의 실제 속성을 클릭 직전에 다시 검사한다."""
    if btn.count() != 1:
        raise Stop("버튼을 하나로 확정할 수 없습니다")
    handle = btn.element_handle(timeout=1500)
    info = handle.evaluate("""el => ({
        ok: el.matches('button[type=button]:enabled, input[type=button]:enabled')
          && !el.closest('a,[aria-disabled=true]') && !el.hasAttribute('formaction'),
        text: el.tagName === 'INPUT' ? el.value : el.innerText,
        names: [el.title, el.getAttribute('aria-label')].filter(Boolean),
        attrs: [el.name, el.id, el.getAttribute('onclick'), el.getAttribute('data-action')].join(' ')
    })""")
    if (not info["ok"] or _WRITE.search(info["attrs"])
            or not all(re.fullmatch(pattern, re.sub(r"\s", "", s), re.I) for s in [info["text"], *info["names"]])):
        raise Stop("허용된 버튼인지 확인할 수 없습니다")
    handle.click(timeout=2500)


def click_education(control: Locator, pattern: str):
    """학력 검색·결과·행 추가에 한해 페이지 내부 링크 한 개를 검증한 뒤 클릭한다."""
    if control.count() != 1 or not control.is_visible():
        raise Stop("학력 화면의 조작 대상을 하나로 확정하지 못했습니다")
    el = control.element_handle(timeout=1500)
    info = el.evaluate(r"""e => ({
      ok: e.matches('a,button[type=button]:enabled,input[type=button]:enabled,[role=option]')
        && !e.closest('button:not([type=button]),[aria-disabled=true],[formaction],[download]'),
      href: e.getAttribute('href') || '',
      labels: [e.innerText, e.getAttribute('aria-label'), e.title, e.querySelector('img')?.alt,
               e.tagName==='INPUT' ? e.value : ''].filter(t=>t?.trim()),
      action: [e.id, e.name, e.getAttribute('onclick')].join(' ')
    })""")
    href = info["href"].strip()
    allowed = r"(?:#[\w-]*|javascript:\s*(?:void\s*\(0\)|[\w.]*?(?:sch|school|major|search|select|pop|add)\w*\([^;{}]*\))?\s*;?)?"
    if (not info["ok"] or not re.fullmatch(allowed, href, re.I)
            or _WRITE.search(href + " " + info["action"] + " " + " ".join(info["labels"]))
            or not any(re.fullmatch(pattern, re.sub(r"\s", "", s), re.I) for s in info["labels"])):
        raise Stop("학력 관련 링크의 동작이 불명확합니다")
    el.evaluate("el => window.__awEducation(el)")
