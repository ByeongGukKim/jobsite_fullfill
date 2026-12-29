"""학력 표의 고교, 대학, 대학교 구역과 입학·졸업 연월을 구별한다."""

import re
from itertools import groupby


def _by_years(title):
    """'대학(2,3년제)'는 전문대, '대학(4년제)'는 대학교로 본다."""
    if "대학" not in title:
        return ""
    if "전문학사" in title:
        return "junior"
    if re.search(r"\((석사|박사|석\W?박사)\)", title):
        return "grad"
    found = re.search(r"(?<!\d)([2-4])(?:\s*[,~·./-]\s*([34]))?\s*년", title)
    years = set(found.groups()) - {None} if found else set()
    return "univ" if years == {"4"} else "junior" if years and "4" not in years else ""


def _kind(f):
    text = " ".join([f["label"], f["placeholder"], *f["sections"]])
    if "대학원" in text or f.get("edu_kind") == "grad":
        return "grad"
    if re.search(r"highsch", f.get("name", ""), re.I):
        return "highschool"
    if f.get("edu_kind"):
        return f["edu_kind"]
    for title in f["sections"]:
        if found := {"학사": "univ", "전문학사": "junior", "석사": "grad", "박사": "grad"}.get(title.strip()):
            return found
    for title in [f["label"], f["placeholder"], *f["sections"]]:
        if re.search("고교|고등학교", title):
            return "highschool"
        if kind := _by_years(title):
            return kind
        if "전문대" in title:
            return "junior"
        if "대학교" in title:
            return "univ"
        if "대학" in title:
            return "college"
    return ""


def _unit(f):
    if f["type"] not in ("select", "number", "text", "combobox"):
        return ""
    for s in [f["placeholder"], f.get("name", ""), f["label"]]:
        s = re.sub(r"[^a-z가-힣]", "", s.lower())
        if s.endswith(("연월", "년월", "yyyymm")):
            continue
        if s.endswith(("년도", "년", "연도", "yy", "year")):
            return "Y"
        if s.endswith(("월", "mm", "month")):
            return "M"
    nums = [opt.strip().rstrip("년월").strip() for opt in f["options"]]
    numbers = [int(x) for x in nums if re.fullmatch(r"[0-9]{1,4}", x)]
    if numbers and all(1900 <= n <= 2200 for n in numbers):
        return "Y"
    if numbers and all(1 <= n <= 12 for n in numbers):
        return "M"
    return ""


def _section(f):
    return (f.get("frame"), f.get("form_group"), any("학력" in t for t in f["sections"]))


def prepare_education(fields):
    for f in fields:
        f.pop("school_group", None)
        f.pop("school_date", None)
        f.pop("school_key", None)
        # 재학기간 한 줄에 입학구분·졸업여부 목록이 섞여 있는 사이트
        if "재학기간" in f["label"].replace(" ", "") and f["type"] == "select" and not _unit(f):
            options = " ".join(f["options"])
            key = "transfer" if "편입" in options else "graduate_status" if "졸업" in options else None
            if key:
                f["school_key"], f["part"], f["parts"] = key, 0, 1
    for _, seq in groupby(fields, _section):
        block = list(seq)
        kinds = [_kind(f) for f in block]
        # 별도 대학교 구역이 있으면 앞의 대학(전문대) 구역에 같은 이력을 넣지 않는다.
        generic = "junior" if "univ" in kinds else "univ"
        kinds = [generic if k == "college" else k for k in kinds]
        for f, kind in zip(block, kinds):
            if kind:
                f["school_group"] = kind
        dated = [i for i, f in enumerate(block) if not f.get("school_key")]
        whole, block, kinds = block, [block[i] for i in dated], [kinds[i] for i in dated]
        units = [_unit(f) for f in block]
        for i, f in enumerate(block):
            if units[i:i+4] != ["Y", "M", "Y", "M"]:
                continue
            dates = block[i:i+4]
            text = " ".join(d["label"] + d["placeholder"] for d in dates)
            if not (("입학" in text and "졸업" in text) or "재학기간" in text.replace(" ", "")):
                continue
            candidates = set(kinds[i:i+4]) - {""}
            if len(candidates) != 1:
                continue
            group = candidates.pop()
            reverse = "졸업" in text and "입학" in text and text.index("졸업") < text.index("입학")
            for j, d in enumerate(dates):
                d["school_group"] = group
                d["school_date"] = "enter_date" if (j < 2) != reverse else "graduate_date"
                d["part"], d["parts"] = j % 2, 2
        # 현대백화점그룹과 같이 한 '학력' 표 안에서 구역명이 일부 칸에만 있는 경우
        current = ""
        for f in whole:
            if not any("학력" in s for s in f["sections"]):
                continue
            if f.get("school_group"):
                current = f["school_group"]
            elif current and re.search(r"학교|소재지|주야|주간|야간|졸업|전공|학과|학점|편입|학위|평점", f["label"]):
                f["school_group"] = current
