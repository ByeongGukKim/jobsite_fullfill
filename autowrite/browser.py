"""전용 크롬 프로필을 열고 현재 화면을 스캔한다."""

from __future__ import annotations

import queue
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Error, Page, sync_playwright

SCANNER = (Path(__file__).parent / "scanner.js").read_text(encoding="utf-8")


def scan_page(page: Page) -> dict:
    merged: dict = {"fields": [], "orphan_labels": [], "add_buttons": [], "widgets": [], "blind": False}
    for n, frame in enumerate(page.frames):
        try:
            found = frame.evaluate(SCANNER)
        except Error:
            continue  # 스캔 중 사라지거나 접근할 수 없는 프레임
        for item in found["fields"] + found["add_buttons"]:
            item["frame"] = n
            item["frame_url"] = frame.url if n else ""
        for name in ("fields", "orphan_labels", "add_buttons", "widgets"):
            merged[name] += found[name]
        merged["blind"] = merged["blind"] or found["blind"]
    return {
        "host": urlparse(page.url).hostname or "",
        "url": page.url,
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        **merged,
    }


def ask(page: Page, prompt: str) -> str:
    """입력을 기다리는 동안에도 브라우저 이벤트를 처리한다. 멈춰 있으면 로그인 알림창이 굳는다."""
    answers: queue.Queue[str] = queue.Queue()

    def read() -> None:
        try:
            answers.put(input(prompt).strip())
        except EOFError:
            answers.put("q")

    threading.Thread(target=read, daemon=True).start()
    context = page.context
    while answers.empty():
        pages = context.pages
        if not pages:
            return "q"
        try:
            pages[0].wait_for_timeout(200)
        except Error:
            continue  # 대기 중에 탭이 닫힘
    return answers.get()


def _choose(page: Page) -> Page | None:
    pages = [p for p in page.context.pages if p.url.startswith("http")]
    if len(pages) < 2:
        return pages[0] if pages else None
    for n, candidate in enumerate(pages, 1):
        print(f"  {n}. {candidate.title()[:40]} ({urlparse(candidate.url).hostname})")
    answer = ask(page, "스캔할 탭 번호: ")
    return pages[int(answer) - 1] if answer.isdigit() and 0 < int(answer) <= len(pages) else None


def sessions(url: str, profile: Path, action: str = "스캔") -> Iterator[Page]:
    """Enter를 누를 때마다 작업할 화면을 내보낸다."""
    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(profile), channel="chrome", headless=False, no_viewport=True,
        )
        # 아무것도 하지 않는 처리기를 달아 사이트 알림창을 사람이 직접 누르게 둔다
        context.on("dialog", lambda dialog: None)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        except Error as e:
            print(f"페이지를 여는 중 문제가 있었습니다. 브라우저에서 직접 이동해도 됩니다.\n  {e.message.splitlines()[0]}")
        print("\n브라우저에서 로그인하고 지원서 화면까지 이동하세요.")
        while context.pages:
            page = context.pages[0]
            if ask(page, f"\n[Enter] 현재 화면 {action}   [q] 종료: ").lower() == "q":
                break
            if target := _choose(page):
                yield target
            else:
                print("스캔할 화면이 없습니다.")
        try:
            context.close()
        except Error:
            pass
