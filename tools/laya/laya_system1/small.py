"""LAYA's small CPU model: 48,257 trained numbers on top of a frozen word table. No torch, no download, no GPU.

A folder with these files is a model:

    model.json       name, settings, checksums, training record and licences
    embedding.npy    50,368 token vectors of 64 numbers (a fixed random projection of the LAYA encoder's table)
    head.npz         the trained part
    tokenizer.json   the ModernBERT tokenizer

The older project layout (``evidence/r5/candidates.json`` plus ``manifest.json``) is read too. Only data is taken from
either folder; the code that runs is always this file, so an update of Neyvia reaches everyone.
"""
from __future__ import annotations

import json
import re
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

from .bpe import load_tokenizer
from .contracts import labels, native_answer
from .files import NEEDED, describe, file_sha256, verify

KINDS = ("choice", "score", "noul")
STOP = set("a an the of to for is are was were and or in on with by it this that be as at from".split())
TEXT_LIMIT = 8192  # characters of one instruction or option; a longer one keeps its beginning and its end


def words(text):
    return {word for word in re.findall(r"[a-z0-9]+", str(text).lower()) if word not in STOP}


def chunks(state):
    """The state as short lines: one per field of an object, one per sentence of a text."""
    if isinstance(state, dict):
        lines = []

        def visit(value, path):
            if isinstance(value, dict):
                for key, child in value.items():
                    visit(child, path + [str(key)])
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    visit(child, path + [str(index)])
            else:
                lines.append(".".join(path) + ": " + str(value))
        visit(state, [])
        return lines or ["{}"]
    parts = re.split(r"\n+|(?<=[.!?])\s+", str(state))
    return [part[i:i + 512] for part in parts for i in range(0, len(part), 512) if part[i:i + 512].strip()] or [""]


def option_texts(question):
    keys = labels(question)
    if question["type"] == "noul":
        return keys, ["false no not satisfied", "true yes satisfied"]
    if question["type"] == "choice":
        return keys, [key.replace("_", " ") + " " + str(question["criteria"][key]) for key in keys]
    return keys, [str(text) for text in question["criteria"]]


def unit(vector):
    return vector / np.maximum(np.linalg.norm(vector, axis=-1, keepdims=True), 1e-6)


def softmax(values):
    values = np.exp(values - np.max(values, axis=-1, keepdims=True))
    return values / values.sum(axis=-1, keepdims=True)


class SmallModel:
    def __init__(self, directory, name=None):
        folder, self.name, settings, checksums, manifest = describe(directory, name)
        verify(folder, checksums)
        self.mix = float(settings["lexical_mix"])
        self.margin = float(settings["early_exit_margin"])
        self.chunk_cap = int(settings["chunk_cap"])
        self.tokenizer = load_tokenizer(folder / "tokenizer.json")
        self.embedding = np.load(folder / "embedding.npy", mmap_mode="r")
        with np.load(folder / "head.npz") as archive:
            self.weights = {key: value for key, value in archive.items()}
        self.texts = OrderedDict()
        # What the answers depend on. No folder path: moving the files does not make another model.
        self.identity = {"model": "laya/small", "name": self.name, "device": "cpu", "weights_frozen": True,
                         "settings": {"lexical_mix": self.mix, "early_exit_margin": self.margin, "chunk_cap": self.chunk_cap},
                         "artifact_sha256": {key: checksums[key] for key in NEEDED},
                         "manifest_sha256": file_sha256(manifest), "confidence_kind": "distilled_not_calibrated"}

    def encode(self, text):
        if len(text) > TEXT_LIMIT:
            text = text[:TEXT_LIMIT // 2] + " " + text[-TEXT_LIMIT // 2:]
        if text in self.texts:
            self.texts.move_to_end(text)
            return self.texts[text]
        ids = self.tokenizer.encode(text, add_special_tokens=False).ids or [0]
        value = unit(np.mean(self.embedding[ids], axis=0, dtype=np.float32)).astype(np.float32)
        self.texts[text] = value
        if len(self.texts) > 512:
            self.texts.popitem(last=False)
        return value

    def features(self, state, question):
        texts = chunks(state)
        cut = max(0, len(texts) - self.chunk_cap)
        if cut:
            texts = texts[:self.chunk_cap // 2] + texts[-(self.chunk_cap - self.chunk_cap // 2):]
        lines = np.stack([self.encode(text) for text in texts])
        whole = unit(lines.mean(axis=0)).astype(np.float32)
        keys, descriptions = option_texts(question)
        asked = self.encode(question["instructions"])
        options = np.stack([self.encode(text) for text in descriptions])
        cut += sum(len(text) > TEXT_LIMIT for text in [question["instructions"], *descriptions, *texts])
        line_words, asked_words = [words(text) for text in texts], words(question["instructions"])
        option_words = [words(text) for text in descriptions]
        overlap = np.asarray([[len(line & wanted) / max(1, len(wanted)) for line in line_words]
                              for wanted in option_words], dtype=np.float32)
        semantic = unit(options + asked[None, :]) @ lines.T
        lexical = 2 * overlap.max(axis=1) + semantic.max(axis=1) + options @ whole
        attention = softmax(4 * semantic + 2 * overlap)
        evidence = attention @ lines
        everything, extra = " ".join(texts).lower(), []
        for index, (wanted, description) in enumerate(zip(option_words, descriptions)):
            best = line_words[int(np.argmax(semantic[index] + overlap[index]))]
            numbers = {word for word in wanted if word.isdigit()}
            extra.append([overlap[index].max(), semantic[index].max(), float(options[index] @ whole), float(asked @ whole),
                          len(best & asked_words) / max(1, len(asked_words)), len(numbers & best) / max(1, len(numbers)),
                          float(description.lower() in everything), float(bool(best & {"no", "not", "never", "without"})),
                          index / max(1, len(keys) - 1) if question["type"] == "score" else 0.0,
                          len(texts) / 256.0, len(wanted) / 64.0, float(question["type"] == "noul" and index == 1)])
        kind = np.tile(np.eye(3, dtype=np.float32)[KINDS.index(question["type"])], (len(keys), 1))
        base = np.concatenate([np.tile(asked, (len(keys), 1)), options, evidence, evidence * options,
                               np.abs(evidence - options), asked[None, :] * options,
                               np.asarray(extra, dtype=np.float32), kind], axis=1)
        return keys, base, whole, lexical.astype(np.float32), cut

    def head(self, base, whole):
        weights = self.weights
        latent = np.tanh(whole @ weights["sw"].T + weights["sb"])
        x = np.concatenate([base, np.tile(latent, (len(base), 1))], axis=1).astype(np.float32)
        for layer in ("1", "2", "3"):
            x = x @ weights["w" + layer].T + weights["b" + layer]
            if layer != "3":
                x = np.maximum(x, 0)
        return x.reshape(-1)

    def predict(self, state, questions):
        started = time.perf_counter()
        answers, total_cut = {}, 0
        # Apple's matrix library raises spurious divide/overflow flags on finite inputs; results are checked below.
        with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
            for qid, question in questions.items():
                observed = {key: state.get(key) for key in question["view"]} \
                    if question.get("view") and isinstance(state, dict) else state
                keys, base, whole, lexical, cut = self.features(observed, question)
                probabilities = softmax(lexical)
                ordered = np.sort(probabilities)
                if self.mix < 1 and ordered[-1] - ordered[-2] < self.margin:
                    probabilities = self.mix * probabilities + (1 - self.mix) * softmax(self.head(base, whole))
                if not np.isfinite(probabilities).all():
                    raise ValueError("The LAYA model produced a value that is not a number")
                values = dict(zip(keys, map(float, probabilities)))
                total_cut += cut
                answers[qid] = {**native_answer(question, values), "confidence": max(values.values()),
                                "confidence_kind": "distilled_not_calibrated", "calibrated": False, "cut": cut}
        return {"model": self.identity["model"], "answers": answers, "usage": {"input_tokens": 0, "output_tokens": 0},
                "runtime": {"total_ms": (time.perf_counter() - started) * 1000, "cut": total_cut, "execution": "cpu"}}
