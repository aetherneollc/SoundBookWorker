"""Minimal zero-dependency binary glTF 2.0 (.glb/.gltf) mesh loader for OpenGL display lists."""
import json, struct
from functools import lru_cache
from math import hypot
from pathlib import Path
from raster import o, list_start, color, normal, vertex, push, pop, scale, rotate, rgb

HERE = Path(__file__).resolve().parent


def _read_accessor(glb_json, bin_chunk, accessor_idx):
    acc = glb_json['accessors'][accessor_idx]
    bv = glb_json['bufferViews'][acc['bufferView']]
    offset = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
    count = acc['count']
    comp = acc['componentType']
    kind = acc['type']
    ncomp = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}[kind]
    fmt_char = {5120: 'b', 5121: 'B', 5122: 'h', 5123: 'H', 5125: 'I', 5126: 'f'}[comp]
    elem_size = struct.calcsize(fmt_char)
    stride = bv.get('byteStride') or (ncomp * elem_size)
    out = []
    for i in range(count):
        base = offset + i * stride
        vals = struct.unpack_from('<' + fmt_char * ncomp, bin_chunk, base)
        out.append(vals[0] if ncomp == 1 else vals)
    return out


def _face_normal(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    l = hypot(nx, ny, nz) or 1.0
    return (nx / l, ny / l, nz / l)


@lru_cache(None)
def load_glb(path_str):
    p = Path(path_str)
    raw = p.read_bytes()
    if raw[:4] == b'glTF':
        magic, version, length = struct.unpack_from('<III', raw, 0)
        if magic != 0x46546C67 or version != 2:
            raise ValueError(f'Unsupported glTF version: {version}')
        pos = 12
        glb_json = None
        bin_chunk = b''
        while pos < length:
            clen, ctype = struct.unpack_from('<II', raw, pos)
            pos += 8
            payload = raw[pos:pos + clen]
            pos += clen
            if ctype == 0x4E4F534A:
                glb_json = json.loads(payload.decode('utf-8'))
            elif ctype == 0x004E4942:
                bin_chunk = payload
        if glb_json is None:
            raise ValueError('Missing JSON chunk in glb')
    else:
        glb_json = json.loads(raw.decode('utf-8'))
        bin_chunk = (p.parent / glb_json['buffers'][0]['uri']).read_bytes() if glb_json.get('buffers') else b''

    materials = glb_json.get('materials') or []
    dl = list_start()
    o.glBegin(4)  # GL_TRIANGLES
    for mesh in glb_json.get('meshes', []):
        for prim in mesh.get('primitives', []):
            attrs = prim['attributes']
            positions = _read_accessor(glb_json, bin_chunk, attrs['POSITION'])
            normals = _read_accessor(glb_json, bin_chunk, attrs['NORMAL']) if 'NORMAL' in attrs else None
            if 'indices' in prim:
                indices = _read_accessor(glb_json, bin_chunk, prim['indices'])
            else:
                indices = list(range(len(positions)))
            rgba_f = (0.85, 0.75, 0.55, 1.0)
            if 'material' in prim and prim['material'] < len(materials):
                pbr = materials[prim['material']].get('pbrMetallicRoughness', {})
                rgba_f = tuple(pbr.get('baseColorFactor', rgba_f))
            rgb(rgba_f[0], rgba_f[1], rgba_f[2])
            for k in range(0, len(indices) - 2, 3):
                i0, i1, i2 = indices[k], indices[k + 1], indices[k + 2]
                p0, p1, p2 = positions[i0], positions[i1], positions[i2]
                fn = None if normals else _face_normal(p0, p1, p2)
                for idx, pt in ((i0, p0), (i1, p1), (i2, p2)):
                    n = normals[idx] if normals else fn
                    normal(*n)
                    vertex(*pt)
    o.glEnd()
    o.glEndList()
    return dl


def draw_glb(path, x=0, y=0, z=0, s=1.0, yaw=0, tint=None):
    dl = load_glb(str(Path(path).resolve()))
    push(x, y, z, yaw)
    scale(s, s, s)
    if tint:
        color(tint)
    o.glCallList(dl)
    pop()


def _build_crest_geometry():
    # Multi-layered hexagonal industrial bridge guard nameplate crest (chamfered shield + twin ribs)
    from math import cos, sin, tau
    verts = []
    norms = []
    idxs = []

    def add_tri(a, b, c):
        n = _face_normal(a, b, c)
        base = len(verts)
        verts.extend([a, b, c])
        norms.extend([n, n, n])
        idxs.extend([base, base + 1, base + 2])

    def add_quad(a, b, c, d):
        add_tri(a, b, c)
        add_tri(a, c, d)

    def add_prism(ring_pts, z0, z1):
        m = len(ring_pts)
        c0 = (0.0, 0.0, z0)
        c1 = (0.0, 0.0, z1)
        for i in range(m):
            p = ring_pts[i]
            q = ring_pts[(i + 1) % m]
            add_tri(c1, (p[0], p[1], z1), (q[0], q[1], z1))
            add_tri(c0, (q[0], q[1], z0), (p[0], p[1], z0))
            add_quad((p[0], p[1], z0), (q[0], q[1], z0), (q[0], q[1], z1), (p[0], p[1], z1))

    outer = []
    for i in range(6):
        ang = tau * i / 6 + tau / 12
        r = 0.92 if i in (0, 3) else 0.78
        outer.append((r * cos(ang), r * sin(ang) * 1.15))
    add_prism(outer, -0.14, 0.14)

    inner = [(x * 0.56, y * 0.56) for x, y in outer]
    add_prism(inner, 0.14, 0.26)

    # Central bridge arch bar
    arch = [(-0.46, -0.11), (0.46, -0.11), (0.34, 0.18), (-0.34, 0.18)]
    add_prism(arch, 0.26, 0.34)
    return verts, norms, idxs


def ensure_bridge_crest(path=None):
    target = Path(path) if path else (HERE / 'bridge_crest.glb')
    if target.is_file() and target.stat().st_size > 128:
        return target
    verts, norms, idxs = _build_crest_geometry()
    v_bytes = b''.join(struct.pack('<3f', *v) for v in verts)
    n_bytes = b''.join(struct.pack('<3f', *n) for n in norms)
    i_bytes = b''.join(struct.pack('<H', i) for i in idxs)
    while len(i_bytes) % 4:
        i_bytes += b'\x00'
    bin_blob = v_bytes + n_bytes + i_bytes
    while len(bin_blob) % 4:
        bin_blob += b'\x00'

    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    doc = {
        'asset': {'version': '2.0', 'generator': 'SoundBookWorker gltf_mesh'},
        'scene': 0,
        'scenes': [{'nodes': [0]}],
        'nodes': [{'mesh': 0, 'name': 'BridgeCrest'}],
        'materials': [{
            'name': 'AgedBrass',
            'pbrMetallicRoughness': {
                'baseColorFactor': [0.92, 0.64, 0.24, 1.0],
                'metallicFactor': 0.85,
                'roughnessFactor': 0.32,
            },
        }],
        'meshes': [{
            'name': 'BridgeCrestMesh',
            'primitives': [{
                'attributes': {'POSITION': 0, 'NORMAL': 1},
                'indices': 2,
                'material': 0,
            }],
        }],
        'buffers': [{'byteLength': len(bin_blob)}],
        'bufferViews': [
            {'buffer': 0, 'byteOffset': 0, 'byteLength': len(v_bytes), 'target': 34962},
            {'buffer': 0, 'byteOffset': len(v_bytes), 'byteLength': len(n_bytes), 'target': 34962},
            {'buffer': 0, 'byteOffset': len(v_bytes) + len(n_bytes), 'byteLength': len(i_bytes), 'target': 34963},
        ],
        'accessors': [
            {
                'bufferView': 0, 'componentType': 5126, 'count': len(verts), 'type': 'VEC3',
                'min': [min(xs), min(ys), min(zs)], 'max': [max(xs), max(ys), max(zs)],
            },
            {'bufferView': 1, 'componentType': 5126, 'count': len(norms), 'type': 'VEC3'},
            {'bufferView': 2, 'componentType': 5123, 'count': len(idxs), 'type': 'SCALAR'},
        ],
    }
    json_bytes = json.dumps(doc, separators=(',', ':')).encode('utf-8')
    while len(json_bytes) % 4:
        json_bytes += b' '
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    glb = (
        struct.pack('<III', 0x46546C67, 2, total)
        + struct.pack('<II', len(json_bytes), 0x4E4F534A) + json_bytes
        + struct.pack('<II', len(bin_blob), 0x004E4942) + bin_blob
    )
    target.write_bytes(glb)
    return target
