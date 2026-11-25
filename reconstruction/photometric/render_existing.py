"""Render Rig's published static mesh at the exact evaluation cameras (requires moderngl)."""

import argparse
import json
from contextlib import ExitStack
from pathlib import Path

import moderngl
import numpy as np
from PIL import Image

VERTEX_SHADER = """
#version 330
in vec3 position;
in vec2 texture_uv;
out vec2 uv;
uniform mat4 clip_from_scene;
void main() {
    gl_Position = clip_from_scene * vec4(position, 1.);
    uv = texture_uv;
}
"""
FRAGMENT_SHADER = """
#version 330
uniform sampler2D photograph;
in vec2 uv;
out vec4 color;
void main() { color = vec4(texture(photograph, uv).rgb, 1.); }
"""


def pinhole_to_clip(intrinsics, width, height, near=0.05, far=2000.0):
    # OpenCV has +z forward and +y down. OpenGL clips to [-w, w] on all three axes.
    fx, skew, cx = intrinsics[0]
    _, fy, cy = intrinsics[1]
    return np.array(
        [
            [2 * fx / width, 2 * skew / width, 2 * cx / width - 1, 0],
            [0, -2 * fy / height, 1 - 2 * cy / height, 0],
            [0, 0, (far + near) / (far - near), -2 * far * near / (far - near)],
            [0, 0, 1, 0],
        ]
    )


def upload_patch(context, program, directory, patch, resources):
    def use(resource):
        resources.callback(resource.release)
        return resource

    vertices = use(context.buffer((directory / patch["vertices"]).read_bytes()))
    indices = use(context.buffer((directory / patch["indices"]).read_bytes()))
    vertex_array = use(
        context.vertex_array(
            program,
            [(vertices, "3f 2f", "position", "texture_uv")],
            index_buffer=indices,
            index_element_size=4,
        )
    )
    with Image.open(directory / patch["texture"]) as image:
        pixels = image.convert("RGB").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        tex = use(context.texture(pixels.size, 3, pixels.tobytes(), alignment=1))
    tex.repeat_x = tex.repeat_y = False
    tex.build_mipmaps()
    return tex, vertex_array


def render_existing(surface_directory, cameras, output):
    camera_data = json.loads(cameras.read_text())
    views = [row for row in camera_data["views"] if row["split"] == "holdout"]
    if not views:
        raise ValueError("Missing holdout camera poses")
    transform = np.asarray(camera_data["world"]["from_legacy_display"])
    manifest = json.loads((surface_directory / "manifest.json").read_text())
    output.mkdir(parents=True, exist_ok=True)
    with ExitStack() as resources:
        context = moderngl.create_standalone_context(require=330)
        resources.callback(context.release)
        context.enable(moderngl.DEPTH_TEST)
        program = context.program(
            vertex_shader=VERTEX_SHADER, fragment_shader=FRAGMENT_SHADER
        )
        resources.callback(program.release)
        patches = [
            upload_patch(context, program, surface_directory, patch, resources)
            for patch in manifest["patches"]
        ]
        width, height = views[0]["width"], views[0]["height"]
        target = context.simple_framebuffer((width, height), components=4)
        resources.callback(target.release)
        target.use()
        for view in views:
            if (view["width"], view["height"]) != (width, height):
                raise ValueError(
                    "Evaluate mixed camera resolutions in separate batches"
                )
            matrix = (
                pinhole_to_clip(view["K"], width, height)
                @ np.linalg.inv(view["c2w"])
                @ transform
            )
            program["clip_from_scene"].write(
                np.ascontiguousarray(matrix.T, dtype="<f4").tobytes()
            )
            target.clear(0.13, 0.15, 0.18, 0, depth=1)
            for texture, vertices in patches:
                texture.use()
                vertices.render()
            # Render exactly the static geometry, with the same neutral background as the Gaussian fit.
            pixels = Image.frombytes(
                "RGB", (width, height), target.read(components=3, alignment=1)
            )
            pixels.transpose(Image.Transpose.FLIP_TOP_BOTTOM).save(
                output / (view["id"] + ".png")
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("surfaces", type=Path)
    parser.add_argument("cameras", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render_existing(args.surfaces, args.cameras, args.output)
