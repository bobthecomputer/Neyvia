"""CL effect family for Image Studio's working half (plan 37, B14): jobs, upscale and stopping a job.

Every long Image Studio operation is a job that writes its receipt into image:jobs (neyvia.image.job reads it).
A job action is observed through that receipt, reread after the call: a job that did not exist before, of the
requested kind, started with the requested arguments, and (for wait=true) settled done with a non-empty result
whose image files still have the bytes the receipt names. Upscale is synchronous: the new requested image has the
old one as parent, exactly factor times its size, and its file has the published bytes. Stop is observed as the
job settling cancelled, or still running with the stop recorded as its newest step. Generate (after the owner's
approval of the exact request or of the whole project) is observed as the image:generation receipt for that requestId
carrying the request's fingerprint, new or replayed, running or completed. Whether a picture is any good
is never this adapter's call: procedures add LAYA's pixel check (neyvia.image.check) and the job goal (job-done).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

JOBS = {'neyvia.image.edit': 'edit', 'neyvia.image.inpaint': 'inpaint', 'neyvia.image.variations': 'variations', 'neyvia.image.directions': 'directions',
        'neyvia.image.hillclimb': 'hillclimb', 'neyvia.image.assets': 'assets', 'neyvia.image.model3d': 'model3d'}
SUPPORTED = set(JOBS) | {'neyvia.image.upscale', 'neyvia.image.job_cancel', 'neyvia.image.generate'}
# Arguments the job receipt keeps as given (others are normalised: paths resolved, defaults filled).
COMPARED = ('prompt', 'goal', 'kind', 'count', 'iterations', 'judge')
READS = {'neyvia.image.check', 'neyvia.image.compare', 'neyvia.image.job', 'neyvia.image.jobs', 'neyvia.image.library',
         'neyvia.image.readiness'}


def readonly(name, args):
    # Image Studio's observers only decode files or read the bus and answer; none writes, publishes or emits:
    # LAYA's pixel check runs judge_file with record off, compare is two inspects, job/jobs/library read the bus
    # (job falls back to its receipt file without creating folders), readiness runs `codex login status` and
    # looks for Blender. Their verbs are not in the protocol's read-verb list, so they are named here.
    return True if name in READS else None


def _service(protocol):
    from ..neyvia_workspace_tools import workspace_for
    return workspace_for(protocol.gateway.root)


def _jobs(protocol):
    from ..neyvia_image_studio import _jobs as jobs
    return jobs(_service(protocol))


def _sha(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _requested(protocol):
    row = _service(protocol).bus.get('image:requested')
    return dict(row) if isinstance(row, dict) else None


def _generations(protocol):
    row = _service(protocol).bus.get('image:generation', {})
    return dict(row) if isinstance(row, dict) else {}


def snapshot_for(protocol, name, args):
    return {'jobs': sorted(_jobs(protocol)), 'requested': _requested(protocol), 'generations': sorted(_generations(protocol)),
            'job': dict(_jobs(protocol).get(str(args.get('id') or '')) or {}) if name == 'neyvia.image.job_cancel' else None}


def _files_intact(result):
    """Every image a finished job names still has the bytes its receipt recorded."""
    assets = []
    for key in ('asset', 'preview'):
        if isinstance(result.get(key), dict):
            assets.append(result[key])
    assets += [row['asset'] for row in result.get('candidates') or [] if row.get('ok') and isinstance(row.get('asset'), dict)]
    if isinstance(result.get('best'), dict):
        assets.append(result['best'])
    return all(row.get('path') and _sha(row['path']) == row.get('sha256') for row in assets if row.get('sha256'))


def _job_started(protocol, name, arguments, value, previous):
    identity = value.get('jobId') or value.get('id')
    if not identity or identity in previous['jobs']:
        return False
    job = _jobs(protocol).get(identity)
    if not job or job.get('kind') != JOBS[name]:
        return False
    started = job.get('args') or {}
    same = lambda a, b: (a.strip() == b.strip()) if isinstance(a, str) and isinstance(b, str) else a == b
    if any(key in arguments and not same(started.get(key), arguments[key]) for key in COMPARED):
        return False
    if arguments.get('wait'):
        result = job.get('result')
        return (job.get('status') == 'done' and value.get('status') == 'done' and isinstance(result, dict) and bool(result)
                and _files_intact(result))
    return job.get('status') in {'running', 'done', 'failed', 'cancelled'} and value.get('status') == 'running'


def _upscaled(protocol, arguments, value, previous):
    before, after = previous.get('requested'), _requested(protocol)
    factor = arguments.get('factor', 2)
    if not before or not after or after.get('sha256') == before.get('sha256'):
        return False
    return (after.get('parentSha256') == before['sha256'] and after.get('operation') == 'upscale'
            and after.get('dimensions') == {'width': before['dimensions']['width'] * factor, 'height': before['dimensions']['height'] * factor}
            and _sha(after['path']) == after['sha256'] and (value.get('asset') or {}).get('sha256') == after['sha256'])


def _generated(protocol, arguments, value, previous):
    import json
    identity, payload = arguments.get('requestId'), arguments.get('request')
    receipt = _generations(protocol).get(identity) if isinstance(identity, str) else None
    if not receipt or not isinstance(payload, dict) or value.get('ok') is not True:
        return False
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    fresh = identity not in previous.get('generations', [])
    return (receipt.get('fingerprint') == fingerprint and receipt.get('status') in {'running', 'completed'}
            and (fresh or value.get('replayed') is True))


def _stopped(protocol, arguments, value, previous):
    from ..neyvia_image_studio import _CANCEL
    identity = str(arguments.get('id') or '')
    before, job = previous.get('job') or {}, _jobs(protocol).get(identity) or {}
    if before.get('status') != 'running' or value.get('status') != 'stopping':
        return False
    if job.get('status') == 'cancelled':
        return True
    steps = job.get('steps') or []
    return (job.get('status') == 'running' and identity in _CANCEL and len(steps) > len(before.get('steps') or [])
            and str(steps[-1].get('text', '')).startswith('Stop requested'))


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        if not isinstance(value, dict) or not isinstance(previous, dict):
            return False
        try:
            if name in JOBS:
                return _job_started(protocol, name, arguments, value, previous)
            if name == 'neyvia.image.upscale':
                return _upscaled(protocol, arguments, value, previous)
            if name == 'neyvia.image.generate':
                return _generated(protocol, arguments, value, previous)
            return _stopped(protocol, arguments, value, previous)
        except (KeyError, TypeError, ValueError):
            return False

    expectation = ('A new job receipt of the requested kind and arguments; with wait, settled done with a non-empty result whose files keep their bytes'
                   if name in JOBS else 'The new current image is the old one scaled exactly by the factor, with the old one as parent'
                   if name == 'neyvia.image.upscale' else 'The image:generation receipt for this requestId has the request fingerprint, running or completed'
                   if name == 'neyvia.image.generate' else 'The job settles cancelled or records the stop as its newest step')
    subject = ('image-job:' + JOBS[name] if name in JOBS else 'image:requested' if name == 'neyvia.image.upscale'
               else 'image-generation:' + str(args.get('requestId') or '') if name == 'neyvia.image.generate' else 'image-job:' + str(args.get('id') or ''))

    def bind(arguments, value, previous):
        # A job that published a new current image (edit, inpaint, the best of a climb) supersedes the earlier
        # open/resize/upscale binding of the current image, exactly as those supersede each other.
        if name in JOBS:
            before, after = (previous or {}).get('requested') or {}, _requested(protocol) or {}
            if after.get('sha256') and after.get('sha256') != before.get('sha256') and after.get('jobId') == (value.get('jobId') or value.get('id')):
                return 'image:requested'
            return 'image-job:' + str(value.get('jobId') or value.get('id') or JOBS[name])
        return subject
    return [{'name': 'image-studio-job-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': subject, 'bindSubject': bind, 'subject': {key: args[key] for key in args if key != 'wait'},
             'observerTool': 'neyvia.image.state' if name in {'neyvia.image.upscale', 'neyvia.image.generate'} else 'neyvia.image.job',
             'expectation': expectation, 'check': verify}]
