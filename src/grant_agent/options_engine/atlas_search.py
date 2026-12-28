"""Search for the Idea Atlas when the semantic encoder is not available, and scouting for what exists.

``Lexicon`` is a small text model fitted on an atlas's own texts. It reuses Neyvia's tool-search word handling
(``tool_intent.terms``: stemming, synonyms, stop words), weighs rare words more (IDF), and adds a latent part
(truncated SVD of the TF-IDF matrix, numpy only) so two texts that share no word but live in the same
neighbourhood of the corpus still come out close. Measured by scripts/atlas_search_bench.py against
bench/atlas-search.json. It is still a word model: it declares itself as one and never claims to be MiniLM.

``scout`` looks for things an agent may not know exist: Neyvia tools (the existing intent ranker), feature
families (manuals), files in the workspace (the options engine's bounded corpus mining) and other atlases.
"""
from __future__ import annotations

import re
import unicodedata

import hashlib
import json
import math
from pathlib import Path

from ..tool_intent import terms

HASH_DIMS, LATENT_DIMS = 256, 48
IDENTITY = {"id": "atlas-lexicon", "version": 2, "hash": HASH_DIMS, "latent": LATENT_DIMS}


# Scripts written without spaces between words: Thai, Lao, Burmese, Khmer, Japanese kana and Chinese characters.
_UNSPACED = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]")


def _other_words(text):
    """The words ``terms`` cannot read, because it knows the letters a to z only. Where a script puts no spaces between
    words, every two letters next to each other count as one."""
    if text.isascii():
        return []
    text = unicodedata.normalize("NFKC", text).lower()
    found = []
    for word in "".join(char if unicodedata.category(char)[0] in "LMN" else " " for char in text).split():
        if word.isascii():
            continue
        found += [word[at:at + 2] for at in range(max(1, len(word) - 1))] if _UNSPACED.search(word) else [word]
    return found


def _words(text):
    text = str(text)
    words = terms(text.replace("-", " ").replace("_", " ").replace(".", " "))
    # A text of signs alone (an emoji) is one word, so that it has a place on the map like any other.
    return words + [a + "~" + b for a, b in zip(words, words[1:])] + _other_words(text) or text.lower().split()


def _slot(term):
    digest = hashlib.sha1(term.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "little") % HASH_DIMS, (1. if digest[4] & 1 else -1.)


class Lexicon:
    """Fitted on a list of texts; ``encode`` then turns any text into one unit vector."""

    def __init__(self, texts):
        import numpy as np
        self._np = np
        docs = [_words(t) for t in texts]
        frequency = {}
        for doc in docs:
            for term in set(doc):
                frequency[term] = frequency.get(term, 0) + 1
        count = max(1, len(docs))
        self.idf = {term: math.log((count + 1) / (seen + 1)) + 1 for term, seen in frequency.items()}
        self.unseen = math.log(count + 1) + 1
        self.vocab = {term: index for index, term in enumerate(sorted(t for t, seen in frequency.items() if seen >= 2 and "~" not in t))}
        self.rarity = {term: math.log((count + 1) / (seen + 1)) for term, seen in frequency.items()}  # 0 for words every text has
        self._weights = np.asarray([self.idf[term] for term in self.vocab]) if self.vocab else np.zeros(0)
        self.projection = None
        if len(docs) >= 12 and len(self.vocab) >= 12:
            matrix = np.vstack([self._bag(doc) for doc in docs])
            _, strength, vt = np.linalg.svd(matrix, full_matrices=False)
            keep = int(min(LATENT_DIMS, (strength > 1e-9).sum()))
            self.projection = vt[:keep].copy() if keep >= 4 else None  # a plain slice keeps the whole matrix in memory

    def _bag(self, doc):
        np = self._np
        row = np.zeros(len(self.vocab))
        for term in doc:
            index = self.vocab.get(term)
            if index is not None:
                row[index] += 1.
        nonzero = row > 0
        row[nonzero] = (1 + np.log(row[nonzero])) * self._weights[nonzero]
        norm = np.linalg.norm(row)
        return row / norm if norm else row

    def _one(self, text):
        np = self._np
        doc = _words(text)
        hashed = np.zeros(HASH_DIMS)
        for term in doc:
            index, sign = _slot(term)
            hashed[index] += sign * self.idf.get(term, self.unseen) * (.6 if "~" in term else 1.)
        norm = np.linalg.norm(hashed)
        hashed = hashed / norm if norm else hashed
        if self.projection is None:
            return hashed.tolist()
        latent = self.projection @ self._bag(doc)
        norm = np.linalg.norm(latent)
        latent = latent / norm if norm else latent
        vector = np.concatenate([hashed, .8 * latent])
        norm = np.linalg.norm(vector)
        return (vector / norm if norm else vector).tolist()

    def encode(self, texts):
        return [self._one(text) for text in texts]

    def top_terms(self, texts, limit=3):
        """The words that set these texts apart from the rest of the corpus (for naming a region of the map)."""
        import re
        from ..tool_intent import STOP, SYNONYMS, stem
        seen, surface = {}, {}
        for text in texts:
            found = set()
            for word in re.findall(r"[a-z0-9]+", str(text).lower()):
                if word in STOP or len(word) <= 2 or word.isdigit():
                    continue
                term = stem(SYNONYMS.get(word, word))
                found.add(term)
                forms = surface.setdefault(term, {})
                forms[word] = forms.get(word, 0) + 1
            for term in found:
                seen[term] = seen.get(term, 0) + 1
        # Common inside the group and rare in the whole corpus; a word every text has scores zero.
        scored = [((count / len(texts)) * self.rarity.get(term, 0.), term) for term, count in seen.items() if count > 1 or len(texts) == 1]
        # Shown to people, so each stem goes back to the word it was most often written as.
        return [max(surface[term], key=surface[term].get) for score, term in sorted(scored, reverse=True)[:limit] if score > 0]


def is_case_catalog(manual):
    """Generated catalogs of test cases (the C7e-* manuals: "Generated pure cases with strict family pass...") describe
    checks, not something a person or an agent can do. Forty-four of them crowded real feature families out of search
    and scout results."""
    return bool(re.match(r"^C\d+[a-z]?-", str(manual.get("id") or ""))) or str(manual.get("description") or "").startswith("Generated ")


def feature_texts(repo=None):
    """One searchable text per feature family: id, description, chapter titles, what its tools do, what its contracts claim."""
    repo = Path(repo or Path(__file__).resolve().parents[3])
    rows = []
    for manual in json.loads((repo / "config/neyvia_manuals.json").read_text(encoding="utf-8"))["manuals"]:
        if is_case_catalog(manual):
            continue
        parts = [manual["id"].replace("-", " "), str(manual.get("description") or "")]
        try:
            data = json.loads((repo / manual["path"]).read_text(encoding="utf-8-sig"))
            chapters = data.get("chapters") or {}
            parts += [str(ch.get("title") or name) for name, ch in chapters.items()]
            parts += [str(action.get("effect") or "")[:200] for ch in chapters.values() for action in list((ch.get("actions") or {}).values())[:6]]
            parts += [str(c.get("claim") or "")[:140] for c in ((data.get("proofs") or {}).get("contracts") or [])[:8]]
        except (OSError, ValueError):
            pass
        rows.append({"id": manual["id"], "description": str(manual.get("description") or ""), "source": manual.get("clSource") or manual["path"],
                     "text": ". ".join(part for part in parts if part)[:4000]})
    return rows


FUSION_K = 10.  # reciprocal-rank fusion constant, as in tool_intent


def _name_score(query_terms, name):
    """Does the query name the thing? Whole words, and word starts ("cad" names cadcraft, "note" names notes)."""
    parts = terms(name.replace("-", " ").replace("_", " "))
    score = 0.
    for word in query_terms:
        if len(word) < 3:
            continue
        for part in parts:
            if word == part:
                score += 1.
            elif len(word) >= 3 and (part.startswith(word) or word.startswith(part)) and min(len(word), len(part)) >= 3:
                score += .6
    return score


def rank_texts(query, rows, limit=5):
    """Rank rows ({title, short, text}) for a query by fusing three views: the name, the short text, the long text.

    Each view votes with its rank (reciprocal-rank fusion), so one view shouting cannot drown the others: a long
    text full of loosely related words no longer buries the thing whose name is the query.
    """
    if not rows:
        return []
    shorts = [row["title"].replace("-", " ") + ". " + row.get("short", "") for row in rows]
    longs = [row.get("text") or short for row, short in zip(rows, shorts)]
    short_scores = _similar(Lexicon(shorts + [query]), query, shorts)
    long_scores = _similar(Lexicon(longs + [query]), query, longs)
    query_terms = terms(query)
    name_scores = [_name_score(query_terms, row["title"]) for row in rows]
    fused = [0.] * len(rows)
    for scores, weight in ((short_scores, 1.), (long_scores, .8), (name_scores, 1.)):
        order = sorted(range(len(rows)), key=lambda i: -scores[i])
        for position, index in enumerate(order):
            if scores[index] > 0:
                fused[index] += weight / (FUSION_K + position + 1)
    order = sorted(range(len(rows)), key=lambda i: -fused[i])[:limit]
    top = fused[order[0]] or 1.
    return [{**rows[i], "closeness": round(fused[i] / top, 3)} for i in order if fused[i] > 0]


def _similar(lexicon, query, texts):
    vectors = lexicon.encode([query] + texts)
    head = vectors[0]
    return [sum(a * b for a, b in zip(head, v)) for v in vectors[1:]]


def scout(root, query, *, workspace=None, have=(), limit=5):
    """Things related to ``query`` that exist around the agent, by source. ``have`` are titles already in the atlas.

    Nothing is added to any atlas here: the agent reads the finds, checks the ones that matter and adds those
    with a proven level it can justify.
    """
    root = Path(root)
    query = str(query or "").strip()
    if not query:
        raise ValueError("Say what to look for")
    limit = max(1, min(int(limit or 4), 10))
    known = {str(title).lower() for title in have}
    found, notes = {}, []
    # 1. Tools this harness already has (Neyvia's own intent ranker: names, aliases, rare words, meaning when on).
    try:
        from ..native_tools import NativeToolRegistry
        from ..tool_intent import rank
        rows = NativeToolRegistry(root).list_tools(include_schemas=False)
        found["tools"] = [{"title": row["name"], "text": " ".join(str(row.get("description") or "").split())[:140],
                           "source": "Neyvia tool registry"} for row in rank(rows, query, limit)]
    except Exception as exc:  # noqa: BLE001 - one source failing must not hide the others
        notes.append("tools: " + str(exc)[:160])
    # 2. Feature families (manuals) by description.
    try:
        manuals = [{"title": m["id"], "short": m["description"], "text": m["text"], "source": m["source"]} for m in feature_texts()]
        found["featureFamilies"] = [{"title": m["title"], "text": m["short"][:140], "source": m["source"], "closeness": m["closeness"]}
                                    for m in rank_texts(query, manuals, limit)]
    except Exception as exc:  # noqa: BLE001
        notes.append("feature families: " + str(exc)[:160])
    # 3. Files in the workspace the chat works in (bounded text mining from the options engine).
    try:
        from .corpus import collect
        rows, _ = collect({"text": query, "goal": query}, root=Path(workspace or root), limit=40)
        if rows:
            texts = [row["text"] for row in rows]
            scores = _similar(Lexicon(texts + [query]), query, texts)
            seen, finds = set(), []
            for score, row in sorted(zip(scores, rows), key=lambda pair: -pair[0]):
                source = str(row["source"])
                if source in seen or score <= .05:
                    continue
                seen.add(source)
                try:
                    source = str(Path(source).resolve().relative_to(Path(workspace or root).resolve()))
                except ValueError:
                    pass
                finds.append({"title": Path(source).name, "text": " ".join(row["text"].split())[:140], "source": source, "closeness": round(score, 3)})
                if len(finds) >= limit:
                    break
            found["workspaceFiles"] = finds
    except Exception as exc:  # noqa: BLE001
        notes.append("workspace files: " + str(exc)[:160])
    # 4. Other atlases on this PC: what was already mapped for another question.
    try:
        from . import atlas_open
        rows = []
        for other in atlas_open.list_atlases(root):
            record = atlas_open._load(root, other["id"])
            rows += [{"title": i["title"], "text": i["text"], "source": "atlas: " + record["title"]} for i in record["items"] if i["kind"] == "existing"]
            rows += [{"title": i["title"], "text": i["text"], "source": "idea (" + i["status"] + ") in atlas: " + record["title"]} for i in record["ideas"]]
            # What was already decided for another question: so a choice made once is found again, not made blind twice.
            rows += [{"title": d["question"], "text": "Decided: " + d["pick"] + ". " + d["why"], "source": "decision in atlas: " + record["title"]}
                     for d in (record.get("brief") or {}).get("decisions", [])]
        if rows:
            texts = [row["title"] + ". " + row["text"] for row in rows]
            scores = _similar(Lexicon(texts + [query]), query, texts)
            best = sorted(zip(scores, rows), key=lambda pair: -pair[0])[:limit]
            found["otherAtlases"] = [{"title": row["title"], "text": row["text"][:140], "source": row["source"], "closeness": round(score, 3)}
                                     for score, row in best if score > .08]
    except Exception as exc:  # noqa: BLE001
        notes.append("other atlases: " + str(exc)[:160])
    for rows in found.values():
        for row in rows:
            row["alreadyInAtlas"] = row["title"].lower() in known
    return {"query": query, "found": found, "couldNotSearch": notes,
            "then": "Read what matters, then atlas.add the real ones as existing things with a proven level and a source. A find is a lead, not a fact."}


def bench(repo=None):
    """Plain sentences -> the feature families that should come back (bench/atlas-search.json; even rows held out)."""
    from .atlas import word_hash
    repo = Path(repo or Path(__file__).resolve().parents[3])
    features = feature_texts(repo)
    ids = [row["id"] for row in features]
    short = [row["id"] + ". " + row["description"] for row in features]
    cases = json.loads((repo / "bench/atlas-search.json").read_text(encoding="utf-8"))["cases"]

    def summary(part):
        return {"n": len(part), "top1": round(sum(r["rank"] == 1 for r in part) / len(part), 3),
                "top5": round(sum(r["rank"] <= 5 for r in part) / len(part), 3),
                "meanReciprocalRank": round(sum(1 / r["rank"] for r in part) / len(part), 3)}

    def measured(order_for):
        rows = []
        for query, wanted in cases:
            order = order_for(query)
            rows.append({"query": query, "rank": next((n + 1 for n, name in enumerate(order) if name in wanted), len(ids)), "top": order[:3]})
        return {"all": summary(rows), "heldOut": summary(rows[1::2]), "misses": [r for r in rows if r["rank"] > 5]}

    def by_vectors(encode, corpus):
        docs = encode(corpus)
        def order_for(query):
            head = encode([query])[0]
            return [ids[i] for i in sorted(range(len(ids)), key=lambda i: -sum(a * b for a, b in zip(head, docs[i])))]
        return order_for

    rows = [{"title": row["id"], "short": row["description"], "text": row["text"]} for row in features]
    report = {"schema": "neyvia.atlas-search-result.v1", "cases": len(cases), "featureFamilies": len(ids), "encoders": {
        "wordHash": measured(by_vectors(word_hash, short)),
        "lexicon": measured(by_vectors(Lexicon(short).encode, short)),
        "fused": measured(lambda query: [row["title"] for row in rank_texts(query, rows, limit=len(rows))])}}
    report["heldOutTop5"] = {name: row["heldOut"]["top5"] for name, row in report["encoders"].items()}
    report["heldOutTop5Gain"] = round(report["heldOutTop5"]["fused"] - report["heldOutTop5"]["wordHash"], 3)
    return report


# What an agent can do here, in plain words, by tool family. Counted from the live registry, so a family that is
# not installed is not claimed. Agents undersell themselves when they only remember the tools listed up front.
ABILITIES = (
    ("Browse the web and act on pages", ("browser", "web")),
    ("See and control the computer screen and its apps", ("cua", "perception", "nativeapp", "host", "view")),
    ("Make and edit images and game art", ("image", "gameart", "design")),
    ("Make and edit video, motion, scenes and sound", ("video", "motion", "scene", "voice", "dictation")),
    ("Write and edit documents, PDFs, notes and files", ("documents", "pdf", "notes", "files", "workspace", "artifact", "comments")),
    ("Build games, apps and phone screens, with a live preview", ("gamedev", "forge", "app_sdk", "mobile", "preview", "scroll")),
    ("Start and steer other agents, in parallel, in the cloud or overnight", ("agents", "parallel", "nightshift", "taskloop", "autopilot", "workflow", "mission", "conductor", "cloud", "session")),
    ("Remember and recall across chats", ("memory", "semantic", "experience", "context")),
    ("Check work with LAYA, the local judge on this PC (glance at a screen, judge, layout check), and with proofs", ("laya", "verify", "quality", "judge")),
    ("Improve something by measured experiments", ("evolver", "rsi", "lab", "efficiency")),
    ("Map options and test ideas (this Idea Atlas), plans and briefs", ("atlas", "intelligence", "options")),
    ("Schedule, time and get someone's attention", ("schedule", "timer", "attention", "notify")),
    ("Reach other devices and the NAS", ("devices", "remote", "nas")),
)


def capabilities(root):
    """A short, counted answer to "what can I do here?" for an agent about to say it cannot."""
    from ..native_tools import NativeToolRegistry
    rows = NativeToolRegistry(Path(root)).list_tools(include_schemas=False)
    families = {}
    for row in rows:
        families.setdefault(str(row["name"]).removeprefix("neyvia.").split(".")[0], []).append(str(row["name"]))
    can = []
    for label, names in ABILITIES:
        tools = sorted((tool for name in names for tool in families.get(name, [])), key=lambda tool: (not tool.startswith("neyvia."), tool))
        if tools:
            can.append({"youCan": label, "tools": len(tools), "forExample": tools[:2]})
    return {"tools": len(rows), "youCan": can,
            "then": "Before telling anyone you cannot do something, call atlas.scout with a query for it. Schemas load with tools_describe."}
