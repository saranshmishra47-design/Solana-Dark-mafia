"""Social and narrative signals (v14).

* Reddit (free, no key): new posts in a few crypto subs. A post naming a Solana token
  (by its address, or by a $TICKER that is trending right now) is a 'social' signal.
  Each poster counts once per token; social points are capped at 50 in total.
* Telegram channels (needs your own Telegram API login) and X (needs a paid API key)
  are OFF. They can be switched on later; this build has no code that logs in for you.
* Narrative: words that suddenly show up much more in trending token names and posts
  ("rising words"), plus an hourly AI brief when an AI key is set. A token whose name
  matches a hot word gets a 'narrative' signal (never enough to buy on its own).
"""
import logging
import re
from collections import Counter

log = logging.getLogger("copybot")

MINT_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
TICKER_RE = re.compile(r"\$([A-Za-z][A-Za-z0-9]{1,11})\b")
WORD_RE = re.compile(r"[A-Za-z]{3,15}")
STOP = set("""the and for you this that with are was have has not but all can will out new now get
sol solana coin coins token tokens meme memes pump pumping dump buy sell price chart moon gem gems
just what when who why how its it's from your they them then than about into been more some any
dev devs team launch launched today guys anyone help need does like look looks good bad big
""".split())


def words(text):
    return [w.lower() for w in WORD_RE.findall(text or "") if w.lower() not in STOP]


class NarrativeTracker:
    def __init__(self):
        self.buckets = {}            # hour -> Counter
        self.ai_hot = {}             # word -> expires at

    def feed(self, text, now):
        h = int(now // 3600)
        self.buckets.setdefault(h, Counter()).update(set(words(text)))
        for k in [k for k in self.buckets if k < h - 3]:
            self.buckets.pop(k)

    def rising(self, now, min_count=3, ratio=2.0):
        h = int(now // 3600)
        cur, prev = self.buckets.get(h, Counter()), self.buckets.get(h - 1, Counter())
        return {w for w, c in cur.items() if c >= min_count and c >= ratio * max(prev.get(w, 0), 1)}

    def hot(self, now):
        ai = {w for w, t in self.ai_hot.items() if t > now}
        return self.rising(now) | ai

    def add_ai(self, wordlist, now, hours=3):
        for w in wordlist:
            w = str(w).lower().strip()
            if 3 <= len(w) <= 20:
                self.ai_hot[w] = now + hours * 3600

    def match(self, name, now):
        toks = set(words(name))
        return sorted(toks & self.hot(now))

    def tag(self, book, trend_list, now):
        n = 0
        for p in trend_list:
            for w in self.match(p.get("name", ""), now):
                if p.get("mint") and book.add(p["mint"], "narrative", w, now):
                    n += 1
        return n


class SocialScanner:
    def __init__(self, clients, cfg, trend, narrative):
        self.c, self.cfg, self.trend, self.narrative = clients, cfg, trend, narrative
        self.seen = set()
        self.ok_at = 0

    def symbol_map(self):
        out = {}
        for p in self.trend.latest:
            sym = (p.get("name") or "").split("/")[0].strip().lstrip("$").upper()
            if sym and p.get("mint"):
                out.setdefault(sym, p["mint"])
        return out

    def run(self, book, now):
        if not self.cfg.get("social_reddit"):
            return 0
        posts = []
        for sub in self.cfg.get("reddit_subs") or []:
            try:
                posts += self.c.reddit.new_posts(sub)
            except Exception as e:     # one sub failing should not stop the others
                log.info("reddit %s: %s", sub, e)
        self.ok_at = now
        syms = self.symbol_map()
        cands = {}
        for p in posts:
            if p["id"] in self.seen:
                continue
            self.seen.add(p["id"])
            self.narrative.feed(p["text"], now)
            for m in MINT_RE.findall(p["text"]):
                cands.setdefault(m, set()).add(p["author"])
            for t in TICKER_RE.findall(p["text"]):
                m = syms.get(t.upper())
                if m:
                    cands.setdefault(m, set()).add(p["author"])
        n = 0
        if cands:
            real = self.c.dex.pairs(list(cands)[:60])
            for m, authors in cands.items():
                if m not in real:
                    continue
                for a in authors:
                    if book.add(m, "social", f"reddit:{a}", now):
                        n += 1
        if len(self.seen) > 20000:
            self.seen = set(list(self.seen)[-5000:])
        return n
