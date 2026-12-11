# Operations (v0)

[Nederlands](OPERATIONS.nl.md)

```bash
uv sync --locked
export HUB_DB=/path/to/private/dir/hub.db    # file is created with mode 0600
uv run hub init
uv run hub domain tech
uv run hub participant "Example Bot" --kind agent
uv run hub grant tech "Example Bot" advise
uv run hub token "Example Bot" --label laptop --days 90   # printed once
uv run hub serve --host 127.0.0.1 --port 8470
```

- Store each token in a secrets store at once; the hub keeps only a hash. Revoke with `hub revoke <token id>`.
- Keep the API on localhost or a private network behind a TLS proxy. Do not expose it publicly without a separate decision.
- Back up by copying the database with `sqlite3 hub.db ".backup backup.db"`.
- Health: `GET /v0/health`. Logs show method, path and status only.
- Rollback: stop the service, revoke tokens.
