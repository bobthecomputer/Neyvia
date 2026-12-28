"""Migrate only legacy app-authored workspace descriptions, never user prompts."""

WORKSPACE_DESCRIPTION = "Settings for agent actions and approvals in the selected local workspace."
LEGACY_DESCRIPTIONS = {
    WORKSPACE_DESCRIPTION + " These settings do not describe an organization or establish ownership of connected hardware.",
    "Defines what agents can do, when approval is required, and what scope the permissions apply to across the organization.",
}


def normalize_workspace_context(context: str) -> str:
    lines = context.splitlines(keepends=True)
    for index, line in enumerate(lines):
        value = line.rstrip("\r\n")
        if value in {"Workflow intent: " + text for text in LEGACY_DESCRIPTIONS}:
            lines[index] = "Workflow intent: " + WORKSPACE_DESCRIPTION + line[len(value):]
    return "".join(lines)


def whole_text(value):
    """The same value; half an emoji (a text cut in the middle of one) becomes "?".

    Half an emoji has no UTF-8 form, so no request, file or hash can hold it: one of them in a saved message ended every
    later turn of that chat."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
            return value
        except UnicodeEncodeError:
            return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        whole = [(whole_text(key), whole_text(item)) for key, item in value.items()]
        return dict(whole) if any(key is not old or item is not value[old] for (key, item), old in zip(whole, value)) else value
    if isinstance(value, list):
        whole = [whole_text(item) for item in value]
        return whole if any(new is not old for new, old in zip(whole, value)) else value
    return value


def normalize_replay_context(items):
    """Repair old generated envelopes in memory; leave the durable archive intact."""
    if not isinstance(items, list):
        return items
    result = []
    for item in items:
        if isinstance(item, dict) and item.get("role") == "user" and isinstance(item.get("content"), str):
            request, marker, context = item["content"].rpartition("\n\nCurrent workspace context:\n")
            if marker and context.startswith("Workspace:") and "\nWorkspace path:" in context:
                # Quoted history is not generated workspace metadata.
                metadata, history_marker, history = context.partition("\n\nRecent conversation:")
                cleaned = normalize_workspace_context(metadata)
                if cleaned != metadata:
                    item = {**item, "content": request + marker + cleaned + history_marker + history}
        result.append(item)
    return result
