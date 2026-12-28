"""Owner-only settings and private original-draft access on the existing command bus."""
from .store import Store

COMMANDS = frozenset({'connected_second_look_settings_command'})


def handle(backend, body):
    from ..connected_sessions.registry import ConnectedError
    store = Store(backend.root)
    if 'enabled' in body:
        if body['enabled'] is True and not store.settings()['validated']:
            raise ConnectedError('second_look_not_validated', 'Second look is still being measured and cannot be enabled yet.', 409)
        try:
            store.configure(enabled=body['enabled'])
        except ValueError as exc:
            raise ConnectedError('invalid_second_look_setting', str(exc), 400) from exc
    return store.summary()
