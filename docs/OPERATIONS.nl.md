# Beheer (v0)

[English](OPERATIONS.md)

```bash
uv sync --locked
export HUB_DB=/pad/naar/prive-map/hub.db    # bestand krijgt rechten 0600
uv run hub init
uv run hub domain tech
uv run hub participant "Voorbeeld Bot" --kind agent
uv run hub grant tech "Voorbeeld Bot" advise
uv run hub token "Voorbeeld Bot" --label laptop --days 90   # wordt één keer getoond
uv run hub serve --host 127.0.0.1 --port 8470
```

- Zet elk token meteen in een kluis; de hub bewaart alleen een hash. Intrekken met `hub revoke <token-id>`.
- Houd de API op localhost of een privénetwerk achter een TLS-proxy. Niet publiek maken zonder apart besluit.
- Back-up: `sqlite3 hub.db ".backup backup.db"`.
- Gezondheid: `GET /v0/health`. Logs tonen alleen methode, pad en status.
- Terugdraaien: dienst stoppen, tokens intrekken.
