from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

from . import ai, master as master_file
from .catalog import KEYS
from .mapper import signature
from .review import ASK, READY, Store, judge, redact, report, summary

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _config() -> dict:
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)


def _review(scan: dict, name: str, master, config: dict, use_ai: bool):
    mappings, result = judge(scan, master, Store(DATA), config["ai"], use_ai)
    path = DATA / "reports" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report(scan, mappings, result, master), encoding="utf-8")
    print(summary(mappings, result))
    print(f"리포트: {path}")
    return mappings


def cmd_check(args, master, config) -> int:
    errors, missing = master_file.check(master)
    print("읽은 항목: " + ", ".join(f"{g} {len(items)}건" for g, items in master.lists.items()))
    print(f"\n오류 {len(errors)}건", *(f"  - {e}" for e in errors), sep="\n")
    print(f"\n빠진 항목 {len(missing)}건", *(f"  - {m}" for m in missing), sep="\n")
    return 1 if errors else 0


def cmd_ai(args, master, config) -> int:
    failed = 0
    for name in config["ai"]["providers"]:
        try:
            _, account = ai.PROVIDERS[name](config["ai"]).login()
            print(f"{name}: 사용 가능 ({account})")
        except ai.ProviderError as e:
            failed += 1
            print(f"{name}: 사용 불가 - {e}")
    return 1 if failed == len(config["ai"]["providers"]) else 0


def _scan(page, master, config: dict, use_ai: bool):
    from .browser import scan_page

    scan = redact(scan_page(page), master)
    if scan["failed_frames"]:
        print(f"읽지 못한 프레임 {scan['failed_frames']}이 있습니다. 화면이 다 뜬 뒤 다시 스캔하세요.")
    name = f"{scan['host']}_{scan['scanned_at'].replace(':', '').replace('-', '')}"
    path = DATA / "scans" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(scan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"입력칸 {len(scan['fields'])}개를 찾았습니다. 스캔: {path}")
    if scan["fields"]:
        return _review(scan, name, master, config, use_ai)
    return []


def cmd_scan(args, master, config) -> int:
    from .browser import sessions

    for page in sessions(args.url, DATA / "profile"):
        _scan(page, master, config, args.ai)
    return 0


def _name(m) -> str:
    part = f" ({m.part + 1}/{m.parts})" if m.parts > 1 else ""
    return (m.field["label"] or m.field["placeholder"] or m.field["name"]) + part


def cmd_fill(args, master, config) -> int:
    """빈칸만 채운다. 선택에 따라 새로 열리는 칸이 있어 몇 번 되풀이한다."""
    from .browser import ask, sessions
    from .fill import DONE, fill_all

    for page in sessions(args.url, DATA / "profile", "입력"):
        tried: set[str] = set()
        for _ in range(3):
            mappings = _scan(page, master, config, args.ai)
            todo = [m for m in mappings if m.status == READY and not m.field["disabled"] and m.field["selector"] not in tried]
            if not todo:
                print("새로 입력할 빈칸이 없습니다.")
                break
            print(f"\n입력할 빈칸 {len(todo)}개")
            for m in todo:
                value = " ".join((m.input_value(master) or "").split())
                print(f"  {_name(m)}  <-  {value[:60]}{'…' if len(value) > 60 else ''}")
            if ask(page, "\n입력할까요? [y/N]: ").lower() != "y":
                break
            tried |= {m.field["selector"] for m in todo}
            outcomes = fill_all(page, todo, master, mappings)
            done = [o for o in outcomes if o.status == DONE]
            print(f"\n입력하고 확인함 {len(done)}개, 직접 입력 필요 {len(outcomes) - len(done)}개")
            for o in outcomes:
                if o.status != DONE:
                    print(f"  - {_name(o.mapping)}: {o.note}")
            if not done:
                break
        print("\n화면을 확인하고 임시저장은 직접 눌러주세요.")
    return 0


def cmd_review(args, master, config) -> int:
    scan = redact(json.loads(args.scan.read_text(encoding="utf-8")), master)
    _review(scan, args.scan.stem, master, config, args.ai)
    return 0


def cmd_decide(args, master, config) -> int:
    """확인 필요 항목을 하나씩 확정한다. 다음부터 같은 모양의 칸에 자동 적용된다."""
    scan = json.loads(args.scan.read_text(encoding="utf-8"))
    store = Store(DATA)
    mappings, _ = judge(scan, master, store, config["ai"], use_ai=False)
    done: set[str] = set()
    for m in mappings:
        sig = signature(m.field) if not m.skip else ""
        if m.status != ASK or sig in done or m.note.startswith("원문"):
            continue
        done.add(sig)
        f = m.field
        print(f"\n[{' < '.join(f['sections'])}] {f['label'] or f['placeholder'] or f['name']} ({f['type']}) - {m.note}")
        if f["options"]:
            print("  선택지: " + ", ".join(f["options"][:10]))
        hint = f" [Enter={m.key}]" if m.key else ""
        while True:
            answer = input(f"  항목 키 또는 검색어, x=입력 제외, s=건너뛰기, q=종료{hint}: ").strip()
            if answer == "q":
                return 0
            if answer == "s" or (not answer and not m.key):
                break
            key = ai.UNKNOWN if answer == "x" else answer or m.key
            if key == ai.UNKNOWN or any(k.key == key for k in KEYS):
                store.decisions[sig] = key
                store.save()
                break
            found = [k for k in KEYS if answer in k.key or answer in k.desc or any(answer in s for s in k.synonyms)]
            print("\n".join(f"    {k.key}: {k.desc}" for k in found) or "    맞는 항목이 없습니다.")
    print("\n확인할 항목을 모두 봤습니다.")
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="autowrite", description="입사지원서 자동 입력 도구")
    sub = parser.add_subparsers(required=True)
    sub.add_parser("check", help="마스터 파일 검사").set_defaults(run=cmd_check)
    sub.add_parser("ai", help="AI 구독 로그인 확인").set_defaults(run=cmd_ai)
    scan = sub.add_parser("scan", help="브라우저를 열어 폼 스캔")
    scan.add_argument("url")
    scan.set_defaults(run=cmd_scan)
    fill = sub.add_parser("fill", help="빈칸에 값 입력 (저장과 제출은 하지 않음)")
    fill.add_argument("url")
    fill.set_defaults(run=cmd_fill)
    from .auto import cmd_auto
    auto = sub.add_parser("auto", help="규칙 우선 입력 후 Codex 보완 및 다음 단계 진행")
    auto.add_argument("url")
    auto.set_defaults(run=lambda args, master, config: cmd_auto(args, master, config, DATA))
    review = sub.add_parser("review", help="저장된 스캔을 다시 판정")
    review.add_argument("scan", type=Path)
    review.set_defaults(run=cmd_review)
    decide = sub.add_parser("decide", help="확인 필요 항목을 직접 확정")
    decide.add_argument("scan", type=Path)
    decide.set_defaults(run=cmd_decide)
    for command in (scan, fill, review, auto):
        command.add_argument("--no-ai", dest="ai", action="store_false", help="규칙만 사용")
    args = parser.parse_args()

    config = _config()
    return args.run(args, master_file.load(ROOT / config["master"]), config)


if __name__ == "__main__":
    sys.exit(main())
