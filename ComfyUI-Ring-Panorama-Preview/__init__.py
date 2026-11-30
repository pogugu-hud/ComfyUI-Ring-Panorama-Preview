"""ComfyUI output node for a textured five-panel scenery ring."""
import base64
import io
import json
import re
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import folder_paths
import numpy as np
from aiohttp import web
from server import PromptServer

from .ring import load_ring, model_preview, strip_preview


def preview_dir():
    directory = Path(folder_paths.get_temp_directory()) / "ring-panorama"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def model_file(value):
    root = Path(folder_paths.get_output_directory()).resolve()
    path = (root / value).resolve(strict=True)
    if root not in path.parents or path.suffix.lower() != ".glb" or not path.is_file():
        raise ValueError("Connect a GLB file in the ComfyUI output directory")
    return path


def save_viewer(pieces, images, target):
    keys = list(images)
    textures = []
    for key in keys:
        stream = io.BytesIO()
        images[key].save(stream, format="PNG")
        textures.append(base64.b64encode(stream.getvalue()).decode("ascii"))
    bounds = np.concatenate([pos for pos, _, _, _ in pieces])
    center = (bounds.min(0) + bounds.max(0)) / 2
    radius = max(1e-9, np.linalg.norm(bounds - center, axis=1).max())
    meshes = [{"pos": ((pos - center) / radius).round(7).tolist(), "uv": uv.round(7).tolist(),
               "indices": idx.tolist(), "texture": keys.index(key)} for pos, uv, idx, key in pieces]
    payload = json.dumps({"textures": textures, "pieces": meshes}, separators=(",", ":"), allow_nan=False)
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    target.write_text(template.replace("__RING_SCENE__", payload), encoding="utf-8")


@PromptServer.instance.routes.get("/ring-panorama/view/{token}")
async def show_viewer(request):
    token = request.match_info["token"]
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise web.HTTPNotFound()
    target = preview_dir() / (token + ".html")
    if not target.is_file():
        raise web.HTTPNotFound(text="Preview expired. Run the preview node again.")
    return web.FileResponse(target, headers={"Content-Type": "text/html; charset=utf-8",
                                             "X-Content-Type-Options": "nosniff",
                                             "Referrer-Policy": "no-referrer",
                                             "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'"})


class RingPanoramaPreview:
    CATEGORY = "image/preview"
    FUNCTION = "preview"
    OUTPUT_NODE = True
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("viewer_url",)

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"glb_path": ("STRING", {"forceInput": True}),
                             "preview_glb": ("BOOLEAN", {"default": True}),
                             "preview_strip": ("BOOLEAN", {"default": True})},
                "optional": {"download_url": ("STRING", {"forceInput": True}),
                             "viewer_origin": ("STRING", {"default": ""})}}

    def preview(self, glb_path, preview_glb, preview_strip, download_url="", viewer_origin=""):
        pictures = []
        link = ""
        if preview_glb or preview_strip:
            pieces, images = load_ring(model_file(glb_path))
            token = uuid.uuid4().hex
            directory = preview_dir()

            def save_picture(image, kind):
                name = f"{token}-{kind}.png"
                image.save(directory / name, format="PNG")
                pictures.append({"filename": name, "subfolder": directory.name, "type": "temp"})

            if preview_strip:
                strip = strip_preview(pieces, images)
            if preview_glb:
                save_picture(model_preview(pieces, images), "model")
                save_viewer(pieces, images, directory / (token + ".html"))
                source = urlsplit(viewer_origin.strip() or download_url.strip())
                prefix = "/api" if viewer_origin.strip() or "/api/view" in source.path else ""
                route = f"{prefix}/ring-panorama/view/{token}"
                link = (urlunsplit((source.scheme, source.netloc, route, "", ""))
                        if source.scheme in ("http", "https") and source.hostname else route)
            if preview_strip:
                save_picture(strip, "strip")
        return {"ui": {"images": pictures, "text": [link] if link else []}, "result": (link,)}


NODE_CLASS_MAPPINGS = {"RingPanoramaPreview": RingPanoramaPreview}
NODE_DISPLAY_NAME_MAPPINGS = {"RingPanoramaPreview": "Ring Panorama Preview / 环景 GLB 与五图长条预览"}
