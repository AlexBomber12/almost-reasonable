"""Synthetic SDK output only. No account credentials or network."""

from datetime import timedelta
import json
from types import SimpleNamespace as NS

import pytest

from app.habitat import Habitat, ProjectSol, WebProjectSol
from app.habitat_cli import main
from app.habitat_views import Portal
from app.habitat_web import sources
from tests.test_habitat import Agent, NOW


def search(*urls):
    return NS(
        type="web_search_call",
        status="completed",
        action=NS(type="search", sources=[NS(url=u) for u in urls]),
    )


def response(kwargs, output, research=False):
    frame = json.loads(kwargs["input"][1]["content"])
    key = frame["trigger_id"]
    choice = Agent().complete(frame)
    if research:
        choice.update(
            action="research",
            text="A question",
            question_key="q",
            updates=[
                dict(
                    key="q",
                    text="A question",
                    kind="question",
                    reason="curious",
                    sources=[key],
                    base_revision=len(frame["memory"]),
                )
            ],
        )
    return NS(status="completed", output=output, output_text=json.dumps(choice))


def test_web_is_optional_public_and_journaled(tmp_path):
    home = Habitat.create(tmp_path / "lab")
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return response(
            kwargs, [search("https://science.example/paper")], len(calls) in (1, 3)
        )

    model = WebProjectSol(NS(create=create), stopped=lambda: False)
    first = home.cycle(NOW, model)
    assert first["status"] == "decided"
    assert calls[0]["tools"] == [dict(type="web_search", external_web_access=True)]
    assert calls[0]["include"] == ["web_search_call.action.sources"]
    assert calls[0]["store"] is False
    assert "wikipedia_epoch" in calls[0]["input"][1]["content"]
    assert home.enqueue("a", "chat", "message", "PRIVATE_CANARY") == "queued"
    assert home.cycle(NOW, model)["status"] == "decided"
    assert calls[1]["tools"] == [] and "PRIVATE_CANARY" in str(calls[1])
    assert home.cycle(NOW + timedelta(days=1), model)["status"] == "decided"
    assert "PRIVATE_CANARY" not in str(calls[2])
    frame = json.loads(calls[2]["input"][1]["content"])
    assert not frame["pending"] and frame["wikipedia_epoch"] is None
    assert "science.example" in str(frame["sources"])
    owner = Portal(home, owner_participant="a")
    assert owner.view("a")["management"]["decisions"][0]["web"] == [
        "https://science.example/paper"
    ]
    assert "science.example" not in str(owner.view("b"))
    assert home.cycle(NOW + timedelta(days=1), model)["status"] == "waiting"
    assert len(calls) == 3


def test_receipts_are_provider_only():
    url = "https://journals.example/p"
    output = [
        search(
            url,
            url,
            "javascript:alert(1)",
            "https://a@b.example/x",
            "https://[invalid",
            "https://example.org/" + ("a" * 2500),
            None,
        ),
        NS(
            type="web_search_call",
            status="completed",
            action=NS(type="open_page", url="http://news.example/"),
        ),
        NS(type="web_search_call", status="failed"),
        NS(
            type="message",
            content=[
                NS(
                    type="output_text",
                    annotations=[
                        NS(type="url_citation", url="https://example.org/article"),
                        NS(type="other"),
                    ],
                )
            ],
        ),
    ]
    assert sources(output) == [
        url,
        "http://news.example/",
        "https://example.org/article",
    ]
    assert sources([]) == []


@pytest.mark.parametrize("with_search", [False, True])
def test_no_fabricated_sources_or_unrequested_search(tmp_path, with_search):
    home = Habitat.create(tmp_path / "lab")
    output = [search("https://news.example")] if with_search else []
    model = WebProjectSol(
        NS(create=lambda **kw: response(kw, output)), stopped=lambda: False
    )
    assert home.cycle(NOW, model)["status"] == "decided"
    view = Portal(home, owner=True).view("operator")
    assert bool(view["decisions"][0]["web"]) == with_search


def test_research_without_receipts_does_not_queue_another_paid_call(tmp_path):
    home = Habitat.create(tmp_path / "lab")
    model = WebProjectSol(
        NS(create=lambda **kw: response(kw, [], True)), stopped=lambda: False
    )
    assert home.cycle(NOW, model)["status"] == "decided"
    assert Portal(home, owner=True).view("operator")["decisions"][0]["web"] == []
    with home._open() as db:
        assert (
            db.execute("SELECT text FROM events WHERE kind='research'").fetchone()[0]
            == "No verified web sources"
        )


def test_project_web_cli(tmp_path, monkeypatch):
    home = Habitat.create(tmp_path / "lab")
    with home._open() as db, db:
        db.execute("INSERT INTO archive VALUES('synthetic',2)")
    args = [str(home.root), "tick", "--config", "protected", "--allow-web"]
    assert main(args + ["--allow-paid"]) == 1
    assert main(args + ["--project-budget"]) == 1
    monkeypatch.setattr(
        WebProjectSol,
        "from_config",
        lambda *a: WebProjectSol(
            NS(create=lambda **kw: response(kw, [])), stopped=lambda: False
        ),
    )
    assert main(args + ["--project-budget", "--allow-paid"]) == 0
    assert not hasattr(ProjectSol, "browse")


def test_real_sdk_wire_format_with_offline_transport(tmp_path):
    import httpx2 as httpx
    import openai

    def serve(request):
        body = json.loads(request.content)
        assert body["tools"][0]["external_web_access"]
        assert body["text"]["format"]["strict"]
        answer = response(body, [])
        return httpx.Response(
            200,
            json=dict(
                id="resp_synthetic",
                object="response",
                created_at=1,
                model=body["model"],
                status="completed",
                output=[
                    dict(
                        id="ws_a",
                        type="web_search_call",
                        status="completed",
                        action=dict(
                            type="search",
                            sources=[dict(type="url", url="https://example.org/study")],
                        ),
                    ),
                    dict(
                        id="msg_a",
                        type="message",
                        role="assistant",
                        status="completed",
                        content=[
                            dict(
                                type="output_text",
                                text=answer.output_text,
                                annotations=[],
                            )
                        ],
                    ),
                ],
            ),
        )

    home = Habitat.create(tmp_path / "lab")
    with openai.OpenAI(
        api_key="synthetic",
        base_url="https://provider.invalid/v1",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(serve)),
    ) as client:
        model = WebProjectSol(client.responses, stopped=lambda: False)
        assert home.cycle(NOW, model)["status"] == "decided"
    assert Portal(home, owner=True).view("operator")["decisions"][0]["web"] == [
        "https://example.org/study"
    ]
