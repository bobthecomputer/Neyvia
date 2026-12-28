"""The Craft suite: link and check every ArtCraft app from your own copies (grant_agent.craft_apps)."""
from grant_agent.craft_apps import suite_link, suite_status


def status(args, *, root):
    return suite_status(args, root=root)


def link(args, *, root):
    return suite_link(args, root=root)


def artcraft_status(args, *, root):
    from grant_agent.craft_gui import artcraft_status as status
    return status(root)


def artcraft_link(args, *, root):
    from grant_agent.craft_gui import artcraft_link as link
    return link(args["path"], root)


def artcraft_window(args, *, root):
    from pathlib import Path
    from grant_agent.craft_gui import window
    out = args.get("out")
    out = str(out if Path(out).is_absolute() else Path(root) / out) if out else None
    return window("artcraft", None, root=root, out=out, expect=args.get("expect"))
