"""Render the existing vertex-colored vehicle hull and photographic patches at actor fit poses."""

import argparse
import json
from contextlib import ExitStack
from pathlib import Path

import moderngl
import numpy as np
from PIL import Image
from render_existing import (
    FRAGMENT_SHADER,
    VERTEX_SHADER,
    pinhole_to_clip,
    upload_patch,
)

VERTEX_COLOR = """
#version 330
in vec3 position;
in vec3 linear_rgb;
out vec3 color;
uniform mat4 clip_from_scene;
void main(){ gl_Position=clip_from_scene*vec4(position,1.); color=linear_rgb; }
"""
FRAGMENT_COLOR = """
#version 330
in vec3 color;
out vec4 result;
void main(){
    vec3 srgb=mix(12.92*color, 1.055*pow(max(color,vec3(0.)),vec3(1./2.4))-.055,
                  greaterThan(color,vec3(.0031308)));
    result=vec4(clamp(srgb,0.,1.),1.);
}
"""


def render(replay, cameras, output, track_id):
    old = json.loads((replay / "tracks/manifest.json").read_text())
    actor = next(track for track in old["tracks"] if track["id"] == track_id)
    to_meters = np.diag([old["scale"]["meters_per_display_unit"]] * 3 + [1])
    views = [
        v for v in json.loads(cameras.read_text())["views"] if v["split"] == "holdout"
    ]
    if not views:
        raise ValueError("No actor holdout views")
    output.mkdir(parents=True, exist_ok=True)
    with ExitStack() as resources:

        def managed(resource):
            resources.callback(resource.release)
            return resource

        context = managed(moderngl.create_standalone_context(require=330))
        context.enable(moderngl.DEPTH_TEST)
        color = managed(
            context.program(vertex_shader=VERTEX_COLOR, fragment_shader=FRAGMENT_COLOR)
        )
        surface = managed(context.buffer((replay / actor["shape"]).read_bytes()))
        indices = managed(context.buffer((replay / actor["triangles"]).read_bytes()))
        hull = managed(
            context.vertex_array(
                color,
                [(surface, "3f 3f", "position", "linear_rgb")],
                index_buffer=indices,
                index_element_size=4,
            )
        )
        textured = managed(
            context.program(
                vertex_shader=VERTEX_SHADER, fragment_shader=FRAGMENT_SHADER
            )
        )
        texture, panels = upload_patch(
            context, textured, replay, actor["texture_patch"], resources
        )
        size = (views[0]["width"], views[0]["height"])
        target = managed(context.simple_framebuffer(size, components=4))
        target.use()
        for view in views:
            if size != (view["width"], view["height"]):
                raise ValueError("Each crop must have one common size")
            matrix = (
                pinhole_to_clip(view["K"], *size)
                @ np.linalg.inv(view["c2w"])
                @ to_meters
            )
            uniform = np.ascontiguousarray(matrix.T, dtype="<f4").tobytes()
            color["clip_from_scene"].write(uniform)
            textured["clip_from_scene"].write(uniform)
            target.clear(0.13, 0.15, 0.18, 0, depth=1)
            hull.render()
            context.polygon_offset = (-1.0, -1.0)
            texture.use()
            panels.render()
            context.polygon_offset = (0.0, 0.0)
            pixels = Image.frombytes(
                "RGBA", size, target.read(components=4, alignment=1)
            ).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            pixels.convert("RGB").save(output / (view["id"] + ".png"))
            pixels.getchannel("A").save(output / (view["id"] + "-alpha.png"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("replay", "cameras", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--actor", required=True)
    args = parser.parse_args()
    render(args.replay, args.cameras, args.output, args.actor)
