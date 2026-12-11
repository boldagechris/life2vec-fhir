"""Small, explicit statistics used by the hypothesis engine (no hidden model fitting)."""

from __future__ import annotations

import math

import numpy as np
from scipy import stats as st
from sklearn.metrics import roc_auc_score


def rate_ratio(exposed: np.ndarray, outcome: np.ndarray) -> dict:
    """Crude risk ratio with Katz log CI (0.5 continuity correction for CI only) and Fisher exact p."""
    exposed, outcome = exposed.astype(bool), outcome.astype(bool)
    a, b = int((exposed & outcome).sum()), int((exposed & ~outcome).sum())
    c, d = int((~exposed & outcome).sum()), int((~exposed & ~outcome).sum())
    n1, n0 = a + b, c + d
    r1, r0 = (a / n1 if n1 else float("nan")), (c / n0 if n0 else float("nan"))
    rr = r1 / r0 if r0 else float("inf")
    ac, bc, cc, dc = (x + 0.5 for x in (a, b, c, d)) if 0 in (a, b, c, d) else (a, b, c, d)
    log_rr = math.log((ac / (ac + bc)) / (cc / (cc + dc)))
    se = math.sqrt(1 / ac - 1 / (ac + bc) + 1 / cc - 1 / (cc + dc))
    p = float(st.fisher_exact([[a, b], [c, d]])[1]) if n1 and n0 else float("nan")
    return {"method": "crude risk ratio; Katz log 95% CI; Fisher exact two-sided p",
            "n": n1 + n0, "n_exposed": n1, "events_exposed": a, "n_unexposed": n0, "events_unexposed": c,
            "risk_exposed": r1, "risk_unexposed": r0, "rr": rr,
            "ci95": [math.exp(log_rr - 1.96 * se), math.exp(log_rr + 1.96 * se)], "p": p}


def mantel_haenszel_rr(exposed: np.ndarray, outcome: np.ndarray, strata: np.ndarray) -> dict:
    """Mantel-Haenszel risk ratio across strata with Greenland-Robins variance."""
    num = den = var_num = 0.0
    used = 0
    for s in np.unique(strata):
        m = strata == s
        e, o = exposed[m].astype(bool), outcome[m].astype(bool)
        a, b, c, d = (e & o).sum(), (e & ~o).sum(), (~e & o).sum(), (~e & ~o).sum()
        n1, n0, n = a + b, c + d, a + b + c + d
        if n1 == 0 or n0 == 0:
            continue
        used += 1
        num += a * n0 / n
        den += c * n1 / n
        var_num += (n1 * n0 * (a + c) - a * c * n) / n ** 2
    if num == 0 or den == 0:
        return {"method": "Mantel-Haenszel risk ratio", "rr": float("nan"), "ci95": [float("nan")] * 2,
                "strata_used": used}
    rr = num / den
    se = math.sqrt(var_num / (num * den))
    return {"method": "Mantel-Haenszel risk ratio (Greenland-Robins variance)", "rr": rr,
            "ci95": [math.exp(math.log(rr) - 1.96 * se), math.exp(math.log(rr) + 1.96 * se)], "strata_used": used}


def benjamini_hochberg(pvalues: list[float]) -> list[float]:
    p = np.asarray(pvalues, dtype=float)
    n = len(p)
    if n == 0:
        return []
    order = np.argsort(p)
    ranked = p[order] * n / (np.arange(n) + 1)
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.minimum(q, 1.0)
    return out.tolist()


def bootstrap_auc(y: np.ndarray, score: np.ndarray, seed: int, n_boot: int = 1000) -> dict:
    rng = np.random.default_rng(seed)
    auc = float(roc_auc_score(y, score))
    boots = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(y), len(y))
        if y[idx].min() == y[idx].max():
            continue
        boots.append(roc_auc_score(y[idx], score[idx]))
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return {"auc": auc, "ci95": [float(lo), float(hi)], "n_boot": len(boots), "n": int(len(y)),
            "n_positive": int(y.sum())}
