"""Defect-only gates and measured variety, shared by the existing taste tools.

Check classifications and all style advice come from the authored CL source.
Unknown style opinions are advisory; a new blocking check must be classified.
"""
from __future__ import annotations

from functools import lru_cache
from itertools import combinations
import json
import math

from . import taste_memory as memory


def guidance(topic, manual="taste"):
    prefix = "M " + topic + " "
    result = []
    for line in (memory.REPO / "manuals/cl" / (manual + ".cl")).read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            result.append(line)
        elif line.startswith("M " + manual + " "):
            value, _ = json.JSONDecoder().raw_decode(line[len("M " + manual + " "):])
            if value.startswith(topic + " "):
                result.append(prefix + json.dumps(value[len(topic) + 1:], ensure_ascii=False) + ' src:"authored manual" state:verified')
    return result


@lru_cache(maxsize=4)
def _catalogue(stamp):
    rows = {}
    for line in guidance("taste-check"):
        value, _ = json.JSONDecoder().raw_decode(line[len("M taste-check "):])
        row = json.loads(value)
        if row["kind"] not in {"broken", "unusual"} or row["check"] in rows:
            raise ValueError("Duplicate or unclassified taste check")
        rows[row["check"]] = row
    return rows


def catalogue():
    path = memory.REPO / "manuals/cl/taste.cl"
    return _catalogue(path.stat().st_mtime_ns)


def check_kind(check):
    return catalogue().get(check, {}).get("kind", "unusual")


def advice(check):
    return catalogue().get(check, {}).get("advice", "")


def policy_data(name):
    for line in guidance("taste-data"):
        value, _ = json.JSONDecoder().raw_decode(line[len("M taste-data "):])
        row = json.loads(value)
        if row["name"] == name:
            return row["value"]
    raise ValueError("Missing authored taste data: " + name)


def normalize(finding, on_purpose=()):
    row = dict(finding)
    check = str(row.get("check") or row.get("id") or row.get("rule") or "unknown")
    # A known style check cannot promote itself to a defect by saying FAIL.
    kind = check_kind(check) if check in catalogue() else row.get("kind", "unusual")
    if kind not in {"broken", "unusual"}:
        kind = "unusual"
    silenced = bool(row.get("silenced") or check in on_purpose)
    row.update(check=check, kind=kind, silenced=silenced)
    if kind == "unusual" or silenced:
        if "level" in row:
            row["level"] = "WARN" if row["level"].isupper() else "warn"
        if "severity" in row:
            row["severity"] = "note"
    if check in catalogue():
        row["fix"] = advice(check)
    return row


def findings(rows, on_purpose=()):
    result, mentioned = [], set()
    for raw in rows:
        row = normalize(raw, on_purpose)
        if row["kind"] == "unusual":
            if row["check"] in mentioned:
                continue
            mentioned.add(row["check"])
        result.append(row)
    return result


def mention_once(rows, scope, *, root=None):
    """One advisory per check and work scope, including resumed reviews."""
    result = []
    with memory._db(root) as db:
        db.execute('CREATE TABLE IF NOT EXISTS notices (scope TEXT, check_id TEXT, PRIMARY KEY(scope,check_id))')
        for row in rows:
            if row.get('silenced'):
                result.append({**row, 'mentioned': False})
                continue
            if row.get('kind') == 'unusual':
                cursor = db.execute('INSERT OR IGNORE INTO notices VALUES (?,?)', (str(scope), row['check']))
                if not cursor.rowcount:
                    continue
            result.append(row)
    return result


def blocks(row, on_purpose=()):
    row = normalize(row, on_purpose)
    return row["kind"] == "broken" and not row["silenced"] and row.get("passed") is not True


def page_findings(report, on_purpose=()):
    """Classify the existing page-check protocol without rebuilding its renderer."""
    rows = []
    if report.get('error'):
        rows.append({'check': 'render', 'where': 'page', 'value': report['error']})
    for view, observed in (report.get('views') or {}).items():
        for name in ('overflow', 'overlaps', 'cut', 'small', 'unseen', 'errors', 'broken'):
            value = observed.get(name)
            if value:
                rows.append({'check': name, 'where': view, 'value': value, 'passed': False})
    return findings(rows, on_purpose)


def boldness(value=None, default=.5):
    if isinstance(value, dict):
        value = value.get("bold", value.get('outcome') or value.get('text') or value.get('request') or default)
    if type(value) in (int, float) and math.isfinite(value):
        return max(0., min(1., float(value)))
    text = str(value or "").lower()
    if any(s in text for s in ("surprise me", "surprends-moi", "surprends moi")):
        return 1.
    if any(s in text for s in ("go bolder", "plus audacieux", "be bold")):
        return .85
    if any(s in text for s in ("keep it close", "what i like", "keep it safe", "reste proche")):
        return .1
    return default


def distance(a, b):
    left, right = memory.measured(a), memory.measured(b)
    keys = left.keys() & right.keys()
    if not keys:
        return None
    values = []
    remaining = set(keys)
    from .options_engine.novelty import cosine
    for prefix in ('embedding.', 'text.lexical.'):
        vector_keys = sorted(k for k in keys if k.startswith(prefix))
        if vector_keys:
            remaining.difference_update(vector_keys)
            try:
                values.append(min(1., 1 - cosine([left[k] for k in vector_keys], [right[k] for k in vector_keys])))
            except ValueError:
                pass
    if remaining:
        values.append(sum(abs(left[k] - right[k]) / max(1., abs(left[k]), abs(right[k])) for k in remaining) / len(remaining))
    return sum(values) / len(values) if values else None


def select_wild_card(candidates, past_picks, bold):
    eligible = [(i, row) for i, row in enumerate(candidates)
                if not any(blocks(f) for f in row.get("findings", []))
                and not any(blocks(f) for f in (row.get("judge") or {}).get("findings", []))]
    if not eligible:
        return -1
    past = [r.get("chosen", r) for r in past_picks if not r.get('heldBack')]
    population = past or [r for _, r in eligible]
    def novelty(item):
        _, version = item
        values = [d for other in population if other is not version and (d := distance(version, other)) is not None]
        if not values:
            values = [d for _, other in eligible if other is not version and (d := distance(version, other)) is not None]
        # k-nearest distance reuses the options-engine novelty principle without
        # requiring an encoder download. Bold scales the excursion, not a veto.
        nearest = sorted(values)[:5]
        return ((sum(nearest) / len(nearest)) if nearest else 0) * (.25 + .75 * boldness(bold))
    return max(eligible, key=novelty)[0]


def sameness(kind, last_n=20, *, root=None):
    versions = [r["version"] for r in memory.deliveries(kind, last_n, root=root)]
    values = [d for a, b in combinations(versions, 2) if (d := distance(a, b)) is not None]
    return 1 - sum(values) / len(values) if values else 0.


def measured_pairs(kind, last_n=20, *, root=None):
    versions = [r['version'] for r in memory.deliveries(kind, last_n, root=root)]
    return sum(distance(a, b) is not None for a, b in combinations(versions, 2))


def variety(kind, *, root=None):
    rows = memory.picks(kind, root=root)
    shown = [r for r in rows if r["chosen"].get("wildCard") or any(v.get("wildCard") for v in r["rejected"])]
    chosen = sum(bool(r["chosen"].get("wildCard")) for r in shown)
    delivered = memory.deliveries(kind, root=root)
    score = sameness(kind, root=root)
    pairs = measured_pairs(kind, root=root)
    latest = memory.digest([r['id'] for r in delivered])[:12]
    return memory.metric("variety-kept", kind + "-" + latest + "-" + str(len(rows)),
                         {"sameness": score, "results": len(delivered), "measuredPairs": pairs, "wildCardsShown": len(shown),
                          "wildCardsPicked": chosen, "wildCardPickRate": chosen / len(shown) if shown else None},
                         root=root, method="Mean normalized measured-feature distance over the last twenty stored deliveries; wild-card picks from normal-use events.",
                         failures=[] if pairs else ["Fewer than two comparable measured delivered results; sameness not established."])


def widen(kind, brief=None, *, root=None):
    value = boldness(brief)
    score = sameness(kind, root=root)
    return {"sameness": score, "bold": value, "widen": score >= .8 and value > .2,
            "answer": "go_bolder" if score >= .8 and value > .2 else "keep_going",
            "breadth": min(1., value + .3) if score >= .8 else value}


def order_options(options, brief=None, *, root=None):
    """Taste ranks, never removes. Every batch keeps the measured wild card."""
    from .taste_judge_pair import _fit, _predict, _split, validation
    brief = brief or {}
    kind = memory.work_kind(brief.get("kind", "interface"))
    rows = memory.picks(kind, root=root)
    bold = boldness(brief)
    wild = select_wild_card(options, rows, bold)
    versions = [dict(row, wildCard=(i == wild)) for i, row in enumerate(options)]
    training, _ = _split(rows)
    if bold < 1 and validation(kind, root=root)["proven"]:
        model = _fit(json.dumps(training, sort_keys=True))
        # Higher boldness leaves a larger prefix in its original diverse order.
        start = round(bold * max(0, len(versions) - 1))
        for i in range(start + 1, len(versions)):
            j = i
            while j > start:
                verdict = _predict(versions[j], versions[j - 1], model)
                memory.remember_comparison(kind, versions[j], versions[j - 1], verdict, root=root)
                if verdict["better"] != "a":
                    break
                versions[j - 1], versions[j] = versions[j], versions[j - 1]
                j -= 1
    return versions
