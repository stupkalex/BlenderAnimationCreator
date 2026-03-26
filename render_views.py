"""
Render Views — Phase 4.2 (required by Phase 3)
================================================
Runs INSIDE Blender headless. Creates 4 diagnostic camera views of the current pose.
Called by Orchestrator at RENDERING stage via BlenderBridge.

Cameras: side, 3/4 front, top-down, close-up (hands/feet).
Output: 4 JPEG files + optional base64 strings.

Usage (inside Blender via BlenderBridge):
    from render_views import render_current_pose
    result = render_current_pose(output_dir="/path/to/renders")
    # result = {"paths": ["side.jpg", "front.jpg", "top.jpg", "detail.jpg"]}
"""

import json
import math
import os
import sys
from pathlib import Path

try:
    import bpy
    from mathutils import Vector, Euler
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False


# ═══════════════════════════════════════════════════════════════
# Camera presets
# ═══════════════════════════════════════════════════════════════

# Default camera configurations
# Each: (name, location, rotation_euler_degrees, ortho_scale)
DEFAULT_CAMERAS = [
    {
        "name": "side",
        "location": (3.0, 0.8, 0.5),
        "look_at": (0.0, 0.8, 0.5),
        "ortho_scale": 2.2,
    },
    {
        "name": "front",
        "location": (1.5, -2.0, 0.5),
        "look_at": (0.0, 0.8, 0.5),
        "ortho_scale": 2.2,
    },
    {
        "name": "top",
        "location": (0.0, 0.8, 3.0),
        "look_at": (0.0, 0.8, 0.0),
        "ortho_scale": 2.5,
    },
    {
        "name": "detail",
        "location": (0.8, 0.5, 0.3),
        "look_at": (0.0, 0.8, 0.0),
        "ortho_scale": 1.2,
    },
]

RENDER_WIDTH = 512
RENDER_HEIGHT = 384
JPEG_QUALITY = 70


# ═══════════════════════════════════════════════════════════════
# Core rendering functions
# ═══════════════════════════════════════════════════════════════

def setup_render_settings():
    """Configure Blender render settings for fast diagnostic renders."""
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE_NEXT'  # Blender 4.x
    scene.render.resolution_x = RENDER_WIDTH
    scene.render.resolution_y = RENDER_HEIGHT
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'JPEG'
    scene.render.image_settings.quality = JPEG_QUALITY
    scene.render.film_transparent = False

    # Minimal EEVEE settings for speed
    if hasattr(scene.eevee, 'taa_render_samples'):
        scene.eevee.taa_render_samples = 16
    if hasattr(scene.eevee, 'use_gtao'):
        scene.eevee.use_gtao = True


def create_floor_plane():
    """Create a simple floor plane at z=0 for visual reference."""
    # Check if floor already exists
    if "DiagFloor" in bpy.data.objects:
        return bpy.data.objects["DiagFloor"]

    bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0.8, 0))
    floor = bpy.context.active_object
    floor.name = "DiagFloor"

    # Gray material
    mat = bpy.data.materials.new(name="DiagFloorMat")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.35, 0.35, 0.35, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.8
    floor.data.materials.append(mat)

    return floor


def setup_lighting():
    """Create basic 3-point lighting if not present."""
    if "DiagKeyLight" in bpy.data.objects:
        return

    # Key light
    bpy.ops.object.light_add(type='SUN', location=(2, -1, 3))
    key = bpy.context.active_object
    key.name = "DiagKeyLight"
    key.data.energy = 3.0
    key.rotation_euler = (math.radians(45), math.radians(15), math.radians(-30))

    # Fill light
    bpy.ops.object.light_add(type='SUN', location=(-2, -1, 2))
    fill = bpy.context.active_object
    fill.name = "DiagFillLight"
    fill.data.energy = 1.5
    fill.rotation_euler = (math.radians(60), math.radians(-15), math.radians(30))

    # Rim light
    bpy.ops.object.light_add(type='SUN', location=(0, 3, 2))
    rim = bpy.context.active_object
    rim.name = "DiagRimLight"
    rim.data.energy = 2.0
    rim.rotation_euler = (math.radians(30), 0, math.radians(180))


def look_at(camera_obj, target: tuple):
    """Point camera at target location."""
    loc = camera_obj.location
    target_v = Vector(target)
    direction = target_v - Vector(loc)
    rot_quat = direction.to_track_quat('-Z', 'Y')
    camera_obj.rotation_euler = rot_quat.to_euler()


def create_camera(cam_config: dict) -> object:
    """Create or reuse a diagnostic camera."""
    name = f"DiagCam_{cam_config['name']}"

    # Reuse existing
    if name in bpy.data.objects:
        cam_obj = bpy.data.objects[name]
    else:
        cam_data = bpy.data.cameras.new(name=name)
        cam_obj = bpy.data.objects.new(name=name, object_data=cam_data)
        bpy.context.collection.objects.link(cam_obj)

    cam_obj.location = cam_config["location"]
    cam_obj.data.type = 'ORTHO'
    cam_obj.data.ortho_scale = cam_config.get("ortho_scale", 2.2)
    cam_obj.data.clip_start = 0.01
    cam_obj.data.clip_end = 100.0

    look_at(cam_obj, cam_config["look_at"])

    return cam_obj


def render_view(cam_config: dict, output_path: str) -> str:
    """Render one view and save to file."""
    cam_obj = create_camera(cam_config)
    bpy.context.scene.camera = cam_obj

    bpy.context.scene.render.filepath = output_path
    bpy.ops.render.render(write_still=True)

    return output_path


def cleanup_diagnostic_objects():
    """Remove all diagnostic objects (cameras, floor, lights)."""
    to_remove = [obj for obj in bpy.data.objects if obj.name.startswith("Diag")]
    for obj in to_remove:
        bpy.data.objects.remove(obj, do_unlink=True)


# ═══════════════════════════════════════════════════════════════
# Main entry point (called via BlenderBridge)
# ═══════════════════════════════════════════════════════════════

def render_current_pose(
    output_dir: str = "/tmp/renders",
    cameras: list = None,
    cleanup: bool = True,
) -> dict:
    """
    Render 4 diagnostic views of the current pose.
    
    Args:
        output_dir: Directory to save JPEG files.
        cameras: Custom camera configs (overrides defaults).
                 Each: {"name": str, "location": tuple, "look_at": tuple, "ortho_scale": float}
        cleanup: Remove diagnostic objects after rendering.
        
    Returns:
        {"paths": ["/path/to/side.jpg", "/path/to/front.jpg", ...]}
    """
    if not IN_BLENDER:
        raise RuntimeError("render_views must run inside Blender")

    os.makedirs(output_dir, exist_ok=True)
    cam_configs = cameras or DEFAULT_CAMERAS

    # Setup scene
    setup_render_settings()
    create_floor_plane()
    setup_lighting()

    # Render each view
    paths = []
    for cam_config in cam_configs:
        filename = f"{cam_config['name']}.jpg"
        output_path = os.path.join(output_dir, filename)
        render_view(cam_config, output_path)
        paths.append(output_path)

    # Cleanup
    if cleanup:
        cleanup_diagnostic_objects()

    return {"paths": paths}


def render_animation_frames(
    output_dir: str,
    frames: list[int],
    cameras: list = None,
) -> dict:
    """
    Render specific frames of the animation for review.
    
    Args:
        output_dir: Base output directory.
        frames: List of frame numbers to render.
        cameras: Camera configs (defaults to side + front only for speed).
        
    Returns:
        {"frames": {frame_num: [path1, path2, ...], ...}}
    """
    if not IN_BLENDER:
        raise RuntimeError("render_views must run inside Blender")

    os.makedirs(output_dir, exist_ok=True)
    cam_configs = cameras or [DEFAULT_CAMERAS[0], DEFAULT_CAMERAS[1]]  # side + front

    setup_render_settings()
    create_floor_plane()
    setup_lighting()

    result = {"frames": {}}

    for frame in frames:
        bpy.context.scene.frame_set(frame)
        bpy.context.view_layer.update()

        frame_dir = os.path.join(output_dir, f"frame_{frame:04d}")
        os.makedirs(frame_dir, exist_ok=True)

        frame_paths = []
        for cam_config in cam_configs:
            filename = f"{cam_config['name']}.jpg"
            output_path = os.path.join(frame_dir, filename)
            render_view(cam_config, output_path)
            frame_paths.append(output_path)

        result["frames"][frame] = frame_paths

    cleanup_diagnostic_objects()
    return result


def render_preview_video(
    output_path: str,
    start_frame: int = 1,
    end_frame: int = 60,
    fps: int = 24,
) -> dict:
    """
    Render a preview video of the animation (side view, orbit optional).
    
    Args:
        output_path: Path for output MP4 file.
        start_frame: First frame.
        end_frame: Last frame.
        fps: Frames per second.
        
    Returns:
        {"path": "/path/to/preview.mp4", "frames": count}
    """
    if not IN_BLENDER:
        raise RuntimeError("render_views must run inside Blender")

    scene = bpy.context.scene
    setup_render_settings()
    create_floor_plane()
    setup_lighting()

    # Use side camera
    cam_obj = create_camera(DEFAULT_CAMERAS[0])
    scene.camera = cam_obj

    # Configure video output
    scene.render.image_settings.file_format = 'FFMPEG'
    scene.render.ffmpeg.format = 'MPEG4'
    scene.render.ffmpeg.codec = 'H264'
    scene.render.ffmpeg.constant_rate_factor = 'MEDIUM'
    scene.render.filepath = output_path
    scene.frame_start = start_frame
    scene.frame_end = end_frame
    scene.render.fps = fps

    # Render animation
    bpy.ops.render.render(animation=True)

    cleanup_diagnostic_objects()

    # Restore JPEG settings
    scene.render.image_settings.file_format = 'JPEG'

    return {
        "path": output_path,
        "frames": end_frame - start_frame + 1,
    }
