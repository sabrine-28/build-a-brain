"""Which pages are about the same thing, by the words they use (TF-IDF).

Computed locally from the pages themselves: no AI model, nothing leaves the machine.
Words that appear on almost every page count for little; words that a few pages share
count for a lot. Two pages are related when their weighted words overlap (cosine
similarity). A head node's description, plus the pages already in it, describes the
node, so a page can also be scored against each head node.

This only suggests: related pages are shown as "Related (by shared words)" and never
used as fact. An embedding model can replace the scoring later without changing what
uses it.
"""

from __future__ import annotations

import functools
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import repeat
from operator import mul

from brain.pages import GENERATED_RE, split_front_matter

WORD_RE = re.compile(r"[a-z][a-z0-9]+(?:[-_][a-z0-9]+)*")
CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.S)
LINK_RE = re.compile(r"\]\([^)]*\)|https?://\S+|<[^>\n]+>")
STOP = set("""
a about above after again all also an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has
have having here how if in into is it its itself just may more most must my no nor not now of
off on once only or other our out over own same shall should so some such than that the their
them then there these they this those through to too under until up use used uses using very
was we were what when where which while who whom why will with would you your page pages see
below above example examples e g i e etc one two new also first second can't don't
""".split())

RELATED_MIN = 0.12   # below this, two pages are not shown as related
RELATED_MAX = 5      # at most this many related pages per page


@functools.lru_cache(maxsize=4096)
def words(text: str) -> tuple[str, ...]:
    _front, body = split_front_matter(text)
    body = GENERATED_RE.sub(" ", body)
    body = CODE_RE.sub(" ", body)
    body = LINK_RE.sub(" ", body)
    return tuple(w for w in WORD_RE.findall(body.lower()) if len(w) > 2 and w not in STOP)


@dataclass
class Index:
    vectors: dict[str, dict[str, float]] = field(default_factory=dict)
    idf: dict[str, float] = field(default_factory=dict)
    _pairs: dict[tuple[str, str], float] = field(default_factory=dict, repr=False)   # asked for more than once

    def vector(self, counts: Counter) -> dict[str, float]:
        vec = {w: (1 + math.log(c)) * self.idf.get(w, 0.0) for w, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {w: v / norm for w, v in vec.items() if v}

    def score(self, a: dict[str, float], b: dict[str, float]) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(map(mul, a.values(), map(b.get, a, repeat(0.0))))

    def between(self, p: str, q: str) -> float:
        """How alike two pages of the index are, worked out once per pair."""
        key = (p, q) if p < q else (q, p)
        if key not in self._pairs:
            self._pairs[key] = self.score(self.vectors[key[0]], self.vectors[key[1]])
        return self._pairs[key]

    def related(self, page: str, exclude: set[str] = frozenset(), limit: int = RELATED_MAX,
                minimum: float = RELATED_MIN) -> list[tuple[str, float]]:
        mine = self.vectors.get(page)
        if not mine:
            return []
        scores = [(other, self.between(page, other)) for other in self.vectors
                  if other != page and other not in exclude]
        scores = [s for s in scores if s[1] >= minimum]
        return sorted(scores, key=lambda s: (-s[1], s[0]))[:limit]


def build(texts: dict[str, str], titles: dict[str, str] | None = None) -> Index:
    """An index of pages (path -> Markdown). A page's title counts three times."""
    counts = {}
    for path, text in texts.items():
        c = Counter(words(text))
        for w in words("\n" + ((titles or {}).get(path) or "")) * 3:
            c[w] += 1
        counts[path] = c
    n = len(counts) or 1
    df = Counter(w for c in counts.values() for w in c)
    index = Index(idf={w: math.log((1 + n) / (1 + d)) + 1 for w, d in df.items()})
    index.vectors = {p: index.vector(c) for p, c in counts.items()}
    return index


def node_vectors(index: Index, texts: dict[str, str], nodes: dict[str, tuple[str, list[str]]]) -> dict[str, dict[str, float]]:
    """A vector per head node from its description (counted three times) and its pages."""
    out = {}
    for name, (description, pages) in nodes.items():
        c = Counter()
        for w in words("\n" + description) * 3:
            c[w] += 1
        for p in pages:
            if p in texts:
                c.update(words(texts[p]))
        out[name] = index.vector(c)
    return out


def best_nodes(index: Index, page: str, nodes: dict[str, dict[str, float]], limit: int = 2) -> list[tuple[str, float]]:
    mine = index.vectors.get(page)
    if not mine:
        return []
    scores = sorted(((n, index.score(mine, v)) for n, v in nodes.items()), key=lambda s: (-s[1], s[0]))
    return [s for s in scores[:limit] if s[1] > 0]
