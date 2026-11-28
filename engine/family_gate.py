"""family_gate.py — wire seed_scan receipts into the escalation loop and Rule Brick.

Rung mapping (docs/ESCALATION_LOOP_SPEC_v0_1.md):

- seed_scan is RUNG 0: the free, exact script. It answers what it can and
  emits stop codes for the rest.
- Exact-hash duplicate → the DUPLICATE stop code. Per the spec, "which file
  is which edition" is an authority question: it skips the ladder and goes
  straight to RUNG 4 (David). No model gets a vote.
- Strong kin (markers, refs) → a script proposal, handed to decision_loop
  as a local Review. Next legal step is ASK_JEV; JEV adjudicates.
- Weak or no kin → the script abstains (UNKNOWN) and names its candidates.
  The question climbs with the evidence attached.

Every gate also records a Rule Brick prediction, so the prediction engine
can learn per-question-type hit rates once David's rulings land as outcomes.
Nothing here mutates files.
"""
from __future__ import annotations

from engine.decision_loop import Answer, Decision, NextStep, Review, evaluate

try:
    from rule_brick.core import RuleBrick, Signal
except ImportError:  # rule_brick not on path (e.g. bare script use)
    RuleBrick = None
    Signal = None

STOP_DUPLICATE_AUTHORITY = "DUPLICATE_DECLARED_ID"
STOP_FAMILY_UNKNOWN = "FAMILY_UNKNOWN"

# channel name → (weight, reliability) for Rule Brick signals
_CHANNEL_WEIGHTS = {
    "hash_match": (1.0, 1.0),
    "marker_match": (0.9, 0.9),
    "ref_match": (0.8, 0.8),
    "name_match": (0.6, 0.7),
    "title_match": (0.5, 0.7),
    "subject_match": (0.3, 0.5),
    "series_folder": (0.2, 0.4),
}


def _channel(reason: str) -> str:
    return reason.split(":", 1)[0]


def _signals(family: list) -> list:
    if Signal is None:
        return []
    signals = []
    for k in family[:5]:
        for reason in k.get("reasons", []):
            weight, reliability = _CHANNEL_WEIGHTS.get(_channel(reason), (0.2, 0.3))
            signals.append(Signal(
                name=reason, direction=1, weight=weight * k.get("score", 1.0),
                reliability=reliability, evidence=k.get("path", ""),
            ))
    return signals


def gate_convergence(receipts: list, *, min_engines: int = 2) -> dict:
    """David's protocol: independent engines vote; agreement is the evidence.

    receipts: family receipts from DIFFERENT engines (seed_scan, link_family, …),
              each normalized to {engine, family: [{path, score, reasons}]}.
    A candidate backed by >= min_engines distinct engines is proposed;
    anything backed by only one engine stays UNKNOWN and climbs. Engines are
    assumed independent — running the same engine twice is not convergence.
    """
    backers = {}
    for r in receipts:
        engine = r.get("engine", "unknown")
        for k in r.get("family", []):
            backers.setdefault(k["path"], set()).add(engine)

    converged = {p: sorted(e) for p, e in backers.items() if len(e) >= min_engines}
    solo = {p: sorted(e) for p, e in backers.items() if len(e) < min_engines}

    if converged:
        top = max(converged.items(), key=lambda kv: len(kv[1]))
        local = Review(
            reviewer="family_vote",
            answer=Answer.YES,
            reason=f"{len(top[1])} independent engines agree: {', '.join(top[1])}",
            evidence=tuple(converged.keys()),
        )
        proposition = f"The family is anchored at {top[0]} ({len(top[1])} engines agree)"
    else:
        local = Review(
            reviewer="family_vote",
            answer=Answer.UNKNOWN,
            reason="no candidate backed by enough independent engines",
            evidence=tuple(f"{p} ({'/'.join(e)})" for p, e in list(solo.items())[:8]),
        )
        proposition = "No family anchor reached convergence"

    decision = evaluate(
        question="Does this paper have an identified family in the corpus?",
        proposition=proposition,
        local_reviews=[local],
    )
    return {
        "decision": decision.to_dict(),
        "converged": converged,
        "solo": solo,
        "proposition": proposition,
        "note": "convergence counts DISTINCT engines; two runs of one engine are one vote",
    }


def gate_family(receipt: dict, *, brick=None, session_id: str | None = None) -> dict:
    """Turn one family receipt into an escalation decision (+ prediction).

    receipt: the dict from engine.seed_scan.scan_seed / family_receipt.
    brick:   optional open rule_brick.core.RuleBrick; session_id required with it.
    Returns a JSON-safe dict: {decision, stop_code, proposition, prediction?}.
    """
    family = receipt.get("family", [])
    seed = receipt.get("seed", {})
    seed_path = seed.get("path", "")
    strong = [k for k in family if k.get("score", 0) >= 0.6]

    if any("hash_match" in k.get("reasons", []) for k in family):
        decision = Decision(
            question="Which file is which edition?",
            proposition=f"{seed_path} is a byte-exact duplicate of a corpus member",
            answer=Answer.UNKNOWN,
            next_step=NextStep.HOLD,
            stop_reason="authority question — skips the ladder to David (rung 4)",
        )
        stop_code = STOP_DUPLICATE_AUTHORITY
        question_id = "exact_duplicate_probability"
        proposition = decision.proposition
    elif strong:
        top = strong[0]
        proposition = f"{seed_path} belongs to the family anchored at {top['path']}"
        local = Review(
            reviewer="seed_scan",
            answer=Answer.YES,
            reason="strong kin: " + ", ".join(top.get("reasons", [])[:3]),
            evidence=tuple(k["path"] for k in strong[:5]),
        )
        decision = evaluate(
            question="Does this paper have an identified family in the corpus?",
            proposition=proposition,
            local_reviews=[local],
        )
        stop_code = None
        question_id = "relationship_strength"
    else:
        proposition = f"{seed_path} has no identifiable family in the indexed corpus"
        local = Review(
            reviewer="seed_scan",
            answer=Answer.UNKNOWN,
            reason="no kin at or above the strong threshold",
            evidence=tuple(k["path"] for k in family[:5]),
        )
        decision = evaluate(
            question="Does this paper have an identified family in the corpus?",
            proposition=proposition,
            local_reviews=[local],
        )
        stop_code = STOP_FAMILY_UNKNOWN
        question_id = "relationship_strength"

    prediction = None
    if brick is not None and session_id is not None:
        prediction = brick.record_prediction(
            session_id=session_id,
            question_id=question_id,
            subject_path=seed_path,
            engine="seed_scan/0.1 + family_gate/0.1",
            signals=_signals(family),
            counterevidence=[] if strong else ["no strong channel fired"],
            unknowns=receipt.get("unknowns", []),
            recommendation=proposition,
        )

    return {
        "decision": decision.to_dict(),
        "stop_code": stop_code,
        "proposition": proposition,
        "question_id": question_id,
        "prediction": prediction,
    }
