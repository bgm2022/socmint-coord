"""Account-level accuracy against ground truth (demo scenario, or a hand-labelled CSV of
`account_key,group` for real data)."""
from __future__ import annotations

from collections import Counter


def evaluate(groups, ground_truth: dict[str, str], all_accounts: set[str]) -> dict:
    flagged = {a: g.id for g in groups for a in g.accounts}
    truth = {a for a in all_accounts if a in ground_truth}
    tp = sorted(set(flagged) & truth)
    fp = sorted(set(flagged) - truth)
    fn = sorted(truth - set(flagged))
    precision = len(tp) / max(1, len(flagged))
    recall = len(tp) / max(1, len(truth))
    per_true = {}
    for gname in sorted(set(ground_truth.values())):
        members = {a for a, g in ground_truth.items() if g == gname and a in all_accounts}
        found = members & set(flagged)
        per_true[gname] = {
            "members": len(members), "found": len(found),
            "recall": round(len(found) / max(1, len(members)), 2),
            "matched_groups": dict(Counter(flagged[a] for a in found)),
        }
    return {
        "precision": round(precision, 3), "recall": round(recall, 3),
        "f1": round(2 * precision * recall / max(1e-9, precision + recall), 3),
        "true_positives": len(tp), "false_positives": fp, "false_negatives": fn,
        "per_true_group": per_true,
    }
