"""Headless, isolated human-style preview journeys with per-step LAYA geometry.

Input is a JSON manifest, not executable browser code. Never borrows the owner's
profile. Screenshots, visible text and measured observations survive a failed step.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
from urllib.parse import quote, urljoin, urlsplit

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
from grant_agent.laya_glance import LAYOUT_PROBE, layout_glance

VIEWPORTS = {'desktop': (1440, 900), 'phone': (390, 844)}
CONTROL = ('role', 'name', 'label', 'text')
FIELDS = {'open': ('path',), 'click': CONTROL, 'tap': CONTROL, 'dictation': (*CONTROL, 'readyText', 'transcriptText'),
          'type': (*CONTROL, 'value', 'replace', 'keyDelayMs'), 'press': (*CONTROL, 'key'), 'wait': ('text',), 'read': ('contains',), 'settle': ()}


def check_steps(steps):
    """A field that no step reads, such as a misspelt "contains", would let a check pass that never ran."""
    for number, step in enumerate(steps, 1):
        action = step.get('action')
        if action not in FIELDS:
            raise ValueError(f'Step {number}: unknown action {action}. The actions are ' + ', '.join(FIELDS))
        known = ('action', *FIELDS[action], 'timeoutMs', 'settleMs')
        strange = [field for field in step if field not in known]
        if strange:
            raise ValueError(f'Step {number} ({action}) does not know {", ".join(strange)}. It takes ' + ', '.join(known[1:]))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def target(page, step):
    """Visible, named controls only: ambiguous selectors fail instead of guessing."""
    if step.get('role'):
        return page.get_by_role(step['role'], name=step.get('name', ''), exact=True)
    if step.get('label'):
        return page.get_by_label(step['label'], exact=True)
    if step.get('text'):
        return page.get_by_text(step['text'], exact=True)
    raise ValueError('A role/name, label or visible text is required')


def settle(page, timeout_ms=8000, quiet_ms=300):
    """Wait for stable visible layout/text, not networkidle (apps keep polling).

    Bounded because a spinner/animation can otherwise hang a journey forever.
    The caller can increase settleMs for a genuinely slow screen.
    """
    from playwright.sync_api import Error
    end, last, since = time.monotonic() + timeout_ms / 1000, None, time.monotonic()
    while time.monotonic() < end:
        try:
            startup, state = page.evaluate("""() => {
              const t=(document.body?.innerText||'').trim();
              const startup=!t || (/Opening your workspace|^Loading(?:[.…]*)$/i.test(t) && t.length<160);
              const controls=[...document.querySelectorAll('button,input,textarea,[role=button]')].map(e=>{
                const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height,e.value,e.disabled];});
              return [startup,JSON.stringify([performance.timeOrigin,document.readyState,document.fonts.status,t,controls])];
            }""")
        except Error as exc:
            if "Execution context was destroyed" not in str(exc):
                raise
            startup, state = True, None
        if startup:
            last, since = None, time.monotonic()
        elif state != last:
            last, since = state, time.monotonic()
        elif time.monotonic() - since >= quiet_ms / 1000:
            return True
        page.wait_for_timeout(75)
    return False


def force_capture_scheme(context, scheme):
    """Override only this disposable context, including the server settings reply.

    No settings write is sent. Reject settings writes in this capture context so
    a page auto-save cannot persist the temporary preference.
    """
    theme, setting = ('light', 'morning') if scheme == 'light' else ('dark', 'forest')
    context.add_init_script("localStorage.setItem('nx.os.theme', JSON.stringify(" + json.dumps(theme) + '));')
    receipts = []

    def intercept(route):
        try:
            body = route.request.post_data_json or {}
        except Exception:
            body = {}
        command = body.get('command') if isinstance(body, dict) else None
        if command == 'settings_update_command':
            receipts.append({'command': command, 'blocked': True})
            route.fulfill(status=409, json={'ok': False, 'error': 'Capture-only theme; settings were not saved.'})
        elif command == 'settings_get_command':
            try:
                response = route.fetch()
                data = response.json()
                record = data.get('data', data)
                # The canonical command returns {revision, settings:{theme,...}}.
                prefs = record.get('settings', record)
                if not response.ok or data.get('ok') is False or 'theme' not in prefs:
                    receipts.append({'command': command, 'captureError': 'Settings reply did not contain a theme'})
                    route.fulfill(response=response)
                    return
                original = prefs['theme']
                prefs['theme'] = setting
                route.fulfill(response=response, json=data)
                receipts.append({'command': command, 'original': original, 'captured': setting})
            except Exception as exc:
                # Playwright exception dumps include Cookie headers. Keep only
                # the exception type, including on context shutdown.
                receipts.append({'command': command, 'captureError': type(exc).__name__})
                try:
                    route.abort()
                except Exception:
                    pass
        else:
            route.continue_()
    context.route('**/api/backend', intercept)
    return receipts


def wait_for_capture_scheme(page, scheme, receipts, timeout_ms=30000):
    """Neyvia must consume its canonical settings reply, not just localStorage."""
    if not page.locator('[data-nx-theme]').count():
        return
    end = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < end:
        if any(r.get('captured') for r in receipts):
            expected = 'light' if scheme == 'light' else 'dark'
            page.locator('[data-nx-theme=' + expected + ']').wait_for(state='visible')
            return
        page.wait_for_timeout(100)
    raise RuntimeError('Capture did not observe the canonical settings reply; theme is unverified')


OWN_SCREEN = 'The page led to Neyvia itself, which shows every chat of the person, so nothing of it was read or saved'


def of_neyvia(manifest, *, previews=False):
    """Whether this walk was made for one of Neyvia's own screens, with ``previews`` also for an app somebody builds with it.
    This process is told where Neyvia runs by the manifest only."""
    from grant_agent import browser_site_policy
    from grant_agent.local_browser_authority import own_screen
    if port := urlsplit(manifest.get('backendUrl') or '').port:
        browser_site_policy.SERVICE_PORTS.add(port)
    return (browser_site_policy.own_service if previews else own_screen)(manifest['url'])


def keep_out(page, manifest, held=None):
    """A walk made for any other page never arrives at Neyvia's own screens, also not by a redirect, a click or a frame.
    Returns the check to make before anything of the page is read or saved, and the addresses that were not shown. ``held``:
    those of an earlier page in this browser, whose rule goes on for every later one."""
    if of_neyvia(manifest):
        return (lambda: None), []
    from grant_agent.local_browser_authority import hold_requests, own_screen, page_rule
    from grant_agent.native_access import address_refusal
    folder = manifest.get('pageFolder')  # the only folder this chat may see pages of, when there is one

    def refusal(address):
        return OWN_SCREEN if own_screen(address) else address_refusal(folder, address) if folder else ''
    refused = held
    if held is None:
        with page_rule(refusal) as refused:
            hold_requests(page)  # the whole browser, until it closes

    def check():
        nowhere = not page.url.startswith(('http:', 'https:', 'file:'))  # the browser's own page for what it was not given
        if why := next((why for address in (page.url, *(refused if nowhere else ())) if (why := refusal(address))), ''):
            raise PermissionError(why)
    return check, refused


def said(exc, check):
    """What went wrong, in one line: when the page was kept out, why, rather than the browser's own code for that."""
    try:
        check()
    except PermissionError as why:
        exc = why
    return str(exc).splitlines()[0]


def prepare_context(context, manifest):
    """Use only the host-selected loopback bridge, never an owner's browser profile. Only a walk of Neyvia itself is signed
    in: a cookie for this computer goes to every page on it, whatever its port. An app somebody builds is served by Neyvia
    too: its short address leads a browser that is signed in to the app, which runs apart from that sign-in."""
    backend = manifest.get('backendUrl')
    if not backend or not of_neyvia(manifest, previews=True):
        return
    parsed = urlsplit(backend)
    if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1') or parsed.username or parsed.password:
        raise ValueError('Preview session bridge must be the host-selected credential-free loopback service')
    response = context.request.post(backend.rstrip('/') + '/api/auth/local-session', data={})
    if not response.ok:
        raise RuntimeError('The local preview session could not be established: HTTP ' + str(response.status))


def perform(page, step, *, phone=False):
    action = step['action']
    timeout = int(step.get('timeoutMs', 8000))
    page.set_default_timeout(timeout)
    if action in ('click', 'tap', 'dictation'):
        control = target(page, step)
        if action == 'tap' or phone:
            control.tap()
        else:
            control.click()
        if action == 'dictation':
            # A click alone does not prove the engine became ready or transcribed.
            ready = step.get('readyText')
            if not ready:
                raise ValueError('Dictation requires readyText (and optionally transcriptText); a mic click is not proof')
            try:
                page.get_by_text(ready, exact=True).wait_for(state='visible', timeout=timeout)
            except Exception as exc:
                raise RuntimeError('dictation-warm-up: readiness did not appear within ' + str(timeout) + ' ms') from exc
            if step.get('transcriptText'):
                page.get_by_text(step['transcriptText'], exact=True).wait_for(state='visible', timeout=timeout)
            return {'readinessObserved': True, 'audioTranscriptionProven': bool(step.get('transcriptText'))}
    elif action == 'type':
        control = target(page, step)
        control.click()
        if step.get('replace', False):
            control.press('ControlOrMeta+A')
            control.press('Backspace')
        control.press_sequentially(str(step['value']), delay=int(step.get('keyDelayMs', 25)))
    elif action == 'press':
        target(page, step).press(step['key'])
    elif action == 'wait':
        page.get_by_text(step['text'], exact=True).wait_for(state='visible', timeout=timeout)
    elif action == 'read':
        scene = page.evaluate(LAYOUT_PROBE)
        visible = '\n'.join(n['attributes'].get('text', '') for n in scene['nodes'] if n['measurements'].get('onScreen'))
        if step.get('contains') and step['contains'] not in visible:
            raise RuntimeError('Expected visible text absent: ' + step['contains'])
    elif action == 'settle':
        pass
    else:
        raise ValueError('Unknown journey action: ' + str(action))
    return {}


def installed_browser():
    """Edge comes with Windows; anywhere else, the Chrome, Edge or Chromium that is installed."""
    from grant_agent.chromium_review import _browser_executable
    return {'channel': 'msedge'} if sys.platform == 'win32' else {'executable_path': str(_browser_executable())}


def run(manifest, output_dir):
    from playwright.sync_api import sync_playwright
    url = manifest['url']
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https', 'file') or parsed.username or parsed.password:
        raise ValueError('Use a credential-free http(s) or file URL')
    viewport = manifest.get('viewport', 'desktop')
    width, height = VIEWPORTS[viewport]
    output = Path(output_dir).resolve()
    if parsed.scheme == 'file' and parsed.netloc not in ('', 'localhost'):
        raise ValueError('Remote file shares are not local preview pages')
    check_steps(manifest.get('steps', []))
    output.mkdir(parents=True, exist_ok=True)
    result = {'schema': 'neyvia.human-journey.v1', 'url': url, 'viewport': viewport,
              'steps': [], 'findings': [], 'errors': [], 'headless': True,
              'boundary': 'Fresh browser context; real input events; dictation readiness is not audio-quality proof.'}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**installed_browser(), headless=True)
        try:
            # pageScheme sets only the page colour scheme; colorScheme also overrides Neyvia's own theme reply.
            context = browser.new_context(viewport={'width': width, 'height': height}, has_touch=viewport == 'phone',
                                          color_scheme=manifest.get('colorScheme') or manifest.get('pageScheme', 'dark'))
            prepare_context(context, manifest)
            if manifest.get('colorScheme'):
                result['captureSettings'] = force_capture_scheme(context, manifest['colorScheme'])
            page = context.new_page()
            page.on('pageerror', lambda error: result['errors'].append(str(error)))
            check, refused = keep_out(page, manifest)
            steps = [{'action': 'open'}] + manifest.get('steps', [])
            for index, step in enumerate(steps):
                started = time.perf_counter()
                row = {'index': index, 'action': step['action'], 'ok': True}
                try:
                    if step['action'] == 'open':
                        # path opens another page of the same site; without it the entry page is reloaded.
                        address = urljoin(url, quote(str(step['path']).replace(chr(92), '/'))) if step.get('path') else url
                        if urlsplit(address)[:2] != parsed[:2]:
                            raise ValueError('An open step stays on the site of the journey')
                        response = page.goto(address, wait_until='domcontentloaded', timeout=int(manifest.get('openTimeoutMs', 30000)))
                        if response and response.status >= 400:
                            raise RuntimeError('HTTP ' + str(response.status))
                        if manifest.get('waitFor'):
                            page.wait_for_selector(manifest['waitFor'], state='visible')
                    else:
                        row.update(perform(page, step, phone=viewport == 'phone'))
                except Exception as exc:
                    row.update(ok=False, error=said(exc, check))
                try:
                    check()
                    row['settled'] = settle(page, int(step.get('settleMs', 8000)))
                    check()  # a page can lead on while it settles
                    if step['action'] == 'open' and manifest.get('colorScheme'):
                        wait_for_capture_scheme(page, manifest['colorScheme'], result['captureSettings'])
                    if not row['settled']:
                        row.update(ok=False, error=row.get('error', 'Screen did not settle'))
                    row['scene'] = page.evaluate(LAYOUT_PROBE)
                    row['visibleText'] = '\n'.join(n['attributes'].get('text', '') for n in row['scene']['nodes']
                                                   if n['measurements'].get('onScreen'))
                    row['laya'] = layout_glance(row['scene'])
                    row['findings'] = row['laya']['findings']
                    result['findings'].extend({'step': index, **finding} for finding in row['findings'])
                    shot = output / f'{index:02d}-{step["action"]}.png'
                    page.screenshot(path=str(shot), full_page=False)
                    row['screenshot'] = {'path': str(shot), 'sha256': hashlib.sha256(shot.read_bytes()).hexdigest()}
                    row['theme'] = page.evaluate("() => ({theme:document.querySelector('[data-nx-theme]')?.getAttribute('data-nx-theme') || document.querySelector('[data-theme]')?.getAttribute('data-theme'),scheme:getComputedStyle(document.documentElement).colorScheme})")
                except Exception as exc:
                    row.update(ok=False, observationError=str(exc).splitlines()[0])
                row['durationMs'] = round((time.perf_counter() - started) * 1000)
                result['steps'].append(row)
                write_json(output / 'journey-report.json', result)
                if not row['ok'] and not manifest.get('continueOnFailure', False):
                    break
        finally:
            browser.close()
    if refused:
        result['notShown'] = refused[:10]
    result['passed'] = all(row['ok'] for row in result['steps']) and not result['findings'] and not result['errors']
    result['report'] = str(output / 'journey-report.json')
    write_json(result['report'], result)
    return result


def capture(manifest, output_dir):
    """The existing taste lens, with a capture-only scheme override."""
    from playwright.sync_api import sync_playwright
    from grant_agent.taste_lens import PROBE_SCRIPT, TASTE_LENS_SCHEMA, evaluate
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    measurements, screenshots, settings, refused = {}, {}, [], None
    scheme = manifest['colorScheme']
    parsed = urlsplit(manifest['url'])
    if parsed.scheme not in ('http', 'https', 'file') or parsed.username or parsed.password:
        raise ValueError('Use a credential-free http(s) or file URL')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**installed_browser(), headless=True)
        try:
            for name, (width, height) in VIEWPORTS.items():
                if name not in manifest.get('viewports', VIEWPORTS):
                    continue
                with browser.new_context(viewport={'width': width, 'height': height}, color_scheme=scheme) as context:
                    prepare_context(context, manifest)
                    receipts = force_capture_scheme(context, scheme)
                    settings.append(receipts)
                    page = context.new_page()
                    check, refused = keep_out(page, manifest, refused)
                    try:
                        response = page.goto(manifest['url'], wait_until='domcontentloaded')
                        check()
                        if response and response.status >= 400:
                            raise RuntimeError('HTTP ' + str(response.status))
                        if manifest.get('waitFor'):
                            page.wait_for_selector(manifest['waitFor'])
                        if not settle(page):
                            raise RuntimeError('Screen did not settle')
                        check()  # a page can lead on while it settles
                        wait_for_capture_scheme(page, scheme, receipts)
                        path = output / (name + '.png')
                        page.screenshot(path=str(path))
                        measurements[name] = page.evaluate(PROBE_SCRIPT)
                        screenshots[name] = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                                             'width': width, 'height': height}
                    except Exception as exc:
                        measurements[name] = {'error': said(exc, check)}
        finally:
            browser.close()
    result = {**evaluate(measurements), 'schema': TASTE_LENS_SCHEMA, 'url': manifest['url'], 'colorScheme': scheme,
              'measurements': measurements, 'screenshots': screenshots, 'captureSettings': settings,
              'report': str(output / 'taste-report.json'), **({'notShown': refused[:10]} if refused else {})}
    result['passed'] = result['gate'] == 'clear' and all('error' not in m for m in measurements.values())
    write_json(result['report'], result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding='utf-8-sig'))
    for name in ('journey-report.json', 'taste-report.json'):  # an earlier try in this folder never answers for this one
        (args.output / name).unlink(missing_ok=True)
    result = (capture if manifest.get('capture') else run)(manifest, args.output)
    print(json.dumps({k: v for k, v in result.items() if k != 'steps'}, ensure_ascii=False))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
