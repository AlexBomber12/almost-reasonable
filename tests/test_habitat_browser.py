"""Exercise the browser with synthetic HTTP, no profile access."""

from pathlib import Path
import sys
from playwright.sync_api import sync_playwright, expect
from app.private_web.presentation import document


def test_habitat_browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, **({"channel": "chrome"} if sys.platform == "win32" else {})
        )
        try:
            page = browser.new_page(viewport={"width": 1100, "height": 920})
            page.set_default_timeout(5000)
            sent = []
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            root = Path("app/private_web")

            def route(r):
                path = r.request.url.split("chat.test/", 1)[1]
                if path in ("chat", "owner"):
                    html = document(
                        "Almost Reasonable",
                        '<main id="habitat" data-mode="'
                        + path
                        + '" data-account="alice" data-csrf="fixture">'
                        + (root / "habitat.html").read_text(encoding="utf-8")
                        + "</main>",
                        body_class="habitat-page",
                    )
                    r.fulfill(content_type="text/html; charset=utf-8", body=html)
                elif path.startswith("assets/"):
                    ext = path.split(".")[-1]
                    source = (
                        (root / ("chat." + ext)).read_bytes()
                        + b"\n"
                        + (root / ("habitat." + ext)).read_bytes()
                    )
                    r.fulfill(
                        content_type="text/javascript" if ext == "js" else "text/css",
                        body=source,
                    )
                elif path == "api/messages":
                    assert r.request.headers["x-chat-account"] == "alice"
                    sent.append(r.request.post_data_json)
                    if len(sent) == 1:
                        r.fulfill(status=503, body="")
                    else:
                        r.fulfill(json={"status": "queued"})
                elif path == "api/history":
                    r.fulfill(
                        json=dict(
                            posts=[dict(id="p", text="Почему море светится?")],
                            turns=[]
                            if len(sent) < 2
                            else [
                                dict(
                                    text="Почему?",
                                    post="Почему море светится?",
                                    status="reply",
                                    answer="Проверяю источники.",
                                )
                            ],
                            control=dict(
                                stopped=False,
                                queued=0,
                                inherited_posts=1,
                                next_wake=None,
                                observed=None,
                                last_status="decided",
                            ),
                            decisions=[
                                dict(
                                    action="no_action",
                                    reason="Пока недостаточно данных.",
                                    text="",
                                    at=None,
                                )
                            ],
                        )
                    )
                else:
                    r.abort()

            page.route("https://chat.test/**", route)
            page.goto("https://chat.test/chat")
            page.get_by_text("Почему море светится?", exact=True).click()
            page.locator("textarea").fill("Почему?")
            page.locator("#consent").check()
            page.locator("#send").click()
            expect(page.locator("#send")).to_have_text("Проверить отправку")
            page.locator("#send").click()
            expect(page.get_by_text("Проверяю источники.", exact=True)).to_be_visible()
            assert sent[0] == sent[1] and sent[0]["post"] == "p"
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.goto("https://chat.test/owner")
            expect(
                page.get_by_text("Пока недостаточно данных.", exact=True)
            ).to_be_visible()
            page.locator("#switch").click()
            expect(page.locator("#compose")).to_be_hidden()
            assert not errors
        finally:
            browser.close()
