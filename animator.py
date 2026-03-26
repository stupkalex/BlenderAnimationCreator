"""
Dense Keyframe Animator — Phase 3.3
====================================
Creates smooth animation between key poses with IK solving on EVERY frame.
This eliminates mid-frame drift entirely — hands and feet stay on target surfaces.

Runs INSIDE Blender via BlenderBridge.

Algorithm per frame:
  1. Interpolate world-space targets (eased) between top and bottom poses
  2. Set CON_Global height
  3. Interpolate rotations (spine, hands, feet)
  4. solve_arm_ik → solve_hand_floor → solve_leg_floor → mirror_lr
  5. keyframe_all_controls
  6. (Optional) Sync equipment to grip points

Usage (via BlenderBridge.run_calls or direct):
    from animator import DenseAnimator
    animator = DenseAnimator()
    result = animator.animate(top_snapshot, bottom_snapshot, spec)
"""

import json
import logging
import math
from typing import Optional

logger = logging.getLogger("animator")

try:
    import bpy
    from mathutils import Vector, Euler, Quaternion
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False


# ═══════════════════════════════════════════════════════════════
# Easing functions
# ═══════════════════════════════════════════════════════════════

def ease_in_out_cubic(t: float) -> float:
    """Smooth ease-in-out curve. t in [0,1] -> [0,1]."""
    if t < 0.5:
        return 4 * t * t * t
    else:
        return 1 - ((-2 * t + 2) ** 3) / 2


def ease_in_out_sine(t: float) -> float:
    """Sinusoidal ease-in-out. Gentler than cubic."""
    return -(math.cos(math.pi * t) - 1) / 2


def lerp(a: float, b: float, t: float) -> float:
    """Linear interpolation."""
    return a + (b - a) * t


def lerp_vector(a, b, t: float) -> list:
    """Interpolate between two 3D vectors/lists."""
    return [lerp(a[i], b[i], t) for i in range(3)]


def lerp_angle(a: float, b: float, t: float) -> float:
    """Interpolate angle in degrees (handles wrapping)."""
    diff = b - a
    # No wrapping needed for small angles in our use case
    return a + diff * t


# ═══════════════════════════════════════════════════════════════
# Animation phase timing
# ═══════════════════════════════════════════════════════════════

def parse_animation_timing(spec: dict) -> dict:
    """
    Parse animation timing from Exercise Specification.
    
    Returns dict with:
        total_frames, fps, phases (list of {name, start, end})
        down_start, down_end, pause_start, pause_end, up_start, up_end
    """
    anim = spec.get("part3_animation", {})
    fps = anim.get("fps", 24)
    total = anim.get("total_frames", 120)

    phases = anim.get("phases", [])
    if phases:
        return {
            "fps": fps,
            "total_frames": total,
            "phases": phases,
        }

    # Fallback: parse from tempo string
    # Default: 2s down + 1s pause + 2s up = 5s
    tempo = anim.get("tempo", "2s down, 1s pause, 2s up")
    down_frames = 2 * fps    # 48 at 24fps
    pause_frames = 1 * fps   # 24
    up_frames = 2 * fps      # 48
    total = down_frames + pause_frames + up_frames

    return {
        "fps": fps,
        "total_frames": total,
        "phases": [
            {"name": "top", "start_frame": 1, "end_frame": 1},
            {"name": "down", "start_frame": 2, "end_frame": down_frames + 1},
            {"name": "pause", "start_frame": down_frames + 2,
             "end_frame": down_frames + pause_frames + 1},
            {"name": "up", "start_frame": down_frames + pause_frames + 2,
             "end_frame": total},
        ],
    }


def frame_to_t(frame: int, timing: dict) -> float:
    """
    Convert frame number to interpolation parameter t in [0, 1].
    
    t=0 at top pose, t=1 at bottom pose.
    Handles down→pause→up cycle with easing.
    
    Returns float in [0, 1] where 0=top, 1=bottom.
    """
    phases = timing["phases"]
    phase_map = {p["name"]: p for p in phases}

    # Find which phase this frame is in
    if "down" in phase_map:
        down = phase_map["down"]
        pause = phase_map.get("pause", {"start_frame": down["end_frame"] + 1,
                                         "end_frame": down["end_frame"]})
        up = phase_map.get("up", {"start_frame": pause["end_frame"] + 1,
                                   "end_frame": timing["total_frames"]})
    else:
        # Simple two-phase: first half down, second half up
        mid = timing["total_frames"] // 2
        down = {"start_frame": 1, "end_frame": mid}
        pause = {"start_frame": mid, "end_frame": mid}
        up = {"start_frame": mid + 1, "end_frame": timing["total_frames"]}

    if frame <= down["start_frame"]:
        # Top pose
        return 0.0
    elif frame <= down["end_frame"]:
        # Going down: 0 → 1
        progress = (frame - down["start_frame"]) / max(1, down["end_frame"] - down["start_frame"])
        return ease_in_out_sine(progress)
    elif frame <= pause["end_frame"]:
        # Pause at bottom
        return 1.0
    elif frame <= up["end_frame"]:
        # Going up: 1 → 0
        progress = (frame - up["start_frame"]) / max(1, up["end_frame"] - up["start_frame"])
        return 1.0 - ease_in_out_sine(progress)
    else:
        # Past end = top
        return 0.0


# ═══════════════════════════════════════════════════════════════
# Snapshot data extraction
# ═══════════════════════════════════════════════════════════════

def extract_pose_targets(snapshot: dict, measurements: dict) -> dict:
    """
    Extract world-space targets from a pose snapshot + measurements.
    
    Returns dict with all values needed for interpolation.
    """
    targets = {}

    # Global height (CON_Global world Z)
    if "world_positions" in snapshot:
        wp = snapshot["world_positions"]
        targets["hand_world_L"] = wp.get("Hand_Carpal.L", [0, 0, 0])
        targets["hand_world_R"] = wp.get("Hand_Carpal.R", [0, 0, 0])
        targets["hip_world"] = wp.get("Hip", [0, 0, 0])
    
    # Extract bone values from snapshot
    bones = snapshot if "world_positions" not in snapshot else snapshot
    
    # CON_Global location (for height)
    con_global = bones.get("CON_Global", {})
    targets["global_loc"] = con_global.get("location", [0, 0, 0])
    targets["global_rot"] = con_global.get("rotation_quaternion",
                                            con_global.get("rotation_euler", [0, 0, 0]))

    # Foot rotation (Foot_Tarsals.X = plantarflexion)
    foot_L = bones.get("Foot_Tarsals.L", {})
    targets["foot_rot_L"] = foot_L.get("rotation_euler", [0, 0, 0])
    
    # Finger curl
    fingers_L = bones.get("CON_Fingers_Bend.L", {})
    targets["fingers_rot_L"] = fingers_L.get("rotation_euler", [0, 0, 0])

    # Hand rotation
    hand_L = bones.get("Hand_Carpal.L", {})
    targets["hand_rot_L"] = hand_L.get("rotation_euler", [0, 0, 0])

    # Spine
    for spine_name in ["CON_Spine_Lumbar", "CON_Spine_Thoracic", "CON_Spine_Cervical"]:
        bone = bones.get(spine_name, {})
        targets[f"{spine_name}_rot"] = bone.get("rotation_euler", [0, 0, 0])

    # From measurements
    if measurements:
        targets["arm_angle_L"] = measurements.get("arm_angle_L", 170)
        targets["lowest_z_hand_L"] = measurements.get("lowest_z_hand_L", 0)
        targets["lowest_z_foot_L"] = measurements.get("lowest_z_foot_L", 0)

    return targets


# ═══════════════════════════════════════════════════════════════
# Dense Animator (runs inside Blender)
# ═══════════════════════════════════════════════════════════════

class DenseAnimator:
    """
    Creates dense keyframe animation between key poses.
    
    IK is solved on EVERY frame — no drift.
    Must run inside Blender (uses bpy + ecorche_rig).
    """

    def __init__(self):
        if not IN_BLENDER:
            raise RuntimeError("DenseAnimator must run inside Blender")
        from ecorche_rig import EcorcheRig
        self.rig = EcorcheRig()

    def animate(
        self,
        top_snapshot: dict,
        bottom_snapshot: dict,
        top_measurements: dict,
        bottom_measurements: dict,
        spec: dict,
        equipment_config: dict = None,
    ) -> dict:
        """
        Create dense keyframe animation.
        
        Args:
            top_snapshot: Snapshot from approved top pose.
            bottom_snapshot: Snapshot from approved bottom pose.
            top_measurements: measure_all() from top pose.
            bottom_measurements: measure_all() from bottom pose.
            spec: Full Exercise Specification.
            equipment_config: Optional equipment animation config.
            
        Returns:
            {"start_frame": 1, "end_frame": N, "fps": 24,
             "frames_keyframed": N}
        """
        timing = parse_animation_timing(spec)
        total_frames = timing["total_frames"]
        fps = timing["fps"]

        top_targets = extract_pose_targets(top_snapshot, top_measurements)
        bottom_targets = extract_pose_targets(bottom_snapshot, bottom_measurements)

        logger.info(f"Animating {total_frames} frames at {fps}fps")

        # Create or clear action
        armature = bpy.data.objects["Armature_Ecorche"]
        action_name = f"{spec.get('exercise', 'anim')}_{spec.get('variant', 'v1')}"
        if armature.animation_data is None:
            armature.animation_data_create()
        action = bpy.data.actions.new(name=action_name)
        armature.animation_data.action = action

        # Set scene frame range
        bpy.context.scene.frame_start = 1
        bpy.context.scene.frame_end = total_frames
        bpy.context.scene.render.fps = fps

        # Dense keyframe loop
        for frame in range(1, total_frames + 1):
            t = frame_to_t(frame, timing)
            self._pose_frame(frame, t, top_targets, bottom_targets, spec)

            # Equipment sync
            if equipment_config:
                self._sync_equipment(frame, equipment_config)

        # Smooth f-curves
        self._smooth_fcurves(action)

        logger.info(f"Animation complete: {total_frames} frames keyframed")

        return {
            "start_frame": 1,
            "end_frame": total_frames,
            "fps": fps,
            "frames_keyframed": total_frames,
        }

    def _pose_frame(
        self,
        frame: int,
        t: float,
        top: dict,
        bottom: dict,
        spec: dict,
    ):
        """Pose and keyframe a single frame."""
        bpy.context.scene.frame_set(frame)
        rig = self.rig

        # 1. Interpolate CON_Global location (height)
        global_loc = lerp_vector(top["global_loc"], bottom["global_loc"], t)
        pb_global = rig.armature.pose.bones["CON_Global"]
        pb_global.location[0] = global_loc[0]
        pb_global.location[1] = global_loc[1]
        pb_global.location[2] = global_loc[2]
        bpy.context.view_layer.update()

        # 2. Interpolate foot rotation (plantarflexion)
        foot_rot = lerp_vector(top["foot_rot_L"], bottom["foot_rot_L"], t)
        pb_foot = rig.armature.pose.bones["Foot_Tarsals.L"]
        pb_foot.rotation_euler[0] = foot_rot[0]
        pb_foot.rotation_euler[1] = foot_rot[1]
        pb_foot.rotation_euler[2] = foot_rot[2]

        # 3. Interpolate finger curl
        finger_rot = lerp_vector(top["fingers_rot_L"], bottom["fingers_rot_L"], t)
        pb_fingers = rig.armature.pose.bones["CON_Fingers_Bend.L"]
        pb_fingers.rotation_euler[0] = finger_rot[0]

        # 4. Interpolate spine
        for spine_name in ["CON_Spine_Lumbar", "CON_Spine_Thoracic", "CON_Spine_Cervical"]:
            top_rot = top.get(f"{spine_name}_rot", [0, 0, 0])
            bot_rot = bottom.get(f"{spine_name}_rot", [0, 0, 0])
            interp_rot = lerp_vector(top_rot, bot_rot, t)
            pb = rig.armature.pose.bones[spine_name]
            for axis in range(3):
                pb.rotation_euler[axis] = interp_rot[axis]

        bpy.context.view_layer.update()

        # 5. Solve arm IK (interpolate world-space hand target)
        hand_target = lerp_vector(top["hand_world_L"], bottom["hand_world_L"], t)
        rig.solve_arm_ik(".L", hand_target)

        # 6. Correct floor contact (binary search per frame)
        rig.solve_hand_floor(".L")
        rig.solve_leg_floor(".L")

        # 7. Mirror L → R
        rig.mirror_lr()

        # 8. Keyframe all controls
        rig.keyframe_all_controls(frame)

    def _sync_equipment(self, frame: int, config: dict):
        """
        Sync equipment objects to hand positions on this frame.
        
        Config example:
        {
            "barbell": {
                "object_name": "Barbell",
                "type": "two_hand_center",  # midpoint of both hands
                "offset": [0, 0, 0]
            }
        }
        """
        rig = self.rig

        for item_name, item_config in config.items():
            obj_name = item_config.get("object_name", item_name)
            obj = bpy.data.objects.get(obj_name)
            if obj is None:
                continue

            sync_type = item_config.get("type", "two_hand_center")
            offset = Vector(item_config.get("offset", [0, 0, 0]))

            if sync_type == "two_hand_center":
                hand_L = rig.get_world_pos("Hand_Carpal.L")
                hand_R = rig.get_world_pos("Hand_Carpal.R")
                center = (hand_L + hand_R) / 2.0
                obj.location = center + offset

            elif sync_type == "left_hand":
                hand_L = rig.get_world_pos("Hand_Carpal.L")
                obj.location = hand_L + offset

            elif sync_type == "right_hand":
                hand_R = rig.get_world_pos("Hand_Carpal.R")
                obj.location = hand_R + offset

            obj.keyframe_insert("location", frame=frame)
            obj.keyframe_insert("rotation_euler", frame=frame)

    def _smooth_fcurves(self, action):
        """Apply smooth interpolation to all keyframes."""
        for fc in action.fcurves:
            for kf in fc.keyframe_points:
                kf.interpolation = 'BEZIER'
                kf.handle_left_type = 'AUTO_CLAMPED'
                kf.handle_right_type = 'AUTO_CLAMPED'


# ═══════════════════════════════════════════════════════════════
# Entry point for BlenderBridge
# ═══════════════════════════════════════════════════════════════

def animate_from_snapshots(
    top_snapshot: dict,
    bottom_snapshot: dict,
    top_measurements: dict,
    bottom_measurements: dict,
    spec: dict,
    equipment_config: dict = None,
) -> dict:
    """
    Top-level function callable via BlenderBridge.run_function().
    
    Returns animation result dict.
    """
    animator = DenseAnimator()
    return animator.animate(
        top_snapshot, bottom_snapshot,
        top_measurements, bottom_measurements,
        spec, equipment_config,
    )
