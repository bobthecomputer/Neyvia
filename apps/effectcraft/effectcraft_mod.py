"""EffectCraft (ArtCraft/storytold) for Neyvia agents: the shared Craft pattern in grant_agent.craft_apps, from your own copy."""
from grant_agent.craft_apps import mod_actions

globals().update(mod_actions('effectcraft'))


def _review_export(action, function):
    def observed(args, *, root):
        from grant_agent.eyes import invoke
        return invoke(root, 'mod.effectcraft.'+action, {**args, 'effects': True}, lambda: function(args, root=root))
    return observed


for _action in ('run', 'convert', 'sprite', 'title', 'verify'):
    # Mod entry points are also used directly, outside the native tool registry.
    _name=_action
    if _name in globals():
        globals()[_name]=_review_export(_action,globals()[_name])
