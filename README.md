# hy350-feed

Aggregatore personale che produce `feed.json` (prezzi ritardati di 3 strumenti + 3 titoli di notizie con fonte e ora) per un launcher domestico.
Eseguito da GitHub Actions ogni ~30 minuti e pubblicato con GitHub Pages. Solo libreria standard Python; nessuna chiave nel codice.

- Prezzi: Yahoo `v8/finance/chart` (non ufficiale, ritardati). Non sono consigli di investimento.
- Notizie: RSS pubblici (BBC, Al Jazeera, DW, France 24) — solo titolo, fonte, ora e link; i diritti restano degli editori.
- Traduzione opzionale (`TRANSLATOR` = none | deepl | anthropic) con chiavi nei Secrets.
- Formato: `{v:1, generated, markets:[…], news:[…]}` (vedi `build_feed.py`).
