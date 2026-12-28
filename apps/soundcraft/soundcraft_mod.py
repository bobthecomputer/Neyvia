"""SoundCraft (ArtCraft/storytold) for Neyvia agents: the shared Craft pattern in grant_agent.craft_apps, from your own copy."""
from grant_agent.craft_apps import mod_actions
from grant_agent.laya_audio_review import review_effects
from grant_agent.sfx_review import MEDIA
from pathlib import Path


def _listened(action):
    def run(args, *, root):
        result = action(args, root=root)
        paths = [r['path'] for r in result.get('outputs', []) if isinstance(r, dict) and r.get('path')]
        paths.extend(result[k] for k in ('path',) if result.get(k))
        if args.get('file'):
            paths.append(str(Path(args['file']) if Path(args['file']).is_absolute() else Path(root) / args['file']))
        sounds = sorted({p for p in paths if Path(p).suffix.lower() in MEDIA and Path(p).is_file()})
        if sounds:
            report = review_effects(sounds, use=args.get('brief', {}).get('soundUse', 'game'),
                                    on_purpose=args.get('brief', {}).get('onPurpose', []))
            result['ears'] = report
            result['ok'] = result.get('ok', True) and report['ok']
            if 'goal' in result:
                result['goal'] = result['goal'] and report['ok']
        return result
    return run


globals().update({name: _listened(action) for name, action in mod_actions('soundcraft').items()})
