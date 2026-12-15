"""Single public decision with provider-hosted web access. No local URL fetches."""

from urllib.parse import urlsplit


def sources(output):
    """Bound the journal entry. Never infer URLs from generated text."""
    links = []
    remaining = 2048
    for item in output:
        if item.type == "web_search_call" and item.status == "completed":
            action = item.action
            links.extend(
                getattr(s, "url", None) for s in getattr(action, "sources", None) or ()
            )
            links.append(getattr(action, "url", None))
        if item.type == "message":
            for part in item.content:
                links.extend(
                    a.url
                    for a in getattr(part, "annotations", ())
                    if a.type == "url_citation"
                )
    urls = []
    for url in links:
        if (
            not isinstance(url, str)
            or not url.isascii()
            or not url.isprintable()
            or " " in url
            or "\\" in url
        ):
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if (
            parsed.scheme not in ("https", "http")
            or not parsed.hostname
            or parsed.username is not None
        ):
            continue
        if url not in urls and len(url) + 1 <= remaining:
            urls.append(url)
            remaining -= len(url) + 1
    return urls


class WebTurn:
    """One-use wrapper for a public turn or a separately approved query."""

    def __init__(self, responses):
        self.responses = responses

    def create(self, **kwargs):
        kwargs.update(
            tools=[dict(type="web_search", external_web_access=True)],
            include=["web_search_call.action.sources"],
            timeout=120,
            max_output_tokens=4096,
        )
        raw = self.responses.create(**kwargs)
        self.urls = sources(raw.output)
        self.attempted = any(item.type == "web_search_call" for item in raw.output)
        return raw
