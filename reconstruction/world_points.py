"""Convert calibrated camera rays and combine static observations for the prototype."""
import numpy as np


def linear_colors(rgb):
    colors = rgb.astype(np.float32)/255
    return np.where(colors <= .04045, colors/12.92, ((colors+.055)/1.055)**2.4)


def color_points(points, rgb, transform, translation):
    display = (np.einsum('ij,nj->ni',transform,points) + translation)*10
    return np.column_stack((display,linear_colors(rgb))).astype('<f4')


def fuse_static(clouds, voxel_size=.12):
    """Keep voxels supported by at least two distinct source images."""
    if not clouds or not any(len(cloud) for cloud in clouds):
        return np.empty((0,6),dtype='<f4')
    values = np.concatenate(clouds)
    sources = np.concatenate([np.full(len(cloud),index,dtype=np.int32) for index,cloud in enumerate(clouds)])
    _, inverse = np.unique(np.floor(values[:,:3]/voxel_size).astype(np.int32),axis=0,return_inverse=True)
    observations = np.unique(np.column_stack((inverse,sources)),axis=0)
    support = np.bincount(observations[:,0],minlength=int(inverse.max())+1)
    counts = np.bincount(inverse)
    means = np.column_stack([np.bincount(inverse,weights=values[:,axis])/counts for axis in range(6)])
    return means[support >= 2].astype('<f4')


def write_points(path, points):
    if points.ndim != 2 or points.shape[1] != 6 or not np.isfinite(points).all():
        raise ValueError('Invalid XYZ + linear RGB point data')
    points.astype('<f4').tofile(path)
    return len(points)


def camera_pose(image, transform, translation):
    world_from_camera = image.cam_from_world().inverse()
    position = (transform@world_from_camera.translation+translation)*10
    forward = transform@world_from_camera.rotation.matrix()@np.array([0,0,1])
    up = transform@world_from_camera.rotation.matrix()@np.array([0,-1,0])
    return {'position':position.tolist(),'target':(position+forward*5).tolist(),'up':up.tolist()}
