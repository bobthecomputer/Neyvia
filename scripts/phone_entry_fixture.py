"""Disposable Tailscale Serve / peer adapters for the production phone router.

PC application backends are real disposable services. Only transport identity,
TLS and the existing pair grant are simulated; never bind this fixture publicly.
"""
import argparse
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import sys
from http.server import ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument('--root', required=True)
parser.add_argument('--build', required=True)
parser.add_argument('--port', type=int, required=True)
parser.add_argument('--a', type=int, required=True)
parser.add_argument('--b', type=int, required=True)
args = parser.parse_args()
repo = Path(__file__).resolve().parents[1]
root = Path(args.root).resolve()
if not root.is_relative_to(repo / '.agent_control/proofs') or any(port == 47881 for port in (args.port, args.a, args.b)):
    raise ValueError('Use disposable state and service ports')
sys.path.insert(0, str(repo / 'src'))
from grant_agent.phone_entry import Entry, PC, make_handler

origin = 'https://entry.fixture.ts.net:8443'
pcs = [PC('desktop', 'Study desktop', 'https://desktop.fixture.ts.net:8443', 'node-a', 'fixture-token'),
       PC('laptop', 'Study laptop', 'https://laptop.fixture.ts.net:8443', 'node-b', 'fixture-token')]
ports = {pcs[0].origin: args.a, pcs[1].origin: args.b}


class PeerReply:
    def __init__(self, ok):
        self.status = 200 if ok else 503
        self.body = io.BytesIO(json.dumps({'neyvia': ok, 'network': ok}).encode())
    def read(self, size): return self.body.read(size)


class Connection(HTTPConnection):
    def __init__(self, target, **kwargs):
        self.target = target
        self.peer = False
        if json.loads((root / 'availability.json').read_text()).get(target) is False:
            raise ConnectionRefusedError('Disposable PC is off')
        super().__init__('127.0.0.1', ports[target], **kwargs)

    def request(self, method, route, *more, **kwargs):
        if route == '/api/peer/v1/network/check':
            self.peer = True
            return super().request('GET', '/api/health')
        return super().request(method, route, *more, **kwargs)

    def putheader(self, key, value):
        if key.lower() == 'host': value = f'127.0.0.1:{ports[self.target]}'
        if key.lower() == 'origin': value = f'http://127.0.0.1:{ports[self.target]}'
        return super().putheader(key, value)

    def getresponse(self):
        response = super().getresponse()
        if self.peer:
            ok = response.status == 200
            response.read()
            return PeerReply(ok)
        return response


entry = Entry(origin, pcs, args.build, connector=lambda target, **kwargs: Connection(target, **kwargs),
              nodes=lambda: {'node-a': 'desktop.fixture.ts.net', 'node-b': 'laptop.fixture.ts.net'},
              owner=lambda headers: headers.get('Tailscale-User-Login') == 'fixture-owner')
ProductionHandler = make_handler(entry)


class FixtureServe(ProductionHandler):
    def parse_request(self):
        if not super().parse_request(): return False
        # Simulate Serve overwriting caller identity. A saved disposable sign-in
        # is required; URL query parameters never grant identity.
        signed_in = 'phone_fixture=owner' in self.headers.get('Cookie', '')
        for name in ['Host', 'X-Forwarded-Proto', 'Tailscale-User-Login']:
            while name in self.headers: del self.headers[name]
        self.headers['Host'] = origin.split('//')[1]
        self.headers['X-Forwarded-Proto'] = 'https'
        if signed_in: self.headers['Tailscale-User-Login'] = 'fixture-owner'
        if self.headers.get('Origin') == f'http://127.0.0.1:{args.port}':
            del self.headers['Origin']
            self.headers['Origin'] = origin
        referer = self.headers.get('Referer', '')
        if referer.startswith(f'http://127.0.0.1:{args.port}/'):
            del self.headers['Referer']
            self.headers['Referer'] = referer.replace(f'http://127.0.0.1:{args.port}', origin, 1)
        return True


server = ThreadingHTTPServer(('127.0.0.1', args.port), FixtureServe)
print('Disposable private entry ready', flush=True)
try:
    server.serve_forever()
finally:
    server.server_close()
