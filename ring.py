"""Read textured triangle meshes and embedded base-color images from a GLB 2.0."""
import io
import json
import struct
from pathlib import Path

import numpy as np
from PIL import Image


def load_ring(path):
    with Path(path).open("rb") as stream:
        magic, version, size = struct.unpack("<4sII", stream.read(12))
        if (magic, version) != (b"glTF", 2) or size != Path(path).stat().st_size or size > 128 << 20:
            raise ValueError("Expected an embedded GLB 2.0 up to 128 MiB")
        length, kind = struct.unpack("<I4s", stream.read(8))
        if kind != b"JSON" or length > min(size - 20, 8 << 20):
            raise ValueError("Invalid glTF metadata")
        doc = json.loads(stream.read(length))
        length, kind = struct.unpack("<I4s", stream.read(8))
        if kind != b"BIN\0" or stream.tell() + length != size:
            raise ValueError("Expected one embedded GLB buffer")
        blob = stream.read(length)

    def view(index):
        desc = doc["bufferViews"][index]
        offset = desc.get("byteOffset", 0)
        length = desc["byteLength"]
        if desc["buffer"] != 0 or offset < 0 or length < 0 or offset + length > len(blob):
            raise ValueError("Invalid embedded buffer view")
        return memoryview(blob)[offset:offset + length], desc.get("byteStride")

    def attribute(index, shape):
        acc = doc["accessors"][index]
        if acc["type"] != shape or "sparse" in acc or not 0 < acc["count"] <= 300000:
            raise ValueError("Unsupported mesh accessor")
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[shape]
        dtype = np.dtype({5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[acc["componentType"]])
        data, stride = view(acc["bufferView"])
        values = np.ndarray((acc["count"], width), dtype=dtype, buffer=data,
                            offset=acc.get("byteOffset", 0),
                            strides=(stride or width * dtype.itemsize, dtype.itemsize))
        if acc.get("normalized") and dtype.kind == "u":
            return values.astype(float) / np.iinfo(dtype).max
        return values

    pieces = []
    images = {}

    def visit(index, parent, ancestors):
        if index in ancestors or len(ancestors) > 64:
            raise ValueError("Invalid glTF scene hierarchy")
        node = doc["nodes"][index]
        world = parent @ transform(node)
        if "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                if prim.get("mode", 4) != 4:
                    raise ValueError("Expected textured triangles")
                mat = doc["materials"][prim["material"]]["pbrMetallicRoughness"]
                tex = mat["baseColorTexture"]
                image_index = doc["textures"][tex["index"]]["source"]
                if image_index not in images:
                    if len(images) >= 16:
                        raise ValueError("Too many textures for a scenery preview")
                    data, _ = view(doc["images"][image_index]["bufferView"])
                    with Image.open(io.BytesIO(data)) as source:
                        if source.width * source.height > 16_777_216:
                            raise ValueError("Texture exceeds 16 megapixels")
                        source.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                        images[image_index] = source.convert("RGBA")
                attrs = prim["attributes"]
                pos = attribute(attrs["POSITION"], "VEC3") @ world[:3, :3].T + world[:3, 3]
                uv = attribute(attrs["TEXCOORD_" + str(tex.get("texCoord", 0))], "VEC2")
                idx = attribute(prim["indices"], "SCALAR").ravel() if "indices" in prim else np.arange(len(pos))
                if idx.dtype.kind not in "ui" or idx.max() >= len(pos) or len(uv) != len(pos):
                    raise ValueError("Invalid triangle indices or UVs")
                if sum(len(p[2]) for p in pieces) + len(idx) // 3 > 12000:
                    raise ValueError("Preview supports up to 12000 scenery triangles")
                pieces.append((pos, uv, idx.reshape(-1, 3), image_index))
        for child in node.get("children", []):
            visit(child, world, ancestors | {index})

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4), set())
    if not pieces:
        raise ValueError("No textured scenery meshes found")
    return pieces, images


def transform(node):
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=float).reshape(4, 4).T
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    rotation = np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                         [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                         [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])
    matrix = np.eye(4)
    matrix[:3, :3] = rotation * node.get("scale", [1, 1, 1])
    matrix[:3, 3] = node.get("translation", [0, 0, 0])
    return matrix


BACKGROUND = (47, 55, 67)


def strip_preview(pieces, images):
    # Each primitive in the merged ring is one panel, including reused textures.
    panels = [images[key] for _, _, _, key in pieces]
    if len(panels) != 5:
        raise ValueError(f"Five-panel strip requires five textured primitives, found {len(panels)}")
    ratios = [im.width / im.height for im in panels]
    height = max(1, min(512, min(im.height for im in panels), int(5120 / sum(ratios))))
    widths = [max(1, round(height * r)) for r in ratios]
    canvas = Image.new("RGB", (sum(widths), height), BACKGROUND)
    left = 0
    for panel, width in zip(panels, widths):
        panel = panel.resize((width, height), Image.Resampling.LANCZOS)
        canvas.paste(panel, (left, 0), panel)
        left += width
    return canvas


def model_preview(pieces, images):
    # Orthographic orbit view. Sample the actual GLB triangles at pixel centers.
    width, height = 1280, 640
    canvas = np.full((height, width, 3), BACKGROUND, dtype=np.uint8)
    yaw, pitch = np.radians([25, 24])
    right = np.array([np.cos(yaw), 0, -np.sin(yaw)])
    depth = np.array([np.sin(yaw)*np.cos(pitch), np.sin(pitch), np.cos(yaw)*np.cos(pitch)])
    camera = np.stack([right, -np.cross(depth, right), depth], axis=1)
    projected = [pos @ camera for pos, _, _, _ in pieces]
    xy = np.concatenate(projected)[:, :2]
    center = (xy.min(0) + xy.max(0)) / 2
    scale = min(np.array([width - 60, height - 60]) / np.maximum(np.ptp(xy, axis=0), 1e-9))
    triangles = []
    for projected_piece, (_, uv, indices, key) in zip(projected, pieces):
        pts = (projected_piece[:, :2] - center) * scale + [width/2, height/2]
        for ids in indices:
            triangles.append((projected_piece[ids, 2].mean(), pts[ids], uv[ids], key))
    textures = {k: np.asarray(v) for k, v in images.items()}
    for _, pts, uv, key in sorted(triangles, key=lambda t: t[0]):
        lo = np.maximum(np.floor(pts.min(0)).astype(int), 0)
        hi = np.minimum(np.ceil(pts.max(0)).astype(int), [width, height])
        if np.any(hi <= lo):
            continue
        basis = (pts[1:] - pts[0]).T
        if abs(np.linalg.det(basis)) < 1e-7:
            continue
        yy, xx = np.mgrid[lo[1]:hi[1], lo[0]:hi[0]]
        coords = np.stack([xx + .5 - pts[0, 0], yy + .5 - pts[0, 1]], axis=-1)
        weights = coords @ np.linalg.inv(basis).T
        inside = (weights.min(-1) >= 0) & (weights.sum(-1) <= 1)
        texcoord = np.clip(uv[0] + weights[inside] @ (uv[1:] - uv[0]), 0, 1)
        texture = textures[key]
        tx, ty = np.rint(texcoord * [texture.shape[1]-1, texture.shape[0]-1]).astype(int).T
        rgba = texture[ty, tx]
        alpha = rgba[:, 3:] / 255.
        dest = canvas[lo[1]:hi[1], lo[0]:hi[0]]
        dest[inside] = rgba[:, :3] * alpha + dest[inside] * (1-alpha)
    return Image.fromarray(canvas)
