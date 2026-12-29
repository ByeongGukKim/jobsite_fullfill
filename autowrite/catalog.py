"""표준 항목 목록: 마스터 파일과 채용 사이트 폼을 잇는 공통 키."""

from __future__ import annotations

import re
from dataclasses import dataclass

LIST_GROUPS = ("cert", "lang", "award", "edu", "activity")


@dataclass(frozen=True)
class Key:
    key: str
    kind: str  # text | date | choice | body
    desc: str
    synonyms: tuple[str, ...]

    @property
    def group(self) -> str:
        return self.key.split(".")[0]


def _k(key: str, kind: str, desc: str, synonyms: str) -> Key:
    return Key(key, kind, desc, tuple(synonyms.split()))


KEYS: tuple[Key, ...] = (
    _k("person.name_ko", "text", "지원자 한글 이름", "한글이름 이름 성명 성명한글 이름한글 한글성명 국문이름 국문성명 지원자명"),
    _k("person.name_en", "text", "지원자 영문 이름 전체", "영문이름 영문성명 성명영문 이름영문 영어이름 영문명"),
    _k("person.name_en_last", "text", "영문 성", "영문성 성영문 영문이름성 lastname surname familyname"),
    _k("person.name_en_first", "text", "영문 이름(성 제외)", "영문이름이름 영문명이름 firstname givenname"),
    _k("person.gender", "choice", "성별", "성별"),
    _k("person.birth_date", "date", "생년월일", "생년월일 생일 출생일"),
    _k("person.calendar", "choice", "양력/음력", "양력음력 양음력 음양력"),
    _k("person.nationality", "choice", "국적", "국적 국가"),
    _k("person.phone", "text", "본인 휴대폰", "휴대폰 휴대폰번호 휴대전화 휴대전화번호 핸드폰 핸드폰번호 연락처 전화번호 휴대폰연락처 핸드폰연락처"),
    _k("person.email", "text", "이메일", "이메일 이메일주소 email 전자우편"),
    _k("person.zipcode", "text", "우편번호", "우편번호"),
    _k("person.address", "text", "기본 주소", "주소 기본주소 현주소 도로명주소 거주지 거주지주소 자택주소 현거주지"),
    _k("person.address_detail", "text", "상세 주소", "상세주소 나머지주소"),
    _k("person.emergency_phone", "text", "긴급연락처 전화번호", "긴급연락처 비상연락처 비상연락망 긴급연락처번호 긴급연락망"),
    _k("person.emergency_relation", "choice", "긴급연락처와의 관계", "긴급연락처관계 비상연락처관계 긴급연락처와의관계"),
    _k("person.residence", "choice", "거주 국가", "거주국가 거주국 현거주국가"),
    _k("person.education_level", "choice", "최종 학력", "최종학력"),
    _k("person.veteran", "choice", "보훈 대상 여부", "보훈여부 보훈대상 보훈대상여부 보훈 국가보훈 보훈사항 국가보훈대상여부 보훈정보"),
    _k("person.disability", "choice", "장애 여부", "장애여부 장애 장애사항 장애대상여부 장애인여부 장애정보"),

    _k("military.subject", "choice", "병역 대상 여부(대상/비대상)", "병역대상 병역대상여부"),
    _k("military.status", "choice", "병역 구분(군필/미필/면제)", "병역구분 병역사항 병역여부 병역 군필여부 군필 병역상태 병역정보 병역이행여부"),
    _k("military.service_type", "choice", "복무 구분(현역병/보충역 등)", "복무구분 복무형태 역종 병역유형"),
    _k("military.branch", "choice", "군별(육군/해군/공군)", "군별 군종 군구분 복무군"),
    _k("military.rank", "choice", "계급", "계급 최종계급 전역계급 제대계급"),
    _k("military.specialty", "text", "병과", "병과 주특기 특기"),
    _k("military.discharge_type", "choice", "전역 사유(만기제대 등)", "전역사유 제대사유 제대구분 전역구분"),
    _k("military.enlist_date", "date", "입대일", "입대일 입대일자 입영일 입대년월 입대연월 입대년월일 복무시작일 복무년월 시작일"),
    _k("military.discharge_date", "date", "전역일", "전역일 전역일자 제대일 제대일자 전역년월 전역연월 제대년월 제대연월 복무종료일 제대일제대예정일 전역일전역예정일 종료일"),

    _k("highschool.name", "text", "고등학교 이름", "고등학교명 고등학교 고교명 학교명 학교 출신고교"),
    _k("highschool.region", "choice", "고등학교 소재지", "고등학교소재지 소재지 지역 학교소재지"),
    _k("highschool.track", "choice", "고등학교 계열(인문/자연)", "계열 고교계열 고등학교계열 전공계열 계열구분"),
    _k("highschool.day_night", "choice", "고등학교 주간/야간", "주야구분 주야간 주간야간"),
    _k("highschool.enter_date", "date", "고등학교 입학일", "입학일 입학년월 입학연월 입학일자 입학년도 시작년월입학일"),
    _k("highschool.graduate_date", "date", "고등학교 졸업일", "졸업일 졸업예정년월 졸업예정일 졸업년월 졸업연월 졸업일자 졸업년도 종료년월졸업등"),
    _k("highschool.graduate_status", "choice", "고등학교 졸업 구분", "졸업구분 졸업여부 졸업상태 재학상태"),
    _k("highschool.ged", "choice", "고졸 검정고시 여부", "검정고시 검정고시여부 고졸검정고시 대입검정고시"),

    _k("univ.name", "text", "대학교 이름", "대학교명 대학교 대학명 학교명 학교"),
    _k("univ.region", "choice", "대학교 소재지", "대학교소재지 소재지 지역 학교소재지"),
    _k("univ.degree", "choice", "학위(학사 등)", "학위 학위구분 학위과정 취득학위 학력구분 학업과정"),
    _k("univ.graduate_status", "choice", "대학교 졸업 구분", "졸업구분 졸업여부 졸업상태 재학상태"),
    _k("univ.enter_date", "date", "대학교 입학일", "입학일 입학년월 입학연월 입학일자 입학년도 시작년월입학일"),
    _k("univ.graduate_date", "date", "대학교 졸업일", "졸업일 졸업예정년월 졸업예정일 졸업년월 졸업연월 졸업일자 졸업년도 종료년월졸업등"),
    _k("univ.day_night", "choice", "대학교 주간/야간", "주야구분 주야간 주간야간"),
    _k("univ.major", "text", "주전공", "주전공 전공 전공명 주전공명 학과 학과명 전공학과"),
    _k("univ.double_major", "text", "복수전공 이름", "복수전공 복수전공명 이중전공 복수이중전공"),
    _k("univ.minor", "text", "부전공 이름", "부전공 부전공명"),
    _k("univ.transfer", "choice", "편입 여부", "편입여부 편입 편입구분 입학구분"),
    _k("univ.gpa", "text", "전체 평점(취득)", "전체평점 평점 학점 평균평점 평균학점 총평점 성적 졸업평점 취득평점 전체학점"),
    _k("univ.gpa_max", "choice", "평점 만점 기준", "만점 기준학점 만점기준 평점만점 만점학점 기준평점"),
    _k("univ.credits", "text", "총 이수학점", "총이수학점 이수학점 취득학점 총취득학점"),
    _k("univ.major_gpa", "text", "주전공 평점", "주전공평점 전공평점 전공학점 주전공학점"),
    _k("univ.double_major_gpa", "text", "복수전공 평점", "복수전공평점 복수전공학점"),
    _k("univ.double_major_gpa_max", "choice", "복수전공 평점의 만점 기준", "복수전공만점 복수전공평점만점"),

    _k("univ.major_gpa_max", "choice", "전공 평점 만점 기준", "전공만점 전공만점기준 전공기준평점 전공평점만점 주전공평점만점"),
    _k("univ.major_type", "choice", "첫 번째 전공의 구분(주전공)", "주전공구분"),
    _k("univ.double_major_type", "choice", "두 번째 전공의 구분(복수전공)", "복수전공구분"),
    _k("univ.major_track", "choice", "주전공 계열", "주전공계열"),
    _k("univ.double_major_track", "choice", "복수전공 계열", "복수전공계열"),

    _k("cert.name", "text", "자격증 이름", "자격명 자격증명 자격증 자격면허명 자격증명칭 자격종목"),
    _k("cert.issuer", "text", "자격증 발행기관", "발행기관 발급기관 발행처 발급처 시행기관 주관기관 인증기관 발행처기관"),
    _k("cert.date", "date", "자격증 취득일", "취득일 취득일자 취득년월 취득연월 발급일 합격일 취득년월일"),
    _k("cert.number", "text", "자격증 번호", "자격번호 자격증번호 등록번호 자격증등록번호 인증번호"),

    _k("lang.language", "choice", "외국어 종류", "언어 외국어 외국어명 어학구분 언어명 외국어구분"),
    _k("lang.test", "choice", "어학시험 이름", "시험명 어학시험 어학시험명 시험종류 시험구분 공인시험명 공인시험"),
    _k("lang.grade", "choice", "어학 등급/점수", "등급 점수 점수등급 취득점수 점수및등급 등급점수 급수 취득등급 점수급 점수및급 점수급수"),
    _k("lang.date", "date", "어학 취득일(시험일)", "취득일 시험일 시험응시일 응시일 시험일자 응시일자 취득일자 취득년월 취득연월"),
    _k("lang.number", "text", "어학 성적 번호", "자격번호 수험번호 등록번호 인증번호 성적표번호 자격증번호"),

    _k("award.title", "text", "수상명", "상훈명 수상명 상명 수상내역 수상명칭 수상내용명"),
    _k("award.org", "text", "수상 주관기관", "주관기관 수여기관 시상기관 주최기관 수상기관 주최 기관"),
    _k("award.date", "date", "수상일", "수상일 수상일자 수상년월 수상연월 수여일 발급일"),
    _k("award.body", "body", "수상 상세 내용", "수상내용 상세내용 내용 세부내용 주요내용"),

    _k("edu.name", "text", "교육 과정명", "교육명 과정명 교육과정명 교육과정 연수명 교육이수명"),
    _k("edu.org", "text", "교육 기관", "교육기관 교육기관명 기관명 주관기관 연수기관"),
    _k("edu.hours", "text", "교육 이수 시간", "교육시간 이수시간 교육이수시간 총교육시간"),
    _k("edu.start", "date", "교육 시작일", "시작일 교육시작일 시작년월 시작일자"),
    _k("edu.end", "date", "교육 종료일", "종료일 교육종료일 수료일 종료년월 이수일 종료일자"),
    _k("edu.body", "body", "교육 상세 내용", "교육내용 상세내용 내용 세부내용 주요내용 학습내용"),

    _k("activity.name", "text", "활동/프로젝트 이름", "활동명 프로젝트명 경험명 단체명 활동단체"),
    _k("activity.type", "choice", "활동 구분(학내외활동)", "활동구분"),
    _k("activity.start", "date", "활동 시작일", "시작일 활동시작일 시작년월 시작일자"),
    _k("activity.end", "date", "활동 종료일", "종료일 활동종료일 종료년월 종료일자"),
    _k("activity.body", "body", "활동 상세 내용", "활동내용 상세내용 내용 세부내용 주요내용 경험내용"),
)

BY_KEY = {k.key: k for k in KEYS}

# "기간" 하나로 시작일과 종료일을 함께 받는 폼
PERIODS = {
    "military": ("military.enlist_date", "military.discharge_date"),
    "highschool": ("highschool.enter_date", "highschool.graduate_date"),
    "univ": ("univ.enter_date", "univ.graduate_date"),
    "edu": ("edu.start", "edu.end"),
    "activity": ("activity.start", "activity.end"),
}

_GROUP_PATTERNS: tuple[tuple[str, frozenset[str]], ...] = tuple(
    (pattern, frozenset(groups.split()))
    for pattern, groups in (
        (r"고등학교|고교", "highschool"),
        (r"대학(?!원)", "univ"),
        (r"대학원", "grad"),
        (r"^학사$", "univ"),
        (r"^전문학사$", "junior"),
        (r"학력|^학교\W*$", "highschool univ"),
        (r"병역|군복무", "military"),
        (r"어학|외국어", "lang"),
        (r"(?<!지원)자격|면허", "cert"),
        (r"수상|상훈", "award"),
        (r"교육|연수", "edu"),
        (r"활동|경험|프로젝트|동아리", "activity"),
        (r"경력|직장|인턴", "career"),
        (r"인적|기본|개인정보|지원자정보|신상|주소|연락처|보훈|장애|우대", "person"),
    )
)


# 마스터에 해당 내용이 없는 섹션. "활동", "경험"이라는 말이 들어 있어도 개인 프로젝트를 넣으면 안 된다.
UNSUPPORTED = re.compile(r"봉사|해외|어학연수|연구실적|논문|특허|인턴|관련활동|^경력|^직장|대학원")


def _posting(title: str) -> bool:
    """'2026 신입/경력 채용'처럼 공고 제목에 든 '경력', '교육' 등은 구역 이름이 아니다."""
    return bool(re.search(r"채용|모집|공고", title)) and not re.search(r"우대|보훈|장애", title)


def career_context(field: dict) -> bool:
    """안쪽 '프로젝트' 제목보다 바깥의 근무 경력 구역을 우선한다."""
    for title in [*field["sections"], field["label"]]:
        text = re.sub(r"\s", "", title)
        if _posting(text):
            continue
        if re.search(r"직무경력|근무경력|(?<!수상)경력(사항|기술|정보|이력)|직장|재직|근무처|근무이력|인턴", text):
            return True
        if re.fullmatch(r"[\d.()\-]*경력(사항|상세|입력)?", text):
            return True
    return bool(re.search(r"career|employment|workHistory", field.get("name", ""), re.I))


def activity_context(field: dict) -> bool:
    return not career_context(field) and any(
        re.search(r"학내외|교내외|대외활동|동아리|개인프로젝트|사회활동|^활동사항$", re.sub(r"\s", "", title))
        for title in field["sections"]
    )


def unsupported(sections: list[str], label: str) -> bool:
    for title in sections:
        text = re.sub(r"\s", "", title)
        if _posting(text):
            continue
        if UNSUPPORTED.search(text):
            return True
        if groups_of([title]):
            return False
    return bool(UNSUPPORTED.search(re.sub(r"\s", "", label)))


def groups_of(sections: list[str]) -> frozenset[str]:
    """안쪽 제목부터 살펴 처음 알아본 제목의 소속 그룹을 돌려준다."""
    for title in sections:
        text = re.sub(r"\s", "", title)
        if _posting(text):
            continue
        found: set[str] = set()
        for pattern, groups in _GROUP_PATTERNS:
            if re.search(pattern, text):
                found |= groups
        if {"highschool", "univ"} <= found and not re.search(r"고등학교|고교", text):
            # "학력사항 - 대학교"처럼 한쪽만 명시된 경우 좁힌다
            if re.search(r"대학(?!원)", text):
                found.discard("highschool")
        elif {"highschool", "univ"} <= found and not re.search(r"대학(?!원)", text):
            found.discard("univ")
        if found:
            return frozenset(found)
    return frozenset()
