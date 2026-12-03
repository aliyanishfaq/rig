"""Closed tractor/trailer completion for a partially observed UNFI semi.

This is an explicit procedural appearance prior, not a reconstructed or learned
asset. Its white aerodynamic cab, metal fuel tanks, plain pale refrigerated
trailer and eighteen wheels follow the visible clip. Unseen surfaces and the
default 18 m dimensions are class priors; no world position or trajectory is
created here. Local axes are nose +X, left +Y, roof +Z, ground Z=0.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import trimesh
from trimesh.visual.material import PBRMaterial


def material(name, color, metal=0, rough=.5, emission=None, texture=None):
    return PBRMaterial(name=name, baseColorFactor=color, metallicFactor=metal,
                       roughnessFactor=rough, emissiveFactor=np.clip(emission,0,1).tolist() if emission is not None else None,
                       baseColorTexture=texture, doubleSided=False)


def rounded_section(width, low, high, radius):
    points = []
    for cy, cz, start in [(width-radius, high-radius, 0), (-width+radius, high-radius, 90),
                          (-width+radius, low+radius, 180), (width-radius, low+radius, 270)]:
        for angle in np.radians(np.linspace(start, start+90, 5)):
            points.append([cy+radius*np.cos(angle), cz+radius*np.sin(angle)])
    return np.array(points)


def loft(sections):
    n = 20
    vertices = np.vstack([np.column_stack((np.full(n, x), rounded_section(w, low, high, radius)))
                          for x, w, low, high, radius in sections])
    faces = []
    for s in range(len(sections)-1):
        for j in range(n):
            a, b = s*n+j, s*n+(j+1)%n
            faces.extend([[a, b, b+n], [a, b+n, a+n]])
    for j in range(1, n-1):
        faces.extend([[0, j+1, j], [(len(sections)-1)*n, (len(sections)-1)*n+j, (len(sections)-1)*n+j+1]])
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=True)
    mesh.fix_normals()
    return mesh


def plate(points, thickness=.012):
    points = np.asarray(points, float)
    normal = np.cross(points[1]-points[0], points[2]-points[0])
    normal /= np.linalg.norm(normal)
    return trimesh.convex.convex_hull(np.vstack([points, points-normal*thickness]))


def build_semi(length=18.0, width=2.55, height=4.15, logo=False):
    scene = trimesh.Scene()
    mats = {
        'paint': material('Warm white cab paint', [220, 221, 210, 255], .12, .29),
        'trailer': material('Ivory insulated trailer panels', [211, 212, 203, 255], .05, .64),
        'metal': material('Satin aluminum', [155, 165, 168, 255], .78, .28),
        'dark': material('Chassis and rubber trim', [24, 29, 30, 255], .05, .75),
        'rubber': material('Tire rubber', [18, 20, 21, 255], 0, .92),
        'glass': material('Dark tinted cab glass', [24, 43, 49, 255], .35, .12),
        'lamp': material('Headlamp lens', [211, 230, 231, 255], .2, .18, [1.7, 1.9, 2.0]),
        'red': material('Red reflectors', [165, 18, 18, 255], .12, .35, [.2, .005, .005]),
        'amber': material('Amber markers', [219, 123, 28, 255], .1, .33, [.6, .15, .01]),
    }

    def add(name, mesh, mat):
        mesh.visual = trimesh.visual.TextureVisuals(material=mats[mat] if isinstance(mat, str) else mat)
        scene.add_geometry(mesh, node_name=name, geom_name=name)
        return mesh

    def box(name, center, size, mat):
        mesh = trimesh.creation.box(extents=size)
        mesh.apply_translation(center)
        return add(name, mesh, mat)

    def cylinder(name, center, radius, depth, mat, axis='y', sections=36):
        mesh = trimesh.creation.cylinder(radius, depth, sections=sections)
        if axis == 'y': mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi/2, [1, 0, 0]))
        if axis == 'x': mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi/2, [0, 1, 0]))
        mesh.apply_translation(center)
        return add(name, mesh, mat)

    # Cab and hood use rounded closed cross-sections, including a complete roof.
    add('Aerodynamic sleeper cab', loft([(4.45, 1.10, .70, 3.55, .18),
        (4.8, 1.16, .68, 3.83, .23), (5.65, 1.16, .68, 3.83, .23),
        (6.55, 1.13, .68, 3.33, .20), (7.10, 1.07, .74, 2.16, .18)]), 'paint')
    add('Sculpted bonnet', loft([(7.04, 1.08, .71, 2.14, .22),
        (7.6, 1.09, .69, 1.99, .25), (8.55, 1.02, .63, 1.75, .27),
        (9.0, .91, .62, 1.61, .22)]), 'paint')
    box('Front bumper', [8.97, 0, .56], [.12, 2.13, .27], 'paint')
    add('Windshield', plate([[7.105, -.99, 2.20], [7.105, .99, 2.20],
        [6.65, .95, 3.20], [6.65, -.95, 3.20]]), 'glass')
    box('Windshield center divider', [6.88, 0, 2.70], [.045, .035, 1.02], 'dark')
    for side in (-1, 1):
        y = side*1.166
        add(f'Door glass {side}', plate([[5.84, side*1.178, 2.24], [6.96, side*1.10, 2.24],
            [6.50, side*1.148, 3.18], [5.84, side*1.178, 3.23]]), 'glass')
        box(f'Door handle {side}', [5.78, side*1.18, 1.91], [.22, .035, .065], 'dark')
        box(f'Mirror arm {side}', [6.82, side*1.28, 2.48], [.07, .36, .06], 'metal')
        box(f'Side mirror {side}', [6.78, side*1.45, 2.70], [.17, .15, .48], 'dark')
        box(f'Mirror glass {side}', [6.69, side*1.45, 2.70], [.018, .13, .42], 'glass')
        cylinder(f'Fuel tank {side}', [4.85, side*.99, .72], .32, 1.42, 'metal', axis='x')
        for x in (4.4, 5.3):
            cylinder(f'Tank strap {side} {x}', [x, side*.99, .72], .327, .055, 'dark', axis='x')
        box(f'Lower access step {side}', [6.05, side*1.09, .38], [1.15, .35, .09], 'metal')
        box(f'Upper access step {side}', [6.05, side*1.12, .65], [1.15, .31, .08], 'metal')
        add(f'Headlamp {side}', plate([[8.91, side*.62, 1.16], [8.69, side*.99, 1.22],
            [8.64, side*.99, 1.43], [8.88, side*.63, 1.37]]), 'lamp')
        box(f'Front amber marker {side}', [8.61, side*1.02, 1.33], [.13, .025, .13], 'amber')
    box('Front grille surround', [9.005, 0, 1.08], [.045, 1.10, .63], 'metal')
    box('Front grille dark core', [9.032, 0, 1.08], [.02, .94, .53], 'dark')
    for z in np.linspace(.86, 1.30, 7): box(f'Grille slat {z}', [9.046, 0, z], [.018, .96, .025], 'metal')
    for y in np.linspace(-.7, .7, 5): box(f'Cab clearance light {y}', [5.70, y, 3.79], [.15, .075, .045], 'amber')
    box('Tractor frame', [4.0, 0, .72], [6.1, 1.42, .28], 'dark')
    cylinder('Fifth wheel', [2.98, 0, 1.08], .68, .08, 'dark', axis='z')

    # A full closed refrigerated trailer with roof, floor and rear doors.
    add('Insulated trailer shell', loft([(-9.0, 1.26, 1.12, 4.12, .055),
        (4.20, 1.26, 1.12, 4.12, .055)]), 'trailer')
    box('Trailer underframe', [-2.45, 0, 1.06], [13.1, 1.9, .20], 'dark')
    for side in (-1, 1):
        for z in (1.18, 4.08): box(f'Trailer rail {side} {z}', [-2.4, side*1.267, z], [13.2, .025, .085], 'metal')
        for x in np.arange(-8.7, 4.1, .55):
            box(f'Panel seam {side} {x}', [x, side*1.269, 2.66], [.012, .008, 2.72], 'metal')
        for j, x in enumerate(np.arange(-8.7, 4.15, .55)):
            box(f'Reflector strip {side} {j}', [x, side*1.285, 1.31], [.30, .013, .075], 'red' if j%2 else 'paint')
        for x in (-8.7, -4.0, .3, 3.9): box(f'Trailer marker {side} {x}', [x, side*1.283, 1.19], [.12, .023, .07], 'amber')
        box(f'Trailer skirt {side}', [-1.6, side*1.15, .91], [6.8, .055, .42], 'trailer')
        box(f'Landing leg {side}', [.8, side*.84, .66], [.16, .16, .75], 'dark')
        box(f'Landing foot {side}', [.8, side*.84, .27], [.35, .30, .06], 'metal')
        box(f'Rear door {side}', [-9.035, side*.62, 2.65], [.04, 1.20, 2.80], 'trailer')
        cylinder(f'Door locking rod {side}', [-9.07, side*.55, 2.65], .022, 2.63, 'metal', axis='z', sections=12)
        for z in (1.55, 2.5, 3.55): box(f'Rear hinge {side} {z}', [-9.07, side*1.18, z], [.04, .17, .07], 'metal')
        box(f'Rear lamp {side}', [-9.08, side*.92, 1.12], [.04, .30, .11], 'red')
    box('Rear underride guard', [-9.04, 0, .50], [.11, 2.30, .14], 'metal')
    box('Refrigeration housing', [4.37, 0, 2.74], [.34, 1.20, 2.37], 'paint')
    box('Refrigeration grille', [4.55, 0, 2.45], [.035, 1.03, 1.12], 'dark')
    for z in np.linspace(1.96, 2.95, 13): box(f'Refrigerator grille {z}', [4.58, 0, z], [.02, 1.02, .025], 'metal')

    # Five axles, two front singles and eight dual pairs: eighteen tires.
    for axle, x in enumerate((7.88, 3.30, 2.05, -6.80, -8.08)):
        cylinder(f'Axle {axle}', [x, 0, .51], .085, 2.3, 'dark')
        for side in (-1, 1):
            centers = [side*1.10] if axle == 0 else [side*.92, side*1.16]
            for wheel, y in enumerate(centers):
                cylinder(f'Tire {axle} {side} {wheel}', [x, y, .51], .51, .235, 'rubber', sections=48)
                outer = y + side*.121
                cylinder(f'Wheel rim {axle} {side} {wheel}', [x, outer, .51], .338, .025, 'metal')
                cylinder(f'Wheel hub {axle} {side} {wheel}', [x, outer+side*.018, .51], .13, .055, 'metal')
                for a in np.linspace(0, 2*np.pi, 8, endpoint=False):
                    cylinder(f'Rim vent {axle} {side} {wheel} {a:.2f}',
                        [x+.237*np.cos(a), outer+side*.016, .51+.237*np.sin(a)], .048, .009, 'dark', sections=12)
            if axle:
                box(f'Mudflap {axle} {side}', [x-.58, side*1.02, .40], [.025, .49, .66], 'rubber')

    if logo:
        # Only the cab wordmark is supported by this clip. No trailer-side
        # artwork or unseen brand marks are invented.
        image = Image.new('RGBA', (512, 160), (220, 221, 210, 255))
        draw = ImageDraw.Draw(image)
        font_path = Path('/System/Library/Fonts/Supplemental/Arial Bold.ttf')
        font = ImageFont.truetype(str(font_path), 123) if font_path.exists() else ImageFont.load_default()
        draw.text((18, 0), 'UNFI', font=font, fill=(35, 45, 46, 255))
        label = material('Observed UNFI cab wordmark', [255,255,255,255], .05, .55, texture=image)
        for side in (-1, 1):
            pts = np.array([[5.70, side*1.173, 1.54], [6.54, side*1.173, 1.54],
                            [6.54, side*1.173, 1.91], [5.70, side*1.173, 1.91]])
            faces = [[0,1,2],[0,2,3]] if side < 0 else [[2,1,0],[3,2,0]]
            mesh = trimesh.Trimesh(vertices=pts, faces=faces, process=False)
            mesh.visual = trimesh.visual.TextureVisuals(uv=[[0,0],[1,0],[1,1],[0,1]], material=label)
            scene.add_geometry(mesh, node_name=f'Observed cab logo {side}')
    # Width is the body width. Mirrors extend beyond it, as on the source.
    # Do not shrink the whole trailer merely to fit mirrors inside 2.55 m.
    bounds = scene.bounds
    transform = np.eye(4)
    transform[:3, :3] = np.diag([length/(bounds[1,0]-bounds[0,0]), width/2.52,
                               height/(bounds[1,2]-bounds[0,2])])
    transform[:3, 3] = -transform[:3,:3] @ np.array([(bounds[0,0]+bounds[1,0])/2, 0, bounds[0,2]])
    scene.apply_transform(transform)
    scene.metadata['reference_points_m'] = {name: (transform @ np.r_[point,1])[:3].tolist()
        for name, point in {'cab_center':[6.0,0,1.8], 'front_axle':[7.88,0,.51],
                            'tractor_front':[9.05,0,1.0], 'trailer_rear':[-9.0,0,2.6]}.items()}
    return scene


def inspect(scene, output):
    """True depth-tested CPU inspection; no painter sorting or browser needed."""
    meshes = list(scene.dump())
    all_vertices = np.vstack([m.vertices for m in meshes])
    canvas = Image.new('RGB',(1280,768),(20,32,43))
    labels = ImageDraw.Draw(canvas)
    for i, (elevation, azimuth, name) in enumerate([(18,-35,'Front / left'),(20,145,'Rear / right'),
                                                  (8,-90,'Full side'),(55,35,'Closed roof')]):
        a,e=np.radians([azimuth,elevation])
        eye=np.array([np.cos(a)*np.cos(e),np.sin(a)*np.cos(e),np.sin(e)])
        right=np.cross(-eye,[0,0,1]); right/=np.linalg.norm(right)
        up=np.cross(right,-eye)
        basis=np.stack([right,-up,-eye],axis=1)
        projected=np.einsum('ni,ij->nj',all_vertices,basis)
        extent=np.ptp(projected[:,:2],axis=0)
        scale=min(580/extent[0],310/extent[1])
        offset=np.array([320,180])-(projected[:,:2].min(0)+projected[:,:2].max(0))/2*scale
        image=np.full((360,640,3),[20,32,43],dtype=np.uint8)
        depth=np.full((360,640),np.inf)
        light=np.array([.3,-.4,.866])
        for mesh in meshes:
            projected=np.einsum('ni,ij->nj',mesh.vertices,basis)
            projected[:,:2]=projected[:,:2]*scale+offset
            base=np.asarray(mesh.visual.material.baseColorFactor[:3],float)
            texture=mesh.visual.material.baseColorTexture
            texture=np.asarray(texture.convert('RGB')) if texture is not None else None
            for face,normal in zip(mesh.faces,mesh.face_normals):
                if normal@eye < -1e-7: continue
                tri=projected[face]; x,y=tri[:,:2].T
                xmin,xmax=max(0,int(np.floor(x.min()))),min(639,int(np.ceil(x.max())))
                ymin,ymax=max(0,int(np.floor(y.min()))),min(359,int(np.ceil(y.max())))
                denominator=(y[1]-y[2])*(x[0]-x[2])+(x[2]-x[1])*(y[0]-y[2])
                if abs(denominator)<1e-8 or xmax<xmin or ymax<ymin: continue
                yy,xx=np.mgrid[ymin:ymax+1,xmin:xmax+1]+.5
                w0=((y[1]-y[2])*(xx-x[2])+(x[2]-x[1])*(yy-y[2]))/denominator
                w1=((y[2]-y[0])*(xx-x[2])+(x[0]-x[2])*(yy-y[2]))/denominator
                w2=1-w0-w1
                z=w0*tri[0,2]+w1*tri[1,2]+w2*tri[2,2]
                target=depth[ymin:ymax+1,xmin:xmax+1]
                visible=(w0>=0)&(w1>=0)&(w2>=0)&(z<target)
                if not visible.any(): continue
                color=base
                if texture is not None:
                    uv=mesh.visual.uv[face]
                    u=np.clip((w0*uv[0,0]+w1*uv[1,0]+w2*uv[2,0])*texture.shape[1],0,texture.shape[1]-1).astype(int)
                    v=np.clip((1-w0*uv[0,1]-w1*uv[1,1]-w2*uv[2,1])*texture.shape[0],0,texture.shape[0]-1).astype(int)
                    color=texture[v,u]
                shade=.6+.4*max(0,float(normal@light))
                colored=np.clip(color*shade,0,255).astype(np.uint8)
                image[ymin:ymax+1,xmin:xmax+1][visible]=colored[visible] if texture is not None else colored
                target[visible]=z[visible]
        canvas.paste(Image.fromarray(image),(i%2*640,i//2*384+24))
        labels.text((i%2*640+18,i//2*384+6),name,fill=(215,228,233))
    canvas.save(output,quality=94)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('--length', type=float, default=18)
    p.add_argument('--width', type=float, default=2.55)
    p.add_argument('--height', type=float, default=4.15)
    p.add_argument('--source', type=Path, action='append', required=True)
    p.add_argument('--observed-unfi-logo', action='store_true')
    args = p.parse_args()
    if args.output.exists(): raise FileExistsError(args.output)
    if min(args.length,args.width,args.height) <= 0: raise ValueError('Dimensions must be positive')
    sources = [{'path': str(path.resolve()), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()} for path in args.source]
    args.output.mkdir(parents=True)
    scene = build_semi(args.length,args.width,args.height,args.observed_unfi_logo)
    scene.export(args.output/'semi.glb')
    inspect(scene,args.output/'contact.jpg')
    solids = [mesh for mesh in scene.geometry.values() if 'logo' not in str(mesh.visual.material.name).lower() and 'wordmark' not in str(mesh.visual.material.name).lower()]
    receipt = {'method':'procedural completion from visible clip cues; no learned generation',
        'geometry':'One rigid full tractor and trailer; no articulated hitch animation',
        'axes':'nose +X, left +Y, roof +Z, bottom0; centered XY',
        'dimensions_body_m':[args.length,args.width,args.height], 'dimension_basis':'class prior pending actual silhouette/track registration; mirrors extend beyond body width',
        'sources':sources, 'observed_cues':['white aerodynamic tractor','metal cylindrical fuel tanks','dark cab windshield','pale insulated box trailer','18-wheel tractor-trailer layout'],
        'completed_cues':['unseen roof and far side','rear door details','axle positions and full body proportions'],
        'logo': 'UNFI wordmark transcribed from source cab, not a projected photo' if args.observed_unfi_logo else None,
        'world_trajectory_created':False, 'asset_sha256':hashlib.sha256((args.output/'semi.glb').read_bytes()).hexdigest(),
        'reference_points_m':scene.metadata['reference_points_m'],
        'geometry_count':len(scene.geometry), 'triangles':sum(len(m.faces) for m in scene.geometry.values()),
        'all_solid_components_watertight':all(m.is_watertight for m in solids), 'bounds':scene.bounds.tolist()}
    (args.output/'provenance.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(receipt))


if __name__ == '__main__': main()
