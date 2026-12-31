// 화면의 입력칸 구조만 수집한다. 입력된 값은 읽어가지 않고, 비어 있는지 여부만 남긴다.
// 페이지를 클릭하거나 바꾸지 않는다.
() => {
  const FIELD = [
    'input', 'select', 'textarea', '[contenteditable="true"]', '[role="combobox"]',
    '[role="radio"]', '[role="checkbox"]', '[aria-haspopup="listbox"]',
  ].join(',');
  const HEADING = 'h1,h2,h3,h4,h5,h6,legend,caption,[role="heading"],[class*="title" i],[class*="tit_" i]';
  const SKIP_TEXT = 'script,style,select,textarea,button,[role="combobox"],[role="listbox"],[contenteditable="true"]';
  // 일부 채용 사이트는 전역 Map, Set을 순회할 수 없는 자체 구현으로 바꾼다.
  const IGNORED = ['hidden', 'password', 'submit', 'button', 'image', 'reset', 'search'];
  const WRAPPER = '[role="combobox"],[aria-haspopup="listbox"]';
  const EMPTY_CHOICE = /^(-+|선택|선택하세요|선택해\s?주세요|select.*|YYYY|MM|(?:연도|년도?|월)(?:\s*선택)?|.{1,30}선택(?:\s?(?:하세요|하십시오|해\s?주세요))?\.?|.{1,30}\*)?$/i;
  const tidy = (t) => t.replace(/[\u200b-\u200d\ufeff]/g, '').replace(/\s+/g, ' ').trim();
  const UNIT = /^[\s\d년월일시분/~.,:@()*\-–—+]*$/;

  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const textOf = (node) => {
    if (!node) return '';
    if (node.nodeType === Node.TEXT_NODE) return tidy(node.textContent);
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches(SKIP_TEXT)) return '';
    return tidy([...node.childNodes].map(textOf).filter(Boolean).join(' '));
  };
  const usable = (t) => t && t.length <= 120 && !UNIT.test(t);
  const hasField = (n) => n.nodeType === Node.ELEMENT_NODE && (n.matches(FIELD) || !!n.querySelector(FIELD));

  const ids = new WeakMap();
  let nextId = 1;
  const idOf = (node) => {
    if (!ids.has(node)) ids.set(node, nextId++);
    return ids.get(node);
  };
  const hit = (node, text, scope = '') => ({ text, node, group: idOf(node) + scope });

  const tableLabel = (el) => {
    const cell = el.closest('td,dd');
    if (!cell) return null;
    if (cell.tagName === 'DD') {
      let p = cell.previousElementSibling;
      while (p && p.tagName !== 'DT') p = p.previousElementSibling;
      return p && usable(textOf(p)) ? hit(p, textOf(p)) : null;
    }
    const row = cell.closest('tr');
    let p = cell.previousElementSibling;
    while (p && p.tagName !== 'TH') p = p.previousElementSibling;
    if (p && usable(textOf(p))) return hit(p, textOf(p));
    const head = cell.closest('table')?.tHead?.rows;
    const th = head?.[head.length - 1]?.cells[cell.cellIndex];
    return th && usable(textOf(th)) ? hit(th, textOf(th), ':' + row.rowIndex) : null;
  };
  const SENTENCE = /(니다|세요|십시오|시오|바랍니다|나요|까요)\s*[.?!)]*$/;
  // "이름 / 공백 없이 입력해 주세요."처럼 이름과 안내문이 한 상자에 있으면 이름만 쓴다
  const titleOf = (el, p) => {
    const all = textOf(p);
    if (el.tagName === 'TEXTAREA' || p.nodeType !== Node.ELEMENT_NODE || !SENTENCE.test(all)) return all;
    let first = p;
    while (first) {
      const next = [...first.childNodes].find((c) => textOf(c));
      if (!next || next.nodeType === Node.TEXT_NODE) break;
      first = next;
    }
    const t = textOf(first);
    return usable(t) && t.length <= 30 && !SENTENCE.test(t) ? t : all;
  };
  const nearbyLabel = (el) => {
    let node = el;
    // 달력 칸은 겉상자가 여러 겹이라 라벨이 더 멀리 있다
    const limit = /^YYYY/.test(el.getAttribute('placeholder') || '') ? 9 : 6;
    for (let depth = 0; depth < 13 && node && node !== document.body; depth++, node = node.parentElement) {
      // 멀리 있는 글자는 이 칸 하나만 감싼 상자의 이름일 때만 라벨로 본다
      if (depth >= limit && (node.querySelectorAll(FIELD).length > 1 || node.matches('form,main,section'))) return null;
      let notice = null;
      for (let p = node.previousSibling; p; p = p.previousSibling) {
        if (hasField(p)) continue;
        const t = titleOf(el, p);
        if (!usable(t)) continue;
        if (!SENTENCE.test(t) || el.tagName === 'TEXTAREA') return hit(p, t);
        notice ??= hit(p, t); // 이름과 칸 사이에 안내문이 있으면 같은 상자의 앞쪽 이름을 먼저 찾는다
      }
      if (notice) return notice;
    }
    return null;
  };
  const TOGGLE = /^(toggle|open|close|clear|show)\b|suggestions/i; // 칸 이름이 아니라 버튼의 동작 설명
  const ownLabel = (el) => {
    const refs = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map((id) => document.getElementById(id)).filter(Boolean);
    const refText = refs.map(textOf).join(' ').trim();
    if (usable(refText)) return hit(refs[0], refText);
    for (const l of el.labels || []) if (usable(textOf(l))) return hit(l, textOf(l));
    const aria = el.getAttribute('aria-label');
    return usable(aria) && !TOGGLE.test(aria.trim()) ? hit(el, aria.trim()) : null;
  };
  // 드롭다운은 바깥 상자가 아니라 안쪽 input에 라벨이 붙어 있는 경우가 많다
  const innerInput = (el) => (el.matches(WRAPPER) && el.tagName !== 'INPUT' ? el.querySelector('input:not([type="hidden"])') : null);
  const labelOf = (el) => {
    const inner = innerInput(el);
    return ownLabel(el) || (inner && ownLabel(inner)) || tableLabel(el) || nearbyLabel(el);
  };
  // 펼침 버튼이 실제 입력칸을 감싼 구조에서는 안쪽 입력칸을 쓴다
  const isToggle = (el) => !!el && el.tagName !== 'INPUT' && el.getAttribute('role') !== 'combobox'
    && el.matches('[aria-haspopup="listbox"]') && !!el.querySelector('input[role="combobox"]');
  const choiceFilled = (el) => {
    // 고른 값이 없다고 위젯이 스스로 표시한 경우. 안내 문구가 "만점기준"처럼 제각각이다
    if (el.hasAttribute('data-placeholder-shown') || el.getAttribute('data-placeholder') === '') return false;
    const copy = el.cloneNode(true);
    copy.querySelectorAll('label,[role="listbox"],svg,i,legend').forEach((n) => n.remove());
    const value = el.tagName === 'INPUT' ? el.value : innerInput(el)?.value || '';
    return !EMPTY_CHOICE.test(tidy(copy.textContent)) || !EMPTY_CHOICE.test(tidy(value));
  };
  // 날짜 값 자체는 내보내지 않고 구분 기호가 든 형식만 남긴다
  // recruiter.co.kr은 칸마다 날짜 단위를 적어 둔다. 종료일(END)은 짝인 시작일의 단위를 따른다
  const dateUnit = (el) => {
    const [pair, unit] = (el.getAttribute('data-dates') || '').split(/[: ]/);
    const own = unit === 'END' ? [...document.querySelectorAll('[data-dates]')].map((e) => e.getAttribute('data-dates').split(/[: ]/))
      .find(([name, u]) => name === pair && /^YMD?$/.test(u))?.[1] : unit;
    return { YM: 'YYYY.MM', YMD: 'YYYY.MM.DD' }[own] || '';
  };
  const dateFormat = (el) => {
    const m = /^\d{4}([.\-/])\d{2}(\1\d{2})?$/.exec(el.value || '');
    return m ? `YYYY${m[1]}MM${m[2] ? m[1] + 'DD' : ''}` : '';
  };

  const sectionsOf = (el, label) => {
    const out = [];
    const push = (raw) => { const t = raw.replace(/^[-–·•]\s*/, '').replace(/^(학내외활동|해외경험|수상경력|교육이수사항|직장경력)\s*\d+$/, '$1'); if (usable(t) && t.length <= 40 && t !== label && !out.includes(t)) out.push(t); };
    // "대학교(4년)", "대학(2,3년제)", "4년제 대학교"처럼 수업 연한이나 학위가 붙은 이름도 학교 구분으로 본다
    const school = /^(?:(?:[-–·•]\s*)?(?:[2-4](?:\s*[,~·.\/-]\s*[34])?\s*년제?\s*)?(고등학교|고교|대학교|전문대학|대학원|대학)(?:\s*\((?:[2-6](?:\s*[,~·.\/-]\s*[3-6])?\s*년제?|교|학사|전문학사|석사|박사|석[,·\/]?박사)\))?(?:\s*(?:학력|정보|사항|\d+))?|[-–·•]\s*(?:학내외활동|해외경험|수상경력|교육이수사항|직장경력)(?:\s*\d+)?)\s*\*?$/;
    const row = el.closest('tr');
    if (row) {
      for (const th of row.querySelectorAll('th')) {
        const t = textOf(th);
        if (school.test(t)) push(t);
      }
    }
    for (let node = el; node && node !== document.body && out.length < 3; node = node.parentElement) {
      const own = [...node.children].find((c) => c.matches('legend,caption'));
      if (own) push(textOf(own));
      for (let p = node.previousElementSibling; p; p = p.previousElementSibling) {
        if (hasField(p)) continue;
        if (school.test(textOf(p))) { push(textOf(p)); break; }
        const heads = p.matches(HEADING) ? [p] : [...p.querySelectorAll(HEADING)];
        if (heads.length) { push(textOf(heads[heads.length - 1])); break; }
      }
    }
    return out;
  };
  const selectorOf = (el) => {
    if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) return '#' + CSS.escape(el.id);
    const path = [];
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      if (n !== el && n.id && document.querySelectorAll('#' + CSS.escape(n.id)).length === 1) {
        path.unshift('#' + CSS.escape(n.id));
        break;
      }
      const same = n.parentElement ? [...n.parentElement.children].filter((c) => c.tagName === n.tagName) : [n];
      path.unshift(n.tagName.toLowerCase() + (same.length > 1 ? `:nth-of-type(${same.indexOf(n) + 1})` : ''));
    }
    return path.join(' > ');
  };
  const typeOf = (el) => {
    const role = el.getAttribute('role');
    if (el.tagName === 'SELECT') return 'select';
    if (el.tagName === 'TEXTAREA' || el.isContentEditable) return 'textarea';
    if (role === 'radio' || role === 'checkbox') return role;
    if (role === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox') return 'combobox';
    return ['radio', 'checkbox', 'file', 'date', 'month', 'email', 'tel', 'number'].includes(el.type) ? el.type : 'text';
  };
  // 학력 검색 링크의 고정 문구와 필드 속성만 읽는다. 학교명이나 선택값은 기록하지 않는다.
  const eduInfo = (el) => {
    const marker = [el.title, el.getAttribute('aria-label'), el.getAttribute('placeholder')].join(' ');
    const box = el.closest('td,dd,li') || el.closest('label')?.parentElement || el.parentElement;
    const controls = box && !box.matches('body,form,main') && box.querySelectorAll('a,button,input[type=button]');
    const hints = Array.from(controls || []).map(b => tidy([b.textContent, b.title, b.getAttribute('aria-label'),
      b.querySelector('img')?.alt, b.type === 'button' ? b.value : ''].join(' ')));
    const school = hints.find(t=>/(학교|대학|고교).*(검색|찾기)/.test(t) && !/전공|학과/.test(t));
    const major = hints.some(t=>/(전공|학과).*(검색|찾기)/.test(t));
    const text = marker + ' ' + (school || '');
    const kind = /대학원/.test(text) ? 'grad' : /고등학교|고교/.test(text) || /highsch/i.test(el.name) ? 'highschool'
      : /전문대/.test(text) ? 'junior' : /대학교/.test(text) ? 'univ' : /대학/.test(text) ? 'college' : '';
    return {edu_kind:kind, edu_search:school ? 'school' : major ? 'major' : ''};
  };
  // 목록의 첫 안내 문구("만점기준 선택")는 그 칸의 이름이다. 고른 뒤에도 같은 칸으로 알아보게 선택 여부와 무관하게 읽는다
  const promptOf = (el) => {
    const t = el.tagName === 'SELECT' && el.options.length ? tidy(el.options[0].text) : '';
    return /선택/.test(t) && EMPTY_CHOICE.test(t) ? t : '';
  };
  // 누르면 검색창이 뜨는 읽기 전용 칸: 칸 자체를 누르는 곳('click')과 돋보기 버튼만 있는 곳('icon')
  const lookupOf = (el, type) => {
    if (type !== 'text' || !el.readOnly) return '';
    if (/search|popup/i.test(el.getAttribute('onclick') || '')) return 'click';
    if (!/검색|우편번호|주소/.test(el.getAttribute('placeholder') || '')) return '';
    for (let n = el.parentElement, i = 0; n && i < 3; n = n.parentElement, i++) {
      const bs = [...n.querySelectorAll('button[type=button]')].filter(visible);
      if (bs.length) return bs.length === 1 && !tidy(bs[0].textContent) && bs[0].querySelector('img,svg') ? 'icon' : '';
    }
    return '';
  };
  // 전공을 여러 줄로 추가하는 화면에서 몇 번째 전공 줄인지. 줄마다 '주전공·복수전공' 버튼이 한 묶음씩 있다
  const majorRow = (el, inside) => {
    const kinds = [...document.querySelectorAll('button[type=button]')].filter((b) => visible(b) && tidy(b.textContent) === '주전공');
    const n = kinds.filter((b) => b !== el && (b.compareDocumentPosition(el) & 4)).length;
    return kinds.length ? (inside ? n - 1 : n) : null;
  };
  // 칸 바로 앞과 뒤에 적힌 글자("입학 [칸] 년"). 사이에 다른 칸이 있으면 그 칸의 글자이므로 읽지 않는다
  const aroundOf = (el) => {
    const box = el.closest('td,dd,li') || el.parentElement?.parentElement || el.parentElement;
    if (!box) return ['', ''];
    const parts = ['', ''];
    let side = 0;
    const walk = (n) => {
      if (n === el) { side = 1; return true; }
      if (n.nodeType === Node.TEXT_NODE) { parts[side] += ' ' + n.textContent; return true; }
      if (n.nodeType !== Node.ELEMENT_NODE) return true;
      if (n.matches(FIELD) && !n.contains(el)) {
        if (n.type === 'hidden') return true;
        if (side) return false;
        parts[0] = '';
        return true;
      }
      if (n.matches(SKIP_TEXT) && !n.contains(el)) return true;
      return [...n.childNodes].every(walk);
    };
    walk(box);
    return [tidy(parts[0]).slice(-30), tidy(parts[1]).slice(0, 30)];
  };
  // 표에서 이 행에 걸친 머리글 전부. '일어' 하나가 OPIc, OPI 두 줄에 걸치면 둘째 줄 안에는 '일어'가 없다
  const rowHeads = (el) => {
    const row = el.closest('tr');
    const rows = row ? [...row.parentElement.children].filter((r) => r.tagName === 'TR') : [];
    const at = rows.indexOf(row), out = [];
    rows.slice(Math.max(0, at - 30), at + 1).forEach((r, i, all) => {
      for (const th of r.children) {
        const t = th.tagName === 'TH' && (r === row || th.rowSpan > all.length - 1 - i) ? textOf(th) : '';
        if (t && t.length <= 40) out.push(t);
      }
    });
    return out.slice(0, 4);
  };
  const base = (el, type, label) => ({
    lookup: lookupOf(el, type),
    around: aroundOf(el),
    row_heads: rowHeads(el),
    ...eduInfo(el),
    type,
    form_group: el.form ? idOf(el.form) : 0,
    autocomplete: (el.getAttribute('autocomplete') || '').split(/\s+/)
      .find(t => ['address-line1', 'address-line2', 'postal-code', 'family-name', 'given-name'].includes(t)) || '',
    label: label?.text || '',
    label_group: label ? String(label.group) : '',
    sections: sectionsOf(el, label?.text || ''),
    placeholder: el.getAttribute('placeholder') || el.getAttribute('title') || promptOf(el),
    name: el.getAttribute('name') || '',
    selector: selectorOf(el),
    max_length: el.maxLength > 0 ? el.maxLength : null,
    required: !!el.required || el.getAttribute('aria-required') === 'true'
      || /\*|필수/.test(label?.node?.textContent || '')
      || !!label?.node?.matches?.('[class*="required" i],[class*="essential" i]'),
    disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true' || !!innerInput(el)?.disabled,
    readonly: type !== 'combobox' && (!!el.readOnly || el.getAttribute('aria-readonly') === 'true'),
    searchable: type === 'combobox' && !!(el.tagName === 'INPUT' ? !el.readOnly : innerInput(el) && !innerInput(el).readOnly),
    value_format: dateFormat(el),
    date_unit: dateUnit(el),
    // 글자를 친 뒤 뜨는 목록에서 골라야 등록되는 칸
    pick: type === 'text' && !el.readOnly && (/검색\s?(?:해\s?주세요|하세요)/.test(el.getAttribute('placeholder') || '')
      || el.classList.contains('ui-autocomplete-input')),
    major_row: /^전공명을 검색/.test(el.getAttribute('placeholder') || '') ? majorRow(el, false) : null,
    options: [],
  });

  // 선택 여부를 나타내는 표준 속성이 없으면 버튼끼리 모양이 다른지로 판단한다.
  const pressed = (b) => ['aria-pressed', 'aria-checked', 'aria-selected'].some((a) => b.getAttribute(a) === 'true');
  const lookOf = (b) => {
    const s = getComputedStyle(b);
    const inner = b.firstElementChild ? getComputedStyle(b.firstElementChild) : s;
    return [s.backgroundColor, s.borderTopColor, s.color, inner.color, inner.fontWeight].join('|');
  };
  const hasFieldBetween = (a, b) => [...document.querySelectorAll(FIELD)].some((f) =>
    visible(f) && (a.compareDocumentPosition(f) & 4) && (f.compareDocumentPosition(b) & 4));

  const fields = [];
  const radios = Object.create(null);
  const role = (el) => el.getAttribute('role') === 'radio';
  // 글자가 이웃 상자에 있는 선택지는 그 라디오 하나만 감싼 가장 큰 상자에서 읽는다
  const besideRadio = (el) => {
    let text = '';
    for (let n = el.parentElement; n && n !== document.body && n.querySelectorAll('input,select,textarea,[role="radio"]').length === 1; n = n.parentElement) {
      text = textOf(n);
      if (text) break;
    }
    return text.length <= 40 ? text : '';
  };
  const used = [];
  for (const el of document.querySelectorAll(FIELD)) {
    if (el.tagName === 'INPUT' && IGNORED.includes(el.type)) continue;
    if (el.closest('.ui-datepicker,.react-datepicker')) continue;  // 열려 있는 달력의 연·월 목록
    if (isToggle(el)) continue;
    const outer = el.parentElement?.closest(WRAPPER + ',[role="radio"],[role="checkbox"],[role="listbox"]');
    if (outer && !(isToggle(outer) && el.getAttribute('role') === 'combobox')) continue;
    const type = typeOf(el);
    const styled = ['radio', 'checkbox', 'file'].includes(type);
    if (!visible(el) && !(styled && [...(el.labels || []), el.parentElement].some((l) => l && visible(l)))) continue;

    if (type === 'radio') {
      let container = el.closest('[role="radiogroup"],fieldset');
      for (let n = el.parentElement; !container && n && n !== document.body; n = n.parentElement) {
        if (n.querySelectorAll('input[type="radio"],[role="radio"]').length > 1) container = n;
      }
      container ||= el.parentElement;
      const key = el.name ? 'name:' + el.name : 'box:' + idOf(container);
      const wrap = el.closest('label'); // 제목 라벨도 첫 선택지를 가리키는 폼이 있어 감싼 글자를 먼저 쓴다
      const option = (wrap && textOf(wrap)) || ownLabel(el)?.text || textOf(el) || (role(el) ? tidy(el.textContent) : '') || textOf(el.nextSibling) || besideRadio(el);
      const checked = !!el.checked || el.getAttribute('aria-checked') === 'true';
      const group = radios[key] ??= { first: el, els: [], options: [], before: [], selectors: [], checked: false, selected: '' };
      group.els.push(el);
      group.options.push(option);
      group.before.push(textOf(el.previousSibling));
      group.selectors.push(selectorOf(el));
      group.checked = group.checked || checked;
      if (checked) group.selected = option;
      if (group.options.length === 1) fields.push({ radioKey: key });
      continue;
    }
    const label = labelOf(el);
    if (label) used.push(label.node);
    const f = base(el, type, label);
    if (type === 'select') f.options = [...el.options].map((o) => o.text.trim()).filter(Boolean).slice(0, 60);
    if (type === 'select' && el.selectedIndex === 0) f.selected = tidy(el.options[0].text); // 사이트가 처음부터 골라 둔 첫 선택지
    f.filled = type === 'checkbox' ? !!el.checked || el.getAttribute('aria-checked') === 'true'
      : type === 'select' ? el.selectedIndex > 0 || (!!el.value && !EMPTY_CHOICE.test(tidy(el.selectedOptions[0]?.text || '')))
      : type === 'combobox' ? choiceFilled(el)
      : !!(el.value || (el.isContentEditable && el.textContent.trim()));
    fields.push(f);
  }
  const resolved = fields.map((f) => {
    if (!f.radioKey) return f;
    const { first, els, before, selectors, checked } = radios[f.radioKey];
    let { options, selected } = radios[f.radioKey];
    // '남 ○ 여 ○'처럼 글자가 버튼 앞에 있으면 뒤의 글자는 다음 선택지의 것이라 마지막 선택지만 이름이 없다
    if (options.length > 1 && !options[options.length - 1] && before.every(Boolean)) {
      options = before;
      selected = before[els.findIndex((e) => e.checked || e.getAttribute('aria-checked') === 'true')] || '';
    }
    // 학교 줄마다 '최종졸업(예정)'이 하나씩 있는 폼. 이름이 모두 같아 어느 학교의 선택지인지를 이름으로 쓴다
    if (options.length > 1 && options.every((o) => o === options[0] && /^최종\s?(?:학력|졸업|학교)/.test(o))) {
      const schools = els.map((e) => (sectionsOf(e, '')[0] || '').replace(/\s*\*.*$/, ''));
      if (schools.every((x, i) => x && schools.indexOf(x) === i)) {
        return { ...base(first, 'radio', null), label: '최종학력', options: schools, option_selectors: selectors,
          selected: schools[els.findIndex((e) => e.checked)] || '', filled: checked };
      }
    }
    const box = first.closest('[role="radiogroup"],fieldset');
    const legend = box && [...box.children].find((c) => c.tagName === 'LEGEND');
    const title = [...(first.labels || [])].find((l) => !l.contains(first) && usable(textOf(l)) && !options.includes(textOf(l)));
    let label = (box && ownLabel(box)) || (title && hit(title, textOf(title))) || (legend && usable(textOf(legend)) && hit(legend, textOf(legend))) || tableLabel(first);
    for (let n = first.closest('label') || first; !label && n && n !== document.body; n = n.parentElement) {
      for (let p = n.previousSibling; p; p = p.previousSibling) {
        const t = hasField(p) ? '' : textOf(p);
        if (usable(t) && !options.includes(t)) { label = hit(p, t); break; }
      }
    }
    if (label) used.push(label.node);
    return { ...base(first, 'radio', label), options, option_values: els.map((e) => String(e.value || '').slice(0, 20)),
      option_selectors: selectors, selected, filled: checked };
  });

  // 라디오 대신 일반 버튼을 나란히 둔 선택지. 저장·이동 버튼과 섞이지 않게 정해진 라벨에서만 찾는다.
  const CHOICE_LABEL = /^(병역|군필|보훈|장애|국적|성별|내외국인|주야|졸업구분|학위구분|입학구분)/;
  const MAJOR_KIND = /^(주전공|복수전공|부전공|연계전공|융합전공)$/;
  const NOT_CHOICE = /추가|삭제|저장|제출|이전|다음|검색|찾기|등록|업로드|첨부|닫기|취소|확인|동의|수정|개월/;
  const PROMPT = /^(.{0,20}?)(?:을|를)?\s*선택해\s?주세요\.?$|^(만점\s?기준|전공\s?계열|등급)$/;
  const groups = [];
  for (const b of document.querySelectorAll('button[type="button"]')) {
    const text = tidy(b.textContent);
    if (!visible(b) || !text || text.length > 40 || NOT_CHOICE.test(text) || PROMPT.test(text) || b.dataset.awMenu || b.matches(FIELD)
      || b.closest('a,nav,header,footer,[role="dialog"],[role="listbox"],[role="combobox"],[role="tablist"]')) continue;
    const label = nearbyLabel(b);
    const kind = MAJOR_KIND.test(text);
    if (!label || (!kind && !CHOICE_LABEL.test(label.text.replace(/\s/g, '')))) continue;
    const last = groups[groups.length - 1];
    if (last && last.kind === kind && (kind ? text !== '주전공' : last.label.node === label.node) && !hasFieldBetween(last.buttons[last.buttons.length - 1], b)) last.buttons.push(b);
    else groups.push({ label, buttons: [b], kind });
  }
  for (const { label, buttons, kind } of groups) {
    if (buttons.length < 2 || buttons.length > 8) continue;
    used.push(label.node);
    const looks = buttons.map(lookOf);
    const on = buttons.filter(pressed);
    const odd = buttons.filter((b, i) => looks.filter((l) => l === looks[i]).length === 1);
    const chosen = on.length ? on : buttons.length > 2 ? odd : [];
    resolved.push({
      ...base(buttons[0], 'buttons', label), placeholder: '', major_row: kind ? majorRow(buttons[0], false) : null,
      options: buttons.map((b) => tidy(b.textContent)), button_selectors: buttons.map(selectorOf),
      selected: chosen.length === 1 ? tidy(chosen[0].textContent) : '',
      disabled: buttons.every((b) => b.disabled), filled: looks.some((l) => l !== looks[0]) || buttons.some(pressed),
    });
  }

  // 누르면 목록이 열리는 버튼. 고른 뒤에는 안내 문구가 사라지므로 도구가 남긴 표시로 같은 칸을 알아본다.
  for (const b of document.querySelectorAll('button[type="button"]')) {
    const prompt = PROMPT.exec(tidy(b.textContent));
    if (!visible(b) || (!prompt && !b.dataset.awMenu) || b.matches(FIELD) || b.closest(`a,${WRAPPER},[role="listbox"],[role="dialog"]`)) continue;
    const near = nearbyLabel(b);
    const text = b.dataset.awMenu || prompt[1] || prompt[2] || near?.text || '';
    if (!text) continue;
    resolved.push({ ...base(b, 'menu', { text, node: near?.node, group: idOf(b) }), placeholder: '', filled: !prompt,
      major_row: /^전공\s?계열$/.test(text) ? majorRow(b, true) : null });
  }

  // 입력칸과 연결하지 못한 라벨: 자체 제작 위젯을 놓쳤는지 진단하는 용도
  const orphans = [...document.querySelectorAll('label,th,dt')]
    .filter((n) => visible(n) && !n.querySelector(FIELD) && !n.control && !used.some((u) => u === n || u.contains?.(n) || n.contains(u)))
    .map(textOf).filter((t) => usable(t) && t.length <= 40);
  const buttonText = b => tidy((b.tagName === 'INPUT' ? b.value : b.textContent) || b.getAttribute('aria-label') || b.title || '');
  // "+ 고등학교"처럼 아이콘과 학교 구분만 있는 추가 버튼. 이미 칸이 펼쳐진 구역에서는 또 추가하지 않는다.
  const addsSchool = (b) => b.matches('button[type=button]') && b.querySelector('svg,i,img') && !hasField(b.parentElement)
    && /^\+?(고등학교|대학교)\*?$/.test(buttonText(b).replace(/\s/g, '')) && sectionsOf(b, '').some((t) => /^학력/.test(t));
  const addsRow = (b) => b.matches('button[type=button]') && b.querySelector('svg,i,img')
    && /^\+?(학내외활동|수상경력|교육이수사항)\*?$/.test(buttonText(b).replace(/\s/g, ''));
  // 버튼 태그 없이 '+ 수상경력'만 적힌 클릭 상자
  const addBoxes = [...document.querySelectorAll('div')].filter((d) => visible(d) && getComputedStyle(d).cursor === 'pointer'
    && getComputedStyle(d.parentElement).cursor !== 'pointer' && d.querySelector('svg,i,img') && !d.querySelector('a,button') && !hasField(d)
    && !d.closest('nav,[data-testid*="nav" i]')  // 화면 옆 목차
    && /^\+?(학내외활동|수상경력|교육이수사항)$/.test(tidy(d.textContent).replace(/\s/g, '')));
  const addButtons = [...document.querySelectorAll('button,input[type=button],a[role="button"],a[href="#"],a[href^="javascript"]')]
    .filter((b) => visible(b) && (/추가/.test(buttonText(b)) || addsSchool(b) || addsRow(b))).concat(addBoxes).map((b) => ({
      text: buttonText(b).slice(0, 40), sections: sectionsOf(b, ''), selector: selectorOf(b), label: nearbyLabel(b)?.text || '',
    }));
  // 표준 속성이 없어 입력칸으로 알아보지 못한 클릭 위젯의 뼈대. 글자는 남기지 않는다.
  const skeleton = (n, depth = 0) => {
    const attrs = [...n.attributes].filter((a) => /^(class|role|type|aria-[a-z]+|data-testid|tabindex)$/.test(a.name) && !/label$/.test(a.name))
      .map((a) => `${a.name}="${a.value.slice(0, 60)}"`).join(' ');
    const kids = depth < 3 ? [...n.children].slice(0, 6).map((c) => skeleton(c, depth + 1)).join('') : '';
    return `<${n.tagName.toLowerCase()}${attrs ? ' ' + attrs : ''}>${kids}`;
  };
  const clickable = (n) => getComputedStyle(n).cursor === 'pointer' || n.hasAttribute('tabindex');
  const widgets = [...document.querySelectorAll('div,span,button,ul')]
    .filter((n) => visible(n) && clickable(n) && !(n.parentElement && clickable(n.parentElement))
      && !hasField(n) && !n.closest(`${FIELD},label,a,nav,header,footer`)
      && !/추가|삭제|저장|제출|이전|다음|로그아웃/.test(n.textContent))
    .slice(0, 40).map((n) => ({ label: nearbyLabel(n)?.text.slice(0, 40) || '', sections: sectionsOf(n, ''), html: skeleton(n).slice(0, 600) }));
  return {
    fields: resolved,
    widgets,
    orphan_labels: orphans.filter((t, i) => orphans.indexOf(t) === i).slice(0, 60),
    add_buttons: addButtons.slice(0, 40),
    blind: /블라인드/.test(document.body?.innerText || ''),
  };
}
