"""Loopback web UI with optional management for one authenticated participant."""

import argparse
from html import escape
from http import HTTPStatus
import json
from pathlib import Path
from wsgiref.simple_server import make_server

from app.habitat import Habitat, LabError
from app.habitat_views import Portal
from .auth import AuthStore
from .presentation import document
from .server import PrivateWSGIRequestHandler, PrivateWSGIServer
from .wsgi import PrivateWebApplication, PrivateWebConfig, CSRF_COOKIE, _RequestError


class HabitatApplication(PrivateWebApplication):
    def _chat_page(self, session, environ):
        csrf = self._cookie_value(environ, CSRF_COOKIE)
        if not session.accepts_csrf(csrf):
            return self._error(HTTPStatus.UNAUTHORIZED, "Session expired", api=True)
        mode = "owner" if self._conversations.owner else "chat"
        skeleton = (Path(__file__).parent / "habitat.html").read_text(encoding="utf-8")
        body = document(
            "Almost Reasonable",
            f'<main id="habitat" data-mode="{mode}" data-account="{escape(session.username)}" data-csrf="{escape(csrf)}">'
            + skeleton
            + "</main>",
            body_class="habitat-page",
        )
        return HTTPStatus.OK, [("Content-Type", "text/html; charset=utf-8")], body

    def _javascript(self):
        status, headers, script = super()._javascript()
        return (
            status,
            headers,
            script + b"\n;" + Path(__file__).with_suffix(".js").read_bytes(),
        )

    @staticmethod
    def _stylesheet():
        status, headers, css = PrivateWebApplication._stylesheet()
        return (
            status,
            headers,
            css + b"\n" + Path(__file__).with_suffix(".css").read_bytes(),
        )

    def _respond(self, session, environ, *, write):
        if environ.get("HTTP_X_CHAT_ACCOUNT") != session.username:
            raise _RequestError(HTTPStatus.CONFLICT, "Account changed")
        if not self._session_current(session, environ):
            raise _RequestError(HTTPStatus.UNAUTHORIZED, "Session expired")
        principal = session.principal_id.value
        try:
            if write:
                if self._media_type(environ) != "application/json":
                    raise _RequestError(
                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "JSON required"
                    )
                data = json.loads(self._read_body(environ))
                if not self._session_current(session, environ):
                    raise _RequestError(HTTPStatus.UNAUTHORIZED, "Session expired")
                value = self._conversations.act(principal, data)
            else:
                value = self._conversations.view(principal)
        except (ValueError, TypeError) as error:
            status = (
                HTTPStatus.FORBIDDEN
                if isinstance(error, LabError) and str(error) == "forbidden"
                else HTTPStatus.BAD_REQUEST
            )
            raise _RequestError(status, "Request not accepted") from None
        if not self._session_current(session, environ):
            raise _RequestError(HTTPStatus.UNAUTHORIZED, "Session expired")
        return self._json(HTTPStatus.OK, value)

    def _history(self, session, environ):
        return self._respond(session, environ, write=False)

    def _submit_message(self, environ, session):
        return self._respond(session, environ, write=True)


def main(argv=None, *, server_factory=make_server):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("auth_db")
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", default=8790, type=int)
    roles = parser.add_mutually_exclusive_group()
    roles.add_argument("--owner", action="store_true")
    roles.add_argument(
        "--owner-participant", help="Grant controls to this chat participant ID"
    )
    args = parser.parse_args(argv)
    config = PrivateWebConfig(
        frozenset({args.host}), frozenset({"https://" + args.host})
    )
    portal = Portal(
        Habitat(args.root), owner=args.owner, owner_participant=args.owner_participant
    )
    application = HabitatApplication(AuthStore(args.auth_db), portal, config)
    server = server_factory(
        "127.0.0.1",
        args.port,
        application,
        server_class=PrivateWSGIServer,
        handler_class=PrivateWSGIRequestHandler,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
