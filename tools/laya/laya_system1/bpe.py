"""Read the frozen tokenizer.json with whichever engine this Python already has.

The trained files ship a Hugging Face ``tokenizer.json`` (byte-level BPE). The ``tokenizers`` package
reads it directly, but Neyvia's own Python does not include that package; it does include ``tiktoken``.
Both give the same token ids (tests/test_laya_bpe.py), so LAYA needs no extra install.
"""
from __future__ import annotations

import json
import re
import unicodedata
from types import SimpleNamespace

# The GPT-2 split that the "ByteLevel" pre-tokenizer applies.
SPLIT = r"""'s|'t|'re|'ve|'m|'ll|'d| ?\p{L}+| ?\p{N}+| ?[^\s\p{L}\p{N}]+|\s+(?!\S)|\s+"""

# What Unicode calls white space. Python's strip() also takes the control characters 1C to 1F, the original does not.
WHITE = "\t\n\x0b\x0c\r \x85\xa0\u1680\u2028\u2029\u202f\u205f\u3000" + "".join(map(chr, range(0x2000, 0x200B)))


def _byte_alphabet():
    """Hugging Face writes each byte as one printable character; this is the reverse table."""
    printable = [*range(33, 127), *range(161, 173), *range(174, 256)]
    table = {chr(byte): byte for byte in printable}
    extra = 0
    for byte in range(256):
        if byte not in printable:
            table[chr(256 + extra)] = byte
            extra += 1
    return table


class TiktokenBPE:
    def __init__(self, path):
        import tiktoken
        with open(path, encoding="utf-8") as handle:
            spec = json.load(handle)
        model = spec["model"]
        pre = spec.get("pre_tokenizer") or {}
        if (model.get("type") != "BPE" or pre.get("type") != "ByteLevel" or pre.get("add_prefix_space")
                or (spec.get("normalizer") or {"type": "NFC"}).get("type") != "NFC"):
            raise ValueError("Unsupported tokenizer.json; install the tokenizers package to read it")
        self.nfc = spec.get("normalizer") is not None
        table, vocab = _byte_alphabet(), model["vocab"]

        def raw(token):
            return bytes(table[char] for char in token)
        merges = [tuple(merge.split(" ")) if isinstance(merge, str) else tuple(merge) for merge in model["merges"]]
        self.ids, ranks = [], {}
        for token in [*table, *(left + right for left, right in merges)]:
            value = raw(token)
            if token in vocab and value not in ranks:
                ranks[value] = len(self.ids)
                self.ids.append(vocab[token])
        self.engine = tiktoken.Encoding("laya", pat_str=SPLIT, mergeable_ranks=ranks, special_tokens={})
        rows = spec.get("added_tokens", [])
        if any(row.get("single_word") or row.get("rstrip") for row in rows):
            raise ValueError("Unsupported added token; install the tokenizers package to read it")
        self.added = {row["content"]: row["id"] for row in rows}
        # These swallow the spaces in front of them ([MASK] is the only one in the shipped file).
        self.lstrip = {row["content"] for row in rows if row.get("lstrip")}
        # Some are looked for in the text as written, the others afterwards in the normalized pieces between them.
        self.written, self.normalized = (self._finder([row["content"] for row in rows if bool(row.get(
            "normalized", not row.get("special"))) is kind]) for kind in (False, True))

    @staticmethod
    def _finder(texts):
        """A longer added token wins over a shorter one that starts at the same place."""
        return re.compile("|".join(map(re.escape, sorted(texts, key=len, reverse=True)))) if texts else None

    def encode(self, text, add_special_tokens=False):
        if add_special_tokens:
            raise ValueError("LAYA encodes text without special tokens")
        ids = []
        for piece, token in self._split(text, self.written):
            if token is not None:
                ids.append(token)
                continue
            for part, token in self._split(unicodedata.normalize("NFC", piece) if self.nfc else piece, self.normalized):
                ids.extend(self._plain(part) if token is None else [token])
        return SimpleNamespace(ids=ids)

    def _split(self, text, pattern):
        """The text between the added tokens, and the tokens."""
        position = 0
        for match in pattern.finditer(text) if pattern else ():
            before = text[position:match.start()]
            yield before.rstrip(WHITE) if match.group() in self.lstrip else before, None
            yield "", self.added[match.group()]
            position = match.end()
        yield text[position:], None

    def _plain(self, text):
        return [self.ids[rank] for rank in self.engine.encode_ordinary(text)] if text else []


def load_tokenizer(path):
    try:
        from tokenizers import Tokenizer
    except ImportError:
        return TiktokenBPE(path)
    return Tokenizer.from_file(str(path))
