"""Time-independent glTF scene observations, with asset-local detail handles."""
from collections import defaultdict
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError
from scipy.spatial.transform import Rotation

from .model_geometry import geometry
from .model_gltf import Model


def rounded(value):
    return np.round(np.asarray(value, dtype=float), 6).tolist()


def transforms(nodes):
    parents = {}
    local = []
    for i, node in enumerate(nodes):
        for child in node.get('children', []):
            if child in parents or not 0 <= child < len(nodes):
                raise ValueError('Invalid scene hierarchy')
            parents[child] = i
        if 'matrix' in node:
            matrix = np.asarray(node['matrix'], float).reshape(4, 4).T
        else:
            matrix = np.eye(4)
            matrix[:3, :3] = Rotation.from_quat(node.get('rotation', [0, 0, 0, 1])).as_matrix() * node.get('scale', [1, 1, 1])
            matrix[:3, 3] = node.get('translation', [0, 0, 0])
        local.append(matrix)
    world = {}
    stack = [i for i in range(len(nodes)) if i not in parents]
    while stack:
        i = stack.pop()
        world[i] = world[parents[i]] @ local[i] if i in parents else local[i]
        stack.extend(nodes[i].get('children', []))
    if len(world) != len(nodes):
        raise ValueError('Cyclic model hierarchy')
    return parents, local, world


def pose(model, prim, pos, node, world, idx):
    hom = np.column_stack((pos, np.ones(len(pos))))
    if 'skin' not in node:
        return (hom @ world[idx].T)[:, :3], {}
    skin = model.doc['skins'][node['skin']]
    inv = model.access(skin['inverseBindMatrices']).reshape(-1, 4, 4).transpose(0, 2, 1) if 'inverseBindMatrices' in skin else np.tile(np.eye(4), (len(skin['joints']), 1, 1))
    matrices = np.stack([world[j] for j in skin['joints']]) @ inv
    transformed = np.zeros_like(hom)
    influence = np.zeros(len(pos), dtype=int)
    attrs = prim['attributes']
    for key, accessor in attrs.items():
        if not key.startswith('WEIGHTS_'):
            continue
        weights = model.access(accessor)
        joints = model.access(attrs[key.replace('WEIGHTS', 'JOINTS')])
        influence += (weights > 0).sum(axis=1)
        for k in range(weights.shape[1]):
            transformed += np.einsum('vij,vj->vi', matrices[joints[:, k]], hom) * weights[:, k, None]
    valid = transformed[:, 3] > 0
    transformed[valid] /= transformed[valid, 3:4]
    # Undefined skin placement cannot contribute a made-up floor or height.
    transformed[~valid] = np.nan
    counts = {'unweightedVertices': int(np.sum(influence == 0)), 'overFourInfluences': int(np.sum(influence > 4))}
    return transformed[:, :3], {k: v for k, v in counts.items() if v}


def material_rows(model):
    doc = model.doc
    materials, images = {}, {}
    usage = defaultdict(list)
    for i, mat in enumerate(doc.get('materials', [])):
        slots = {**mat.get('pbrMetallicRoughness', {}), **mat}
        slots = {k: v['index'] for k, v in slots.items() if k.endswith('Texture') and isinstance(v, dict)}
        maps = {}
        for role, index in slots.items():
            tex = doc['textures'][index]
            space = 'sRGB' if role in ('baseColorTexture', 'emissiveTexture') else 'linear'
            ref = 'image'+str(tex['source'])
            maps[role] = {'image': ref, 'colourSpace': space}
            usage[ref].append('mat'+str(i))
        materials['mat'+str(i)] = {'name': mat.get('name'), 'maps': maps,
                                   'baseColour': mat.get('pbrMetallicRoughness', {}).get('baseColorFactor', [1]*4)}
    for i, image in enumerate(doc.get('images', [])):
        key = 'image'+str(i)
        row = {'name': image.get('name'), 'materials': sorted(set(usage[key]))}
        try:
            raw = model.resource(image['uri']) if 'uri' in image else model.view(image['bufferView'])
            with Image.open(io.BytesIO(raw)) as im:
                row['size'] = list(im.size)
                if max(im.size) > 4096:
                    row['oversized'] = True
        except FileNotFoundError:
            row['missing'] = True
        except (UnidentifiedImageError, OSError):
            row['unreadable'] = True
        images[key] = row
    return materials, images


def clips(model, joints, root_nodes):
    rows = {}
    for idx, clip in enumerate(model.doc.get('animations', [])):
        moving, ends, motion, rotation = set(), [], {}, {}
        start, stop = float('inf'), -float('inf')
        for channel in clip['channels']:
            target = channel['target']
            if 'node' not in target:
                continue
            node, path = target['node'], target['path']
            sampler = clip['samplers'][channel['sampler']]
            times, values = model.access(sampler['input']), model.access(sampler['output'])
            values = values.reshape(len(times), -1)
            cubic = sampler.get('interpolation') == 'CUBICSPLINE'
            tangents = False
            if cubic:
                cubic_keys = values.reshape(len(times), 3, -1)
                tangents = bool(np.any(abs(cubic_keys[:-1, 2]) > 1e-5) or np.any(abs(cubic_keys[1:, 0]) > 1e-5))
                values = cubic_keys[:, 1, :]
            if path == 'rotation':
                values = np.where((values @ values[0] < 0)[:, None], -values, values)
            delta = values - values[0]
            key = 'n'+str(node)
            if np.max(abs(delta)) > 1e-5 or tangents:
                moving.add(node)
                if node in root_nodes and path == 'translation':
                    motion[key] = {'endDelta': rounded(delta[-1]), 'excursion': rounded(np.ptp(values, axis=0))}
                if node in root_nodes and path == 'rotation':
                    angles = np.rad2deg(2 * np.arccos(np.clip(abs(values @ values[0]), 0, 1)))
                    rotation[key] = {'endDegrees': rounded(angles[-1]), 'maxDegrees': rounded(angles.max())}
            if np.max(abs(delta[-1])) > 1e-4:
                ends.append(key+'.'+path)
            start, stop = min(start, float(times[0, 0])), max(stop, float(times[-1, 0]))
        rows['c'+str(idx)] = {'name': clip.get('name'), 'durationS': round(stop-start, 6) if start <= stop else None,
                             'movingNodes': ['n'+str(j) for j in sorted(moving)],
                             'movingJoints': ['n'+str(j) for j in sorted(moving & joints)], 'rootTranslation': motion,
                             'rootRotation': rotation, 'endpointMismatch': ends}
    return rows


def check_geometry_counts(doc, scene):
    """Check decoded totals against the authored glTF primitive descriptors."""
    vertices = triangles = 0
    for mesh in doc.get('meshes', []):
        for primitive in mesh['primitives']:
            position = primitive['attributes']['POSITION']
            vertices += doc['accessors'][position]['count']
            count = doc['accessors'][primitive.get('indices', position)]['count']
            mode = primitive.get('mode', 4)
            if mode == 4:
                triangles += count // 3
            elif mode in (5, 6):
                triangles += max(0, count - 2)
    if (vertices, triangles) != (scene['vertices'], scene['triangles']):
        raise ValueError('model.geometry-counts: decoded primitive totals differ from source descriptors')


def observe_model(path, workspace, handle=None):
    model = Model(Path(path), Path(workspace))
    doc = model.doc
    nodes = doc.get('nodes', [])
    parents, local, world = transforms(nodes)
    active = set()
    scenes = doc.get('scenes', [])
    stack = list(scenes[doc.get('scene', 0)].get('nodes', [])) if scenes else []
    while stack:
        n = stack.pop()
        active.add(n)
        stack.extend(nodes[n].get('children', []))
    skins, joints, roots = {}, set(), set()
    for i, skin in enumerate(doc.get('skins', [])):
        members = set(skin['joints'])
        joints.update(members)
        roots.update(j for j in members if parents.get(j) not in members)
        skins['s'+str(i)] = {'name': skin.get('name'), 'jointCount': len(members), 'joints': ['n'+str(j) for j in skin['joints']]}
    materials, images = material_rows(model)
    meshes, primitives = {}, {}
    for i, mesh in enumerate(doc.get('meshes', [])):
        mesh_rows = []
        for j, prim in enumerate(mesh['primitives']):
            data, pos, parts = geometry(model, prim)
            primitives[i, j] = pos, parts
            mesh_rows.append(data)
        meshes['m'+str(i)] = {'name': mesh.get('name'), 'primitives': mesh_rows,
                              **{k: sum(p[k] for p in mesh_rows) for k in ('vertices', 'triangles')}}
    node_rows, all_bounds, skin_bounds = {}, [], defaultdict(list)
    for i, node in enumerate(nodes):
        key = 'n'+str(i)
        row = {'name': node.get('name'), 'parent': 'n'+str(parents[i]) if i in parents else None,
               'active': i in active,
               **{k: rounded(node[k]) for k in ('translation', 'rotation', 'scale', 'matrix') if k in node}}
        node_rows[key] = row
        if 'mesh' not in node:
            continue
        mid = node['mesh']
        mesh = doc['meshes'][mid]
        row['mesh'] = 'm'+str(mid)
        bounds, issues = [], {}
        if 'skin' in node:
            row['skin'] = 's'+str(node['skin'])
        for j, prim in enumerate(mesh['primitives']):
            pos, parts = primitives[mid, j]
            weights = node.get('weights', mesh.get('weights', []))
            for w, target in zip(weights, prim.get('targets', [])):
                if w and 'POSITION' in target:
                    pos = pos + w * model.access(target['POSITION'])
            points, findings = pose(model, prim, pos, node, world, i)
            valid = points[np.isfinite(points).all(axis=1)]
            if len(valid):
                bounds.extend([valid.min(axis=0), valid.max(axis=0)])
            for part in parts:
                island = points[part]
                if len(valid) and np.isfinite(island).all() and island[:, 1].min() > valid[:, 1].min() + .001:
                    findings.setdefault('disconnectedAboveBase', []).append({'vertex': int(part[0]), 'minY': round(float(island[:, 1].min()), 6)})
            material = 'mat'+str(prim.get('material'))
            for role, entry in materials.get(material, {}).get('maps', {}).items():
                image = images[entry['image']]
                if image.get('missing') or image.get('unreadable') or image.get('oversized'):
                    findings[role] = entry['image']
            if findings:
                issues[str(j)] = findings
        if issues:
            row['primitiveFindings'] = issues
        if bounds:
            bounds = [np.min(bounds, axis=0), np.max(bounds, axis=0)]
            row['boundsM'] = rounded(bounds)
            if i in active:
                all_bounds.extend(bounds)
                if 'skin' in row:
                    skin_bounds[row['skin']].extend(bounds)
    for key, bounds in skin_bounds.items():
        floor, top = float(np.min(bounds, axis=0)[1]), float(np.max(bounds, axis=0)[1])
        skins[key]['minY'] = round(floor, 6)
        names = ' '.join((node_rows[j]['name'] or '').lower() for j in skins[key]['joints'])
        if any(s in names for s in ('leg', 'foot')) and any(s in names for s in ('arm', 'hand')):
            skins[key]['humanoidHeuristic'] = True
            if abs(floor) > .05:
                skins[key]['floorOffsetM'] = round(floor, 6)
                skins[key]['lowestNodes'] = [handle for handle, row in node_rows.items()
                                             if row.get('skin') == key and row.get('active')
                                             and row.get('boundsM') and abs(row['boundsM'][0][1] - floor) < 1e-5]
            if not .8 <= top-floor <= 3:
                skins[key]['unusualHeightM'] = round(top-floor, 6)
    animations = clips(model, joints, roots | (set(range(len(nodes))) - parents.keys()))
    summary = {'scene': doc.get('scene', 0) if scenes else None, 'up': '+Y', 'unit': 'metre',
               'nodes': len(nodes), 'meshes': len(meshes), 'clips': len(animations),
               **{k: sum(m[k] for m in meshes.values()) for k in ('vertices', 'triangles')}}
    check_geometry_counts(doc, summary)
    if all_bounds:
        lo, hi = np.min(all_bounds, axis=0), np.max(all_bounds, axis=0)
        summary.update(boundsM=rounded([lo, hi]), sizeM=rounded(hi-lo), heightM=rounded(hi[1]-lo[1]), originAboveBaseM=rounded(-lo[1]))
    rows = {'scene': summary, **node_rows, **meshes, **skins, **materials, **images, **animations}
    if handle:
        if handle not in rows:
            raise ValueError('Unknown model detail handle: '+handle)
        detail = {handle: rows[handle]}
        if handle in node_rows:
            detail[handle] = {**rows[handle], 'localMatrix': rounded(local[int(handle[1:])]),
                              'worldMatrix': rounded(world[int(handle[1:])])}
            for k in ('mesh', 'skin'):
                if k in rows[handle]:
                    ref = rows[handle][k]
                    detail[ref] = rows[ref]
        return detail
    return rows


def compact_rows(rows):
    """Keep the direct mod JSON inside its text budget. All rows stay on the handle."""
    if len(json.dumps(rows)) <= 40000:
        return rows
    summary = {}
    budget = 36000
    for key, row in rows.items():
        small = row
        if key.startswith('m') and 'primitives' in row:
            small = {k: v for k, v in row.items() if k != 'primitives'}
        elif key.startswith('n') and 'parent' in row:
            small = {k: row[k] for k in ('name', 'parent', 'mesh', 'skin') if k in row}
        cost = len(json.dumps(small)) + len(key) + 8
        if cost <= budget:
            summary[key] = small
            budget -= cost
    summary['detail'] = {'returnedRows': len(summary), 'totalRows': len(rows),
                         'read': 'Use source.handle or perception.project on the observation handle at /state/<key>.'}
    return summary


def render(observation):
    lines = ['S model [untrusted glTF scene] handle='+observation['handle']]
    if observation.get('mode') == 'diff':
        for op in observation.get('diff', []):
            lines.append('D '+json.dumps(op, ensure_ascii=True, separators=(',', ':')))
        if 'diffHandle' in observation:
            lines.append('E diffHandle '+observation['diffHandle']+' changes='+str(observation['changes']))
    else:
        for key, row in observation['model'].items():
            lines.append('E '+key+' '+json.dumps(row, ensure_ascii=True, separators=(',', ':')))
    return '\n'.join(lines)+'\n'
