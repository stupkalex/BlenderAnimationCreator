"""
FBX Exporter — Phase 3.4
=========================
Bakes IK→FK and exports character + equipment FBX files for Unity.

Runs INSIDE Blender via BlenderBridge.

Output files:
    {exercise}_{variant}_character.fbx  — baked FK character animation
    {exercise}_{variant}_{item}.fbx     — animated equipment (if any)
    {item}.fbx                           — static equipment mesh (if any)
    {exercise}_{variant}.json            — metadata (spec + description + muscles)

Usage (via BlenderBridge):
    from exporter import export_all
    result = export_all(spec, output_dir="/path/to/output")
"""

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger("exporter")

try:
    import bpy
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False


# ═══════════════════════════════════════════════════════════════
# FBX Export Settings (verified for Unity compatibility)
# ═══════════════════════════════════════════════════════════════

FBX_SETTINGS_CHARACTER = {
    "use_selection": False,
    "apply_unit_scale": True,
    "apply_scale_options": 'FBX_SCALE_ALL',
    "bake_anim": True,
    "bake_anim_use_all_actions": False,
    "bake_anim_use_nla_strips": False,
    "bake_anim_step": 1.0,
    "bake_anim_simplify_factor": 0.0,   # CRITICAL: no simplification
    "add_leaf_bones": False,             # CRITICAL: Unity doesn't need them
    "primary_bone_axis": 'Y',
    "secondary_bone_axis": 'X',
    "axis_forward": '-Z',
    "axis_up": 'Y',
    "object_types": {'ARMATURE', 'MESH'},
}

FBX_SETTINGS_EQUIPMENT_ANIMATED = {
    "use_selection": True,
    "apply_unit_scale": True,
    "apply_scale_options": 'FBX_SCALE_ALL',
    "bake_anim": True,
    "bake_anim_use_all_actions": False,
    "bake_anim_use_nla_strips": False,
    "bake_anim_step": 1.0,
    "bake_anim_simplify_factor": 0.0,
    "add_leaf_bones": False,
    "axis_forward": '-Z',
    "axis_up": 'Y',
    "object_types": {'MESH', 'EMPTY'},
}

FBX_SETTINGS_EQUIPMENT_STATIC = {
    "use_selection": True,
    "apply_unit_scale": True,
    "apply_scale_options": 'FBX_SCALE_ALL',
    "bake_anim": False,                 # No animation
    "add_leaf_bones": False,
    "axis_forward": '-Z',
    "axis_up": 'Y',
    "object_types": {'MESH'},
}


# ═══════════════════════════════════════════════════════════════
# IK → FK Bake
# ═══════════════════════════════════════════════════════════════

def bake_ik_to_fk(start_frame: int = 1, end_frame: int = 60):
    """
    Bake IK animation to FK keyframes.
    
    CRITICAL: clear_constraints=False — we keep constraints because
    the armature is shared (not modified). The bake creates explicit
    keyframes that reproduce the IK result without needing the constraints
    at playback time.
    """
    if not IN_BLENDER:
        raise RuntimeError("Must run inside Blender")

    armature = bpy.data.objects.get("Armature_Ecorche")
    if armature is None:
        raise RuntimeError("Armature_Ecorche not found")

    # Select armature
    bpy.ops.object.select_all(action='DESELECT')
    armature.select_set(True)
    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode='POSE')

    # Bake
    bpy.ops.nla.bake(
        frame_start=start_frame,
        frame_end=end_frame,
        only_selected=False,
        visual_keying=True,
        clear_constraints=False,  # KEEP constraints (shared rig)
        bake_types={'POSE'},
    )

    bpy.ops.object.mode_set(mode='OBJECT')
    logger.info(f"IK→FK bake complete: frames {start_frame}-{end_frame}")


# ═══════════════════════════════════════════════════════════════
# Export functions
# ═══════════════════════════════════════════════════════════════

def export_character(
    filepath: str,
    start_frame: int = 1,
    end_frame: int = 60,
    bake: bool = True,
) -> dict:
    """
    Export character FBX with baked animation.
    
    Args:
        filepath: Output .fbx path.
        start_frame: Animation start frame.
        end_frame: Animation end frame.
        bake: Whether to bake IK→FK first (default True).
        
    Returns:
        {"path": filepath, "frames": count, "baked": bool}
    """
    if not IN_BLENDER:
        raise RuntimeError("Must run inside Blender")

    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    # Bake IK to FK
    if bake:
        bake_ik_to_fk(start_frame, end_frame)

    # Set frame range
    bpy.context.scene.frame_start = start_frame
    bpy.context.scene.frame_end = end_frame

    # Export
    bpy.ops.export_scene.fbx(
        filepath=filepath,
        **FBX_SETTINGS_CHARACTER,
    )

    size_mb = os.path.getsize(filepath) / (1024 * 1024)
    logger.info(f"Character exported: {filepath} ({size_mb:.1f}MB, {end_frame - start_frame + 1} frames)")

    return {
        "path": filepath,
        "frames": end_frame - start_frame + 1,
        "baked": bake,
        "size_mb": round(size_mb, 2),
    }


def export_equipment_animated(
    object_name: str,
    filepath: str,
) -> dict:
    """
    Export animated equipment (e.g. barbell with keyframed transforms).
    
    Args:
        object_name: Blender object name.
        filepath: Output .fbx path.
        
    Returns:
        {"path": filepath, "object": object_name}
    """
    if not IN_BLENDER:
        raise RuntimeError("Must run inside Blender")

    obj = bpy.data.objects.get(object_name)
    if obj is None:
        raise RuntimeError(f"Equipment object '{object_name}' not found")

    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    # Select only this object
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    bpy.ops.export_scene.fbx(
        filepath=filepath,
        **FBX_SETTINGS_EQUIPMENT_ANIMATED,
    )

    logger.info(f"Equipment (animated) exported: {filepath}")
    return {"path": filepath, "object": object_name}


def export_equipment_static(
    object_name: str,
    filepath: str,
) -> dict:
    """
    Export static equipment mesh (e.g. bench, rack — no animation).
    
    Args:
        object_name: Blender object name.
        filepath: Output .fbx path.
        
    Returns:
        {"path": filepath, "object": object_name}
    """
    if not IN_BLENDER:
        raise RuntimeError("Must run inside Blender")

    obj = bpy.data.objects.get(object_name)
    if obj is None:
        raise RuntimeError(f"Equipment object '{object_name}' not found")

    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    bpy.ops.export_scene.fbx(
        filepath=filepath,
        **FBX_SETTINGS_EQUIPMENT_STATIC,
    )

    logger.info(f"Equipment (static) exported: {filepath}")
    return {"path": filepath, "object": object_name}


def save_metadata(
    filepath: str,
    spec_data: dict,
    animation_info: dict = None,
) -> dict:
    """
    Save metadata JSON (spec + description + muscles + production info).
    
    Args:
        filepath: Output .json path.
        spec_data: Full spec data (from trainer_spec or spec_cache).
        animation_info: Animation details (frames, fps).
        
    Returns:
        {"path": filepath}
    """
    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    metadata = {
        "spec_version": 1,
        "exercise": spec_data.get("exercise", ""),
        "variant": spec_data.get("variant", ""),
        "description": spec_data.get("description", {}),
        "muscles": spec_data.get("muscles", {}),
        "spec": spec_data.get("spec", spec_data),
    }

    if animation_info:
        metadata["animation"] = animation_info

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2, ensure_ascii=False)

    logger.info(f"Metadata saved: {filepath}")
    return {"path": filepath}


# ═══════════════════════════════════════════════════════════════
# Full export pipeline
# ═══════════════════════════════════════════════════════════════

def export_all(
    spec_data: dict,
    output_dir: str,
    start_frame: int = 1,
    end_frame: int = 60,
    equipment: dict = None,
) -> dict:
    """
    Run the complete export pipeline.
    
    Args:
        spec_data: Full spec data (exercise, variant, spec, description, muscles).
        output_dir: Output directory.
        start_frame: Animation start.
        end_frame: Animation end.
        equipment: Equipment config:
            {"barbell": {"object_name": "Barbell", "animated": True},
             "bench": {"object_name": "Bench", "animated": False}}
            
    Returns:
        {"exports": {"character": path, "metadata": path, ...}}
    """
    if not IN_BLENDER:
        raise RuntimeError("Must run inside Blender")

    exercise = spec_data.get("exercise", "exercise")
    variant = spec_data.get("variant", "variant")
    prefix = f"{exercise}_{variant}"

    os.makedirs(output_dir, exist_ok=True)
    exports = {}

    # 1. Export character
    char_path = os.path.join(output_dir, f"{prefix}_character.fbx")
    char_result = export_character(char_path, start_frame, end_frame)
    exports["character"] = char_result

    # 2. Export equipment
    if equipment:
        for item_name, item_config in equipment.items():
            obj_name = item_config.get("object_name", item_name)
            animated = item_config.get("animated", False)

            if animated:
                equip_path = os.path.join(output_dir, f"{prefix}_{item_name}.fbx")
                equip_result = export_equipment_animated(obj_name, equip_path)
                exports[f"equipment_{item_name}"] = equip_result
            else:
                static_path = os.path.join(output_dir, f"{item_name}.fbx")
                static_result = export_equipment_static(obj_name, static_path)
                exports[f"static_{item_name}"] = static_result

    # 3. Save metadata JSON
    anim_info = {
        "total_frames": end_frame - start_frame + 1,
        "fps": spec_data.get("part3_animation", {}).get("fps", 24),
        "phases": spec_data.get("part3_animation", {}).get("phases", []),
    }
    meta_path = os.path.join(output_dir, f"{prefix}.json")
    meta_result = save_metadata(meta_path, spec_data, anim_info)
    exports["metadata"] = meta_result

    logger.info(f"Full export complete: {len(exports)} files to {output_dir}")
    return {"exports": exports}
