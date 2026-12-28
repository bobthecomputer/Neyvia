"""Cosine kNN, labelled duplicate calibration and density-valley gap targets."""
from __future__ import annotations

import math
import json
from pathlib import Path
from itertools import combinations


def cosine(a, b):
    if not a or len(a) != len(b) or any(not math.isfinite(x) for x in [*a, *b]):
        raise ValueError("Embedding dimensions/values differ")
    norm = math.sqrt(sum(x*x for x in a) * sum(x*x for x in b))
    if not norm:
        raise ValueError("Zero embedding has no cosine")
    return max(-1., min(1., sum(x*y for x, y in zip(a, b)) / norm))


def unit(vector):
    norm = math.sqrt(sum(x*x for x in vector))
    if not norm:
        raise ValueError("Zero gap centroid")
    return [float(x / norm) for x in vector]


def nearest(vector, vectors, k=5):
    return sorted(({"index": i, "distance": 1-cosine(vector, other)}
                   for i, other in enumerate(vectors)), key=lambda r: r["distance"])[:k]


def novelty(vector, vectors, k=5):
    rows = nearest(vector, vectors, k)
    return {"distance": sum(r["distance"] for r in rows)/len(rows) if rows else None,
            "nearest": rows, "k": len(rows)}


def pairwise(vectors):
    values = [1-cosine(a, b) for a, b in combinations(vectors, 2)]
    return {"mean": sum(values)/len(values) if values else None,
            "min": min(values) if values else None, "distances": values}


CALIBRATION_PROTOCOL = "length-matched-family-heldout-v3"


def calibration_data(domain="encoder-pairs"):
    path = Path(__file__).with_name("calibration")/(domain+".json")
    return json.loads(path.read_text(encoding="utf-8"))


def auc(same, different):
    import numpy as np
    a, b = np.asarray(same)[:, None], np.asarray(different)[None, :]
    return float(((a > b) + .5*(a == b)).mean())


def separation(embed, data=None, bootstrap_n=2000):
    """Group-disjoint threshold fit; family-block bootstrap, never pair IID CI."""
    import numpy as np
    families = (data or calibration_data())["families"]
    texts = [text for row in families for text in row["texts"]]
    vectors = embed(texts)
    pairs = []
    for split in ("train", "holdout"):
        indices = [i for i, row in enumerate(families) if row["split"] == split]
        for pos, i in enumerate(indices):
            j = indices[(pos+1) % len(indices)]
            for a, b in combinations(range(3), 2):
                for same, left, right in [(True, i*3+a, i*3+b), (False, i*3+a, j*3+b)]:
                    pairs.append({"left": left, "right": right, "same": same, "split": split,
                                  "group": families[i]["id"], "rightGroup":families[i if same else j]["id"],
                                  "similarity": cosine(vectors[left], vectors[right])})
    values = lambda split, same: [p["similarity"] for p in pairs if p["split"] == split and p["same"] == same]
    train_same, train_diff = values("train", True), values("train", False)
    same, different = values("holdout", True), values("holdout", False)
    points = sorted(set(train_same+train_diff))
    thresholds = [points[0]-1e-6, *[(a+b)/2 for a,b in zip(points,points[1:])], points[-1]+1e-6]
    accuracy = lambda t,s,d: (sum(x >= t for x in s)/len(s)+sum(x < t for x in d)/len(d))/2
    threshold = max(thresholds, key=lambda t: (accuracy(t,train_same,train_diff),t))
    groups = sorted({p["group"] for p in pairs if p["split"] == "holdout"})
    heldout = [p for p in pairs if p["split"] == "holdout"]
    rng, bootstrap = np.random.default_rng(1503), []
    while len(bootstrap)<bootstrap_n:
        counts = dict(zip(groups,np.bincount(rng.integers(0,len(groups),len(groups)),minlength=len(groups))))
        weights = [int(counts[p["group"]]*(1 if p["same"] else counts[p["rightGroup"]])) for p in heldout]
        s = [p["similarity"] for p,w in zip(heldout,weights) if p["same"] for _ in range(w)]
        d = [p["similarity"] for p,w in zip(heldout,weights) if not p["same"] for _ in range(w)]
        if s and d: bootstrap.append(auc(s,d))
    return {"auc": auc(same,different), "auc95CI": np.percentile(bootstrap,[2.5,97.5]).tolist(),
            "bootstrapAuc": bootstrap, "bootstrapMethod": "2000 seeded heldout family resamples; same pairs weighted by family count, cross-family pairs by product of endpoint counts; paired seed across encoders",
            "margin": sum(same)/len(same)-sum(different)/len(different),
            "sameSimilarities": same, "differentSimilarities": different,
            "duplicateThreshold": threshold, "calibrationBalancedAccuracy": accuracy(threshold,train_same,train_diff),
            "holdoutBalancedAccuracy": accuracy(threshold,same,different), "pairs": len(pairs),
            "calibrationPairs": len(train_same)+len(train_diff), "holdoutPairs": len(same)+len(different),
            "labelledTexts": texts, "embeddings": vectors, "labelledPairs": pairs, "protocol": CALIBRATION_PROTOCOL}


def representation_noise(measured):
    """Train-only natural text dispersion; holdout is never used for radius fit."""
    import numpy as np
    groups = {}
    for pair in measured["labelledPairs"]:
        if pair["split"] == "train" and pair["same"]:
            groups.setdefault(pair["group"],set()).update([pair["left"],pair["right"]])
    distances = []
    for indices in groups.values():
        vectors = [measured["embeddings"][i] for i in sorted(indices)]
        center = unit([sum(values)/len(vectors) for values in zip(*vectors)])
        distances.extend(1-cosine(v,center) for v in vectors)
    return {"radius":float(np.quantile(distances,.9)),"quantile":.9,"trainDistances":distances,
            "method":"90th percentile train within-mechanism text-to-centroid distance; capped below nearest observed reference"}


def gaps(vectors, items=(), max_gaps=5, neighbours=4, noise_calibration=None):
    """Dense kNN neighbourhood centroids; low-density spherical midpoints.

    No fitted clustering package: each point seeds a kNN neighbourhood, dense
    seeds are greedily separated, and a midpoint must be sparser than BOTH ends.
    Radii come from observed within-neighbourhood distances, not a fixed cutoff.
    """
    if len(vectors) < 6:
        return []
    if type(neighbours) is not int or neighbours<1:
        raise ValueError("Positive neighbourhood size required")
    k = min(neighbours, len(vectors)-1)
    neighbourhoods = []
    for i, vector in enumerate(vectors):
        near = [r for r in nearest(vector, vectors, k+1) if r["index"] != i][:k]
        centroid = unit([sum(vectors[j][d] for j in [i, *[r["index"] for r in near]])/(k+1)
                         for d in range(len(vector))])
        # Compare densities at like query locations. Point-to-neighbour spread
        # overstates centroid density and can erase every genuine valley.
        radius = novelty(centroid,vectors,k)["distance"]
        neighbourhoods.append({"index": i, "radius": radius, "centroid": centroid})
    seeds = []
    for row in sorted(neighbourhoods, key=lambda r: r["radius"]):
        if all(1-cosine(row["centroid"], s["centroid"]) > row["radius"]+s["radius"] for s in seeds):
            seeds.append(row)
    result = []
    for left, right in combinations(seeds, 2):
        center = unit([a+b for a, b in zip(left["centroid"], right["centroid"])])
        local = novelty(center, vectors, k)["distance"]
        if local <= max(left["radius"], right["radius"]):
            continue
        original_radius = min(1-cosine(center, left["centroid"]), 1-cosine(center, right["centroid"])) / 2
        clearance = nearest(center,vectors,1)[0]["distance"]
        radius = min(max(original_radius,noise_calibration["radius"]),.9*clearance) if noise_calibration else original_radius
        result.append({"center": center, "radius": radius, "localKnnDistance": local,
                       "originalHalfSpacingRadius":original_radius,"nearestObservedDistance":clearance,
                       "radiusCalibration":noise_calibration,
                       "endpointDensities": [left["radius"], right["radius"]],
                       "anchors": [items[i] if items else {"index": i} for i in [nearest(left["centroid"],vectors,1)[0]["index"], nearest(right["centroid"],vectors,1)[0]["index"]]],
                       "anchorEmbeddings": [left["centroid"],right["centroid"]],
                       "anchorNeighbourhoods": [[items[r["index"]] if items else {"index":r["index"]} for r in nearest(seed["centroid"],vectors,k+1)] for seed in [left,right]],
                       "neighbours": k,
                       "method": "spherical midpoint between separated dense kNN centroids; same-k density at centroids and midpoint; optional train text-noise radius capped at .9 of nearest observed point distance"})
    return sorted(result, key=lambda r: -r["localKnnDistance"])[:max_gaps]


def gap_check(vector, gap):
    distance = 1-cosine(vector, gap["center"])
    return {"hit": distance <= gap["radius"], "distance": distance, "radius": gap["radius"]}
