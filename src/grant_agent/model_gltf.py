"""Bounded local glTF 2.0 buffers and accessors for model perception."""
import base64
import json
import struct
from urllib.parse import unquote, urlsplit

import numpy as np


LIMIT = 64 * 1024 * 1024
TYPES = {5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}
WIDTH = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}


def local_bytes(path, limit):
    if path.stat().st_size > limit:
        raise ValueError('Model resource exceeds byte budget')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Model resource grew beyond byte budget')
    return raw


class Model:
    def __init__(self, path, workspace):
        self.path, self.workspace = path, workspace.resolve()
        raw = local_bytes(path, LIMIT)
        self.remaining = LIMIT - len(raw)
        binary = None
        if path.suffix.lower() == '.glb':
            magic, version, length = struct.unpack_from('<4sII', raw)
            if (magic, version, length) != (b'glTF', 2, len(raw)):
                raise ValueError('Invalid GLB header')
            size, kind = struct.unpack_from('<II', raw, 12)
            if kind != 0x4e4f534a or size > length - 20:
                raise ValueError('Invalid GLB JSON chunk')
            self.doc = json.loads(raw[20:20+size])
            offset = 20 + size
            while offset < length:
                size, kind = struct.unpack_from('<II', raw, offset)
                offset += 8
                if size > length - offset:
                    raise ValueError('Truncated GLB chunk')
                if kind == 0x004e4942:
                    binary = memoryview(raw)[offset:offset+size]
                offset += size
        elif path.suffix.lower() == '.gltf':
            self.doc = json.loads(raw)
        else:
            raise ValueError('Select a .glb or .gltf file')
        if self.doc['asset']['version'] != '2.0':
            raise ValueError('Expected glTF 2.0')
        unsupported = set(self.doc.get('extensionsRequired', [])) - {'KHR_materials_unlit', 'KHR_mesh_quantization', 'KHR_texture_transform'}
        if unsupported:
            raise ValueError('Unsupported required extensions: ' + ', '.join(sorted(unsupported)))
        self.buffers = []
        for buf in self.doc.get('buffers', []):
            data = self.resource(buf['uri']) if 'uri' in buf else binary
            if data is None or not 0 <= buf['byteLength'] <= len(data):
                raise ValueError('Missing or truncated model buffer')
            self.buffers.append(memoryview(data)[:buf['byteLength']])
        self.cached = {}
        self.accessor_bytes = 0

    def access(self, index):
        if index not in self.cached:
            values = self._access(index)
            self.accessor_bytes += values.nbytes
            if self.accessor_bytes > 4 * LIMIT:
                raise ValueError('Decoded model exceeds accessor budget')
            self.cached[index] = values
        return self.cached[index]

    def resource(self, uri):
        if uri.startswith('data:'):
            header, data = uri.split(',', 1)
            if not header.endswith(';base64'):
                raise ValueError('Expected a base64 data URI')
            return base64.b64decode(data, validate=True)
        parsed = urlsplit(uri)
        relative = unquote(parsed.path)
        if parsed.scheme or parsed.netloc or '\\' in relative or ':' in relative or relative.startswith('/'):
            raise ValueError('Model resource must be workspace-relative')
        path = (self.path.parent / relative).resolve()
        path.relative_to(self.workspace)
        raw = local_bytes(path, self.remaining)
        self.remaining -= len(raw)
        return raw

    def view(self, index):
        view = self.doc['bufferViews'][index]
        data = self.buffers[view['buffer']]
        start, size = view.get('byteOffset', 0), view['byteLength']
        if min(start, size) < 0 or start + size > len(data):
            raise ValueError('Invalid buffer view')
        return data[start:start+size]

    def array(self, ref, dtype, n, width):
        stride = self.doc['bufferViews'][ref['bufferView']].get('byteStride', dtype.itemsize * width)
        return np.ndarray((n, width), dtype=dtype, buffer=self.view(ref['bufferView']),
                          offset=ref.get('byteOffset', 0), strides=(stride, dtype.itemsize))

    def _access(self, index):
        a = self.doc['accessors'][index]
        dtype, width, n = np.dtype(TYPES[a['componentType']]), WIDTH[a['type']], a['count']
        if n < 0 or n * width * dtype.itemsize > LIMIT or n > 2_000_000:
            raise ValueError('Accessor exceeds model observation budget')
        values = self.array(a, dtype, n, width) if 'bufferView' in a else np.zeros((n, width), dtype)
        if 'sparse' in a:
            sparse = a['sparse']
            indices = sparse['indices']
            ids = self.array(indices, np.dtype(TYPES[indices['componentType']]), sparse['count'], 1).ravel()
            values = values.copy()
            values[ids] = self.array(sparse['values'], dtype, sparse['count'], width)
        if a.get('normalized'):
            values = np.maximum(values.astype(np.float64) / np.iinfo(dtype).max, -1)
        if not np.isfinite(values).all():
            raise ValueError('Non-finite model accessor')
        return values
