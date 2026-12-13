# Habitat journal

The existing chat endpoint can optionally include the owner's public decisions and
stop/resume controls. With no flags it stays participant-only. The separate
`--owner` listener remains compatible with its own auth database.

To combine the views, pass `--owner-participant ID` to
`python -m app.private_web.habitat` on the chat listener. Look up the
**participant_id** for the intended enabled account in the chat auth database.
This value is a stable identifier, not the login name. Never reassign it.
Use the same journal, chat database and HTTPS host. The server checks the
authenticated participant on every request. Other participants receive neither
control data nor controls. A separate operator password or network restriction on
a different origin does not protect the new endpoint. Only enable this option
if the chat login is an acceptable boundary for owner actions.

Verify that the owner can see management and the other account cannot.
Retire the old route only after checking the new login. To roll back, remove
the flag and restart just the web listener. There is no schema change.

The personal conversation stays a single thread. Selecting an archived post
links its ID. Discussing an unpublished decision adds a dated excerpt to the
private message without creating a post. The combined view does not publish
anything. Bookmarks and unsent drafts are local to the loaded page and reset
on reload. Chat history and memory are server-backed.
