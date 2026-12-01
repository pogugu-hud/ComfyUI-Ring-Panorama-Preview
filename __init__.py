"""ComfyUI output node for a textured five-panel scenery ring."""
import base64
import io
import json
import re
import struct
import tempfile
import uuid
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import folder_paths
import numpy as np
import torch
from aiohttp import web
from comfy_execution.graph import ExecutionBlocker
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
    RETURN_TYPES = ("STRING", "STRING", "IMAGE", "IMAGE")
    RETURN_NAMES = ("viewer_url", "glb_download_url", "model_image", "strip_image")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"glb_path": ("STRING", {"forceInput": True}),
                             "preview_glb": ("BOOLEAN", {"default": True}),
                             "preview_strip": ("BOOLEAN", {"default": True})},
                "optional": {"download_url": ("STRING", {"forceInput": True}),
                             "viewer_origin": ("STRING", {"default": ""})}}

    def preview(self, glb_path, preview_glb, preview_strip, download_url="", viewer_origin=""):
        path = model_file(glb_path)
        relative = path.relative_to(Path(folder_paths.get_output_directory()).resolve())
        source = urlsplit(viewer_origin.strip() or download_url.strip())
        prefix = "/api" if viewer_origin.strip() or "/api/view" in source.path else ""
        origin = (urlunsplit((source.scheme, source.netloc, "", "", ""))
                  if source.scheme in ("http", "https") and source.hostname else "")
        query = urlencode({"filename": relative.name, "subfolder": "/".join(relative.parts[:-1]),
                           "type": "output"})
        asset_url = (download_url.strip() if download_url.strip() and not viewer_origin.strip()
                     else f"{origin}{prefix}/view?{query}")
        pictures = []
        link = ""
        model_image = ExecutionBlocker(None)
        strip_image = ExecutionBlocker(None)
        if preview_glb or preview_strip:
            pieces, images = load_ring(path)
            token = uuid.uuid4().hex
            directory = preview_dir()

            def save_picture(image, kind):
                name = f"{token}-{kind}.png"
                image.save(directory / name, format="PNG")
                pictures.append({"filename": name, "subfolder": directory.name, "type": "temp"})
                pixels = np.array(image.convert("RGB"), dtype=np.float32) / 255.0
                return torch.from_numpy(pixels).unsqueeze(0)

            if preview_strip:
                strip = strip_preview(pieces, images)
            if preview_glb:
                model_image = save_picture(model_preview(pieces, images), "model")
                save_viewer(pieces, images, directory / (token + ".html"))
                link = f"{origin}{prefix}/ring-panorama/view/{token}"
            if preview_strip:
                strip_image = save_picture(strip, "strip")
        return {"ui": {"images": pictures, "text": [link] if link else []},
                "result": (link, asset_url, model_image, strip_image)}


class RingPanelDownloads:
    CATEGORY = "3d/export"
    FUNCTION = "package"
    OUTPUT_NODE = True
    RETURN_NAMES = ("panel_01_url", "panel_02_url", "panel_03_url", "panel_04_url",
                    "panel_05_url", "zip_url", "all_links")
    RETURN_TYPES = ("STRING",) * len(RETURN_NAMES)

    @classmethod
    def INPUT_TYPES(cls):
        slots = {f"glb_path_{i}": ("STRING", {"forceInput": True,
                 "tooltip": "Connect an export node's download_url or glb_path."}) for i in range(1, 6)}
        slots["workbench_url"] = ("STRING", {"default": ""})
        return {"required": {}, "optional": slots}

    def package(self, glb_path_1="", glb_path_2="", glb_path_3="", glb_path_4="", glb_path_5="", workbench_url=""):
        base = workbench_url.strip().rstrip("/")
        if base:
            parts = urlsplit(base)
            if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                    or parts.path or parts.query or parts.fragment):
                raise ValueError("workbench_url must be the HTTP(S) origin of this workbench")
        root = Path(folder_paths.get_output_directory()).resolve()
        files = []
        for slot, value in enumerate((glb_path_1, glb_path_2, glb_path_3, glb_path_4, glb_path_5)):
            if not value or not value.strip():
                continue
            try:
                value = value.strip()
                url = urlsplit(value)
                is_link = bool(url.scheme or url.netloc) or url.path in ("/api/view", "/view")
                if is_link:
                    if (url.path not in ("/api/view", "/view") or url.fragment or url.username is not None
                            or (url.netloc and (not url.hostname or url.scheme not in ("https", "http")))):
                        raise ValueError("Expected a ComfyUI output download_url")
                    if url.netloc:
                        origin = f"{url.scheme}://{url.netloc}"
                        if base and origin != base:
                            raise ValueError("Connect a download_url from this workbench")
                        base = origin
                    query = parse_qs(url.query, keep_blank_values=True)
                    filename, = query.get("filename", [])
                    subfolder, = query.get("subfolder", [""])
                    if (not filename or Path(filename).name != filename or Path(subfolder).is_absolute()
                            or ".." in Path(subfolder).parts or query.get("type") != ["output"]):
                        raise ValueError("Invalid GLB output link")
                    path = model_file(str(Path(subfolder) / filename))
                else:
                    path = model_file(value)
                with path.open("rb") as stream:
                    if stream.read(12) != struct.pack("<4sII", b"glTF", 2, path.stat().st_size):
                        raise ValueError("Incomplete or invalid GLB 2.0 header")
                files.append((slot, path, value if is_link else ""))
            except (OSError, ValueError, struct.error) as error:
                raise ValueError(f"glb_path_{slot + 1}: {error}") from error

        if not files:
            return {"ui": {"3d": []}, "result": ("",) * 7}
        endpoint = f"{base}/api/view" if base else "/view"
        parent = root / "ring-panel-downloads"
        parent.mkdir(exist_ok=True)
        if parent.resolve().parent != root:
            raise ValueError("Bundle storage must be inside the output directory")
        destination = parent / uuid.uuid4().hex
        archive_name = "ring-panels.zip"
        links = [""] * 5
        descriptors = []
        listing = []
        with tempfile.TemporaryDirectory(dir=parent) as staging:
            ready = Path(staging) / "bundle"
            ready.mkdir()
            with zipfile.ZipFile(ready / archive_name, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as bundle:
                for slot, path, upstream_url in files:
                    folder = path.relative_to(root).parent.as_posix()
                    descriptor = {"filename": path.name, "subfolder": "" if folder == "." else folder, "type": "output"}
                    descriptors.append(descriptor)
                    links[slot] = upstream_url or f"{endpoint}?{urlencode(descriptor)}"
                    name = f"{slot + 1:02d}-{path.name}"
                    bundle.write(path, arcname=name)
                    listing.append(f"{name}\n{links[slot]}")
            ready.rename(destination)
        archive = {"filename": archive_name, "subfolder": destination.relative_to(root).as_posix(), "type": "output"}
        zip_url = f"{endpoint}?{urlencode(archive)}"
        listing.append(f"{archive_name}\n{zip_url}")
        return {"ui": {"3d": descriptors}, "result": (*links, zip_url, "\n\n".join(listing))}


NODE_CLASS_MAPPINGS = {"RingPanoramaPreview": RingPanoramaPreview, "RingPanelDownloads": RingPanelDownloads}
NODE_DISPLAY_NAME_MAPPINGS = {
    "RingPanoramaPreview": "Ring Panorama Preview / 环景 GLB 与五图长条预览",
    "RingPanelDownloads": "Ring Panel Downloads / 五片 GLB 单独下载与 ZIP 打包",
}
