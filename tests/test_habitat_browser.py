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
                if path in ("chat", "owner", "combined"):
                    html = document(
                        "Almost Reasonable",
                        '<main id="habitat" data-mode="'
                        + ("chat" if path == "combined" else path)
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
                    if r.request.post_data_json["action"] == "find":
                        q = r.request.post_data_json["text"]
                        if q == "@chat":
                            r.fulfill(
                                json=dict(
                                    matches=[
                                        dict(id=str(n), text="История " + str(n))
                                        for n in range(20)
                                    ]
                                )
                            )
                        else:
                            assert q == "+20 @chat"
                            r.fulfill(
                                json=dict(
                                    matches=[dict(id="old", text="Первый разговор")]
                                )
                            )
                        return
                    sent.append(r.request.post_data_json)
                    if len(sent) == 1:
                        r.fulfill(status=503, body="")
                    else:
                        r.fulfill(json={"status": "queued"})
                elif path == "api/history":
                    r.fulfill(
                        json=dict(
                            **(
                                {
                                    "management": dict(
                                        control=dict(
                                            stopped=False, queued=0, inherited_posts=1
                                        ),
                                        decisions=[
                                            dict(
                                                action="draft",
                                                text="Новый вопрос",
                                                reason="Причина",
                                                operation="d",
                                                web=[
                                                    "https://journal.example/article",
                                                    "javascript:void(0)",
                                                ],
                                                at="2026-01-03T19:31:00Z",
                                            )
                                        ],
                                    )
                                }
                                if r.request.frame.url.endswith("/combined")
                                else {}
                            ),
                            shared=["Мысль"],
                            posts=[dict(id="p", text="Почему море светится?")],
                            plans=[
                                dict(
                                    name="ocean",
                                    topic="Изучить свечение",
                                    due="2026-03-01T10:00:00+00:00",
                                )
                            ],
                            library=[
                                dict(
                                    ref="37",
                                    query="waves",
                                    excerpt="Подводные источники",
                                    visibility="private",
                                )
                            ],
                            turns=[]
                            if len(sent) < 2
                            else [
                                *[
                                    dict(text="Ранее", status="reply", answer="Ответ")
                                    for _ in range(16)
                                ],
                                dict(
                                    text="Что ещё?",
                                    status="running",
                                    progress=dict(stage="read", number=2),
                                ),
                                dict(
                                    text="Почему?",
                                    post="Почему море светится?",
                                    status="reply",
                                    answer="Проверяю источники.",
                                    id="answer",
                                    queries=["ocean", "site:example.org waves"],
                                    materials=[
                                        dict(query="ocean", source="threads_top"),
                                        dict(query="site:example.org waves"),
                                    ],
                                    followup=dict(
                                        action="publish",
                                        effect="confirmed",
                                        status="decided",
                                    ),
                                    web=["https://example.org/study"],
                                    blocked=1,
                                ),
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
            expect(page.locator("#control")).to_be_hidden()
            page.locator(".readmore").click()
            expect(page.locator("#sheet")).to_contain_text("Почему море светится?")
            page.keyboard.press("Escape")
            page.locator("#save").click()
            expect(page.locator("#save")).to_have_attribute("aria-pressed", "true")
            page.locator("textarea").fill("Почему?")
            page.locator("#consent").check()
            page.locator("#send").click()
            expect(page.locator("#send")).to_have_text("Проверить отправку")
            page.locator("#send").click()
            expect(page.get_by_text("Проверяю источники.", exact=True)).to_be_visible()
            expect(page.locator("#feed .activity")).to_have_text(
                "Изучаю результаты · поиск 2"
            )
            page.locator("#library").click()
            expect(page.locator("#book")).to_contain_text("Изучить свечение")
            expect(page.locator("#book")).to_contain_text("Подводные источники")
            page.locator("#chatArchive").click()
            page.locator("#matches").get_by_role("button", name="Ещё").click()
            expect(page.locator("#matches")).to_contain_text("Первый разговор")
            page.keyboard.press("Escape")
            page.locator("#feed summary").click()
            expect(page.locator("#feed")).to_contain_text(
                "Самостоятельный ход · Пост · Отправка подтверждена"
            )
            expect(page.locator("#feed details")).to_contain_text(
                "Популярное по запросу в Threads"
            )
            expect(page.locator("#feed details a")).to_be_visible()
            page.locator("#refresh").click()
            expect(page.locator("#feed details a")).to_be_visible()
            assert sent[0] == sent[1] and sent[0]["post"] == "p"
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.goto("https://chat.test/combined")
            page.locator("#burger").click()
            page.locator("#posts").get_by_text("Новый вопрос", exact=True).click()
            expect(page.get_by_text("Причина", exact=True)).to_be_visible()
            page.locator(".readmore").click()
            expect(page.locator("#sources a")).to_have_count(1)
            expect(page.locator("#sources a")).to_have_attribute(
                "href", "https://journal.example/article"
            )
            page.keyboard.press("Escape")
            pane = page.locator(".scroll")
            assert pane.evaluate("el => el.scrollHeight > el.clientHeight + 200")
            pane.evaluate("el => el.scrollTop = 73")
            last = page.locator("#feed article").last.element_handle()
            page.locator("#refresh").click()
            last.wait_for_element_state("hidden")
            expect(page.locator("#feed article").last).to_have_text(
                "Проверяю источники."
            )
            assert abs(pane.evaluate("el => el.scrollTop") - 73) < 2
            page.locator("textarea").fill("Вопрос")
            page.locator("#consent").check()
            page.locator("#send").click()
            expect(page.locator("textarea")).to_have_value("")
            assert sent[-1]["post"] is None
            assert "Новый вопрос" in sent[-1]["text"]
            page.locator("#control").click()
            page.locator("#switch").click()
            expect(page.locator("#switch")).to_be_enabled()
            assert sent[-1] == {"action": "stop"}
            page.keyboard.press("Escape")
            expect(page.locator("#compose")).to_be_visible()
            page.locator("#showCommon").click()
            expect(page.locator("#thought")).to_contain_text("Мысль")
            page.keyboard.press("Escape")
            page.locator("#lookup").click()
            page.locator("#thoughtText").fill("запрос")
            page.locator("#thoughtSubmit").click()
            expect(page.locator("#thought")).to_be_hidden()
            assert sent[-1]["text"] == "запрос" and sent[-1]["action"] == "research"
            page.locator("#shareIdea").click()
            page.locator("#thoughtText").fill("только это")
            page.locator("#thoughtSubmit").click()
            expect(page.locator("#commonNotes")).to_be_visible()
            assert sent[-1] == dict(action="share", text="только это", confirmed=True)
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
