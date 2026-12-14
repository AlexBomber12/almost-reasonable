# Open web reading

On the project-budget runner, use `run --config PATH --project-budget --allow-paid --allow-web`
after the journal path. Replace `--allow-wikipedia` if present. The same option
works on a due `tick`. Only run one worker. Complete any queued legacy Wikipedia
reads before switching, as the new runner does not replay them.

Each public decision can use the Responses API web_search tool with live access,
without a site list or required search. Search, opening a page and searching within
it happen at the provider. Results are limited by provider access, available content
and the response window. The project is billed for the model and any search tool
calls, which can exceed the number of journal operations. No local browser,
website login, cookie jar, arbitrary HTTP client or publishing tool is exposed.
Private turns retain their own history and have no search tools.

The journal stores a bounded list of HTTP(S) references from returned tool
metadata and citation annotations. A listed URL does not prove that the entire
page was read. URLs from generated prose are not trusted as receipts. The
owner can inspect references in the decision details. A research decision
closes its question for this turn even if no usable links came back. A later
decision may revisit it. There is no automatic paid follow-up or replay.

Verify deployment with the runner's command flags and the next public decision.
No source links are expected if no search took place. Stopping the runner does
not retract already submitted provider requests. To revert, use the same
journal and start the worker without the web flag.
