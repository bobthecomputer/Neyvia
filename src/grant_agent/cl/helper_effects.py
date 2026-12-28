"""Prove admission using the calling chat's helper and connected-run records."""
from .protocol import unwrap

SUPPORTED = {"neyvia.helper.start"}
OBSERVER = "neyvia.helper.list"


def snapshot_for(protocol, name, args):
    return None


def checks_for(protocol, name, args):
    if protocol.scope is not None and OBSERVER not in protocol.scope:
        return []

    def verify(arguments, value, previous):
        # A caller that names no requestId still gets one back, so the launch is checked by the answer's own.
        request = arguments.get("requestId") or (value or {}).get("requestId")
        if not request:
            return False
        observed = unwrap(protocol.gateway.call_native(OBSERVER, {"requestId": request}))
        helper = observed.get("helper") or {}
        return bool(observed.get("admitted") and helper.get("helperId")
                    and helper["helperId"] == (value or {}).get("helperId"))

    return [{"name": "linked-helper-admitted", "observer": True, "effect": True, "observerTool": OBSERVER,
             "subjectKey": "helper:" + (args.get("requestId") or args.get("title") or "new"), "subject": {"requestId": args.get("requestId")},
             "expectation": "helper.list has this helper under this chat, with its launch record", "check": verify}]
