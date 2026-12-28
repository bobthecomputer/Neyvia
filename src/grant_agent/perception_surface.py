"""Compact local observations and actions on an owned HDESK window or an agent-side tab."""
import hashlib
import json
import time

TEXT = {"type": "string"}
LOCATION = {"surface": TEXT}
ACT = {"action": {"enum": ["click", "type", "key", "scroll", "drag", "select"]},
       "control": TEXT, "value": TEXT, "destination": TEXT}
DEFINITIONS = [
    ("perception.surface", "Observe a private window, desktop inventory or headless tab as CL.",
     LOCATION, ["surface"]),
    ("perception.act", "Resolve an observed control, dispatch once under its driver policy and return observed changes.",
     {**LOCATION, **ACT}, ["surface", "control", "action"]),
    ("perception.until", "Wait for visible text or an enabled control on this surface.",
     {**LOCATION, "text": TEXT, "enabled": TEXT, "timeoutMs": {"type": "integer", "minimum": 0, "maximum": 30000}}, ["surface"]),
]


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def handle(*parts):
    return "u" + hashlib.sha256(encode(parts).encode()).hexdigest()[:16]


def text_change(old, new):
    """Use a splice only when it shortens the field. Offsets count Unicode characters."""
    if not isinstance(old, str) or not isinstance(new, str) or len(new) < 256:
        return new
    prefix = 0
    limit = min(len(old), len(new))
    while prefix < limit and old[prefix] == new[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and old[-suffix-1] == new[-suffix-1]:
        suffix += 1
    splice = {"at": prefix, "delete": len(old)-prefix-suffix,
              "insert": new[prefix:len(new)-suffix], "sha256": hashlib.sha256(new.encode()).hexdigest()}
    return splice if len(encode(splice)) < len(encode(new)) else new


def render(state, before=None):
    rows = []
    for key, row in state.items():
        if before is None:
            rows.append("E " + key + " " + encode(row))
        elif key not in before:
            rows.append("D + " + key + " " + encode(row))
        elif before[key] != row:
            changes = {k: row.get(k) for k in sorted(before[key].keys() | row.keys()) if before[key].get(k) != row.get(k)}
            for field in ("text", "value"):
                if field in changes:
                    changes[field] = text_change(before[key].get(field), changes[field])
            rows.append("D " + key + " " + encode(changes))
    if before is not None:
        rows.extend("D - " + key for key in before if key not in state)
    return rows


def local_objects(raw):
    import io
    import numpy as np
    from PIL import Image
    from scipy import ndimage
    from .window_delta import boxes, overlap
    from .laya_glance_image import _recognize

    image = Image.open(io.BytesIO(raw)).convert("RGBA")
    objects, occupied = [], []
    def add(name, rect):
        x, y, right, bottom = map(int, rect)
        occupied.append((x, y, right, bottom))
        objects.append({"name": name, "certainty": "observed",
                        "bounds": {"x": x, "y": y, "width": right-x, "height": bottom-y}})
    for label, words in _recognize(image):
        if words:
            add(label, (min(w[1] for w in words), min(w[2] for w in words),
                        max(w[1]+w[3] for w in words), max(w[2]+w[4] for w in words)))
    grid = np.asarray(image.convert("L").resize((max(1,image.width//4), max(1,image.height//4))), dtype=float)
    edges = ndimage.generic_gradient_magnitude(grid, ndimage.sobel) > 90
    for box in boxes(ndimage.maximum_filter(edges, size=3)):
        rect = tuple(v*4 for v in box)
        if rect[2]-rect[0] >= 16 and rect[3]-rect[1] >= 12 and not any(overlap(rect, r) for r in occupied):
            add("visual block", rect)
    return objects[:256]


def view(data, identity, browser):
    state = {"surface": {k: data[k] for k in ("title", "text", "windows", "truncated", "source", "scrollPosition") if k in data}}
    targets = {}
    for e in data.get("elements", []):
        if e.get("offscreen"):
            continue
        token = e.get("nodeKey") if browser else e.get("nativeId")
        if e.get("visualId"):
            token = [e["screenshot_frame"], e["label"]]
        key = handle(identity, token)
        if not token or key in targets:
            raise ValueError("Surface supplied ambiguous element identities")
        label = e.get("name" if browser else "label", "")
        state[key] = {"role": e["role"], "label": label, "enabled": e["enabled"]}
        for k in ("focused", "selected", "checked", "value", "options", "toggleState", "scrollTopIndex"):
            if e.get(k) is not None and not e.get("protected") and not e.get("secret"):
                state[key][k] = e[k]
        actions = {"fill": "type", "set_value": "type", "type_text": "type"}
        if e.get("visualId"):
            state[key]["bounds"] = e["screenshot_frame"]
        state[key]["actions"] = sorted({actions.get(a, a) for a in e.get("actions", []) if a != "submit"})
        if e.get("protected") or e.get("secret"):
            state[key]["actions"] = []
        if not browser and not e.get("visualId") and not e.get("protected") and e.get("nativeHandle"):
            state[key]["actions"].extend(["key", "drag"])
        if "selectionItem" in e.get("patterns", []):
            state[key]["actions"].append("select")
        targets[key] = e
    return state, targets


class Browser:
    def __init__(self, workspace, target):
        from .neyvia_browser import service_for
        self.workspace = workspace
        self.service = service_for(workspace.bus.root)
        self.tab = target or self.service.state.get("activeTabId")
        self.lock = self.service.lock

    def read(self):
        tab = self.service.tab({"tabId": self.tab})
        handoff = tab.get("handedToUser") or {}
        if (tab.get("engine") != "obscura" or not tab.get("agentOpened") or not tab.get("live")
                or tab.get("pausedByOwner") or (tab.get("ownerTask") or {}).get("status") == "needs_owner"
                or tab.get("status") == "promoting" or handoff.get("movePending")):
            raise PermissionError("Select a live agent-opened Obscura tab")
        if not self.service.agent_control(tab, ask=False):
            raise PermissionError("This agent browser tab has no current site grant")
        data = self.service.request("observe", {"tabId": self.tab})
        self.revision = data["revision"]
        return view(data, self.tab, True)

    def act(self, args, row, destination):
        payload = {"tabId": self.tab, "revision": self.revision, "element": row["id"],
                   "action": {"type": "fill"}.get(args["action"], args["action"])}
        if "value" in args:
            payload["value"] = args["value"]
        if destination:
            payload["destination"] = destination["id"]
        from .neyvia_cua import DANGEROUS, external_action, owner_control
        policy_tool = {"key": "press_key", "type": "set_value"}.get(args["action"], args["action"])
        policy_args = {"key": args.get("value", "")} if policy_tool == "press_key" else {}
        for element in (row, destination):
            if not element:
                continue
            label = {"label": element.get("name", ""), "role": element.get("role")}
            if (DANGEROUS.search(label["label"]) or owner_control(policy_tool, policy_args, label)
                    or external_action(policy_tool, policy_args, label, {"processName": "obscura"})):
                decision = self.workspace.require_approval(
                    "surface-action:" + handle(self.tab, self.revision, args),
                    "Allow this action on " + label["label"] + " in the agent browser?", always_ask=True)
                if decision:
                    return decision
                break
        result = self.service.request("action", payload)
        if result.get("status") != "done":
            raise ValueError(str(result.get("status") or "Browser dispatch unresolved"))
        return view(result["observation"], self.tab, True)[0]


class Native:
    def __init__(self, workspace, surface):
        from .neyvia_cua import NATIVE_CLIENT, canonical_client, service_for
        self.client = canonical_client(NATIVE_CLIENT.get() or {"chatId": "native", "app": "neyvia"})
        self.service = service_for(workspace.bus.root)
        self.session = self.service.session({}, self.client)
        self.surface = surface
        self.window = None
        self.desktop = self.service.native.isolation()
        self.lock = self.service.action_lock

    def private(self, row):
        hwnd = int(row["windowId"])
        return (self.service.launched_here(self.session, row) and self.service.allowed(self.session, row)
                and self.desktop.owns(hwnd) and not (self.desktop.parked and self.desktop.parked.owns(hwnd)))

    def read(self):
        if self.session["status"] != "active" or self.session["control"] != "agent":
            raise PermissionError("Private session ended or owner took control")
        windows = [w for w in self.service.windows() if self.private(w)]
        if self.surface.startswith("app:"):
            process = self.surface[4:].casefold().removesuffix(".exe")
            windows = [w for w in windows if w["processName"].casefold().removesuffix(".exe") == process]
        inventory = {str(w["windowId"]): w.get("title", "") for w in windows}
        if self.surface == "desktop" or self.surface.startswith("app:"):
            state, targets = {"surface":{"windows":inventory}}, {}
            for w in windows:
                if not w.get("title"):
                    continue
                rows, controls = self.read_window(w, inventory)
                header = rows.pop("surface")
                state[handle(self.session["id"], w["windowId"])] = header
                for item in rows.values():
                    item["window"] = str(w["windowId"])
                state.update(rows)
                targets.update(controls)
            return state, targets
        target = str(self.window["windowId"]) if self.window else self.surface.partition(":")[2]
        if self.window and not any(w["windowId"] == self.window["windowId"] and
                                   w["processStartTime"] == self.window["processStartTime"] for w in windows):
            return {"surface":{"windows":inventory, "closed":True}}, {}
        matches = [w for w in windows if (target in (str(w["windowId"]), w.get("title")) if target else w.get("title"))]
        if len(matches) != 1:
            raise ValueError("Select a unique window from the private desktop inventory")
        self.window = matches[0]
        return self.read_window(self.window, inventory)

    def read_window(self, window, inventory):
        from .cua_adaptation import LOCAL_VISUAL
        w = self.service.target(self.session, {"window_id": window["windowId"]})
        if not self.private(w) or w["processStartTime"] != window["processStartTime"]:
            raise PermissionError("Private window identity changed")
        ctx = LOCAL_VISUAL.set(True)
        try:
            result = self.service.snapshot(self.session, w, image=False)
        finally:
            LOCAL_VISUAL.reset(ctx)
        if result.get("isError"):
            raise ValueError("Native inspection failed")
        data = {**result["structuredContent"], "windows": inventory, "title": w["title"]}
        if (data.get("fallback") or {}).get("source") == "local OCR and visual blocks":
            data["source"] += " + local OCR and visual blocks"
        state, targets = view(data, (self.session["id"], w["windowId"], w["processStartTime"]), False)
        return state, {key:{**row,"ownWindow":w} for key,row in targets.items()}

    def act(self, args, row, destination):
        from .cua_adaptation import LOCAL_VISUAL
        self.window = row["ownWindow"]
        if destination and row["ownWindow"] != destination["ownWindow"]:
            raise ValueError("Native drag needs two controls in the same private window")
        action = args["action"]
        tool = {"type": "set_value", "key": "press_key", "select": "click"}.get(action, action)
        payload = {"window_id": int(self.window["windowId"]), "element_token": row["element_token"]}
        if destination and action == "drag":
            from .neyvia_cua import DANGEROUS, external_action, owner_control
            if destination.get("visualId") or destination.get("protected") or not destination.get("enabled"):
                raise ValueError("Native drag needs an enabled semantic destination")
            drop = {"id":destination["nativeId"],"name":destination["label"],
                    "role":destination["role"],"className":destination["className"]}
            if (DANGEROUS.search(drop["name"]) or owner_control("click", {}, destination)
                    or external_action("click", {}, destination, self.window)):
                decision = self.service.approval(self.session,"action","Drop on " + drop["name"],
                    external=True, tool="drag", binding={"window":self.window["windowId"],
                    "source":row["nativeId"],"destination":drop})
                if decision != "allow":
                    return {"ok":False,"status":"approval_" + decision,"error":"Private drop " + decision}
            payload["dropControl"] = drop
        if action in ("type", "key", "scroll"):
            if "value" not in args:
                raise ValueError("This native action needs a value")
            payload[{"type": "value", "key": "key", "scroll": "direction"}[action]] = args["value"]
        ctx = LOCAL_VISUAL.set(True)
        try:
            result = self.service.driver({"client": self.client, "sessionId": self.session["id"],
                                          "tool": tool, "arguments": payload})
        finally:
            LOCAL_VISUAL.reset(ctx)
        if result.get("isError"):
            error = result.get("structuredContent", {}).get("error") or {}
            return {"ok":False,"status":error.get("code","failed"),"error":error.get("hint","Native action refused")}


def call(workspace, name, args):
    surface = args["surface"]
    if surface == "browser" or surface.startswith("browser:"):
        driver = Browser(workspace, surface.partition(":")[2])
    elif surface in ("desktop", "window") or surface.startswith(("window:", "app:")):
        driver = Native(workspace, surface)
    else:
        raise ValueError("Use desktop, app:<process>, window[:title or HWND] or browser[:tab]")
    deadline = time.monotonic() + args.get("timeoutMs", 3000) / 1000
    if name == "perception.until" and bool(args.get("text")) == bool(args.get("enabled")):
        raise ValueError("Wait for exactly one text or enabled condition")
    while True:
        with driver.lock:
            before, targets = driver.read()
            if name == "perception.surface":
                return {"lines": render(before), "state": before}
            if name == "perception.act":
                control = args["control"]
                if control not in targets or args["action"] not in before[control]["actions"] or not before[control]["enabled"]:
                    raise ValueError("Control is stale, disabled or does not admit this action")
                destination = targets.get(args.get("destination"))
                if args["action"] == "drag" and not destination:
                    raise ValueError("Drag needs an observed destination")
                if args["action"] in ("select", "type", "key") and isinstance(driver, Browser) and "value" not in args:
                    raise ValueError("This browser action needs a value")
                started = time.perf_counter()
                outcome = driver.act(args, targets[control], destination)
                if outcome and outcome.get("ok") is False:
                    return outcome
                after = outcome if outcome is not None else driver.read()[0]
                lines = render(after, before)
                result = {"lines": lines, "actionToDeltaMs": round((time.perf_counter()-started)*1000, 3)}
                if isinstance(driver, Native) and surface.partition(":")[0] == "window":
                    result["windowHandle"] = handle(driver.session["id"], driver.window["windowId"])
                return result
            if args.get("enabled"):
                matched = before.get(args["enabled"], {}).get("enabled") is True
            else:
                matched = any(args["text"] in str(row.get(k, "")) for row in before.values()
                              for k in ("label", "value", "text", "title"))
            if matched:
                return {"matched": True, "lines": ["R perception.until matched"]}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"ok": False, "status": "timeout", "error": "Condition was not observed"}
        time.sleep(min(.03, remaining))
