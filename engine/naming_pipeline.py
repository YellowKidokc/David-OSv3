"""Naming pipeline — spell-check -> Markov -> prediction-style prior -> score.

Every rename candidate runs the full chain BEFORE it reaches David:
  1. spellfix  — deterministic typo repairs from the observed corpus map
  2. markov    — char-level name-plausibility model trained on the corpus itself,
                 plus folder-context category transitions via engine.category_markov
  3. prior     — token-frequency prior across the corpus (the prediction-style score)
Combined 0-100. The keeper auto-applies at >= threshold; below goes to the GUI.
"""
from __future__ import annotations
import json, math, re
from collections import Counter
from pathlib import Path

# Observed-corpus typo map — grown from real Desktop names (receipts cite it).
TYPO_MAP = {
    'theopyhiscs': 'theophysics', 'theopyhisics': 'theophysics', 'theophyiscs': 'theophysics',
    'conciliant': 'consilient', 'recieve': 'receive', 'seperate': 'separate',
    'occured': 'occurred', 'definately': 'definitely', 'untill': 'until',
    'worldveiw': 'worldview', 'worldviewcomparisons': 'worldview comparisons',
}
WORD_RE = re.compile(r'[A-Za-z]+|\d+')
# stray digit glued BEFORE a Capitalized word after a space: "Build 1Assistance" -> "Build Assistance".
# Digits touching - _ . are NEVER touched: dates, versions and IDs (2026-12-04, D6_, Law_08) are load-bearing.
STRAY_DIGIT = re.compile(r'(\s)([1-9])([A-Z][a-z]+)')
GENERATED_PREFIXES = ('~$',)


def spellfix(name: str):
    fixes = []
    if name.startswith(GENERATED_PREFIXES):
        return name, ['generated/lock file — excluded from renaming']
    fixed = name
    for w in WORD_RE.findall(fixed):
        lw = w.lower()
        if lw in TYPO_MAP and TYPO_MAP[lw] != lw:
            fixed = re.sub(r'(?i)\b' + re.escape(w) + r'\b', TYPO_MAP[lw], fixed, count=1)
            fixes.append(f'{w} -> {TYPO_MAP[lw]}')
    def unglue(m):
        fixes.append(f'{m.group(2)}{m.group(3)} -> {m.group(3)}')
        return m.group(1) + m.group(3)
    fixed = STRAY_DIGIT.sub(unglue, fixed)
    fixed = re.sub(r'\s{2,}', ' ', fixed).strip()
    return fixed, fixes


class NameMarkov:
    """Char-level order-3 model; trained on corpus basenames; persisted JSON."""

    def __init__(self, store: Path):
        self.store = store
        self.counts = {}
        if store.exists():
            self.counts = json.loads(store.read_text(encoding='utf-8'))

    def train(self, names):
        c = Counter()
        for n in names:
            s = '^^' + n.lower().replace(' ', '_') + '$'
            for i in range(len(s) - 3):
                c[s[i:i + 3] + s[i + 3]] += 1
        self.counts = dict(c)
        self.store.parent.mkdir(parents=True, exist_ok=True)
        self.store.write_text(json.dumps(self.counts), encoding='utf-8')

    def score(self, name: str) -> float:
        """0..100 name plausibility against the corpus."""
        s = '^^' + name.lower().replace(' ', '_') + '$'
        if len(s) < 4:
            return 50.0
        ll = 0.0
        for i in range(len(s) - 3):
            k = s[i:i + 3]
            nxt = s[i + 3]
            row = {ch: self.counts.get(k + ch, 0) for ch in 'abcdefghijklmnopqrstuvwxyz0123456789_().-'}
            tot = sum(row.values()) + 26
            p = (row.get(nxt, 0) + 1) / tot
            ll += math.log(p)
        n = len(s) - 3
        # normalize: corpus-typical names land ~60-95
        raw = ll / n
        return max(0.0, min(100.0, 100.0 + (raw + 2.6) * 28.0))


class TokenPrior:
    """Prediction-style frequency prior over corpus tokens."""

    def __init__(self):
        self.freq = Counter()

    def train(self, names):
        for n in names:
            for w in WORD_RE.findall(n.lower()):
                self.freq[w] += 1
        self.total = sum(self.freq.values()) or 1

    def score(self, name: str) -> float:
        words = WORD_RE.findall(name.lower())
        if not words:
            return 50.0
        s = 0.0
        for w in words:
            p = (self.freq.get(w, 0) + 1) / (self.total + len(self.freq))
            s += min(1.0, p * 40000)  # cap so ubiquitous tokens saturate
        return 100.0 * s / len(words)


_pipeline = {}


def load_pipeline(data_dir: Path) -> dict:
    global _pipeline
    if _pipeline:
        return _pipeline
    store = data_dir / 'naming_model.json'
    mk = NameMarkov(store)
    if not store.exists():
        mk.train(['master equation', 'ten laws', 'theophysics', 'consilient atlas',
                  'axiom review', 'god as root', 'research paper', 'iso series'])
    prior = TokenPrior()
    prior.train(['master equation', 'ten laws', 'theophysics', 'consilient atlas',
                 'axiom review', 'god as root', 'research paper', 'iso series'])
    _pipeline = {'markov': mk, 'prior': prior}
    return _pipeline


def train_from_corpus(data_dir: Path, basenames) -> None:
    p = load_pipeline(data_dir)
    p['markov'].train(basenames)
    p['prior'].train(basenames)


def run_pipeline(data_dir: Path, old_name: str, new_name: str, folder_hint: str = ''):
    p = load_pipeline(data_dir)
    fixed, fixes = spellfix(new_name)
    mk = p['markov'].score(fixed)
    pr = p['prior'].score(fixed)
    spell = 100.0 if not fixes else 92.0  # deterministic fixes are near-certain; absence neutral
    combined = round(0.25 * spell + 0.40 * mk + 0.35 * pr, 1)
    return {'suggested': fixed, 'fixes': fixes, 'spell': round(spell, 1), 'markov': round(mk, 1),
            'prior': round(pr, 1), 'combined': combined}
