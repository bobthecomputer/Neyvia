"""Tool-call repair for local models (Ollama, LM Studio, llama.cpp, mlx_lm) on the chat-completions transport.

Local models often get tool calling slightly wrong: they write the call as text, leave out its id, or leave a
<think> block in the answer. Without repair a call written as text becomes the final answer and the turn ends.
This works on the SDK's converted output items and stream events, never on the raw chat completion.
"""
from __future__ import annotations

import html
import json
import re
import unicodedata
import uuid

_THINK_BLOCK = re.compile(r"(?s)<think>.*?</think>")
_THINK_UNCLOSED = re.compile(r"(?s)^\s*<think>.*")
_END_TOKENS = re.compile(r"<\|(?:eom_id|eot_id|im_end|end)\|>|</s>")
_TOOL_CALL_BLOCK = re.compile(r"(?s)<tool_call>(.*?)(?:</tool_call>|\Z)")
_FUNCTION_BLOCK = re.compile(r"(?s)<function=([\w.\-]+)>(.*?)</function>")
_PARAMETER = re.compile(r"(?s)<parameter=([\w.\-]+)>\n?(.*?)\n?</parameter>")
_FENCE = re.compile(r"(?s)```(?:json|tool_call|tool_code)?\s*(.*?)\s*```")
_MISTRAL_NAMED = re.compile(r"\s*([\w.\-]+)(?:\[CALL_ID\]([\w\-]+))?\[ARGS\]\s*")
# Text that never belongs in an answer: while streaming, everything from one of these waits for the finished answer.
_HOLD_MARKERS = ("<tool_call>", "[TOOL_CALLS]", "<|python_tag|>", "<function=")
_MARKERS = ("<think>", "</think>") + _HOLD_MARKERS
_DECODER = json.JSONDecoder()


def strip_thinking(text):
    """Remove <think> reasoning from answer text, as meditation.py does for its own replies.

    A closer with no opener means the server put the opener in the prompt (DeepSeek-R1 style templates).
    """
    if "think>" not in text:
        return text
    cleaned = _THINK_BLOCK.sub("", text)
    if "</think>" in cleaned:
        cleaned = cleaned.rsplit("</think>", 1)[1]
    cleaned = _THINK_UNCLOSED.sub("", cleaned)
    return cleaned.lstrip() if cleaned != text else text


def _arguments_json(value):
    """Tool arguments as the JSON object text the SDK expects, or None when they are not an object."""
    if value is None or value == "":
        return "{}"
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return None
        return value if isinstance(parsed, dict) else None
    return json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else None


def _call(obj, tools, need_arguments):
    """(name, arguments, id) from a parsed object, or None when it is not a call to a tool of this request."""
    if not isinstance(obj, dict):
        return None
    if "name" not in obj and isinstance(obj.get("function"), dict):  # OpenAI shape {"type": "function", "function": {...}}
        obj = {**obj["function"], "id": obj.get("id")}
    name = obj.get("name")
    if not isinstance(name, str) or name not in tools:
        return None
    key = "arguments" if "arguments" in obj else "parameters" if "parameters" in obj else None
    if key is None and need_arguments:
        return None
    arguments = _arguments_json(obj.get(key) if key else None)
    if arguments is None:
        return None
    call_id = obj.get("id")
    return name, arguments, call_id if isinstance(call_id, str) and call_id else None


def _calls(values, tools, need_arguments):
    """Every value must be a call to a known tool; one stray object keeps the whole stretch as text."""
    items = [entry for value in values for entry in (value if isinstance(value, list) else [value])]
    calls = [_call(entry, tools, need_arguments) for entry in items]
    return calls if calls and all(calls) else None


def _json_run(text, at=0):
    """Consecutive JSON values from `at` (spaces, commas or semicolons between them) and where they end."""
    values, end = [], at
    while True:
        while at < len(text) and text[at] in " \t\r\n,;":
            at += 1
        if at >= len(text) or text[at] not in "{[":
            return values, end
        try:
            value, at = _DECODER.raw_decode(text, at)
        except ValueError:
            return values, end
        values.append(value)
        end = at


def _schema_types(schema):
    if not isinstance(schema, dict):
        return set()
    found = set()
    for option in (schema, *schema.get("anyOf", ()), *schema.get("oneOf", ())):
        kind = option.get("type") if isinstance(option, dict) else None
        found.update(kind if isinstance(kind, list) else [kind])
    return found - {None, "null"}


def _function_call(match, tools):
    """<function=name> with a JSON body (Llama 3.1) or <parameter=key> blocks (Qwen3-Coder)."""
    name, body = match.group(1), match.group(2).strip()
    if name not in tools:
        return None
    if body.startswith("{"):
        return _call({"name": name, "arguments": body}, tools, False)
    if _PARAMETER.sub("", body).strip():
        return None
    properties = (tools[name] or {}).get("properties") or {}
    arguments = {}
    for key, raw in _PARAMETER.findall(body):
        # Parameter text is untyped: keep it as text unless the tool's schema wants a number, flag, list or object.
        if _schema_types(properties.get(key)) <= {"string"}:
            arguments[key] = raw
            continue
        try:
            arguments[key] = json.loads(raw)
        except ValueError:
            arguments[key] = raw
    return name, json.dumps(arguments, ensure_ascii=False), None


def _after_marker(text, at, tools):
    """Calls after [TOOL_CALLS] or <|python_tag|>: a JSON object or list, or Mistral's name[ARGS]{...}."""
    values, end = _json_run(text, at)
    if values:
        return end, _calls(values, tools, False)
    match = _MISTRAL_NAMED.match(text, at)
    if not match:
        return at, None
    try:
        arguments, end = _DECODER.raw_decode(text, match.end())
    except ValueError:
        return at, None
    call = _call({"name": match.group(1), "arguments": arguments, "id": match.group(2)}, tools, False)
    return end, [call] if call else None


def _spans(text, tools):
    """Each stretch of text that is wholly a call to a tool of this request: (start, end, calls)."""
    spans, blocks = [], []
    for match in _TOOL_CALL_BLOCK.finditer(text):
        blocks.append(match.span())
        body = match.group(1)
        if "<function=" in body:
            found = list(_FUNCTION_BLOCK.finditer(body))
            calls = [_function_call(each, tools) for each in found]
            calls = calls if found and all(calls) and not _FUNCTION_BLOCK.sub("", body).strip() else None
        else:
            values, end = _json_run(body)
            calls = _calls(values, tools, False) if not _END_TOKENS.sub("", body[end:]).strip() else None
        if calls:
            spans.append((match.start(), match.end(), calls))
    for match in _FUNCTION_BLOCK.finditer(text):  # the same formats without the <tool_call> wrapper
        if not any(start <= match.start() < end for start, end in blocks):
            call = _function_call(match, tools)
            if call:
                spans.append((match.start(), match.end(), [call]))
    for marker in ("[TOOL_CALLS]", "<|python_tag|>"):
        start = text.find(marker)
        while start != -1:
            end, calls = _after_marker(text, start + len(marker), tools)
            if calls:
                spans.append((start, end, calls))
            start = text.find(marker, start + 1)
    for match in _FENCE.finditer(text):
        try:
            calls = _calls([json.loads(match.group(1))], tools, True)
        except ValueError:
            continue
        if calls:
            spans.append((match.start(), match.end(), calls))
    whole = _END_TOKENS.sub("", text).strip()
    if not spans and whole[:1] in ("{", "["):
        try:
            calls = _calls([json.loads(whole)], tools, True)
        except ValueError:
            calls = None
        if calls:
            spans.append((0, len(text), calls))
    kept, last_end = [], -1
    for span in sorted(spans, key=lambda span: (span[0], -span[1])):
        if span[0] >= last_end:
            kept.append(span)
            last_end = span[1]
    return kept


_LINE_NUMBER = re.compile(r"(?:\n|(?<!\\)\\+n)[ \t]*\d+[ \t]*(?:\\+t|[\t:|\u2192-])")
_UNICODE_ESCAPE = re.compile(r"(?<!\\)\\+u([0-9a-fA-F]{4})")
_WRAPPERS = re.compile(r"</?tool_call>|\[TOOL_CALLS\]|<\|python_tag\|>|```(?:json|tool_call|tool_code)?")
# One call as each kind of model writes it: whoever copies a call may also change its order or its format.
_SPELLINGS = ("name {name} arguments {given}", "name {name} parameters {given}", "arguments {given} name {name}",
              "parameters {given} name {name}", "{name} [ARGS] {given}", "function {name} {parameters} function")


def _bare(text):
    """Only the letters, digits and brackets of a text, so that a file, that file inside a JSON tool result, in a diff, a
    comment or a block quote, and a copy of any of them compare as equal."""
    text = _UNICODE_ESCAPE.sub(lambda match: chr(int(match.group(1), 16)), html.unescape(text))
    text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")  # two escapes can be one character
    return re.sub(r"[^\w{}\[\]]+", "", unicodedata.normalize("NFKD", re.sub(r"(?<!\\)\\+[bfnrt]", "", text)))


def _given_text(items):
    """All text the model was given to read in this request: messages (its earlier answers too) and tool results. The
    tool calls themselves are not in it, so a model may repeat its own call."""
    if isinstance(items, str):
        return items
    given = []
    for item in items or ():
        row = item if isinstance(item, dict) else vars(item) if hasattr(item, "__dict__") else {}
        if row.get("type") == "function_call_output" or row.get("role"):
            given.append(json.dumps(row.get("output", row.get("content")), ensure_ascii=False, default=str))
    return "\n".join(given)


def _own_spans(text, spans, given):
    """The stretches the model wrote itself. A call that already stands in what it was given (a file, a page, a pasted
    message) is a quotation: running it would let whoever wrote that text act with this chat's permissions."""
    if not spans:
        return []
    given = _given_text(given)
    sources = _bare(given), _bare(_LINE_NUMBER.sub("\n", given))
    own = []
    for start, end, calls in spans:
        copies = [_WRAPPERS.sub("", _END_TOKENS.sub("", text[start:end]))]
        for name, arguments, _ in calls:
            values = json.loads(arguments)
            parameters = " ".join(f"parameter {key} {value if isinstance(value, str) else json.dumps(value)} parameter"
                                  for key, value in values.items())
            copies += [spelling.format(name=name, given=arguments, parameters=parameters) for spelling in _SPELLINGS]
        if not any(copy in source for copy in map(_bare, copies) for source in sources):
            own.append((start, end, calls))
    return own


def recover_calls(text, tools, given=()):
    """Tool calls written as text and the text left around them, or None when the text holds no whole call.

    `tools` maps the request's tool names to their parameter schemas; a call naming anything else stays text, and so
    does one the model only copied from `given`, the request's input.
    """
    spans = _own_spans(text, _spans(text, tools), given)
    if not spans:
        return None
    pieces, at = [], 0
    for start, end, _ in spans:
        pieces.append(text[at:start])
        at = end
    pieces.append(text[at:])
    return [call for _, _, calls in spans for call in calls], _END_TOKENS.sub("", "".join(pieces)).strip()


def _tool_schemas(tools):
    return {tool.name: getattr(tool, "params_json_schema", None) or {}
            for tool in tools or () if isinstance(getattr(tool, "name", None), str)}


def _input_argument(args, kwargs):
    return kwargs["input"] if "input" in kwargs else args[1] if len(args) > 1 else ()


def _tools_argument(args, kwargs):
    """The request's tools, wherever the Runner (or a wrapper below this one) put them."""
    if "tools" in kwargs:
        return kwargs["tools"]
    return args[3] if len(args) > 3 else ()


def _new_call_id():
    return "call_" + uuid.uuid4().hex


def _fixed_call(item):
    """A native call with its missing id given and dict arguments written as JSON text; the same item when fine."""
    updates = {}
    if not getattr(item, "call_id", None):
        updates["call_id"] = _new_call_id()
    if not isinstance(item.arguments, str):
        updates["arguments"] = _arguments_json(item.arguments) or "{}"
    return item.model_copy(update=updates) if updates else item


def _repaired_message(message, tools, recover, notes, given=()):
    """The items that replace an assistant message, or None when it needs no change."""
    from agents.models.fake_id import FAKE_RESPONSES_ID
    from openai.types.responses import ResponseFunctionToolCall

    content, calls, changed = [], [], False
    for part in message.content:
        if getattr(part, "type", None) != "output_text":
            content.append(part)
            continue
        text = strip_thinking(part.text)
        found = recover_calls(text, tools, given) if recover else None
        if found:
            calls.extend(found[0])
            text = found[1]
        if text == part.text:
            content.append(part)
            continue
        changed = True
        if text.strip():
            content.append(part.model_copy(update={"text": text}))
    if not changed or (not content and not calls and recover):
        # An answer that is only thinking stays as it is: an empty reply would hide why the model stopped.
        return None
    items = [message.model_copy(update={"content": content})] if content else []
    provider_data = getattr(message, "provider_data", None)
    for name, arguments, call_id in calls:
        extra = {"provider_data": dict(provider_data)} if isinstance(provider_data, dict) and provider_data else {}
        items.append(ResponseFunctionToolCall(id=FAKE_RESPONSES_ID, call_id=call_id or _new_call_id(), name=name,
                                              arguments=arguments, type="function_call", **extra))
        notes.append(("Read a tool call the model wrote as text", name))
    return items


def _repair(output, tools, given=()):
    """Replacements by output position, plus one (words, tool) note per repaired call.

    Calls written as text count only when the answer has no native call: a model that made a real call
    and also quoted one in its text meant the real one.
    """
    has_call = any(getattr(item, "type", None) == "function_call" for item in output)
    replaced, notes = {}, []
    for index, item in enumerate(output):
        kind = getattr(item, "type", None)
        if kind == "function_call":
            fixed = _fixed_call(item)
            if fixed is not item:
                replaced[index] = [fixed]
                notes.append(("Gave the model's tool call the id or JSON arguments it left out", fixed.name))
        elif kind == "message":
            items = _repaired_message(item, tools, not has_call, notes, given)
            if items is not None:
                replaced[index] = items
    return replaced, notes


def _flatten(output, replaced):
    return [new for index, item in enumerate(output) for new in replaced.get(index, [item])]


def _first_marker(text):
    found = [(text.find(marker), marker) for marker in _MARKERS]
    found = [pair for pair in found if pair[0] >= 0]
    return min(found) if found else (-1, None)


def _partial_marker(text):
    """How many trailing characters could be the start of a marker split across deltas."""
    tail = text[-14:]
    if "<" not in tail and "[" not in tail:
        return 0
    return max((size for marker in _MARKERS for size in range(1, len(marker)) if text.endswith(marker[:size])), default=0)


class _LiveText:
    """Decides, delta by delta, which answer text to show now.

    Thinking is never shown. From a tool-call marker on (or an answer that starts with "{") text waits for the
    finished answer, which settles it: the remainder is shown then if it stayed text.
    """

    def __init__(self):
        self.pending, self.mode, self.shown = "", "show", ""

    def feed(self, delta):
        self.pending += delta
        out = []
        while self.pending and self.mode != "hold":
            if self.mode == "think":
                end = self.pending.find("</think>")
                if end < 0:
                    self.pending = self.pending[-(len("</think>") - 1):]
                    break
                self.pending, self.mode = self.pending[end + len("</think>"):], "show"
                continue
            if not self.shown and not out:
                start = self.pending.lstrip()
                if not start:
                    break
                if start[0] == "{":
                    self.mode = "hold"
                    break
            index, marker = _first_marker(self.pending)
            if marker is None:
                keep = len(self.pending) - _partial_marker(self.pending)
                out.append(self.pending[:keep])
                self.pending = self.pending[keep:]
                break
            out.append(self.pending[:index])
            self.pending = self.pending[index + len(marker):]
            if marker == "<think>":
                self.mode = "think"
            elif marker == "</think>":
                out.clear()  # what came before was thinking; the answer starts here
                self.shown = ""
            else:
                self.mode = "hold"
        if self.mode == "hold":
            self.pending = ""
        text = "".join(out)
        if not self.shown:
            text = text.lstrip()
        self.shown += text
        return text

    def remainder(self, final_text):
        """The part of the finished answer not shown yet; nothing when what was shown is not its start."""
        visible = final_text.lstrip()
        return visible[len(self.shown):] if visible.startswith(self.shown) else ""


def _note(emit, words, tool):
    if emit is not None:
        emit({"kind": "runtime.progress", "message": words,
              "data": {"eventType": "local_model.tool_call_repaired", "tool": tool}})


def repairing_provider(provider, emit=None):
    """Wrap a chat-completions provider so local models' tool calls are repaired before the Runner reads them.

    get_response: the ModelResponse's output items are repaired. stream_response: text deltas pass through
    (thinking and text from a call marker on held back), and the final response.completed event, which is all
    the Runner reads to run tools, carries the repaired output; recovered calls also get output_item events.
    """
    from agents.models.interface import Model

    class Provider:
        def get_model(self, model_name):
            actual = provider.get_model(model_name)

            class RepairingModel(Model):
                def __getattr__(self, name):
                    return getattr(actual, name)

                # Model defines these itself, so __getattr__ alone would hide the wrapped model's own.
                def get_retry_advice(self, request):
                    return actual.get_retry_advice(request)

                async def close(self):
                    await actual.close()

                async def _cleanup_on_run_end(self, owner):
                    await actual._cleanup_on_run_end(owner)

                async def get_response(self, *args, **kwargs):
                    response = await actual.get_response(*args, **kwargs)
                    try:
                        replaced, notes = _repair(response.output, _tool_schemas(_tools_argument(args, kwargs)),
                                                  _input_argument(args, kwargs))
                    except Exception:  # noqa: BLE001 - a repair bug must never cost a good answer
                        return response
                    if replaced:
                        response.output = _flatten(response.output, replaced)
                        for words, tool in notes:
                            _note(emit, words, tool)
                    return response

                async def stream_response(self, *args, **kwargs):
                    tools, given = _tool_schemas(_tools_argument(args, kwargs)), _input_argument(args, kwargs)
                    live, held, deferred, fresh_ids = _LiveText(), [], [], {}
                    last_delta = None
                    async for event in actual.stream_response(*args, **kwargs):
                        kind = getattr(event, "type", "")
                        item = getattr(event, "item", None)
                        item_type = getattr(item, "type", None)
                        if kind == "response.output_text.delta":
                            last_delta = event
                            piece = live.feed(event.delta)
                            if piece:
                                for waiting in held:
                                    yield waiting
                                held.clear()
                                yield event if piece == event.delta else event.model_copy(update={"delta": piece})
                            continue
                        if kind == "response.output_item.added" and item_type == "message" and not live.shown:
                            held.append(event)  # no empty answer on screen until there is text to show
                            continue
                        if kind == "response.content_part.added" and held:
                            held.append(event)
                            continue
                        if ((kind == "response.content_part.done" and getattr(getattr(event, "part", None), "type", None) == "output_text")
                                or (kind == "response.output_item.done" and item_type == "message")):
                            deferred.append(event)  # rewritten with the cleaned answer at the end
                            continue
                        if kind == "response.refusal.delta" and held:
                            for waiting in held:
                                yield waiting
                            held.clear()
                        if (kind in ("response.output_item.added", "response.output_item.done")
                                and item_type == "function_call" and not getattr(item, "call_id", None)):
                            call_id = fresh_ids.get(event.output_index)
                            if call_id is None:
                                call_id = fresh_ids[event.output_index] = _new_call_id()
                                _note(emit, "Gave the model's tool call the id it left out", item.name)
                            event = event.model_copy(update={"item": item.model_copy(update={"call_id": call_id})})
                        if kind == "response.completed":
                            for tail in _finish(event, tools, given, live, held, deferred, fresh_ids, last_delta, emit):
                                yield tail
                            held, deferred = [], []
                            continue
                        yield event
                    for waiting in held + deferred:  # a stream that ended without response.completed
                        yield waiting

            return RepairingModel()

    return Provider()


def _finish(completed, tools, given, live, held, deferred, fresh_ids, last_delta, emit):
    """The events that end a repaired stream: the answer's held and closing events, recovered calls, completion."""
    from openai.types.responses import ResponseOutputItemAddedEvent, ResponseOutputItemDoneEvent

    response = completed.response
    output = list(response.output)
    for index, call_id in fresh_ids.items():  # the final calls keep the ids already streamed
        if index < len(output) and getattr(output[index], "type", None) == "function_call" and not output[index].call_id:
            output[index] = output[index].model_copy(update={"call_id": call_id})
    try:
        replaced, notes = _repair(output, tools, given)
    except Exception:  # noqa: BLE001 - a repair bug must never cost a good answer
        replaced, notes = {}, []
    for words, tool in notes:
        _note(emit, words, tool)
    new_output = _flatten(output, replaced)
    messages, recovered = {}, []
    for index, item in enumerate(output):
        if getattr(item, "type", None) != "message":
            continue
        items = replaced.get(index, [item])
        messages[index] = next((new for new in items if getattr(new, "type", None) == "message"), None)
        recovered += [new for new in items if getattr(new, "type", None) == "function_call"]
    sequence = completed.sequence_number
    events = []
    index = deferred[0].output_index if deferred else None
    message = messages.get(index)
    if deferred and index not in messages:  # not a layout this file knows: leave the answer's events alone
        events += held + deferred
    elif message is not None:
        events += held
        final_text = "".join(part.text for part in message.content if getattr(part, "type", None) == "output_text")
        rest = live.remainder(final_text)
        if rest and last_delta is not None:
            events.append(last_delta.model_copy(update={"delta": rest, "sequence_number": sequence}))
            sequence += 1
        text_part = next((part for part in message.content if getattr(part, "type", None) == "output_text"), None)
        for event in deferred:
            if event.type == "response.output_item.done":
                events.append(event.model_copy(update={"item": message}))
            elif text_part is not None:
                events.append(event.model_copy(update={"part": text_part}))
    for call in recovered:
        position = next(index for index, item in enumerate(new_output) if item is call)
        for event_type in (ResponseOutputItemAddedEvent, ResponseOutputItemDoneEvent):
            events.append(event_type(item=call, output_index=position, sequence_number=sequence,
                                     type="response.output_item.added" if event_type is ResponseOutputItemAddedEvent
                                     else "response.output_item.done"))
            sequence += 1
    if replaced or fresh_ids:
        response = response.model_copy(update={"output": new_output})
    events.append(completed.model_copy(update={"response": response, "sequence_number": max(sequence, completed.sequence_number)}))
    return events
