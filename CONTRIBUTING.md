# Contributing

Contributions that improve reliability, hardware support, security, or documentation are welcome. Keep changes minimal, tested, and grounded in the existing architecture.

## Development Principles

- Keep core runtime code on the Python 3.12 standard library wherever possible. Do not add third-party packages or a Node.js build step without clear justification.
- Preserve the architectural separation: bitstream synthesis stays on the host machine, user/reservation logic stays in `server/`, and hardware control stays in `gateway/`.
- Do not reintroduce PYNQ Linux, microSD boot, board Ethernet, or SSH-into-board code paths.
- Keep `web/` free of inline scripts, external CDNs, and `innerHTML`/`outerHTML`/`document.write`. Use `textContent` and DOM element builders.
- Enforce authorization, ownership, and input validation in the backend (`server/app.py`, `server/db.py`), not just in the UI.

## Adding a New FPGA Board

Do not add a board to `SUPPORTED_BOARDS` in `common/boards.py` until it has been verified on physical hardware:

1. Record the exact FPGA part, USB VID/PID, programmer tool/board target, and JTAG IDs from real hardware output.
2. Add unit tests covering bitstream validation, board allowlisting, and mocked programming commands.
3. Document physical verification results separately from mocked test output.

## Security and Repository Hygiene

Never commit:

- SQLite databases (`*.db`, `*.db-wal`, `*.db-shm`)
- Uploaded or staged bitstreams (`data/server/bitstreams/`, `data/server/project_artifacts/`)
- TLS certificates, private keys, tokens, or `.env` files (`*.crt`, `*.key`, `*.pem`, `*.token`, `*.env`)
- Runtime logs (`data/logs/`) or local machine credentials

Keep `projects/pynq_blink/nexus_blink.bit` and `projects/pynq_smoke/nexus_smoke.bit` intact unless replacing the test fixtures intentionally, as `tests/test_m9_e2e_remote_access.py` references `nexus_blink.bit`.

## Testing Before Submitting a PR

Run the full test suite with system Python:

```bash
/usr/bin/python3 -m unittest discover -s tests -v
```

If you modify `web/static/js/*.js`, `web/static/css/styles.css`, or `web/index.html`, bump the cache-busting query string consistently in `web/index.html` and check the affected views in a browser.

## Pull Requests

Describe:

- What problem the change solves and which files changed.
- Exact test commands and results.
- Whether the change was verified on physical hardware or only with mocks.
- Any security, database migration, or configuration implications.
