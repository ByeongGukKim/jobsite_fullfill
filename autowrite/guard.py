"""자동 진행 중에는 입력 위젯과 명시적으로 허용한 버튼만 조작한다."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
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
# recruiter.co.kr은 1~4단계가 임시저장이고 5단계 저장이 최종 제출이다
_FINAL_STEP = re.compile(r"/resume/(?:save)?step5(?:\.json)?$", re.I)
_STEP_SAVE = re.compile(r"/applicant/v\d+/resume/step[1-4]$")
# 포스코의 최종 제출은 /H22A6000/submit으로 따로 나간다. 기본정보 저장에만 임시저장(T)·제출(S) 표시가 붙는다
_POSCO_SAVE = re.compile(r"/h22a01-recruit/H22A600[0-5]/save$")
_POSCO_DRAFT = re.compile(rb'name="A_FLAG"\r\n\r\nT\r\n')
_MOVE_ASK = "현재페이지를 저장 후 이동하시겠습니까?"
# 다음 단계로 가는 버튼의 글자(공백 제외). 화면 쪽 보호 스크립트에서도 같은 식을 쓴다
NEXT_LABEL = (r"(?:(?:임시)?저장(?:하기)?(?:후|하고|및|&|\+)?)?다음(?:단계|페이지|화면|항목)?(?:으로|로)?(?:이동|진행|작성|가기|계속)?(?:하기)?[>›→»]*"
              r"|(?:임시)?저장(?:후|하고)(?:계속|이동)(?:하기)?|(?:save(?:and|&)?)?(?:next|continue)(?:step|page)?[>›→»]*")
_STATIC = re.compile(r"\.(?:js|css|png|jpe?g|gif|svg|ico|woff2?|map)$", re.I)
_FINAL_FLAG = re.compile(r"(?:is)?(?:final(?:submit)?|submit|complete|applycomplete)(?:yn|flag)?", re.I)
_FINAL_VALUE = re.compile(_FINAL + r"|^(?:final|complete|finish)$", re.I)


def saved_notice(text):
    """'저장되었습니다'처럼 저장이 끝났다는 안내인지."""
    text = re.sub(r"\s", "", text)
    return bool(re.search(r"저장(?:이|을)?(?:완료)?(?:되었|됐|했|하였|완료)", text)) and not re.search(r"못|실패|않|오류|제출|최종", text)


_NO_WAY_BACK = re.compile(r"제출|최종|지원완료|접수|수정(?:이|할수|은)?(?:불가|없)|변경(?:이|할수)?(?:불가|없)|동의|초기화|덮어|삭제(?:하고|후)")


def save_question(text):
    """'변경한 내용을 저장하시겠어요?'처럼 '예'가 저장인 물음인지. 저장하지 않으면 사라진다는 경고가 붙어 있어도 된다."""
    text = re.sub(r"\s", "", text)
    return bool(re.search(r"저장(?!(?:되|하)지|안)[^.?!]{0,14}(?:까요|습니까|겠어요|나요)", text)) and not _NO_WAY_BACK.search(text)


def move_question(text):
    """저장하고 다음 단계로 갈지 묻는 말인지. 제출이나 내용 삭제가 걸린 물음은 아니라고 본다."""
    if save_question(text):
        return True
    text = re.sub(r"\s", "", text)
    return bool(re.search(r"(?:저장|이동|진행|넘어가).{0,12}(?:까요|습니까|겠어요|나요)", text)) and not re.search(
        r"제출|최종|지원완료|접수|수정(?:이|할수|은)?(?:불가|없)|변경(?:이|할수)?(?:불가|없)|삭제|초기화|사라|저장(?:되|하)지|동의", text)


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
        if name == "aflag" and val == "s":
            return True
        if _FINAL_FLAG.fullmatch(name) and val in ("y", "yes", "true", "1", "on"):
            return True
        if name.endswith(("action", "mode", "status", "type", "operation", "cmd", "command", "submit")) and _FINAL_VALUE.search(val):
            return True
    return False


def _final_request(req):
    url = urlsplit(req.url)
    if req.method == "GET" and _STATIC.search(url.path):
        return False  # submit.js처럼 이름만 비슷한 화면 구성 파일
    if _FINAL_PATH.search(unquote(url.path)) or any(_final_params({k: v}) for k, v in parse_qsl(url.query)):
        return True
    if req.method in ("GET", "HEAD", "OPTIONS"):
        return False
    if _FINAL_STEP.search(url.path):
        return True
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
    if re.search(r"\.sentry\.io$", urlsplit(route.request.url).hostname or ""):
        route.abort()  # 사이트의 오류 기록 전송. 입력한 내용이 섞일 수 있어 보내지 않는다
    elif _final_request(route.request):
        print("최종 제출로 판단한 요청을 차단했습니다.")
        route.abort()
    else:
        route.fallback()


_MANUAL = r"""() => {
  if (window.__awFinalGuard) return;
  // 우편번호 검색창의 '검색'도 폼 전송이라 막으면 주소를 찾을 수 없다. 지원서를 제출할 수 있는 화면이 아니다.
  if (/^postcode\.map\.(kakao|daum)\.(com|net)$/.test(location.hostname)) return;
  // 인크루트의 학교·주소·사진 창. 검색 버튼이 frmSubmit()이라 막히면 직접 찾을 수도 없다. 지원서 전송은 본문 화면에서만 나간다.
  if (/(^|\.)incruit\.com$/.test(location.hostname) && location.pathname.startsWith('/_lc/popup/')) return;
  window.__awFinalGuard = true;
  const final = /__FINAL__|^finish$|^complete$/i;
  const draft = /^(?:(?:입사)?지원서)?(?:임시)?저장(?:하기)?$|^(?:save|savedraft|saveasdraft|draftsave|tempsave)$/i;
  const clean = s => (s || '').replace(/\s/g,'');
  const labels = el => [el.innerText, el.getAttribute('aria-label'), el.title,
    el.tagName === 'INPUT' ? el.value : '', el.querySelector('img')?.alt].map(clean);
  // 임시저장 버튼도 form.submit()으로 보내는 일이 흔하다. 그 호출 자체는 제출 표시로 보지 않는다.
  const code = el => {
    const text = el.getAttribute('onclick') || '';
    return labels(el).some(t => draft.test(t)) ? text.replace(/\.submit\(\s*\)/g, '') : text;
  };
  const unsafe = el => !!el && [...labels(el), el.id, el.name, el.getAttribute('data-action'),
    el.getAttribute('formaction'), el.getAttribute('href'), code(el)]
    .some(t => final.test(clean(t)));
  // 공고 화면의 '지원하기'는 작성 화면으로 들어가는 버튼이다. 입력칸이나 제출·검토 문구가 있는 화면에서는 계속 막는다.
  const entry = el => {
    if (el.form || el.closest('form') || !labels(el).some(t => t === '지원하기')) return false;
    if ([...labels(el).filter(t => t !== '지원하기'), el.id, el.name, el.getAttribute('data-action'), el.getAttribute('href'),
         el.getAttribute('onclick')].some(t => final.test(clean(t)))) return false;
    const shown = [...document.querySelectorAll('input,select,textarea')].filter(e => e.getClientRects().length && e.type !== 'hidden');
    const text = document.body.innerText;
    return shown.length <= 2 && /채용\s?공고|모집/.test(text) && !/최종\s?(?:검토|확인|제출|점검)|제출\s?검토|지원서\s?(?:확인|검토|제출|미리)/.test(text);
  };
  const save = el => !!el && !unsafe(el) && labels(el).some(t => draft.test(t));
  const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  const proto = HTMLFormElement.prototype;
  const nativeSubmit = proto.submit, nativeRequest = proto.requestSubmit;
  let saving = null;
  // 본문에 지원서 비밀번호 칸을 둔 사이트가 있다. 칸이 많은 화면은 로그인이나 접수 화면이 아니다.
  const small = root => [...root.querySelectorAll('input,select,textarea')]
    .filter(e => e.getClientRects().length && !/^(hidden|submit|button|image|reset)$/.test(e.type)).length <= 15;
  const login = (form, btn) => !!form.querySelector('input[type=password]') && small(form) && (!btn || labels(btn).some(t => /^(로그인(하기)?|login|signin)$/i.test(t)));
  // 비밀번호를 만드는 접수 화면의 '지원하기'는 최종 제출이 아니라 본문으로 들어가는 버튼이다
  const gate = btn => !!btn && small(document) && labels(btn).some(t => /^(지원하기|지원서작성(하기)?)$/.test(t))
    && [...document.querySelectorAll('input[type=password]')].some(e => e.offsetWidth > 0 && e.offsetHeight > 0);
  // '다음'이나 번호가 붙은 단계 탭을 전송 버튼으로 만든 사이트가 있다. 막으면 화면을 넘길 수 없다.
  const step = btn => !!btn && (labels(btn).some(t => /^(?:__NEXT__|이전(?:단계|페이지|으로)?)$/i.test(t))
    || (/^[1-4]$/.test(btn.getAttribute('data-step') || '') && !!btn.closest('nav')));
  const permitted = (form, btn) => {
    if (gate(btn)) return true;
    const action = btn?.getAttribute('formaction') || form.getAttribute('action') || '';
    if (final.test(clean(action)) || unsafe(btn)) return false;
    if (window.__awStepping || step(btn)) return true;
    return save(btn) || login(form, btn) || (!btn && (saving === form || /draft|tempsave|임시저장|\/save\b/i.test(action)));
  };
  window.addEventListener('click', e => {
    const b = e.target.closest('button,a,input[type=submit],input[type=button],input[type=image],[role=button],[data-action]');
    if (b) saving = null;
    if (!b || entry(b) || gate(b)) return;
    if (unsafe(b) || (b.form && ['submit','image'].includes(b.type) && !permitted(b.form,b))) {
      stop(e);
    } else if (save(b)) {
      // 서버 확인을 거쳐 잠시 뒤에 저장하는 사이트가 있다. 다른 버튼을 누르면 바로 끝난다.
      const form = saving = b.form || b.closest('form');
      setTimeout(() => {if (saving === form) saving = null}, 3000);
    }
  }, true);
  window.addEventListener('submit', e => {if (!permitted(e.target,e.submitter)) stop(e)}, true);
  proto.submit = function() { if (permitted(this)) return nativeSubmit.call(this) };
  proto.requestSubmit = function(btn) {
    if (permitted(this, btn)) return nativeRequest.apply(this, arguments);
  };
}""".replace("__FINAL__", _FINAL).replace("__NEXT__", NEXT_LABEL)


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
    if (((b.closest('a[href]') || b.matches('button:not([type=button])')) && b !== educationLink) || b.matches('input:is([type=submit],[type=image],[type=reset])')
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


# 학교·전공 이름을 조회하는 동안에만, 조회임이 주소에 드러나는 같은 사이트의 요청을 통과시킨다.
LOOKUPS = WeakSet()
_LOOKUP_PATH = re.compile(r"/(?:select|search|find|get|list)[a-z]*(?:schl?|school|univ|mjr|major|dept)[a-z]*(?:\.\w+)?$"
                          r"|/_lc/popup/popup_search(?:school|license)_ajax\.asp$", re.I)
_LOOKUP_API = re.compile(r"/search-filter/(?:high-school|college|college-major|license|foreign-exam)$|^/app/search/addrsearchapi\.do$", re.I)
# 로그인 유지 요청을 막으면 사이트가 스스로 로그아웃해 저장하지 않은 입력이 사라진다.
_KEEPALIVE_PATH = re.compile(r"/(?:keep[-_]?(?:login|alive|session)|(?:extend|refresh)[-_]?(?:login|session|token)|[\w-]*auth/[\w/-]*token)$", re.I)
# 같은 회사 서버의 코드표 조회. 단계가 바뀌거나 선택지가 열릴 때마다 필요하다.
_CODES_PATH = re.compile(r"/(?:get|select)\w*code(?:s|_?list)$", re.I)
_LIST_PATH = re.compile(r"/(?:(?:high)?school|univ|major|licen[sc]e|cert|(?:foreign)?exam)[a-z]*list$|/\w+P\d+/list$|/popup/address$", re.I)
# 카카오 우편번호 서비스. 지원서와 다른 사이트지만 주소를 찾는 동안의 조회만 통과시킨다.
POSTCODE = re.compile(r"postcode\.map\.(?:kakao|daum)\.(?:com|net)")
# 행정안전부 도로명주소 조회. 검색어로 주소만 보낸다.
_JUSO = "business.juso.go.kr"
_AUTOSAVE_PATH = re.compile(r"/auto[-_]?save[\w.-]*$", re.I)


def _school_query(req):
    """주소가 지원서와 같은 학교 자동완성. 본문이 [검색어, 학교 종류] 두 개뿐일 때만 조회로 본다."""
    if req.method != "POST" or not req.headers.get("next-action"):
        return False
    try:
        body = json.loads((req.post_data_buffer or b"").decode())
    except ValueError:
        return False
    return (isinstance(body, list) and len(body) == 2 and all(isinstance(x, str) for x in body)
            and len(body[0]) <= 40 and bool(re.fullmatch(r"(?:HIGH_?SCHOOL|COLLEGE|JUNIOR_COLLEGE|UNIVERSITY|GRADUATE_SCHOOL|MAJOR)", body[1])))


def _family(url, site):
    """api.회사.co.kr처럼 지원서와 같은 회사 도메인의 서버인지."""
    def root(host):
        parts = (host or "").split(".")
        return parts[-(3 if len(parts) > 2 and len(parts[-1]) == 2 and len(parts[-2]) <= 3 else 2):]
    scheme, host, _ = origin(url)
    return scheme == site[0] and len(root(host)) > 1 and root(host) == root(site[1])


class Guard:
    def __init__(self, page: Page):
        self.page = page
        self.site = origin(page.url)
        self.reason = ""
        self.moving = False  # 단계를 옮기는 동안에만 그 단계의 임시저장을 통과시킨다
        self.stepping = False  # 사용자가 확인한 '다음' 버튼을 누르는 동안
        self.notice = ""  # 방금 넣은 칸 때문에 뜬 사이트의 알림이나 확인창. 그 칸만 실패로 남긴다
        self.log = []  # 막거나 취소하고 계속 진행한 일
        self.dialogs = 0  # 사용자가 그대로 두고 계속하라고 한 창의 수
        self.body_ok = False  # 인증 칸이 있지만 지원서 본문이 맞다고 사용자가 확인했는지
        self.incruit = None  # 인크루트 화면에서 처음 볼 때 정한 기본값
        self.blind_ok = False  # 사용자가 블라인드 안내를 읽고 진행하기로 했는지
        self.others = [p for p in page.context.pages if p != page]

    @contextmanager
    def step(self):
        """확인받은 '다음'이 만드는 임시저장과 화면 이동만 통과시킨다. 최종 제출로 보이는 요청은 그대로 막는다."""
        self.stepping = True
        self._each("() => { window.__awStepping = true; window.__awStop?.() }")
        try:
            yield
        finally:
            self.stepping = False
            self._each("() => { delete window.__awStepping }")

    def _each(self, script):
        for f in self.page.frames:
            try:
                f.evaluate(script)
            except Error:
                pass

    def _from_other_tab(self, req):
        """시작 전부터 열려 있던 다른 탭의 요청. 막으면 그 탭의 로그인이 풀릴 수 있다."""
        try:
            return req.frame.page in self.others
        except Error:
            return False

    def _embedded(self, req):
        """다른 사이트를 iframe으로 여는 단순 조회."""
        try:
            return req.method == "GET" and origin(req.url) != self.site and req.frame.parent_frame is not None
        except Error:
            return False

    def _route(self, route):
        req = route.request
        if self._from_other_tab(req):
            route.fallback()
            return
        url = unquote(req.url)
        path = urlsplit(url).path
        background = req.resource_type in ("xhr", "fetch") and origin(req.url) == self.site
        if (background and req.method == "POST" and self.page.context in LOOKUPS and _LOOKUP_PATH.search(path)
                and not _WRITE.search(url) and not _final_request(req)):
            route.fallback()
            return
        if background and _school_query(req) and not _WRITE.search(url) and not _final_request(req):
            route.fallback()
            return
        looking = self.page.context in LOOKUPS
        host = urlsplit(req.url).hostname or ""
        if looking and req.method == "GET" and (POSTCODE.fullmatch(host) or (host == _JUSO and path.startswith("/addrlink/"))):
            route.fallback()
            return
        api = req.resource_type in ("xhr", "fetch") and _family(req.url, self.site)
        if ((background or api) and req.method == "POST" and not _WRITE.search(url) and not _final_request(req)
                and (_CODES_PATH.search(path) or (looking and _LIST_PATH.search(path)))):
            route.fallback()
            return
        if api and not _WRITE.search(url) and not _final_request(req) and (
                req.method in ("GET", "HEAD", "OPTIONS")
                or (req.method == "POST" and (_KEEPALIVE_PATH.search(path)
                    or (self.page.context in LOOKUPS and _LOOKUP_API.search(path))))):
            route.fallback()
            return
        if api and self.moving and req.method == "PUT" and _STEP_SAVE.search(path) and not _final_request(req):
            route.fallback()
            return
        if (background and self.moving and req.method == "POST" and _POSCO_SAVE.search(path) and not _final_request(req)
                and ("H22A6000" not in path or len(_POSCO_DRAFT.findall(req.post_data_buffer or b"")) == 1)):
            route.fallback()
            return
        if self.stepping and (origin(req.url) == self.site or _family(req.url, self.site)):
            if _final_request(req):
                self.reason = "최종 제출로 보이는 요청이라 막았습니다. 지금 화면을 직접 확인하세요"
                route.abort()
                return
            if req.method in ("GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH"):
                route.fallback()
                return
        if background and _AUTOSAVE_PATH.search(path):
            route.abort()  # 사이트가 주기적으로 보내는 자동저장. 사용자의 조작이 아니므로 막기만 하고 계속한다
            return
        still = (req.method == "GET" and req.resource_type in ("image", "stylesheet", "font", "script")
                 and _STATIC.search(path) and not urlsplit(url).query)  # btDelete.gif처럼 이름만 비슷한 그림
        unsafe = (req.method not in ("GET", "HEAD") or (_WRITE.search(url) and not still)
                  or (req.resource_type not in ("image", "stylesheet", "font", "script", "media")
                      and origin(req.url) != self.site))
        if unsafe:
            if self._embedded(req):
                pass  # 광고·통계용 iframe. 막기만 하고 계속한다
            elif req.is_navigation_request() or origin(req.url) == self.site:
                self._blocked(req)
            route.abort()
        else:
            route.fallback()

    def note(self, text):
        """멈추지 않고 넘어간 일. 보고서에 남긴다."""
        if text not in self.log:
            self.log.append(text)

    def _blocked(self, req):
        """저장·전송으로 보이는 요청을 막은 뒤. 입력 중이면 막기만 하고 계속하고, 최종 제출이나 단계 이동이면 전체를 멈춘다."""
        if _final_request(req) and not re.search(r"auto[-_]?complete", urlsplit(req.url).path, re.I):
            self.reason = "최종 제출로 보이는 요청이라 막았습니다. 지금 화면을 직접 확인하세요"
        elif self.moving or self.stepping or req.is_navigation_request():
            self.reason = "저장·전송 가능성이 있는 요청을 차단했습니다"
        else:
            path = re.sub(r"\d{3,}|[^\x20-\x7e]+", "…", urlsplit(req.url).path)[-60:]
            self.note(f"저장·전송 가능성이 있는 요청을 막고 계속함 · {req.method} {path}")

    def _dialog(self, dialog):
        # '군필여부를 군필(을)를 선택하셨습니다'처럼 고른 것을 되읽어 주는 알림
        if dialog.type == "alert" and re.search(r"선택하셨습니다", dialog.message) and not re.search(r"오류|불가|실패|없습니다", dialog.message):
            dialog.accept()
            return
        # 방금 넣은 칸의 형식이 맞지 않는다는 알림. 그 칸만 실패로 남기고 나머지는 계속 채운다
        if (dialog.type == "alert" and not (self.moving or self.stepping)
                and re.search(r"(?:정확히|올바르게|바르게)\s*입력되지\s*않았|숫자로?만\s*입력", dialog.message)):
            self.notice = dialog.message.strip()[:80]
            dialog.accept()
            return
        if self.moving and dialog.type == "confirm" and dialog.message.strip() == _MOVE_ASK:
            dialog.accept()
            return
        if self.stepping and (saved_notice(dialog.message) if dialog.type == "alert"
                              else dialog.type == "confirm" and move_question(dialog.message)):
            dialog.accept()
            return
        if (self.moving or self.stepping) and dialog.type in ("alert", "confirm"):  # 필수 칸이 비어 넘어갈 수 없다는 안내
            self.reason = "다음 단계로 넘어가지 못했습니다 · 사이트 안내: " + dialog.message.strip()[:200]
            dialog.dismiss()
            return
        # 무엇을 묻는지 모르는 창은 취소하고, 그때 넣던 칸만 직접 확인하게 남긴다
        text = re.sub(r"\S+@\S+|\d{3,}", "…", " ".join(dialog.message.split()))[:80]
        self.notice = "확인창을 취소함: " + text
        self.note("사이트 확인창을 취소하고 계속함 · " + text)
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
        if self.stepping:
            return  # 화면이 바뀌는 중에는 클릭 차단을 다시 걸지 않는다. 요청 차단은 계속 동작한다
        for f in self.page.frames:
            if f == self.page.main_frame or origin(f.url) == self.site:
                f.evaluate(_INSTALL)

    def __exit__(self, *_):
        self.page.remove_listener("dialog", self._dialog)
        if self.page.is_closed() and not self.page.context.pages:
            return
        self._each("() => window.__awStop?.()")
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
    handle.evaluate("e => e.scrollIntoView({block: 'center'})")  # 아래에 고정된 메뉴에 가리지 않게 한다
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
    allowed = r"(?:#[\w-]*|javascript:\s*(?:void\s*\(0\)|[\w.]*?(?:sch|school|major|search|select|pop|add)\w*\([^;{}]*\))?\s*;?|javasript:)?"  # 마지막은 오타로 동작이 없는 주소
    if (not info["ok"] or not re.fullmatch(allowed, href, re.I)
            or _WRITE.search(href + " " + info["action"] + " " + " ".join(info["labels"]))
            or not any(re.fullmatch(pattern, re.sub(r"\s", "", s), re.I) for s in info["labels"])):
        raise Stop("학력 관련 링크의 동작이 불명확합니다")
    el.evaluate("el => window.__awEducation(el)")
