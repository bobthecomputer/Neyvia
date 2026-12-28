"""Batch a static Forge prop once for lightweight renderers; no Blender runtime required."""
from pathlib import Path


def flat_prop_from_obj(obj, unlit=()):
    """Return flat-colour WebGL batches and named polygons for a 2D projection.

    Accept the static OBJ/MTL pair from Forge: positive position and normal indices,
    no texture sampling, convex faces. Preserve source normals at hard seams.
    """
    obj = Path(obj)
    colors = {}
    for row in obj.with_suffix('.mtl').read_text().splitlines():
        v = row.split()
        if v[:1] == ['newmtl']:
            name = v[1]
        elif v[:1] == ['Kd']:
            colors[name] = tuple(map(float, v[1:4]))
    points, normals, groups, faces = [], [], {}, []
    for row in obj.read_text().splitlines():
        v = row.split()
        if not v:
            continue
        if v[0] in ('v', 'vn'):
            (points if v[0] == 'v' else normals).append(list(map(float, v[1:4])))
        elif v[0] == 'usemtl':
            mat = v[1]
        elif v[0] == 'f':
            # Batch like colours; keep emissive materials separate. Preserve flat normals at seams.
            key = (colors[mat], mat in unlit)
            part, lookup = groups.setdefault(key, (dict(name=('unlit' if key[1] else 'lit')+str(len(groups)), unlit=key[1],
                pivot=[0,0,0], color=key[0], positions=[], normals=[], indices=[]), {}))
            ring = []
            for tok in v[1:]:
                a, _, n = tok.split('/')
                pair = int(a)-1, int(n)-1
                if not (0 <= pair[0] < len(points) and 0 <= pair[1] < len(normals)):
                    raise ValueError('Expected positive, valid Forge OBJ indices')
                if pair not in lookup:
                    lookup[pair] = len(lookup)
                    part['positions'].extend(points[pair[0]])
                    part['normals'].extend(normals[pair[1]])
                ring.append(lookup[pair])
            if len(ring) < 3 or len(lookup) > 65535:
                raise ValueError('Face or batch cannot be drawn with 16-bit triangle indices')
            for i in range(1, len(ring)-1):
                part['indices'].extend((ring[0],ring[i],ring[i+1]))
            faces.append((mat, key[0], [points[int(t.split('/')[0])-1] for t in v[1:]]))
    if not faces:
        raise ValueError('Empty Forge mesh')
    return dict(height=max(p[1] for p in points), parts=[p for p, _ in groups.values()]), faces
