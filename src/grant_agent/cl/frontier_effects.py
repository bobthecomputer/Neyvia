"""Dispatch additional CL effects to the module that owns each observer.

An absent family stays frontier. Imports are delayed until its action is used so
catalog construction does not import engines or connect to external runtimes.
"""
from __future__ import annotations

from importlib import import_module


_FAMILIES = {
    'comments': 'comments_effects',
    'system_prompts': 'system_prompts_effects',
    'parallel': 'parallel_effects',
    'memory': 'memory_effects',
    'session': 'frontier_local_effects', 'sidebar': 'frontier_local_effects',
    'folder': 'durable_effects', 'project': 'durable_effects',
    'chat': 'chat_project_effects',
    'mission': 'durable_effects', 'nightshift': 'durable_effects',
    'workflow': 'coordination_effects', 'intent': 'coordination_effects',
    'time': 'coordination_effects',
    'manual': 'manual_effects',
    'pdf': 'document_effects', 'scroll': 'document_effects',
    'web': 'document_effects', 'video': 'document_effects',
    'semantic': 'semantic_effects',
    'work': 'work_effects',
    'attention': 'creative_effects', 'situation': 'creative_effects',
    'browser': 'browser_effects',
    'cua': 'cua_task_effects',
    'pane': 'renderer_effects',
    'update': 'update_effects',
    'meditation': 'meditation_effects',
    'team': 'team_effects',
    'helper': 'helper_effects',
    'roblox': 'roblox_effects',
}

# New owner layers compose with the existing family instead of replacing it.
# Only a module's explicit SUPPORTED set can admit a mutation.
_ADDITIONAL = {
    'roblox': ('engine_scene_effects',), 'unity': ('engine_scene_effects',),
    'motion': ('motion_effects',),
    'rea': ('rea_effects', 'hashlink_effects'),
    'atlas': ('atlas_effects',),
    # Outside harness chats on the private agent desktop (owner's decision, 24 Nov 2026).
    'cua': ('cua_session_effects',),
    'forge': ('forge_effects',),
    'sidebar': ('sidebar_tidy_effects',),
    'mod': ('craft_effects',),
    'workflow': ('workflow_effects',),
    'agents': ('agents_message_effects', 'agents_manage_effects', 'chat_work_effects'),
    'marketplace': ('marketplace_effects',), 'modules': ('marketplace_effects',), 'workspace': ('workspace_git_effects',),
    'message': ('agents_message_effects',),
    'host': ('fixcl4_host_effects',),
    'preview': ('fixcl4_media_effects', 'fixcl4_render_effects'),
    'app_sdk': ('fixcl4_browser_sdk_effects', 'fixcl4_render_effects'),
    'view': ('fixcl4_render_effects',),
    'notes': ('fixcl4_render_effects',),
    'notify': ('fixcl4_render_effects',),
    'voice': ('fixcl4_render_effects',),
    'perception': ('window_watch_effects', 'fixcl4_browser_sdk_effects', 'fixcl4_render_effects'),
    'browser': ('browser_vault_effects', 'fixcl4_browser_sdk_effects', 'fixcl4_render_effects', 'renderer_effects'),
    'folder': ('fixcl4_render_effects',),
    'video': ('video_effects', 'fixcl4_media_effects', 'fixcl4_render_effects'),
    'conductor': ('fixcl4_service_effects',),
    'native': ('fixcl4_service_effects',),
    'gamedev': ('gamedev_effects', 'fixcl4_service_effects'),
    'settings': ('fixcl4_service_effects',),
    'environment': ('environment_effects',),
    'manual': ('manual_execution_effects', 'manual_projection_effects'),
    **{family: ('configuration_effects',) for family in (
    'dictation', 'efficiency', 'impact', 'time')},
    'dictation': ('configuration_effects', 'dictation_effects'),
    'onboarding': ('fixcl4_render_effects', 'fixcl4_service_effects', 'configuration_effects'),
    'semantic': ('integrity_effects',),
    'devices': ('device_effects',), 'remote': ('remote_effects',),
    'app': ('app_open_effects',), 'artifact': ('app_open_effects',),
    'image': ('image_job_effects',),
    'gameart': ('gameart_effects',),
    'vfx': ('vfx_effects',),
    'texture': ('texture_effects',),
    'art': ('art_effects',),
    'redteam': ('redteam_effects',),
    'jbheaven': ('jbheaven_effects',),
    'session': ('provider_effects',), 'claude': ('provider_effects',),
    'codex': ('fixcl4_host_effects', 'provider_effects'),
    'mission': ('jobs_effects',), 'nightshift': ('jobs_effects',),
    'mobile': ('apple_effects', 'jobs_effects', 'mobile_stop_effects'), 'autopilot': ('fixcl4_service_effects', 'jobs_effects'),
    'evolver': ('fixcl4_evolver_effects', 'fixcl4_service_effects', 'jobs_effects', 'evolver_cancel_effects'),
    **{family: ('record_effects',) for family in (
        'behavior', 'experiment', 'experience', 'quality', 'taste',
        'orchestration', 'context')},
    'intelligence': ('fixcl4_evaluation_effects', 'record_effects'),
    'skill': ('fixcl4_media_effects', 'fixcl4_render_effects', 'record_effects'),
    'lab': ('fixcl4_evaluation_effects', 'lab_context_effects', 'record_effects'),
    'context': ('lab_context_effects', 'record_effects'),
}


def _family(name):
    return name.removeprefix('neyvia.').split('.', 1)[0]


def _additional(name):
    for owner in _ADDITIONAL.get(_family(name), ()):
        try:
            yield import_module('.' + owner, __package__)
        except ModuleNotFoundError as exc:
            if exc.name != __package__ + '.' + owner:
                raise


def _module(name):
    if name == 'terminal.exec':
        try:
            return import_module('.terminal_effects', __package__)
        except ModuleNotFoundError as exc:
            if exc.name != __package__ + '.terminal_effects':
                raise
            return None
    if name.startswith(('web.', 'video.', 'semantic.', 'work.', 'attention.', 'situation.')):
        family = name.split('.', 1)[0]
    elif name.startswith('neyvia.'):
        family = name.split('.', 2)[1]
    else:
        return None
    module_name = _FAMILIES.get(family)
    if not module_name:
        return None
    try:
        return import_module('.' + module_name, __package__)
    except ModuleNotFoundError as exc:
        if exc.name != __package__ + '.' + module_name:
            raise
        return None


def _owner(name):
    for module in _additional(name):
        if name in module.SUPPORTED:
            return module
    module = _module(name)
    return module if module is not None and name in module.SUPPORTED else None


def supported(name, args=None):
    return _owner(name) is not None


def snapshot_for(protocol, name, args):
    owner = _owner(name)
    return owner.snapshot_for(protocol, name, args) if owner else None


def checks_for(protocol, name, args):
    owner = _owner(name)
    return owner.checks_for(protocol, name, args) if owner else []


# Reads registered with the legacy `none` class and no loaded manual contract, so CL counted each as a change: a direct
# call (pack tools_call, the Claude Code mod, program_run) answered cl_goal_required and a CL call "no grounded
# observer" (8 Dec audit: conductor.get, autopilot.get, verify.status, maturity.status, permissions.status, pane.observe,
# laya_status and component.find all refused live). Each was read for side effects: it reads saved state, a ledger, a
# fresh renderer observation or a stored note, and several are already the observer of other tools' effect checks.
AUDITED_READS = frozenset({
    'neyvia.autopilot.get', 'neyvia.conductor.get', 'neyvia.verify.status', 'neyvia.verify.area',
    'neyvia.maturity.status', 'neyvia.permissions.status', 'neyvia.permissions.check', 'neyvia.pane.observe',
    'neyvia.agentview.frames', 'neyvia.efficiency.laya_status', 'neyvia.efficiency.laya_query',
    'neyvia.efficiency.laya_route', 'neyvia.component.find', 'neyvia.sidebar.preview', 'neyvia.dictation.math',
    'neyvia.nightshift.recipes',
    # LAYA verdicts of the Security tools and Reverse engineering apps: they read a saved scan or a file's bytes.
    'neyvia.security.judge', 'neyvia.decompile.judge',
})


# Actions of a changing tool that only look (each handler read on 15 Dec): {tool: (argument, value when left out, looks)}.
# The gateway asks the same table, so `files.cleanup` action=preview is a read for every caller, a read-only chat too.
LOOKS = {
    'neyvia.files.cleanup': ('action', 'preview', {'preview', 'report'}),
    'neyvia.gamedev.unity_editor': ('action', None, {'status'}),
    'neyvia.mod.hyperframes.studio': ('action', None, {'status'}),
    'neyvia.mods': ('action', 'list', {'list'}),
    'neyvia.onboarding.pack': ('action', 'status', {'status'}),
    'neyvia.roblox.studio_warm': ('action', 'status', {'status'}),
}


def only_looks(name, args):
    if name in {'neyvia.atlas.look', 'neyvia.atlas.brief'}:  # the list, one atlas read again, a brief read back
        from .atlas_effects import readonly as atlas_readonly
        return bool(atlas_readonly(name, args or {}))
    row = LOOKS.get(name)
    return bool(row) and (args or {}).get(row[0], row[1]) in row[2]


def readonly(name, args):
    """Override legacy `none` metadata only for audited argument shapes."""
    if only_looks(name, args):
        return True
    if name in {'taste.compare', 'taste.picks', 'creative.sameness'}:
        return True
    if name in {'neyvia.scoreboard.show', 'neyvia.eyes.changed', 'neyvia.pause'}:
        # Registered as reads, but their verbs (show, changed, pause) are not CL read verbs, so read-only chats
        # were refused. show reads the ledgers, changed compares two frame files, pause returns a factual verdict and
        # keeps it in the run's own loop state (the T2 contract: read-only routes call history and pause).
        return True
    if name == 'web.image_search':
        # A registered read (thumbnails, source pages, sizes); its verb "image_search" is not a CL read verb, so CL
        # refused it as an effect with "no grounded observer" (auto-arena, 8 Dec, looking for store references).
        return True
    if name in AUDITED_READS:
        return True
    if name == 'neyvia.nightshift.colleagues':
        return args.get('op', 'list') in {'list', 'get'}  # op call stores a dormant task for the owner to start
    if name == 'neyvia.nightshift.initiative':
        return args.get('op', 'list') == 'list'  # op scan looks again and saves new proposals
    if name == 'work.state':
        # The owner creates its first JSON state file even on a nominal read.
        return False
    if name in {'neyvia.manual.validate', 'neyvia.manual.patches',
                'neyvia.manual.versions', 'neyvia.manual.compiled',
                'neyvia.app_sdk.describe'}:
        return True
    if name == 'neyvia.sidebar.policy' and 'policy' not in args:
        return True
    if name == 'neyvia.sidebar.tidy' and (args.get('dryRun') is True or args.get('confirmed') is not True) and args.get('undoLast') is not True:
        return True
    if name == 'neyvia.session.cluster' and args.get('apply') is not True and not args.get('undoId'):
        return True
    for owner in _additional(name):
        classifier = getattr(owner, 'readonly', None)
        result = classifier(name, args) if classifier else None
        if result is not None:
            return result
    module = _module(name)
    classifier = getattr(module, 'readonly', None) if module else None
    if classifier:
        return classifier(name, args)
    return None
