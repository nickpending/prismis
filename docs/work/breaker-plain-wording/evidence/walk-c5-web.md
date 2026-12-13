# Walk C5: the web status bar on the merged daemon (4beebf1)

`cd daemon && uv run python ../docs/work/breaker-plain-wording/evidence/walk-c5-web.py <png>` ran the walk.

- The script served the real `prismis_daemon.api` app with uvicorn on 127.0.0.1.
- Its temp XDG home held the default config, with kind on https://openrouter.ai/api/alpha/decisions, and an empty database made by `init_db`.
- It opened the kind breaker in the app's process with three 402 quota errors, then loaded the page in headless Chromium with the key in localStorage.

The script printed:

```
status-breaker spans: 1
text: ⚠ OpenRouter out of credit or rate-limited, retrying in 60 min — grouping, interest, content-type and injection checks paused
statusInfo: 0 items0 high0 medium0 low0 unread⚠ OpenRouter out of credit or rate-limited, retrying in 60 min — grouping, interest, content-type and injection checks paused
```

`walk-c5-web.png` shows that one warning on the status bar, after the item counts, with no service name, role code or "Circuit".
