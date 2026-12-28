"""Frozen embedding design checker: corpus novelty AND written-reference fit.

Calibrations belong to host context, never to option.artifact. Image comparison
uses Neyvia's local CLIP only for supplied image/reference pairs. Text fit is a
semantic relevance proxy, not a claim of aesthetic or gameplay quality.
"""
from __future__ import annotations

from ..novelty import calibration_data, cosine, novelty, nearest

FEATURE_AXES = ("interaction", "resource")


def features(vector, reference_vector, corpus, calibration, *, exclude=None):
    references = list(corpus.get("baselineEmbeddings", []))
    references += [v for i,v in enumerate(calibration.get("clicheEmbeddings", [])) if i != exclude]
    close = nearest(vector,references,1)
    measured = novelty(vector,corpus.get("embeddings", []) or corpus.get("baselineEmbeddings", []))
    return {"novelty": measured["distance"], "fit": cosine(vector,reference_vector),
            "cliche": close[0]["distance"] if close else None}


def calibrate(embed, corpus, *, domain=None, reference=None):
    """Fit all floors on train only; evaluate untouched labelled holdout once.

    Nearest cliché distance catches a single close paraphrase, which mean-k
    distance can conceal. Training clichés use leave-one-out prototypes.
    """
    import numpy as np
    from itertools import product
    unlabelled = {"unavailable": "No labelled calibration for this domain; put one in options_engine/calibration and name it in calibrationDomain"}
    if not domain:
        return unlabelled
    try:
        data = calibration_data(domain)
    except FileNotFoundError:
        return unlabelled
    if "samples" not in data:
        return unlabelled
    if reference and reference != data["reference"]:
        return {"unavailable": "Per-domain reference differs; supply independently labelled calibration for this brief"}
    rows = data["samples"]
    vectors = embed([r["text"] for r in rows])
    reference_vector = embed([data["reference"]])[0]
    indices = [i for i,r in enumerate(rows) if r["split"] == "train" and r["label"] == "cliche"]
    result = {"domain":domain,"reference":data["reference"],"encoder":embed.identity,
              "clicheTexts":[rows[i]["text"] for i in indices],"clicheEmbeddings":[vectors[i] for i in indices]}
    measured = [features(v,reference_vector,corpus,result,exclude=indices.index(i) if i in indices else None) for i,v in enumerate(vectors)]
    train = [i for i,r in enumerate(rows) if r["split"] == "train"]
    axes = ("fit","cliche","novelty")
    matrix = np.asarray([[measured[i][key] if measured[i][key] is not None else 0 for key in axes] for i in train])
    labels = np.asarray([rows[i]["label"] for i in train])
    thresholds = [np.unique(np.r_[0, np.quantile(matrix[:,a],np.linspace(0,1,25))]) for a in range(3)]
    best = None
    for floors in product(*thresholds):
        passed = (matrix >= floors).all(1)
        recalls = [float((passed[labels=="good"]).mean()),float((~passed[labels=="cliche"]).mean()),float((~passed[labels=="off-brief"]).mean())]
        utility = (sum(recalls)/3, min(recalls), sum(floors))
        if best is None or utility > best[0]: best=(utility,floors)
    result.update(dict(zip(("fitFloor","clicheFloor","noveltyFloor"),map(float,best[1]))))
    def summary(split):
        selected=[i for i,r in enumerate(rows) if r["split"]==split]
        predictions=[all(measured[i][key] is not None and measured[i][key]>=result[key+"Floor"] for key in axes) for i in selected]
        tp=sum(p and rows[i]["label"]=="good" for i,p in zip(selected,predictions))
        fp=sum(p and rows[i]["label"]!="good" for i,p in zip(selected,predictions))
        positives=sum(rows[i]["label"]=="good" for i in selected)
        recalls={label:sum(p==(label=="good") for i,p in zip(selected,predictions) if rows[i]["label"]==label)/sum(rows[i]["label"]==label for i in selected) for label in ("good","cliche","off-brief")}
        return {"n":len(selected),"precision":tp/(tp+fp) if tp+fp else 0.,"recall":tp/positives,
                "classRecall":recalls,"balancedAccuracy":(recalls["good"]+(recalls["cliche"]+recalls["off-brief"])/2)/2,
                "macroClassRecall":sum(recalls.values())/3,
                "predictions":[{"id":rows[i]["id"],"label":rows[i]["label"],"passed":bool(p),"scores":measured[i]} for i,p in zip(selected,predictions)]}
    result.update(train=summary("train"),holdout=summary("holdout"),labelledSamples=rows,embeddings=vectors,
                  method="train-only three-floor grid, macro class recall, leave-one-out train cliché prototypes; heldout never fitted",
                  limitations="Model labels and semantic proxy; no human originality or gameplay validation")
    return result


def judge(option: dict, context: dict) -> dict:
    """Measure novelty and fit for ranking; style floors never reject a draft."""
    from ...creative_guard import findings as classify_findings, blocks
    vector = context.get('embedding')
    embed = context.get('embed')
    if vector is None and embed:
        vector = embed([option.get('text', '')])[0]
    reference = context.get('referenceEmbedding')
    calibration = context.get('designCalibration') or {}
    corpus = context.get('corpus') or {}
    scores = features(vector, reference, corpus, calibration) if vector is not None and reference is not None else {}
    observations = list(option.get('findings') or [])
    observations += list(context.get('findings') or [])
    for name, value in scores.items():
        floor = calibration.get(name + 'Floor')
        if value is not None and floor is not None and value < floor:
            observations.append({'check': {'fit': 'reference-fit'}.get(name, name), 'kind': 'unusual',
                                 'value': value, 'limit': floor, 'where': option.get('id', '')})
    observations = classify_findings(observations, (context.get('onPurpose') or []))
    return {'scores': {k: float(v or 0.) for k, v in scores.items()} or {'unmeasured': 0.},
            'kind': 'unusual', 'findings': observations,
            'passed': not any(blocks(f) for f in observations),
            'evidence': ['Measured semantic distances are advisory; taste never removes an option.',
                         'Measured vector available: ' + str(vector is not None),
                         'Reference vector available: ' + str(reference is not None)]}
