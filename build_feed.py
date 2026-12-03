#!/usr/bin/env python3
"""
Pipeline dati del launcher HY350: produce UN solo `feed.json` (mercati + notizie) che il proiettore scarica.
Solo libreria standard. Nessuna chiave nel codice: le chiavi opzionali arrivano da variabili d'ambiente.

  python3 build_feed.py [--out feed.json] [--translator none|deepl|anthropic]

Traduzione (solo dei 3 titoli scelti, con cache su file):
  none       titoli lasciati in lingua originale (lang="en"), l'app li mostra così
  deepl      richiede DEEPL_API_KEY (piano Free, endpoint api-free.deepl.com)
  anthropic  richiede ANTHROPIC_API_KEY (Messages API, modello veloce)
Il meteo NON è qui: l'app lo chiede direttamente a Open-Meteo (nessuna chiave).
"""
import argparse, hashlib, json, os, re, sys, time, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

UA = "Mozilla/5.0 (compatible; personal-feed-builder/1.0)"
HERE = os.path.dirname(os.path.abspath(__file__))

# --- strumenti: nome mostrato, simbolo Yahoo, nota -------------------------------------------------------------
MARKETS = [
    {"id": "sp500", "name": "S&P 500", "symbol": "CSSPX.MI", "isin": "IE00B5BMR087"},
    {"id": "aero", "name": "Aerospace & Defence", "symbol": "DFND.MI", "isin": "IE000U9ODG19"},
    {"id": "anthropic", "name": "Anthropic", "symbol": "ANT", "isin": None},
]

# --- fonti notizie internazionali (inglese). Solo titoli, con fonte e orario. -----------------------------------
FEEDS = [
    ("BBC", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("BBC", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("DW", "https://rss.dw.com/rdf/rss-en-all"),
    ("France 24", "https://www.france24.com/en/rss"),
]
MAX_AGE_H = 18
N_NEWS = 3


def get(url, timeout=20, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ------------------------------------------------------------------------------------------------ mercati
def fetch_market(m):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{m['symbol']}?range=1d&interval=5m"
    try:
        res = json.loads(get(url))["chart"]["result"][0]
    except Exception as e:  # rete, 429, formato cambiato
        print(f"[mercati] {m['symbol']}: {e}", file=sys.stderr)
        return None
    meta = res["meta"]
    price, prev = meta.get("regularMarketPrice"), meta.get("chartPreviousClose") or meta.get("previousClose")
    if price is None or not prev:
        return None
    closes = [c for c in (res.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c is not None]
    if len(closes) > 40:  # sottocampiona a ~40 punti
        step = len(closes) / 40
        closes = [closes[int(i * step)] for i in range(40)] + [closes[-1]]
    t = meta.get("regularMarketTime") or int(time.time())
    return {
        "id": m["id"], "name": m["name"], "symbol": m["symbol"], "ccy": meta.get("currency"),
        "price": round(price, 4), "prev": round(prev, 4), "chg_pct": round((price - prev) / prev * 100, 3),
        "t": t, "open": (time.time() - t) < 20 * 60,
        "spark": [round(c, 4) for c in closes],
    }


# ------------------------------------------------------------------------------------------------ notizie
STOP = set("the a an of in on at to for and or with by from as is are was were be been it its this that after over into amid new says say said "
           "his her their us we you not no than more most up down out about against could would will may might has have had who what why how "
           "live news".split())


def tok(s):
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP and len(w) > 2}


def parse_feed(source, xml):
    root = ET.fromstring(xml)
    out = []
    for it in list(root.iter("item")):
        def g(tag):
            for ch in it:
                if ch.tag.split("}")[-1] == tag:
                    return (ch.text or "").strip()
            return ""
        title = re.sub(r"\s+", " ", g("title"))
        date = g("pubDate") or g("date")
        try:
            t = parsedate_to_datetime(date).timestamp() if "," in date or "GMT" in date or "+" in date[-6:] else datetime.fromisoformat(date.replace("Z", "+00:00")).timestamp()
        except Exception:
            continue
        if title and g("link"):
            out.append({"title": title, "source": source, "t": int(t), "url": g("link")})
    return out


def pick_news():
    items = []
    for src, url in FEEDS:
        try:
            items += parse_feed(src, get(url))
        except Exception as e:
            print(f"[notizie] {src}: {e}", file=sys.stderr)
    now = time.time()
    items = [i for i in items if now - i["t"] < MAX_AGE_H * 3600 and i["t"] < now + 600]
    # cluster per sovrapposizione di parole significative (stessa storia da più testate)
    clusters = []
    for it in sorted(items, key=lambda x: -x["t"]):
        tk = tok(it["title"])
        for c in clusters:
            inter = len(tk & c["tk"])
            if tk and inter >= 2 and inter / len(tk | c["tk"]) >= 0.34:
                c["items"].append(it); c["tk"] |= tk; break
        else:
            clusters.append({"items": [it], "tk": set(tk)})
    def score(c):
        srcs = {i["source"] for i in c["items"]}
        age_h = (now - max(i["t"] for i in c["items"])) / 3600
        return len(srcs) * 10 - age_h  # più testate = più rilevante; a parità, più recente
    best = sorted(clusters, key=score, reverse=True)[:N_NEWS]
    news = []
    for c in best:
        # titolo rappresentativo: testata preferita, poi più recente
        order = {"BBC": 0, "DW": 1, "France 24": 2, "Al Jazeera": 3}
        rep = sorted(c["items"], key=lambda i: (order.get(i["source"], 9), -i["t"]))[0]
        news.append({**rep, "n_sources": len({i["source"] for i in c["items"]})})
    return sorted(news, key=lambda n: -n["t"])


# ------------------------------------------------------------------------------------------------ traduzione
CACHE = os.path.join(HERE, "translations.json")


def load_cache():
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        return {}


def translate(titles, mode):
    cache = load_cache()
    key = lambda t: hashlib.sha1(t.encode()).hexdigest()
    todo = [t for t in titles if key(t) not in cache]
    if todo and mode == "deepl":
        k = os.environ["DEEPL_API_KEY"]
        data = json.dumps({"text": todo, "target_lang": "IT"}).encode()
        r = json.loads(urllib.request.urlopen(urllib.request.Request("https://api-free.deepl.com/v2/translate", data=data, headers={
            "Authorization": f"DeepL-Auth-Key {k}", "Content-Type": "application/json", "User-Agent": UA}), timeout=30).read())
        for t, tr in zip(todo, r["translations"]):
            cache[key(t)] = tr["text"]
    elif todo and mode == "anthropic":
        k = os.environ["ANTHROPIC_API_KEY"]
        prompt = ("Traduci in italiano questi titoli di notizie, in stile giornalistico, brevi e fedeli, senza aggiungere nulla. "
                  "Rispondi SOLO con un array JSON di stringhe nello stesso ordine.\n" + json.dumps(todo, ensure_ascii=False))
        body = json.dumps({"model": os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5"), "max_tokens": 600,
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        r = json.loads(urllib.request.urlopen(urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
            "x-api-key": k, "anthropic-version": "2023-06-01", "content-type": "application/json", "User-Agent": UA}), timeout=60).read())
        arr = json.loads(re.search(r"\[.*\]", r["content"][0]["text"], re.S).group(0))
        for t, tr in zip(todo, arr):
            cache[key(t)] = tr
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return [cache.get(key(t)) for t in titles]


# ------------------------------------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="feed.json")
    ap.add_argument("--prev", help="feed.json precedente: ripiego per ciò che non si riesce a scaricare ora")
    ap.add_argument("--translator", default=os.environ.get("TRANSLATOR", "none"), choices=["none", "deepl", "anthropic"])
    a = ap.parse_args()

    prev = {}
    if a.prev:
        try: prev = json.load(open(a.prev, encoding="utf-8"))
        except Exception: prev = {}
    markets = [x for x in (fetch_market(m) for m in MARKETS) if x]
    have = {m["id"] for m in markets}
    for m in prev.get("markets", []):  # strumento non scaricabile ora → ultimo valore noto, segnato chiuso
        if m.get("id") not in have and m.get("id") in {x["id"] for x in MARKETS}:
            markets.append({**m, "open": False})
    markets.sort(key=lambda m: [x["id"] for x in MARKETS].index(m["id"]))
    news = pick_news()
    if not news:
        news = prev.get("news", [])
    if not markets and not news:
        sys.exit("nessun dato disponibile: feed NON aggiornato")
    if news:
        try:
            tr = translate([n["title"] for n in news], a.translator) if a.translator != "none" else [None] * len(news)
        except Exception as e:
            print(f"[traduzione] {e} -> titoli originali", file=sys.stderr)
            tr = [None] * len(news)
        for n, t in zip(news, tr):
            n["title_orig"] = n["title"]
            n["lang"] = "it" if t else "en"
            n["title"] = t or n["title"]

    feed = {"v": 1, "generated": int(time.time()), "markets": markets, "news": news}
    # scrittura atomica: un lettore non vede mai un file a metà
    tmp = a.out + ".tmp"
    json.dump(feed, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, a.out)
    print(f"ok: {len(markets)} strumenti, {len(news)} notizie -> {a.out} ({os.path.getsize(a.out)} byte)")


if __name__ == "__main__":
    main()
