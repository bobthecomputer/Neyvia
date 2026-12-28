"""MCP wire aliases for CLIs that reject dots in tool names.

Only the advertised/called name changes. The canonical server retains its
schemas, read-only checks, host binding, dispatch and results.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from grant_agent.neyvia_mcp_stdio import CompactNeyviaMCPServer, main


def aliases(tools):
    mapped = {row['name'].replace('.', '_'): row['name'] for row in tools}
    if len(mapped) != len(tools):
        raise ValueError('MCP tool names collide after underscore aliasing')
    return mapped


class HarnessMCPServer(CompactNeyviaMCPServer):
    def handle(self, request):
        if request.get('method') == 'tools/call':
            # Discovery stays lazy, as in the canonical server. No provider or
            # broad native catalog is loaded just to establish the transport.
            params = request.get('params') or {}
            name = params.get('name')
            canonical = getattr(self, '_wire_aliases', {}).get(name, name)
            request = {**request, 'params': {**params, 'name': canonical}}
        reply = super().handle(request)
        if request.get('method') == 'tools/list' and isinstance(reply, dict):
            result = reply.get('result') or {}
            tools = result.get('tools')
            if isinstance(tools, list):
                self._wire_aliases = aliases(tools)
                names = {canonical: wire for wire, canonical in self._wire_aliases.items()}
                tools = [{**row, 'name': names[row['name']]} for row in tools]
                if tools:
                    tools[0]['description'] = tools[0].get('description', '') + (' This transport uses underscores in callable tool names; '
                                                'dotted names in Neyvia manuals refer to those aliases.')
                reply = {**reply, 'result': {**result, 'tools': tools}}
        return reply


def self_check():
    from unittest.mock import patch
    server = object.__new__(HarnessMCPServer)
    calls = []
    def canonical(self, request):
        calls.append(request)
        return {'result': {'tools': [{'name': 'neyvia.cl', 'inputSchema': {'type': 'object'}}]}}
    with patch.object(CompactNeyviaMCPServer, 'handle', canonical):
        reply = server.handle({'id': 1, 'method': 'tools/list'})
        assert reply['result']['tools'][0]['name'] == 'neyvia_cl'
        server.handle({'id': 2, 'method': 'tools/call', 'params': {'name': 'neyvia_cl', 'arguments': {'lines': 'help("connections")'}}})
        assert calls[-1]['params'] == {'name': 'neyvia.cl', 'arguments': {'lines': 'help("connections")'}}
    try:
        aliases([{'name': 'a.b'}, {'name': 'a_b'}])
    except ValueError:
        pass
    else:
        raise AssertionError('Ambiguous MCP aliases accepted')
    return {'ok': True, 'wireAlias': 'neyvia_cl -> neyvia.cl', 'authority': 'canonical server unchanged'}


if __name__ == '__main__':
    raise SystemExit(main(server_class=HarnessMCPServer))
