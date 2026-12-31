"""인크루트 채용 시스템(회사.incruit.com). 회사가 달라도 칸 이름이 같아 이름으로 정확히 연결한다."""

from __future__ import annotations

import re

from playwright.sync_api import Error

from .guard import LOOKUPS, Stop, origin
from .mapper import normalize
from .values import address_key

# 칸 이름: (마스터 키, 나뉜 칸 중 몇 번째, 나뉜 수)
_NAMES = {
    "Name_en_first": ("person.name_en_last", 0, 1),  # 이름과 달리 화면에는 '성'이다
    "Name_en_last": ("person.name_en_first", 0, 1),
    "BirthdateY": ("person.birth_date", 0, 3), "BirthdateM": ("person.birth_date", 1, 3), "BirthdateD": ("person.birth_date", 2, 3),
    "Sex": ("person.gender", 0, 1),
    "Zipcode2": ("person.zipcode", 0, 1), "Address21": ("person.address", 0, 1), "Address22": ("person.address_detail", 0, 1),
    "Military": ("military.status", 0, 1), "MilitaryType": ("military.branch", 0, 1), "MilitaryLevel": ("military.rank", 0, 1),
    "MilitaryEnd": ("military.discharge_type", 0, 1),
    "MilitaryS": ("military.enlist_date", 0, 1), "MilitaryD": ("military.discharge_date", 0, 1),
    "HighschoolName": ("highschool.name", 0, 1), "HighschoolLocation": ("highschool.region", 0, 1),
    "cHstartdateY": ("highschool.enter_date", 0, 2), "cHstartdateM": ("highschool.enter_date", 1, 2),
    "cHenddateY": ("highschool.graduate_date", 0, 2), "cHenddateM": ("highschool.graduate_date", 1, 2),
    "HighschoolEndType": ("highschool.graduate_status", 0, 1),
    "UniversityName": ("univ.name", 0, 1), "UniversityDepart": ("univ.major_track", 0, 1), "UniversityLocation": ("univ.region", 0, 1),
    "UniversityMajor": ("univ.major", 0, 1),
    "UstartdateY": ("univ.enter_date", 0, 2), "UstartdateM": ("univ.enter_date", 1, 2),
    "UenddateY": ("univ.graduate_date", 0, 2), "UenddateM": ("univ.graduate_date", 1, 2),
    "UniversityEndType": ("univ.graduate_status", 0, 1), "UniversityType": ("univ.day_night", 0, 1),
    "UniversityFullscore": ("univ.gpa_max", 0, 1), "UniversityAscore": ("univ.gpa", 0, 1),
    "License": ("cert.name", 0, 1), "LicenseNumber": ("cert.number", 0, 1), "LicenseOrg": ("cert.issuer", 0, 1), "LicenseDate": ("cert.date", 0, 1),
}
# 사이트가 처음부터 골라 두는 목록과, 비어 있으면 아직 손대지 않은 것으로 보는 칸
_DEFAULTS = {"HighschoolEndType": "cHenddateY", "UniversityEndType": "UenddateY", "UniversityMinorType": "UniversityMinor"}
# 해외경험 칸을 수상경력으로 바꿔 쓰는 회사가 있다. '수상내역'은 상 이름이 아니라 내용이다
_AWARD = {"AbroadSchool": "award.title", "AbroadNm": "award.org", "AbroadContent": "award.body", "AbroadStartdate": "award.date"}
_ENGLISH = {"opic": 7, "오픽": 7, "토익스피킹": 2, "toeicspeaking": 2, "opi": 3}
_LEVEL = "Ftest8Level"  # 토익스피킹 점수. 이름과 달리 2번 시험의 칸이다
_SEARCH = {"UniversityName", "UniversityMajor", "UniversityMinor", "License"}


def is_incruit(url):
    return bool(re.search(r"(?:^|\.)incruit\.com$", origin(url)[1] or ""))


def prepare(page, known):
    """화면 글자만으로는 알 수 없는 것. 기본값인 목록은 처음 볼 때 정해 두고 바꾸지 않는다."""
    if known is None:
        blank = page.evaluate("names => names.filter(n => {const e = document.getElementsByName(n)[0]; return e && !e.value})",
                              list(_DEFAULTS.values()))
        known = {"defaults": {name for name, pair in _DEFAULTS.items() if pair in blank}}
    return {**known, "sex": page.evaluate("[...document.getElementsByName('Sex')].map(e => e.value)")}


def apply(mappings, info, master):
    """이름표로 정한 연결을 칸 이름으로 정한 연결로 바꾼다."""
    double = master.value("univ.double_major")
    double = None if double in (None, "없음") else double
    minor = master.value("univ.minor")
    minor = None if minor in (None, "없음") else minor
    tests = {}
    for i, item in enumerate(master.lists["lang"]):
        if normalize(item.get("lang.language") or "") in ("영어", "english"):
            tests.setdefault(_ENGLISH.get(normalize(item.get("lang.test") or "")), i)
    for m in mappings:
        name, label = m.field["name"], m.field["label"]
        if name in info["defaults"]:
            m.field["filled"], m.field["site_default"] = False, True
        if name == "Sex" and len(info["sex"]) == len(m.field["options"]):
            m.field["options"] = info["sex"]  # 글자가 버튼 앞에 있어 한 칸씩 밀려 읽힌다
        if name in _SEARCH:
            m.field["incruit"] = "license" if name == "License" else "school"
        if name in _NAMES:
            key, part, parts = _NAMES[name]
            _set(m, key, part, parts)
            if name == "HighschoolName" and (value := master.value(key)):
                m.text = re.sub(r"(?:고등학교|고)$", "", value)  # '전국고→전국'으로 적으라고 안내한다
            if name.endswith("EndType") and master.value(key) == "졸업예정":
                m.text = "졸업(예)"
        elif name in _AWARD and re.search("상훈|수여기관|수상", label):
            _set(m, _AWARD[name])
        elif name == "TempString1" and "대한민국" in m.field["options"]:
            _set(m, "person.nationality")
        elif name == "TempString2" and "관계" in label:
            _set(m, "person.emergency_relation")
        elif name in ("UniversityMinor", "UniversityMinorType"):
            if not double and not minor:
                m.key, m.skip = None, "dependent"
            elif name == "UniversityMinor":
                _set(m, "univ.double_major" if double else "univ.minor")
            else:
                _set(m, "univ.double_major_type" if double else "univ.minor")
                m.text = "복수" if double else "부"
        elif name == "UniversityFinPoint":
            _set(m, "univ.major_gpa")
            if double:
                m.key, m.hold = None, "전공평점은 주전공·복수전공 합산 여부를 공고에서 확인하고 직접 입력"
        elif re.match(r"InU|cLicense", name):
            m.key, m.skip = None, "dependent"  # 편입 후 대학교와 전문자격증(변호사 등)
        elif match := re.fullmatch(r"Ftest(\d+)(Hscore|Number|Date|Level)", name):
            number = 2 if name == _LEVEL else int(match[1])
            if number not in tests:
                m.key = None
                if None in tests:
                    m.hold = "마스터의 영어시험 이름을 이 지원서의 시험과 연결하지 못함"
                else:
                    m.skip = "dependent"
                continue
            _set(m, {"Hscore": "lang.grade", "Level": "lang.grade", "Number": "lang.number", "Date": "lang.date"}[match[2]])
            m.row = tests[number]
            digits = (master.value("lang.grade", m.row) or "").strip().isdigit()
            if number == 2 and match[2] in ("Hscore", "Level") and digits != (name == _LEVEL):
                m.key, m.hold = None, "토익스피킹은 등급과 점수를 모두 묻습니다. 성적표를 보고 직접 입력"


def _set(m, key, part=0, parts=1):
    m.fixed = True
    m.key, m.part, m.parts, m.sure, m.score, m.skip = key, part, parts, True, 1.0, None
    m.field["school_date"] = parts > 1  # 이름표가 '기간'이어도 연과 월을 따로 넣는다


def add_rows(page, master):
    """자격증과 수상의 빈 행을 마스터 건수만큼 늘린다. 하나라도 적혀 있으면 건드리지 않는다."""
    for name, group, title in (("License", "cert", "자격증"), ("AbroadSchool", "award", "상훈명")):
        for _ in range(9):
            grown = page.evaluate("""([name, want, title]) => {
              const rows = [...document.getElementsByName(name)].filter(e => e.getClientRects().length);
              if (!rows.length || rows.length >= want || rows.some(e => e.value)) return false;
              const table = rows[0].closest('table');
              const add = [...table.querySelectorAll('thead img[alt="추가"]')].filter(e => /^RowDataAdd\\(/.test(e.getAttribute('onclick') || ''));
              if (add.length !== 1 || !table.tHead.innerText.includes(title)) return false;
              add[0].click();
              return [...document.getElementsByName(name)].filter(e => e.getClientRects().length).length === rows.length + 1;
            }""", [name, min(len(master.lists[group]), 10), title])
            if not grown:
                break
            page.wait_for_timeout(100)


def _popup(page, action, path):
    """누르면 뜨는 인크루트 검색 창."""
    before = set(page.context.pages)
    action()
    for _ in range(40):
        page.wait_for_timeout(150)
        for p in set(page.context.pages) - before:
            if re.search(path, p.url) and origin(p.url) == origin(page.url) and p.opener() == page:
                p.on("dialog", lambda d: d.dismiss())
                p.wait_for_load_state("domcontentloaded", timeout=8000)
                return p
    for p in set(page.context.pages) - before:
        p.close()
    raise Stop("검색 창이 열리지 않았습니다")


def _finish(page, popup, field):
    for _ in range(40):
        page.wait_for_timeout(100)
        if popup.is_closed() and (shown := field.input_value(timeout=1500)):
            return shown
    raise Stop("고른 결과가 지원서에 들어가지 않았습니다")


def _short(name):
    return re.sub(r"대학교$", "대", name.strip())


def _forms(name, key):
    """같은 이름으로 볼 표기. 대학은 '고려대', 자격증은 'SQL개발자(SQLD)'처럼 등록돼 있다."""
    if key == "univ.name":
        return {normalize(_short(name))}
    if key == "cert.name":
        return {normalize(x) for x in (name, re.sub(r"\(.*?\)", "", name), *re.findall(r"\(([^)]+)\)", name))} - {""}
    return {normalize(name)}


def lookup(frame, m, value, master):
    """학교·전공·자격증 검색. 마스터와 이름이 같은 결과가 하나일 때만 고른다."""
    page, field, popup = frame.page, frame.locator(m.field["selector"]), None
    if field.count() != 1 or field.input_value():
        raise Stop("검색 칸의 상태가 달라졌습니다")
    LOOKUPS.add(page.context)
    try:
        popup = _popup(page, lambda: field.click(timeout=2500), r"/_lc/popup/popup_search(?:school|license)\.asp")
        issuer = normalize(master.value("cert.issuer", m.index) or "") if m.field["incruit"] == "license" else ""
        wanted, terms = _forms(value, m.key), [value, value.replace(" ", ""), *m.aliases]
        if m.key == "univ.name":
            terms.append(_short(value))
        if inner := re.search(r"\(([^)]+)\)", value):
            terms += [inner[1], re.sub(r"\s*\(.*?\)", "", value)]
        for term in dict.fromkeys(terms):
            popup.locator("#Sch_Nm").fill(term, timeout=3000)
            popup.evaluate("() => { document.getElementById('divSearchList').innerHTML = ''; frmSubmit(); }")
            popup.locator("#divSearchList > *").first.wait_for(state="attached", timeout=6000)
            rows = popup.locator("#divSearchList tr:has(td[onclick^=fnConfirm])")
            names = rows.evaluate_all("els => els.map(r => [...r.querySelectorAll('td')].map(c => c.innerText.trim()))")
            hits = [i for i, row in enumerate(names) if _forms(row[0], m.key) & wanted]
            if m.key == "univ.name" and hits and m.region != "서울" and any("캠퍼스" in r[0] and _short(value) in r[0] for r in names):
                raise Stop("캠퍼스가 여러 곳인 학교입니다. 직접 고르세요")
            if issuer:
                hits = [i for i in hits if len(names[i]) > 1 and normalize(names[i][1]) == issuer]
            if len(hits) > 1:
                raise Stop("이름이 같은 검색 결과가 여러 건입니다")
            if hits:
                rows.nth(hits[0]).locator("td").first.click(timeout=2500)
                shown = _finish(page, popup, field)
                if normalize(shown) != normalize(names[hits[0]][0]):
                    raise Stop("고른 결과와 다른 값이 들어갔습니다")
                return shown
        raise Stop("마스터와 이름이 같은 검색 결과가 없습니다")
    except Error:
        raise Stop("검색 창이 응답하지 않았습니다")
    finally:
        _shut(popup)
        LOOKUPS.discard(page.context)


def postcode(frame, m, master):
    """우편번호와 도로명주소가 모두 마스터와 같은 결과만 고르고, 상세주소까지 함께 넣는다."""
    zipcode, address = master.value("person.zipcode"), master.value("person.address")
    page, popup = frame.page, None
    if not zipcode or not address:
        raise Stop("마스터의 우편번호 또는 도로명주소를 확인하세요")
    fields = [frame.locator(f"[name={n}]") for n in ("Zipcode2", "Address21", "Address22")]
    if any(f.count() != 1 or f.input_value() for f in fields):
        raise Stop("주소 칸에 이미 적힌 값이 있습니다")
    button = frame.locator('button[onclick*="Search_Post(2)"]')
    LOOKUPS.add(page.context)
    try:
        popup = _popup(page, lambda: button.click(timeout=2500), r"/_lc/popup/popup_roadsearch\.asp")
        popup.locator("#txtSearchRoad").fill(address, timeout=4000)
        popup.locator("#btnSearchRoad").click(timeout=2500)
        rows = popup.locator("div.load_lay tbody tr:has(#newZip)")
        rows.first.wait_for(timeout=9000)
        found = rows.evaluate_all("els => els.map(r => [r.querySelector('#newZip').value, r.querySelector('#newRoadAddr').value])")
        hits = [i for i, (code, text) in enumerate(found) if code == zipcode and address_key(text) == address_key(address)]
        if len(hits) != 1:
            raise Stop("마스터의 주소와 정확히 같은 검색 결과가 없습니다")
        rows.nth(hits[0]).locator("p.new").click(timeout=2500)
        popup.locator("#btnOk2").wait_for(timeout=6000)
        popup.locator("#txtAddrDet").fill(master.value("person.address_detail") or "", timeout=2500)
        popup.locator("#btnOk2").click(timeout=2500)
        _finish(page, popup, fields[0])
        return frame.locator(m.field["selector"]).input_value(timeout=1500)
    except Error:
        raise Stop("주소 검색 창이 응답하지 않았습니다")
    finally:
        _shut(popup)
        LOOKUPS.discard(page.context)


def _shut(popup):
    if popup and not popup.is_closed():
        popup.close()
