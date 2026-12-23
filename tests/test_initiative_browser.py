"""Two isolated Chromium sessions on the real local TLS application and live journal."""

from datetime import timedelta
from types import SimpleNamespace
from playwright.sync_api import sync_playwright, expect
from app.habitat_live import Live, dispatch
from app.habitat_views import Portal
from app.private_web.auth import AuthStore
from app.private_web.habitat import HabitatApplication, PrivateWebConfig
from test_ui_refresh_browser import ui_server
from tests.test_habitat_feed import setup
from tests.test_habitat import NOW, Agent
from tests.test_habitat_live import Graph
from tests.test_initiative import model
from tests.test_autonomy import Script, run
from tests.test_identity import Choice


def test_two_people_one_agent(tmp_path):
    base, path = setup.__wrapped__(tmp_path)
    home = Live(base.root)
    home.cycle(NOW, Agent(4320))
    graph = Graph()
    auth = AuthStore(tmp_path / "auth.sqlite")
    for user, key in [("alice", "a"), ("bob", "b")]:
        auth.provision_account(user, "test-local-passphrase", key)
    cfg = PrivateWebConfig(frozenset({"chat.test"}), frozenset({"https://chat.test"}))
    app = HabitatApplication(auth, Portal(home, owner_participant="a"), cfg)
    with (
        ui_server((SimpleNamespace(app=app), None), tmp_path) as origin,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(headless=True)
        errors = []

        def login(user, width):
            page = browser.new_page(
                ignore_https_errors=True, viewport=dict(width=width, height=850)
            )
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(8000)
            page.goto(origin + "/login")
            page.get_by_label("Имя пользователя").fill(user)
            page.get_by_label("Пароль", exact=True).fill("test-local-passphrase")
            page.get_by_role("button", name="Войти", exact=True).click()
            expect(page.locator("#lookup")).to_be_visible()
            return page

        try:
            a = login("alice", 1200)
            b = login("bob", 390)
            expect(b.locator("#control")).to_be_hidden()
            a.locator("#lookup").click()
            a.locator("#thoughtText").fill("PRIVATE_QUERY")
            a.locator("#thoughtSubmit").click()
            expect(a.locator("#feed")).to_contain_text("PRIVATE_QUERY")
            assert dispatch(home, path, NOW, graph) == "idle"
            calls = []
            assert home.cycle(NOW, model(calls, 45))["status"] == "decided"
            a.locator("#refresh").click()
            expect(a.locator("#feed")).to_contain_text("my view")
            expect(a.locator("#feed")).to_contain_text("45")
            a.locator("#shareIdea").click()
            a.locator("#thoughtText").fill("A shared idea")
            a.locator("#thoughtSubmit").click()
            expect(a.locator("#commonNotes")).to_contain_text("A shared idea")
            a.keyboard.press("Escape")
            b.reload()
            b.locator("#showCommon").click()
            expect(b.locator("#commonNotes")).to_contain_text("A shared idea")
            expect(b.locator("body")).not_to_contain_text("PRIVATE_QUERY")
            assert b.evaluate("document.documentElement.scrollWidth <= innerWidth")
            b.keyboard.press("Escape")
            home = Live(base.root)
            assert (
                home.cycle(NOW + timedelta(minutes=44), Agent())["status"] == "waiting"
            )
            due = NOW + timedelta(minutes=45)
            reminder = Choice("explore", "Optical recordings")
            returned = run(home, reminder, due)
            assert returned["status"] == "decided" and returned["scope"] == "a"
            assert reminder.frame["original_message"] == "PRIVATE_QUERY"
            assert reminder.frame["return_decision"]["text"] == "my view"
            assert "Material" in str(reminder.frame["prior_research"])
            assert "handoff" in returned["decision"] and not graph.sent
            a.reload()
            expect(a.locator("#feed")).to_contain_text("Агент вернулся к разговору")
            b.reload()
            expect(b.locator("#feed")).not_to_contain_text("Агент вернулся к разговору")
            expect(b.locator("body")).not_to_contain_text("PRIVATE_QUERY")
            agent = Agent(action="publish", text="A public note")
            assert home.cycle(due, agent)["effect"] == "queued"
            assert agent.frames[0]["sources"][0]["text"] == "Optical recordings"
            assert "Material" not in str(agent.frames)
            assert "A shared idea" in str(agent.frames) and "PRIVATE_QUERY" not in str(
                agent.frames
            )
            assert dispatch(home, path, due, graph) == "prepared"
            assert dispatch(Live(base.root), path, due, graph) == "confirmed"
            assert dispatch(home, path, due, graph) == "idle"
            assert len(graph.sent) == 2
            a.reload()
            expect(a.locator("#posts")).to_contain_text("Опубликовано")
            a.locator("#consent").check()
            a.get_by_label("Сообщение", exact=True).fill("PRIVATE ordinary message")
            a.locator("#send").click()
            expect(a.locator("#feed")).to_contain_text("PRIVATE ordinary message")

            class Observe(Script):
                def create(self, **req):
                    if req["tools"]:
                        a.locator("#refresh").click()
                        expect(a.locator("#feed")).to_contain_text("Ищу в интернете")
                    return super().create(**req)

            script = Observe(more=["site:loc.gov audio"])
            assert run(home, script, due)["status"] == "decided"
            a.locator("#refresh").click()
            summary = a.locator("#feed summary").last
            expect(summary).to_contain_text("Запросов · 2")
            expect(a.get_by_text(script.query, exact=True)).to_be_hidden()
            summary.click()
            expect(a.get_by_text(script.query, exact=True)).to_be_visible()
            expect(a.locator("#feed")).to_contain_text(script.query)
            expect(a.locator("#feed")).to_contain_text("site:loc.gov audio")
            expect(a.locator("#feed")).to_contain_text(script.idea)
            a.locator("#library").click()
            expect(a.locator("#book")).to_contain_text(script.query)
            a.locator("#findEntry").fill("optical audio")
            a.locator("#findForm button").click()
            expect(a.locator("#matches")).to_contain_text(script.query)
            a.keyboard.press("Escape")
            b.reload()
            b.locator("#library").click()
            expect(b.locator("#book")).not_to_contain_text(script.query)
            b.keyboard.press("Escape")
            b.locator("#showCommon").click()
            expect(b.locator("#commonNotes")).to_contain_text(script.idea)
            expect(b.locator("body")).not_to_contain_text(script.query)
            expect(b.locator("body")).not_to_contain_text("PRIVATE ordinary message")
            a.locator("#control").click()
            a.locator("#switch").click()
            expect(a.locator("#switch")).to_have_text("Возобновить")
            assert home.status()["stopped"]
            assert not errors
        finally:
            browser.close()
