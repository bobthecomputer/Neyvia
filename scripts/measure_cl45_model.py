"""Reproduce the Track I ledger against a disposable workspace and real mod backend."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import sys
import tempfile
import threading
import time
import uuid

REPO = Path(__file__).resolve().parents[1]
ASSETS = REPO / 'proof/idea-atlas/games/stance'
sys.path.insert(0, str(REPO / 'src'))


def write_glb(path, doc, binary):
    header = json.dumps(doc, separators=(',', ':')).encode()
    header += b' ' * (-len(header) % 4)
    binary = bytes(binary) + bytes(-len(binary) % 4)
    chunks = struct.pack('<II', len(header), 0x4e4f534a) + header
    chunks += struct.pack('<II', len(binary), 0x004e4942) + binary
    path.write_bytes(struct.pack('<4sII', b'glTF', 2, 12+len(chunks)) + chunks)


def measured(root):
    import numpy as np
    from PIL import Image
    from grant_agent.neyvia_workspace_tools import WorkspaceTools
    from grant_agent.neyvia_perception import observe
    from grant_agent.model_gltf import Model
    from grant_agent.neyvia_gamedev import validate_asset
    from grant_agent import manual_state
    from grant_agent.web_backend import FluxioWebBackend, make_handler, _HandshakeSafeThreadingHTTPServer

    from grant_agent.proof_credential_guard import install, prepare_broker_fixture
    install(root)
    prepare_broker_fixture(root)
    session = 'mcp-'+str(os.getpid())
    folder = root / 'claude/projects/model'
    folder.mkdir(parents=True)
    (folder / (session+'.jsonl')).write_text(json.dumps({
        'type': 'user', 'uuid': str(uuid.uuid4()), 'sessionId': session, 'cwd': str(root),
        'timestamp': '2026-12-02T07:20:00Z', 'message': {'role': 'user', 'content': 'Measure model'}
    })+'\n', encoding='utf-8')
    ws = WorkspaceTools(root)
    assert ws.bus.root.resolve() == root
    ledger = []

    def read(path, **kw):
        start = time.perf_counter()
        result = observe(ws, {'layer': 'model', 'source': {'path': path.name}, **kw})
        return result, round((time.perf_counter()-start)*1000, 3)

    for original in sorted(ASSETS.rglob('*.glb')):
        path = root / original.name
        path.write_bytes(original.read_bytes())
        result, ms = read(path)
        row = result['model']['scene']
        reference = validate_asset(root, path, workspace=root)['summary']
        for field, validator_field in [('triangles', 'totalTriangleCount'), ('vertices', 'totalVertexCount'), ('clips', 'animationCount')]:
            assert row[field] == reference[validator_field], (path, field, reference)
        ledger.append({'kind': 'Stance', 'path': original.relative_to(ASSETS).as_posix(), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                       'bytes': path.stat().st_size, 'observerMs': ms, 'scene': row,
                       'Khronos': {k: reference[k] for k in ('totalTriangleCount', 'totalVertexCount', 'animationCount')}})

    brute = root / 'stance-brute.glb'
    baseline = Model(brute, root)
    binary = bytes(baseline.buffers[0])
    path = root / 'edited.glb'
    for fault in ('flippedNormals', 'lift', 'missingTexture', 'openLoop', 'unweighted'):
        doc = deepcopy(baseline.doc)
        raw = bytearray(binary)
        prim = doc['meshes'][0]['primitives'][0]
        if fault == 'missingTexture':
            # Stance has no maps. Give only arm_l its own material and real 2x2 PNG first.
            image_path = root / 'arm.png'
            Image.new('RGB', (2, 2), 'red').save(image_path)
            # Give the textured control planar UVs before deleting its map.
            pos = baseline.access(prim['attributes']['POSITION'])
            uv = np.ascontiguousarray(pos[:, :2], dtype='<f4').tobytes()
            prim['attributes']['TEXCOORD_0'] = len(doc['accessors'])
            doc['accessors'].append({'bufferView': len(doc['bufferViews']), 'type': 'VEC2',
                                     'componentType': 5126, 'count': len(pos)})
            doc['bufferViews'].append({'buffer': 0, 'byteOffset': len(raw), 'byteLength': len(uv)})
            raw.extend(uv)
            doc['buffers'][0]['byteLength'] = len(raw)
            mat = deepcopy(doc['materials'][prim['material']])
            mat.setdefault('pbrMetallicRoughness', {})['baseColorTexture'] = {'index': 0}
            prim['material'] = len(doc['materials'])
            doc['materials'].append(mat)
            doc.update(textures=[{'source': 0}], images=[{'uri': image_path.name}])
        write_glb(path, doc, raw)
        control = validate_asset(root, path, workspace=root)
        assert control['valid'], control['errors']
        clean = read(path, reset=True)[0]['model']
        def array(index):
            a = doc['accessors'][index]
            view = doc['bufferViews'][a['bufferView']]
            original = baseline.access(index)
            return np.ndarray(original.shape, dtype=original.dtype, buffer=raw,
                              offset=view.get('byteOffset', 0)+a.get('byteOffset', 0), strides=original.strides)
        if fault == 'lift':
            doc['nodes'][38]['translation'] = [0, .3, 0]
        elif fault == 'flippedNormals':
            ids = array(prim['indices']).ravel()[:12]
            array(prim['attributes']['NORMAL'])[np.unique(ids)] *= -1
        elif fault == 'openLoop':
            clip = doc['animations'][2]
            channel = next(c for c in clip['channels'] if c['target']['path'] == 'translation')
            array(clip['samplers'][channel['sampler']]['output'])[-1, 0] += .2
        elif fault == 'unweighted':
            array(prim['attributes']['WEIGHTS_0'])[:7] = 0
        else:
            image_path.unlink()
        write_glb(path, doc, raw)
        delta, ms = read(path)
        patch = delta.get('diff')
        if patch is None:
            patch = manual_state.read(root / '.neyvia/perception', delta['diffHandle'])['value']
        final = manual_state.read(root / '.neyvia/perception', delta['handle'])['value']['state']
        if fault == 'flippedNormals':
            key = 'opposedNormalFaces'
            before = clean['m0']['primitives'][0]['findings'][key]
            after = final['m0']['primitives'][0]['findings'][key]
            assert after > before and final['n16']['mesh'] == 'm0'
            evidence = {'n16.arm_l': [before, after]}
        elif fault == 'lift':
            s = final['s0']
            assert abs(s['floorOffsetM']-clean['s0']['minY']-.3) < 1e-5
            evidence = {'s0': s, 'oldMinY': clean['s0']['minY']}
        elif fault == 'missingTexture':
            assert not clean['image0'].get('missing') and final['image0']['missing']
            assert final['n16']['primitiveFindings']['0']['baseColorTexture'] == 'image0'
            evidence = {'image0': final['image0'], 'n16': final['n16']['primitiveFindings']}
        elif fault == 'openLoop':
            assert clean['c2']['endpointMismatch'] == [] and final['c2']['endpointMismatch'] == ['n15.translation']
            evidence = {'c2.idle': final['c2']['endpointMismatch']}
        else:
            assert final['n16']['primitiveFindings']['0']['unweightedVertices'] == 7
            evidence = {'n16': final['n16']['primitiveFindings']}
        assert patch == manual_state.changes(clean, final, '/state')
        validation = validate_asset(root, path, workspace=root)
        counts = validation['summary']
        assert counts['totalTriangleCount'] == final['scene']['triangles']
        assert counts['totalVertexCount'] == final['scene']['vertices']
        independent = {'vertices': counts['totalVertexCount'], 'triangles': counts['totalTriangleCount'],
                       'clipCount': counts['animationCount'], 'valid': validation['valid'],
                       'addedIssues': sorted({m['code'] for m in validation['issueCounts']['messages']}
                                             - {m['code'] for m in control['issueCounts']['messages']})}
        ledger.append({'kind': 'fault', 'Khronos': independent, 'fault': fault, 'patchPaths': [op['path'] for op in patch], 'evidence': evidence, 'observerMs': ms})
    # Increase the animation sample density with real interpolated float keys.
    doc = deepcopy(baseline.doc)
    raw = bytearray(binary)
    indices = sorted({s[k] for clip in doc['animations'] for s in clip['samplers'] for k in ('input', 'output')})
    for index in indices:
        values = baseline.access(index)
        at = np.linspace(0, len(values)-1, 13*(len(values)-1)+1)
        dense = np.stack([np.interp(at, np.arange(len(values)), v) for v in values.T], axis=1)
        if dense.shape[1] == 4:
            dense /= np.linalg.norm(dense, axis=1)[:, None]
        data = dense.astype('<f4').tobytes()
        accessor = doc['accessors'][index]
        accessor.update(bufferView=len(doc['bufferViews']), count=len(dense), byteOffset=0)
        doc['bufferViews'].append({'buffer': 0, 'byteOffset': len(raw), 'byteLength': len(data)})
        raw.extend(data)
    doc['buffers'][0]['byteLength'] = len(raw)
    large = root / 'dense-brute.glb'
    write_glb(large, doc, raw)
    assert large.stat().st_size >= 5_000_000
    read(large)
    samples = [read(large, reset=True)[1] for _ in range(5)]
    ledger.append({'kind': 'warm', 'bytes': large.stat().st_size, 'input': large.name, 'observerMs': samples,
                   'animationSampleFactor': 13})
    # External .gltf with separate .bin, same scene.
    external = deepcopy(baseline.doc)
    external['buffers'][0]['uri'] = 'brute.bin'
    (root / 'brute.bin').write_bytes(binary)
    asset = root / 'external.gltf'
    asset.write_text(json.dumps(external), encoding='utf-8')
    assert read(asset)[0]['model'] == read(brute, reset=True)[0]['model']
    ledger.append({'kind': 'external-gltf', 'identicalRows': True})
    from grant_agent.harness_mods import sync_routes
    from grant_agent.proofs_mod_parity import check_routes
    stale = sync_routes(check=True)
    parity = check_routes()
    assert not stale and parity['ok'], (stale, parity)
    ledger.append({'kind': 'routes', 'syncRoutesStale': stale, **parity})
    path_for_fault = root / 'edited.glb'
    backend = FluxioWebBackend(root, root / 'static')
    server = _HandshakeSafeThreadingHTTPServer(('127.0.0.1', 0), make_handler(backend))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        os.chdir(root)
        for directory in ('plugins/neyvia/mcp/neyvia_mcp.py', 'plugins/neyvia-core/mcp/pack_server.py'):
            runtime = runpy.run_path(str(REPO / directory))
            plugin = runtime['Server'](runtime['Backend']('http://127.0.0.1:'+str(server.server_port)))
            def invoke(name, args):
                start = time.perf_counter()
                response = plugin.call(name, args)
                reply = response['content'][0]['text']
                if response.get('isError'):
                    raise ValueError(reply[:1500])
                return reply, round((time.perf_counter()-start)*1000, 3)
            args = {'layer': 'model', 'source': {'path': brute.name, 'handle': 'n16'}, 'reset': True}
            reply, ms = invoke('tools_call', {'tool': 'neyvia.perception.observe', 'arguments': args})
            assert 'arm_l' in reply, reply[:500]
            calls = {'directNodeMs': ms}
            invoke('cl', {'lines': 'perception.observe(layer="model",source={"path":"stance-brute.glb","handle":"n16"},reset=true)'})
            unchanged, elapsed = invoke('cl', {'lines': 'perception.observe(layer="model",source={"path":"stance-brute.glb","handle":"n16"})'})
            assert 'S model' in unchanged and '\nD ' not in unchanged and '\nE n16 ' not in unchanged, unchanged[:1000]
            calls['unchangedNodeMs'] = elapsed
            replay = root / 'replay.glb'
            replay.write_bytes(brute.read_bytes())
            expr = 'perception.observe(layer="model",source={"path":"replay.glb","handle":"n16"}'
            invoke('cl', {'lines': expr+',reset=true)'})
            replay.write_bytes(path_for_fault.read_bytes())
            patch_text, elapsed = invoke('cl', {'lines': expr+')'})
            operations = [json.loads(line[2:]) for line in patch_text.splitlines() if line.startswith('D ')]
            assert any(op['path'].endswith('/unweightedVertices') and op.get('value') == 7 for op in operations)
            calls['samePathPatch'] = {'ms': elapsed, 'operations': operations}
            for name in ('perception', 'forge', 'game-dev'):
                help_text, _ = invoke('cl', {'lines': 'help("'+name+'")'})
                assert 'model.glb' in help_text, name
            if directory == 'plugins/neyvia/mcp/neyvia_mcp.py':
                for record in (r for r in ledger if r['kind'] == 'Stance'):
                    path = Path(record['path']).name
                    expr = 'perception.observe(layer="model",source={"path":'+json.dumps(path)+'},reset=true)'
                    reply, elapsed = invoke('cl', {'lines': expr})
                    scene = json.loads(next(line[8:] for line in reply.splitlines() if line.startswith('E scene ')))
                    assert scene == record['scene']
                    record['modCLms'] = elapsed
            for expression, expected in [
                ('perception.observe(layer="model",source={"path":"stance-brute.glb","handle":"c2"},reset=true)', 'idle'),
                ('perception.observe(layer="model",source={"path":"external.gltf","compareTo":"stance-brute.glb"},reset=true)', 'E comparison []'),
                ('perception.observe(layer="model",source={"path":"edited.glb","compareTo":"stance-brute.glb","handle":"n16"},reset=true)', 'unweightedVertices'),
                ('run perception.inspect-model(source={"path":"stance-brute.glb"})', '+layer-confirmed'),
                ('perception.observe(layer="model",source={"path":"dense-brute.glb"},reset=true)', 'E scene ')]:
                reply, ms = invoke('cl', {'lines': expression})
                assert expected in reply, reply[:1200]
                calls[expression] = {'ms': ms, 'chars': len(reply), 'excerpt': next((line[:240] for line in reply.splitlines() if expected in line), '')}
            ledger.append({'kind': 'MCP', 'plugin': directory, **calls})
    finally:
        os.chdir(REPO)
        server.shutdown()
        server.server_close()
    return ledger


if __name__ == '__main__':
    parent = REPO / '.agent_control/proofs/model-measurements'
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=parent)).resolve()
    for key in list(os.environ):
        if key.startswith(('NEYVIA_', 'FLUXIO_', 'NX_')):
            del os.environ[key]
    for key in ('NEYVIA_UI_STATE_ROOT', 'FLUXIO_WORKSPACE_ROOT', 'NEYVIA_RUNS_ROOT'):
        os.environ[key] = str(root)
    os.environ.update(NEYVIA_COORDINATOR_AUTOSTART='0', NEYVIA_TOOL_AUTO_UPDATE='0', FLUXIO_WATCHDOG_AUTOSTART='0')
    assert root.parent == parent.resolve()
    os.environ.update(CLAUDE_CONFIG_DIR=str(root/'claude'), CODEX_HOME=str(root/'codex'),
                      USERPROFILE=str(root/'home'), HOME=str(root/'home'), NEYVIA_PROOF_ROOT=str(root))
    print('Disposable workspace:', root, flush=True)
    rows = measured(root)
    (REPO / 'docs/research/cl45-model.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows), encoding='utf-8', newline='\n')
    for row in rows:
        print(json.dumps(row))
