"""Transcript-backed sidebar observations; never infer work from titles or folders."""
from __future__ import annotations

import json
import re
import copy
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import unquote

READ_PAGES = 10
READ_LIMIT = 200
AGENT_TOOLS = {"agent", "task", "spawn_agent", "spawnagent", "delegate", "delegate_task",
               "send_input", "wait", "wait_agent", "close_agent", "resume_agent"}
IMAGE_TOOLS = {"imagegen", "image_gen", "generate_image", "image_generation", "imagegen.imagegen",
               "image_gen.imagegen", "image_gen__imagegen", "neyvia.images.generate", "images.generate",
               "neyvia.image.generate", "image.generate"}


from .sidebar_cache import SidebarCache


def _cache_for(service):
    with service.lock:
        if not hasattr(service, "_sidebar_cache"):
            service._sidebar_cache = SidebarCache(service)
        return service._sidebar_cache


def _inventory(broker, query):
    from .chat_checks import list_sessions
    page = list_sessions(broker, {"limit": None, "query": query, "includeArchived": True}, observe=False)
    return page.get("sessions", []), page.get("sources", [])


def _child_session(broker, identity):
    try:
        broker.read(identity, limit=1)
        return identity
    except Exception:
        return None


def _object(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            pass
    return {}


def _tool_name(data):
    name = str(data.get("name") or "").lower()
    # MCP adapters expose the qualified server/tool separately.
    return str(data.get("tool") or name).lower() if data.get("category") == "mcp" else name


def _picture(item, data, name):
    return data.get("generatedImage") is True or (item.get("kind") == "tool" and (name in IMAGE_TOOLS or name.endswith("__imagegen")))


def row_items(items):
    """A transcript cut down to what project() reads: every item's kind and time, the last spoken words, and the
    picture, agent and milestone steps. Listed chats are kept this way (connected_story_store.FULL_PAGES)."""
    from .summary_signals import milestone_text
    kept, spoken = [], 0
    for item in reversed(items):
        data = _object(item.get("data"))
        name = _tool_name(data)
        if item.get("kind") in ("user", "assistant"):
            whole = spoken < 6
            spoken += bool(str(data.get("text") or "").strip())
        else:
            whole = bool(_picture(item, data, name) or data.get("agent") or data.get("agentThreadIds") or name in AGENT_TOOLS
                         or milestone_text(item.get("kind"), data))
        kept.append(item if whole else {"id": item.get("id"), "seq": item.get("seq"), "kind": item.get("kind"), "at": item.get("at"), "data": {}})
    return kept[::-1]


def project(row: dict, page: dict | None) -> dict[str, Any]:
    """Project observed canonical transcript items. A partial transcript cannot be Quick."""
    page = page or {}
    items = [i for i in page.get("items", []) if isinstance(i, dict)]
    complete = bool(page) and not bool(page.get("has_earlier") or page.get("hasEarlier")
                                        or page.get("truncated") or page.get("readError") or page.get('readPending'))
    turns = sum(i.get("kind") == "user" for i in items)
    generation, agents, seen, generation_ids = [], [], set(), set()
    for item in items:
        data = _object(item.get("data"))
        name = _tool_name(data)
        source = str(item.get("id") or "")
        if _picture(item, data, name):
            event_id = source[:-6] if data.get('generatedImage') is True and source.endswith(':image') else source
            if event_id not in generation_ids:
                generation_ids.add(event_id)
                generation.append({"id": event_id, "name": name or "imageGeneration",
                                   "status": data.get("status") or "ok", "at": item.get("at")})
        if item.get("kind") != "tool":
            continue
        agent = _object(data.get("agent"))
        if name in {"wait", "wait_agent", "send_input", "close_agent", "resume_agent"} and not agent and not data.get("agentThreadIds"):
            continue
        if not (agent or data.get("agentThreadIds") or name in AGENT_TOOLS):
            continue
        args = _object(data.get("input"))
        output = _object(data.get("output"))
        links = data.get("agentThreadIds") or [agent.get("agentId") or agent.get("sessionId") or args.get("sessionId")
                                               or output.get("sessionId")]
        for index, link in enumerate(links):
            # A transcript's actual receiver identifier is retained, but not converted
            # to a navigable session ID until the same session has been observed.
            observed = str(link) if link else None
            identity = observed or source
            if not identity:
                continue
            status = agent.get("status") or data.get("status") or "unknown"
            existing = next((a for a in agents if a["id"] == identity), None)
            if existing:
                # Closing a completed child is housekeeping, not failed work.
                if not (data.get('agentActivity') == 'interrupted' and existing['status'] in {'ok', 'error'}):
                    existing["status"] = status
                continue
            if identity in seen:
                continue
            seen.add(identity)
            agents.append({"id": identity, "title": agent.get("description") or (data.get("input") if name == 'sub_agent' else None) or data.get("title") or name,
                           "harness": row.get("app") or row.get("runtime") or "unknown",
                           "status": status, "at": item.get("at"), "sessionId": None, "children": [], "sourceItemId": source,
                           "observedSessionId": observed,
                           "parentId": agent.get("parentId") or args.get("parentAgentId")})
    by_id = {a["id"]: a for a in agents}
    if row.get("app") == "claude-code":
        from .claude_code_activity import child_status
        parent = page.get("run") or row
        for agent in agents:
            agent["status"] = child_status(agent["status"], parent, agent.get("at"))
    parents = {a['id']: a.get('parentId') for a in agents}
    roots = []
    for node in agents:
        parent = by_id.get(node.pop("parentId", None))
        visited, cursor = {node['id']}, parent
        while cursor is not None and cursor['id'] not in visited:
            visited.add(cursor['id'])
            cursor = by_id.get(parents.get(cursor['id']))
        if parent is not None and cursor is None:
            parent["children"].append(node)
        else:
            roots.append(node)
    texts = [str(_object(i.get("data")).get("text") or "") for i in items
             if i.get("kind") in ("user", "assistant")]
    # A progress sentence has its own clock. A later tool does not make an old
    # sentence "now", and private reasoning never becomes a row preview.
    from .summary_signals import card_words, latest_summary
    from .ui_command_bus import now
    progress, last_step = latest_summary(items)
    context = page.get("context") if isinstance(page.get("context"), dict) else None
    waiting = (page.get("run") or {}).get("waitingOn") or row.get("waiting_on")
    return {"kind": "images" if generation else "quick" if complete and turns < 3 else "other",
            "turnCount": turns if complete else None, "complete": complete,
            "generationEvents": generation, "agents": roots,
            "progress": progress, "lastStep": last_step, "observedAt": now(),
            "context": context, "waitingOn": waiting,
            "readError": bool(page.get("readError")),
            "readErrorReason": page.get('readErrorReason'), "readPending": bool(page.get('readPending')),
            "preview": {"text": next((card_words(t)[:500] for t in reversed(texts) if t), ""),
                        "lastActivity": next((i.get("at") for i in reversed(items) if i.get("at")),
                                             row.get("updated_at") or row.get("updatedAt"))}}


def read_transcript(broker, identity):
    from .connected_story_store import navigation_preview
    return navigation_preview(broker, broker.root, identity)


def pinned_first(rows):
    """Pinned chats lead the listing, so the first page always carries the whole Pinned lane: an older pinned chat was
    otherwise missing until enough pages loaded (2 Nov: never, behind 331 newer chats). Order within each part stays."""
    return sorted(rows, key=lambda row: not row.get("pinned"))


def observe(service, args):
    if any(isinstance(args.get(key), bool) for key in ('limit', 'offset')):
        raise ValueError('limit and offset must be integers')
    limit, offset = int(args.get("limit", 100)), int(args.get("offset", 0))
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("limit must be 1..100 and offset must be nonnegative")
    ids = args.get("ids")
    if ids is not None and (not isinstance(ids, list) or len(ids) > 100 or any(not isinstance(i, str) for i in ids)):
        raise ValueError("ids must be an array of session IDs")
    recent = args.get("updatedWithinMinutes")
    if recent is not None and (type(recent) is not int or recent < 1):
        raise ValueError("updatedWithinMinutes must be a whole number of minutes, at least 1")
    broker, rows, sources = service.broker(), [], []
    cache, inventory_key = _cache_for(service), ("inventory", str(args.get("query") or ""))
    transcripts, errors = {}, []
    if ids is not None:
        # A known child/older thread may be omitted from a provider's capped
        # list. Read only the explicitly requested, paged identities directly.
        for identity in list(dict.fromkeys(ids))[offset:offset + limit]:
            try:
                transcript = read_transcript(broker, identity)
                transcripts[identity] = transcript
                if transcript.get('session'):
                    rows.append(transcript['session'])
                else:
                    known = broker.find_summary(identity, refresh=False)
                    if known:
                        rows.append(known.public())
            except Exception as exc:
                known = broker.find_summary(identity, refresh=False)
                if known:
                    rows.append(known.public())
                else:
                    from .connected_story_store import navigation_failed, read_failure_fields
                    navigation_failed(broker, service.bus.root, identity, exc)
                    fields = read_failure_fields(exc)
                    errors.append({'id': identity, 'error': fields['reason'], **fields})
    else:
        rows, sources = cache.get(inventory_key, lambda: _inventory(broker, inventory_key[1]), 3.0)
    saved, projects = service.bus.get("sessions", {}), service.bus.get("projects", {})
    folders = service.bus.get("sidebar:folders", {})
    folders = list(folders.values()) if isinstance(folders, dict) else folders
    folder_map = {f["id"]: {"id": f["id"], "name": f.get("name"), "path": None} for f in folders}
    project_map = {**projects, **folder_map}
    links = {str(r["id"]): str(r["id"]) for r in rows}
    for r in rows:
        if str(r["id"]).startswith("external:"):
            links[unquote(str(r["id"]).split(":", 3)[-1])] = str(r["id"])
    selected = []
    from .chat_checks import classify, classify_facts
    facts = classify_facts(broker, rows)
    for listed in rows:
        listed = classify(broker, listed, facts)
        overlay = saved.get(listed["id"], {})
        row = {**listed, **overlay}
        if row.get("archived") or (ids is not None and row["id"] not in ids):
            continue
        if "project" in overlay:
            assignment = overlay["project"]
            row["projectOverride"] = project_map.get(assignment) if isinstance(assignment, str) else assignment
        selected.append(row)
    if recent is not None:
        from datetime import datetime, timezone
        cutoff = time.time() - recent * 60

        def fresh(row):
            stamp = row.get("updated_at") or row.get("updatedAt") or row.get("status_since")
            try:
                moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            except ValueError:
                return False
            return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp() >= cutoff
        selected = [row for row in selected if fresh(row)]
    if ids is None:
        selected = pinned_first(selected)
    total, result = len(ids) if ids is not None else len(selected), []
    page_rows = selected if ids is not None else selected[offset:offset + limit]
    def projection(row):
        try:
            page = transcripts.get(row['id']) or read_transcript(broker, row['id'])
            if ids is not None:
                sidebar = project(row, page)
            else:
                # Capture this loop's row in the refresh closure. Cached projections
                # contain bounded hover/agent data, never full transcript pages.
                sidebar = cache.get(("transcript", row["id"]),
                                    lambda row=row: project(row, page),
                                    30.0, signature=(page.get('storyRevision'), row.get("status")))
            sidebar['taskHistory'] = copy.deepcopy(page['taskHistory'])
            sidebar['readError'] = bool(page.get('readError'))
            sidebar['readErrorReason'] = page.get('readErrorReason')
            sidebar['readPending'] = bool(page.get('readPending'))
            return sidebar, {'id': row['id'], 'title': row.get('title'),
                             'error': page.get('readErrorReason') or 'Earlier history is unavailable'} if sidebar['readError'] else None
        except Exception as exc:
            from .connected_story_store import navigation_failed
            page = navigation_failed(broker, service.bus.root, row['id'], exc)
            sidebar = project(row, page)
            sidebar['taskHistory'] = copy.deepcopy(page['taskHistory'])
            return sidebar, {'id': row['id'], 'title': row.get('title'), 'error': page['readErrorReason']} if sidebar['readError'] else None
    # Each provider already supports concurrent reads from connected clients.
    # Bound page I/O rather than serializing up to 100 independent transcripts;
    # map preserves sidebar ordering and the same full/incomplete classifications.
    if len(page_rows) > 1:
        with ThreadPoolExecutor(max_workers=min(16, len(page_rows)), thread_name_prefix="sidebar-page") as pool:
            projections = list(pool.map(projection, page_rows))
    else:
        projections = [projection(row) for row in page_rows]
    from .connected_story_store import backfill_navigation
    for row in page_rows:
        backfill_navigation(broker, service.bus.root, row['id'],
                            lambda ident=row['id']: service.bus.emit('sidebar.refreshed', {'kind': 'transcript', 'id': ident}),
                            cancelled=lambda: bool(getattr(service, 'closed', None) and service.closed.is_set()), fill=False)
    # A cached transcript can be served during refresh, but its live badges
    # must follow the current run immediately, including process-gone recovery.
    parents = broker._latest_runs([row["id"] for row in page_rows if row.get("app") == "claude-code"])
    for row, (sidebar, error) in zip(page_rows, projections):
        if ids is None and cache.failed(("transcript", row["id"])):
            sidebar["readError"] = True
            error = {"id": row["id"], "error": "Couldn't refresh this chat"}
        if error:
            errors.append(error)
        def resolve(nodes):
            for node in nodes:
                if row.get("app") == "claude-code":
                    from .claude_code_activity import child_status
                    node["status"] = child_status(node["status"], parents.get(row["id"]) or row, node.get("at"))
                observed = node.pop("observedSessionId", None)
                node["sessionId"] = links.get(observed)
                if node["sessionId"] is None and str(observed or "").startswith("external:"):
                    # A chat this one started, which was not among the chats asked for: it is a chat here all the same.
                    known = broker.find_summary(observed, refresh=False)
                    if known:
                        links[observed] = node["sessionId"] = known.id
                # The provider's list omits subagent-origin threads; the actual
                # transcript link may still address a real, readable child.
                if node['sessionId'] is None and row.get('app') == 'codex' and re.fullmatch(r'[0-9a-fA-F-]{36}', str(observed or '')):
                    from .connected_sessions.registry import parse_session_id, make_session_id
                    parsed = parse_session_id(row['id'])
                    candidate = make_session_id('codex', parsed[1], observed) if parsed else None
                    if candidate:
                        found = (_child_session(broker, candidate) if ids is not None else
                                 cache.get(("child", candidate), lambda candidate=candidate: _child_session(broker, candidate), 30.0))
                        if found:
                            links[observed] = candidate
                            node['sessionId'] = candidate
                resolve(node["children"])
        resolve(sidebar["agents"])
        result.append({**row, "sidebar": {**sidebar, "check": row.get("origin") == "neyvia-harness"}})
    used = {r.get("projectOverride", {}).get("id") for r in selected
            if isinstance(r.get("projectOverride"), dict)}
    return {"ok": True, "sessions": result, "total": total,
            "nextOffset": offset + limit if offset + limit < total else None, "sources": sources,
            "subjectFolders": [f for identity, f in folder_map.items() if identity in used], "errors": errors,
            "freshness": cache.freshness(inventory_key) if ids is None else {"ageMs": 0, "refreshing": False}}
