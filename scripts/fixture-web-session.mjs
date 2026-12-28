// Python for a verify script's disposable FluxioWebBackend. `owner_backend(root, name)` makes the owner account the way a
// first start does and returns the backend with that owner's Cookie header; only the owner may run agents, tools and
// settings. `sign_in(backend, name)` adds another person's account the way the account screen does. The web server only
// accepts sessions from its own store (web_auth_sessions), each bound to an account that exists.
export const SIGN_IN = String.raw`
def owner_backend(root, username):
    from grant_agent.web_backend import FluxioWebBackend, ensure_admin_config
    _, password = ensure_admin_config(root, username=username)
    backend = FluxioWebBackend(root, root)
    return backend, _cookie(backend, username, password)
def sign_in(backend, username):
    import secrets
    from grant_agent.neyvia_accounts import update_account
    password = secrets.token_urlsafe(24)
    update_account(backend, {'username': backend.username}, {'op': 'create', 'username': username, 'password': password})
    return _cookie(backend, username, password)
def _cookie(backend, username, password):
    from grant_agent.web_backend import SESSION_COOKIE_NAME
    token = backend.login({'username': username, 'password': password})
    assert token, 'fixture sign-in refused'
    return SESSION_COOKIE_NAME + '=' + token
`;
