"""Bounded JSON reduction for rollout lines containing inline screenshots.

Keep JSON structure and ordinary text, counting image strings without retaining
their bytes. State survives an incomplete line; no open file or base64 payload
needs to survive between polls.
"""
import json
import re


_DELIMITERS = re.compile(rb'["\\\n]')


class ImageRecord:
    def __init__(self, start, budget):
        self.start, self.budget, self.length = start, budget, 0
        self.output, self.token = bytearray(), bytearray()
        self.size = 0
        self.quoted = self.escaped = self.image_key = False
        self.key = False
        self.between = b""
        self.overflow = False

    def _outside(self, data):
        if len(self.output) + len(data) <= self.budget:
            self.output.extend(data)
        else:
            self.overflow = True
        self.between = (self.between + data).strip()[:8]

    def _string(self, data):
        self.size += len(data)
        prefix = (self.token[:128] + data[:128])[:128]
        cap = 128 if prefix.startswith(b"data:image/") or self.image_key and self.size > 64 * 1024 else self.budget
        if len(self.token) > cap:
            del self.token[cap:]
        room = max(0, min(cap, self.budget - len(self.output)) - len(self.token))
        self.token.extend(data[:room])

    def _close(self):
        prefix = bytes(self.token[:128])
        inline = prefix.startswith(b"data:image/")
        if inline or self.image_key and self.size > 64 * 1024:
            mime, size = "image", self.size
            if inline and b";base64," in prefix:
                header = prefix.split(b",", 1)[0]
                mime = header[5:].split(b";", 1)[0].decode("ascii", errors="replace")
                size = (self.size - len(header) - 1) * 3 // 4
                # Padding is tracked even after the retained prefix fills up.
                size -= min(2, self.tail.count(b"="))
            value = json.dumps({"_rolloutImage": {"bytes": size, "mime": mime}}).encode()
        elif self.size == len(self.token):
            value = b'"' + self.token + b'"'
        else:
            self.overflow = True
            value = b'""'
        if len(self.output) + len(value) <= self.budget:
            self.output.extend(value)
        else:
            self.overflow = True
        self.key = self.token in (b"url", b"image_url", b"data")
        self.between = b""
        self.token.clear()
        self.quoted = False

    def feed(self, data):
        self.length += len(data)
        position = 0
        for match in _DELIMITERS.finditer(data):
            end, char = match.start(), match[0]
            segment = data[position:end]
            if self.quoted:
                self._string(segment)
                if segment:
                    self.tail = (self.tail + segment[-2:])[-2:]
                    self.escaped = False
                if char == b'"' and not self.escaped:
                    self._close()
                else:
                    self._string(char)
                    self.tail = (self.tail + char)[-2:]
                    self.escaped = char == b"\\" and not self.escaped
            else:
                self._outside(segment)
                if char == b'"':
                    self.image_key = self.key and self.between == b":"
                    self.quoted, self.escaped = True, False
                    self.size, self.tail = 0, b""
                else:
                    self._outside(char)
            position = match.end()
        rest = data[position:]
        if self.quoted:
            self._string(rest)
            if rest:
                self.tail = (self.tail + rest[-2:])[-2:]
                self.escaped = False
        else:
            self._outside(rest)

    def record(self):
        if self.overflow or self.quoted:
            return None
        try:
            row = json.loads(self.output)
            return row if isinstance(row, dict) else None
        except (ValueError, TypeError):
            return None
