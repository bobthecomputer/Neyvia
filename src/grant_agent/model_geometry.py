"""Triangle diagnostics. Counts apply to one primitive, in its rest geometry."""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def faces(model, primitive, count):
    ids = model.access(primitive['indices']).ravel() if 'indices' in primitive else np.arange(count)
    if ids.dtype.kind not in 'ui' or (len(ids) and ids.max() >= count):
        raise ValueError('Invalid primitive index')
    mode = primitive.get('mode', 4)
    if mode == 4:
        return ids.reshape(-1, 3)
    if mode in (5, 6) and len(ids) >= 3:
        if mode == 6:
            return np.column_stack((np.full(len(ids)-2, ids[0]), ids[1:-1], ids[2:]))
        triangles = np.lib.stride_tricks.sliding_window_view(ids, 3).copy()
        triangles[1::2] = triangles[1::2][:, [1, 0, 2]]
        return triangles
    return np.empty((0, 3), dtype=int)


def uv_overlap(uv):
    """Sweep by bounding box then test strict intersection on six separating axes."""
    lo, hi = uv.min(axis=1), uv.max(axis=1)
    order = np.argsort(lo[:, 0], kind='stable')
    lo, hi, uv = lo[order], hi[order], uv[order]
    edges = np.roll(uv, 1, axis=1) - uv
    axes = edges[:, :, ::-1].copy()
    axes[:, :, 0] *= -1
    candidates = examined = 0
    for i, triangle in enumerate(uv):
        end = np.searchsorted(lo[:, 0], hi[i, 0], side='left')
        examined += max(0, end-i-1)
        if examined > 2_000_000:
            return {'coverage': 'bounding box budget reached'}
        nearby = np.arange(i+1, end)
        nearby = nearby[(hi[nearby, 1] > lo[i, 1]) & (lo[nearby, 1] < hi[i, 1])]
        candidates += len(nearby)
        if candidates > 100_000 or i > 50_000:
            return {'coverage': 'candidate budget reached'}
        if len(nearby):
            directions = np.concatenate((np.broadcast_to(axes[i], (len(nearby), 3, 2)), axes[nearby]), axis=1)
            a = triangle @ directions.transpose(0, 2, 1)
            b = uv[nearby] @ directions.transpose(0, 2, 1)
            penetration = np.minimum(a.max(1), b.max(1)) - np.maximum(a.min(1), b.min(1))
            hits = np.where((penetration > 1e-12).all(1))[0]
            if len(hits):
                return {'firstOverlappingFaces': [int(order[i]), int(order[nearby[hits[0]]])]}
    return {'coverage': 'complete'}


def geometry(model, primitive):
    attrs = primitive['attributes']
    pos = model.access(attrs['POSITION'])
    tri = faces(model, primitive, len(pos))
    row = {'vertices': len(pos), 'triangles': len(tri), 'material': primitive.get('material')}
    if not len(tri):
        return row, pos, []
    xyz = pos[tri].astype(float)
    cross = np.cross(xyz[:, 1]-xyz[:, 0], xyz[:, 2]-xyz[:, 0])
    area = np.linalg.norm(cross, axis=1)
    issues = {'zeroAreaFaces': int(np.count_nonzero(area == 0))}
    if 'NORMAL' in attrs:
        normals = model.access(attrs['NORMAL'])[tri]
        issues['opposedNormalFaces'] = int(np.count_nonzero((np.einsum('fvk,fk->fv', normals, cross) < -1e-7*area[:, None]).all(1)))
    else:
        issues['missingNormals'] = len(pos)
    # Weld exact position duplicates so shading and UV seams do not look like holes.
    unique, remap = np.unique(pos, axis=0, return_inverse=True)
    corners = remap.ravel()[tri]
    edges = np.concatenate([corners[:, [0, 1]], corners[:, [1, 2]], corners[:, [2, 0]]])
    edges.sort(axis=1)
    unique_edges, counts = np.unique(edges, axis=0, return_counts=True)
    issues.update(openEdges=int(np.sum(counts == 1)), nonManifoldEdges=int(np.sum(counts > 2)))
    graph = coo_matrix((np.ones(len(unique_edges), bool), unique_edges.T), shape=(len(unique), len(unique)))
    components, labels = connected_components(graph, directed=False)
    parts = []
    if components > 1:
        used = np.unique(tri)
        vertices = used[np.argsort(labels[remap.ravel()[used]], kind='stable')]
        ids = labels[remap.ravel()[vertices]]
        parts = np.split(vertices, np.flatnonzero(np.diff(ids)) + 1)
    row['parts'] = len(parts) or 1
    for key in attrs:
        if key.startswith('TEXCOORD_'):
            row[key] = uv_overlap(model.access(attrs[key])[tri].astype(float))
    row['findings'] = {key: value for key, value in issues.items() if value}
    return row, pos, parts
