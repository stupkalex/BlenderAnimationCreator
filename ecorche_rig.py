"""
EcorcheRig — Deterministic Python library for Armature_Ecorche manipulation.

All solvers (IK, binary search, mirror) are in code, NOT in LLM.
This is the core of the animation system — if it works correctly,
the LLM never needs to do math.

Dependencies: bpy, mathutils (Blender Python API).
Runs ONLY inside Blender Python.

Architecture reference: Ecorche/Rig Architecture.md
Learned principles: Ecorche/Learned Principles.md
"""

import bpy
from mathutils import Vector, Matrix, Quaternion, Euler
from math import radians, degrees, pi
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ARMATURE_NAME = "Armature_Ecorche"

# Bones that should NEVER be keyframed
NEVER_KEYFRAME_PREFIXES = [
    "MCH_", "MCH_STR_", "UI_",
    "Arm_Upper_IK.", "Arm_Lower_IK.",
    "Leg_Upper_IK.", "MCH_Leg_Lower_IK.",
]

# Rotation modes per bone — QUATERNION bones (all others are XYZ Euler)
QUATERNION_BONES = {
    "CON_Global", "Hip",
    "CON_Arm_IK.L", "CON_Arm_IK.R",
    "CON_Elbow_Target.L", "CON_Elbow_Target.R",
    "CON_Knee_Target.L", "CON_Knee_Target.R",
    "Hand_Metacarpal_1st.L", "Hand_Metacarpal_1st.R",
    "Scapula_Main.L", "Scapula_Main.R",
}

# Bones to scan for lowest Z (floor contact)
HAND_BONE_PREFIXES = [
    "Hand_Carpal", "Hand_Metacarpal_1st", "CON_Fingers_Bend",
    "Hand_Phalanx_2nd_03", "Hand_Phalanx_3rd_03",
    "Hand_Phalanx_4th_03", "Hand_Phalanx_5th_03",
]

FOOT_BONE_PREFIXES = [
    "Foot_Tarsals", "CON_Foot_Toes_Bend",
    "Foot_Metatarsal_1st", "Foot_Metatarsal_2nd",
    "Foot_Metatarsal_3rd", "Foot_Metatarsal_4th",
    "Foot_Metatarsal_5th",
    "Foot_Phalanx_1st_01", "Foot_Phalanx_2nd_01",
    "Foot_Phalanx_3rd_01", "Foot_Phalanx_4th_01",
    "Foot_Phalanx_5th_01",
]

# All control bones that should be keyframed
CONTROL_BONES = [
    "CON_Global", "Hip",
    "CON_Spine_Lumbar", "CON_Spine_Thoracic", "CON_Spine_Cervical",
    "CON_Arm_IK.L", "CON_Arm_IK.R",
    "CON_Elbow_Target.L", "CON_Elbow_Target.R",
    "CON_Leg_IK.L", "CON_Leg_IK.R",
    "CON_Knee_Target.L", "CON_Knee_Target.R",
    "Hand_Carpal.L", "Hand_Carpal.R",
    "Hand_Metacarpal_1st.L", "Hand_Metacarpal_1st.R",
    "CON_Fingers_Bend.L", "CON_Fingers_Bend.R",
    "Foot_Tarsals.L", "Foot_Tarsals.R",
    "CON_Foot_Toes_Bend.L", "CON_Foot_Toes_Bend.R",
    "Scapula_Main.L", "Scapula_Main.R",
    "Scapula_Acromion.L", "Scapula_Acromion.R",
    "Clavicle.L", "Clavicle.R",
    "MCH_TRG_Clavicle.L", "MCH_TRG_Clavicle.R",
]

# Orientation quaternions
ORIENTATIONS = {
    "prone": Quaternion((1, 0, 0), radians(-90)) @ Quaternion((0, 0, 1), radians(180)),
    "supine": Quaternion((1, 0, 0), radians(-90)),
    "standing": Quaternion((1, 0, 0, 0)),  # identity
}

# Mirror rules for rotation: which axes to negate when mirroring L→R
# For XYZ euler bones: Z and Y flip sign (pronation/supination, ulnar/radial)
# For quaternion bones: X component negates (reflecting across YZ plane)
EULER_MIRROR_NEGATE = {"Hand_Carpal": (False, True, True)}  # X stays, Y flips, Z flips
# Default euler mirror: (False, True, True) — X stays, Y and Z negate
EULER_MIRROR_DEFAULT = (False, True, True)


# ---------------------------------------------------------------------------
# Helper: ensure bone exists
# ---------------------------------------------------------------------------

def _require_bone(pose_bones, name: str):
    """Raise KeyError with clear message if bone not found."""
    if name not in pose_bones:
        available = [b.name for b in pose_bones if b.name.startswith(name[:5])]
        raise KeyError(
            f"Bone '{name}' not found in armature. "
            f"Similar: {available[:5]}"
        )
    return pose_bones[name]


# ---------------------------------------------------------------------------
# EcorcheRig class
# ---------------------------------------------------------------------------

class EcorcheRig:
    """Deterministic rig manipulation library for Armature_Ecorche.

    All methods assume the armature is already loaded in the scene.
    Call update() after any pose change and before reading world positions.
    """

    def __init__(self):
        """Get armature, switch to POSE mode, initial update."""
        if ARMATURE_NAME not in bpy.data.objects:
            raise RuntimeError(
                f"Armature '{ARMATURE_NAME}' not found in scene. "
                f"Available objects: {list(bpy.data.objects.keys())}"
            )
        self.arm = bpy.data.objects[ARMATURE_NAME]
        self.pose_bones = self.arm.pose.bones

        # Ensure POSE mode
        if bpy.context.active_object != self.arm:
            bpy.context.view_layer.objects.active = self.arm
        if self.arm.mode != 'POSE':
            bpy.ops.object.mode_set(mode='POSE')

        self.update()

    def update(self):
        """Force Blender to recalculate all transforms.
        MUST call before reading any world positions."""
        bpy.context.view_layer.update()

    # =======================================================================
    # World Coordinates
    # =======================================================================

    def get_world_pos(self, bone_name: str) -> Vector:
        """World position of bone HEAD.
        IMPORTANT: call update() before reading!"""
        pb = _require_bone(self.pose_bones, bone_name)
        return (self.arm.matrix_world @ pb.head).copy()

    def get_world_tail(self, bone_name: str) -> Vector:
        """World position of bone TAIL."""
        pb = _require_bone(self.pose_bones, bone_name)
        return (self.arm.matrix_world @ pb.tail).copy()

    def lowest_z(self, bone_prefixes: list, side: str) -> tuple:
        """Find minimum Z among head AND tail of all bones matching prefixes.

        Args:
            bone_prefixes: list of bone name prefixes without side suffix
                           e.g. ['Hand_Carpal', 'CON_Fingers_Bend']
            side: '.L' or '.R'

        Returns:
            (min_z: float, bone_name: str) — the lowest Z found and which bone

        CRITICAL: Bone head ≠ visual contact point!
        Hand_Carpal.head can be at z=0, but fingers at z=-0.15.
        We scan ALL bones in chain including tail.
        """
        self.update()
        min_z = float('inf')
        min_bone = ""

        for prefix in bone_prefixes:
            name = f"{prefix}{side}"
            if name not in self.pose_bones:
                continue
            head_z = self.get_world_pos(name).z
            tail_z = self.get_world_tail(name).z
            if head_z < min_z:
                min_z = head_z
                min_bone = f"{name}.head"
            if tail_z < min_z:
                min_z = tail_z
                min_bone = f"{name}.tail"

        if min_z == float('inf'):
            raise RuntimeError(
                f"No bones found for prefixes {bone_prefixes} side {side}"
            )
        return (min_z, min_bone)

    def lowest_z_hand(self, side: str) -> float:
        """Shortcut: lowest Z of all hand bones on given side."""
        return self.lowest_z(HAND_BONE_PREFIXES, side)[0]

    def lowest_z_foot(self, side: str) -> float:
        """Shortcut: lowest Z of all foot bones on given side."""
        return self.lowest_z(FOOT_BONE_PREFIXES, side)[0]

    def arm_angle(self, side: str) -> float:
        """Elbow angle in degrees.

        Computed from 3 world points: Arm_Upper → Arm_Lower → Hand_Carpal.
        v1 = upper - lower (points from elbow toward shoulder)
        v2 = hand - lower  (points from elbow toward hand)
        Angle between them = elbow angle.

        180° = fully extended (straight arm).
        90° = bent at right angle.

        Args:
            side: '.L' or '.R'
        """
        self.update()
        upper = self.get_world_pos(f"Arm_Upper{side}")
        lower = self.get_world_pos(f"Arm_Lower{side}")
        hand = self.get_world_pos(f"Hand_Carpal{side}")

        v1 = upper - lower
        v2 = hand - lower

        if v1.length < 1e-6 or v2.length < 1e-6:
            return 180.0

        # Straight arm: v1 and v2 point opposite → angle ≈ π → 180°
        # Bent 90°: angle ≈ π/2 → 90°
        return degrees(v1.angle(v2))

    # =======================================================================
    # Orientation
    # =======================================================================

    def set_orientation(self, orientation: str):
        """Set CON_Global orientation.

        'prone': Quaternion(-90°X) @ Quaternion(180°Z) — face DOWN
        'supine': Quaternion(-90°X) — face UP
        'standing': identity quaternion

        TRAP: prone = -90°X + 180°Z. Only -90°X gives supine (face up)!

        Also resets CON_Global location to (0,0,0).
        Calls update() at the end.
        """
        if orientation not in ORIENTATIONS:
            raise ValueError(
                f"Unknown orientation '{orientation}'. "
                f"Valid: {list(ORIENTATIONS.keys())}"
            )

        pb = _require_bone(self.pose_bones, "CON_Global")
        pb.rotation_quaternion = ORIENTATIONS[orientation].copy()
        pb.location = Vector((0, 0, 0))
        self.update()

    # =======================================================================
    # Jacobian IK Solver
    # =======================================================================

    def compute_jacobian(self, bone_name: str, effector_name: str,
                         eps: float = 0.005) -> Matrix:
        """Numerically compute 3x3 Jacobian: d(effector_world) / d(bone.location).

        For each axis: shift bone.location by ±eps, measure effector world pos.

        IMPORTANT: eps=0.005 verified. Too small → noise, too large → nonlinearity.
        """
        pb = _require_bone(self.pose_bones, bone_name)
        cols = []

        for axis in range(3):
            old_loc = pb.location.copy()

            # +eps
            pb.location = old_loc.copy()
            pb.location[axis] += eps
            self.update()
            p_plus = self.get_world_pos(effector_name)

            # -eps
            pb.location = old_loc.copy()
            pb.location[axis] -= eps
            self.update()
            p_minus = self.get_world_pos(effector_name)

            # Restore
            pb.location = old_loc.copy()
            self.update()

            cols.append((p_plus - p_minus) / (2 * eps))

        return Matrix((
            (cols[0].x, cols[1].x, cols[2].x),
            (cols[0].y, cols[1].y, cols[2].y),
            (cols[0].z, cols[1].z, cols[2].z),
        ))

    def solve_bone_to_world(self, bone_name: str, effector_name: str,
                            target_world: Vector) -> Vector:
        """One-step Jacobian solve: compute local offset for bone_name
        so that effector_name ends up at target_world.

        Algorithm: reset loc→0, compute J, offset = J.inv @ (target - current).

        TRAP: Do NOT iterate! One step is correct and stable.
        Iterations DIVERGE on this rig.

        Returns: local offset (already applied to bone).
        """
        pb = _require_bone(self.pose_bones, bone_name)

        # Reset to zero
        pb.location = Vector((0, 0, 0))
        self.update()

        # Compute Jacobian
        J = self.compute_jacobian(bone_name, effector_name)

        # Current effector position (with bone at origin)
        current = self.get_world_pos(effector_name)
        delta = Vector(target_world) - current

        # Solve
        try:
            offset = J.inverted() @ delta
        except ValueError:
            logger.warning(
                f"Jacobian singular for {bone_name}→{effector_name}. "
                f"Using pseudoinverse."
            )
            # Fallback: pseudoinverse via transpose
            JT = J.transposed()
            JJT = J @ JT
            try:
                offset = JT @ JJT.inverted() @ delta
            except ValueError:
                logger.error("Pseudoinverse also failed. Returning zero offset.")
                return Vector((0, 0, 0))

        pb.location = Vector(offset)
        self.update()

        # Log accuracy
        actual = self.get_world_pos(effector_name)
        error = (actual - Vector(target_world)).length
        if error > 0.02:
            logger.warning(
                f"Jacobian residual {error:.4f}m for "
                f"{bone_name}→{effector_name} target={target_world}"
            )

        return Vector(offset)

    # =======================================================================
    # Specialized Solvers
    # =======================================================================

    def solve_arm_ik(self, side: str, hand_world_target: Vector) -> Vector:
        """Position arm via Jacobian.
        bone: CON_Arm_IK.{side}
        effector: Hand_Carpal{side}

        TRAP: CON_Arm_IK parented to Spine_T1, NOT CON_Global.
        Naive parent.matrix.inverted() DOES NOT WORK.
        Jacobian is the ONLY reliable method.
        """
        bone = f"CON_Arm_IK{side}"
        effector = f"Hand_Carpal{side}"
        return self.solve_bone_to_world(bone, effector, hand_world_target)

    def solve_hand_floor(self, side: str, target_z: float = 0.0,
                         tol: float = 0.001, max_iter: int = 25) -> float:
        """Adaptive binary search on CON_Arm_IK so lowest_z_hand ≈ target_z.

        TRAP: CON_Arm_IK sensitivity REVERSES at ~120° arm angle!
        When arms are straight: +Y → hand goes down.
        When bent: +Y → hand goes UP.

        Algorithm:
        1. Measure current lowest_z_hand
        2. Probe +0.01 on a test axis → measure → determine direction
        3. Binary search in correct direction
        4. Criterion: abs(lowest_z - target_z) < tol

        Max max_iter iterations.
        """
        bone_name = f"CON_Arm_IK{side}"
        pb = _require_bone(self.pose_bones, bone_name)

        # --- Determine which axis and direction to search ---
        # Probe small displacement to find the axis with strongest effect on Z
        self.update()
        base_z = self.lowest_z_hand(side)
        best_axis = None
        best_sensitivity = 0.0
        best_sign = 1.0

        probe_delta = 0.01
        for axis in range(3):
            old_loc = pb.location.copy()

            pb.location = old_loc.copy()
            pb.location[axis] += probe_delta
            self.update()
            z_plus = self.lowest_z_hand(side)

            pb.location = old_loc.copy()
            pb.location[axis] -= probe_delta
            self.update()
            z_minus = self.lowest_z_hand(side)

            pb.location = old_loc.copy()
            self.update()

            # sensitivity = d(hand_z) / d(loc[axis])
            sensitivity = (z_plus - z_minus) / (2 * probe_delta)
            if abs(sensitivity) > abs(best_sensitivity):
                best_sensitivity = sensitivity
                best_axis = axis
                # We want lowest_z to DECREASE toward target_z (typically 0)
                # If sensitivity > 0: increasing axis increases z → to lower z, decrease axis
                # If sensitivity < 0: increasing axis decreases z → to lower z, increase axis

        if best_axis is None or abs(best_sensitivity) < 1e-4:
            logger.warning(f"solve_hand_floor({side}): no sensitive axis found")
            return base_z

        logger.info(
            f"solve_hand_floor({side}): axis={best_axis}, "
            f"sensitivity={best_sensitivity:.4f}, base_z={base_z:.4f}"
        )

        # --- Binary search ---
        current_val = pb.location[best_axis]
        # Determine search range: ±2 from current
        if best_sensitivity > 0:
            # Increasing axis → higher z. To go toward target_z (lower if base>target):
            if base_z > target_z:
                lo, hi = current_val - 2.0, current_val
            else:
                lo, hi = current_val, current_val + 2.0
        else:
            if base_z > target_z:
                lo, hi = current_val, current_val + 2.0
            else:
                lo, hi = current_val - 2.0, current_val

        for i in range(max_iter):
            mid = (lo + hi) / 2.0
            pb.location[best_axis] = mid
            self.update()
            z_now = self.lowest_z_hand(side)

            if abs(z_now - target_z) < tol:
                logger.info(
                    f"solve_hand_floor({side}): converged in {i+1} iters, "
                    f"z={z_now:.4f}"
                )
                return z_now

            # Which half contains the target?
            if best_sensitivity > 0:
                # Higher axis value → higher z
                if z_now > target_z:
                    hi = mid  # Need lower axis value
                else:
                    lo = mid
            else:
                # Higher axis value → lower z
                if z_now > target_z:
                    lo = mid  # Need higher axis value
                else:
                    hi = mid

        z_final = self.lowest_z_hand(side)
        logger.warning(
            f"solve_hand_floor({side}): max iterations ({max_iter}), "
            f"z={z_final:.4f} (target={target_z})"
        )
        return z_final

    def solve_leg_floor(self, side: str, target_z: float = 0.0,
                        tol: float = 0.001, max_iter: int = 25) -> float:
        """Binary search on CON_Leg_IK.loc.Z so lowest_z_foot ≈ target_z.

        TRAP: Axis Z, NOT Y!
        d(toe_z)/d(loc.Z) = -0.271 (correct — decreases height)
        d(toe_z)/d(loc.Y) = +0.456 (INCREASES height — counterintuitive!)

        Reason: Foot_Tarsals has CHILD_OF constraint, Jacobian doesn't converge.
        Binary search is the ONLY working method.

        Algorithm: binary search on Z axis of CON_Leg_IK.
        Max max_iter iterations.
        """
        bone_name = f"CON_Leg_IK{side}"
        pb = _require_bone(self.pose_bones, bone_name)

        self.update()
        base_z = self.lowest_z_foot(side)

        # Probe to determine sensitivity on Z axis
        old_loc = pb.location.copy()
        probe = 0.01

        pb.location = old_loc.copy()
        pb.location[2] += probe  # Z axis
        self.update()
        z_plus = self.lowest_z_foot(side)

        pb.location = old_loc.copy()
        self.update()

        sensitivity_z = (z_plus - base_z) / probe

        logger.info(
            f"solve_leg_floor({side}): Z sensitivity={sensitivity_z:.4f}, "
            f"base_z={base_z:.4f}"
        )

        # Binary search on Z axis
        current_z = pb.location[2]
        lo = current_z - 2.0
        hi = current_z + 3.0

        for i in range(max_iter):
            mid = (lo + hi) / 2.0
            pb.location[2] = mid
            self.update()
            foot_z = self.lowest_z_foot(side)

            if abs(foot_z - target_z) < tol:
                logger.info(
                    f"solve_leg_floor({side}): converged in {i+1} iters, "
                    f"z={foot_z:.4f}"
                )
                return foot_z

            if sensitivity_z > 0:
                # Higher loc.Z → higher foot z
                if foot_z > target_z:
                    hi = mid
                else:
                    lo = mid
            else:
                # Higher loc.Z → lower foot z (typical: sensitivity ≈ -0.271)
                if foot_z > target_z:
                    lo = mid
                else:
                    hi = mid

        foot_final = self.lowest_z_foot(side)
        logger.warning(
            f"solve_leg_floor({side}): max iterations ({max_iter}), "
            f"z={foot_final:.4f} (target={target_z})"
        )
        return foot_final

    def solve_body_tilt(self, target_head_hip_delta_z: float = 0.0,
                        tol: float = 0.003, max_iter: int = 25) -> float:
        """Binary search for extra tilt on CON_Global to level the body.

        Problem: Spine S-curve makes head ~24cm higher than hips in prone.
        Solution: binary search for extra X rotation in range [-25°, 0°].

        Measures: head_z - hip_z. Finds tilt where delta ≈ target.
        For push-up: target=0 (horizontal), result ≈ -18°.
        """
        pb = _require_bone(self.pose_bones, "CON_Global")

        # Save current quaternion — we'll modify it
        base_quat = pb.rotation_quaternion.copy()

        def apply_extra_tilt(angle_deg):
            extra = Quaternion((1, 0, 0), radians(angle_deg))
            pb.rotation_quaternion = base_quat @ extra
            self.update()

        lo = -25.0
        hi = 0.0

        for i in range(max_iter):
            mid = (lo + hi) / 2.0
            apply_extra_tilt(mid)

            head_z = self.get_world_pos("Head").z
            hip_z = self.get_world_pos("Hip").z
            delta = head_z - hip_z

            if abs(delta - target_head_hip_delta_z) < tol:
                logger.info(
                    f"solve_body_tilt: converged in {i+1} iters, "
                    f"tilt={mid:.2f}°, delta={delta:.4f}"
                )
                return mid

            # More negative tilt → head goes lower relative to hip
            if delta > target_head_hip_delta_z:
                hi = mid  # Need more negative tilt
            else:
                lo = mid

        final_tilt = (lo + hi) / 2.0
        logger.warning(
            f"solve_body_tilt: max iterations ({max_iter}), "
            f"tilt={final_tilt:.2f}°"
        )
        return final_tilt

    def solve_pole_targets(self, orientation: str):
        """Set pole targets for the given orientation.

        TRAP: after rotating CON_Global, pole targets end up
        on the WRONG side of the body. Must recompute.

        TRAP #2: NEVER use world coords as local position!
        Pole targets are parented to CON_Global/Spine_T1.
        Always use solve_bone_to_world for recomputation.

        Verified world targets for 'prone':
        - CON_Knee_Target.L → world (-0.12, 0.40, -0.37) = BELOW body
        - CON_Elbow_Target.L → world (-0.55, 1.07, 0.78) = ABOVE and OUTWARD
        """
        if orientation == "prone":
            # Knee targets: below the body (negative Z in world = below floor plane)
            self.solve_bone_to_world(
                "CON_Knee_Target.L", "CON_Knee_Target.L",
                Vector((-0.12, 0.40, -0.37))
            )
            self.solve_bone_to_world(
                "CON_Knee_Target.R", "CON_Knee_Target.R",
                Vector((0.12, 0.40, -0.37))
            )
            # Elbow targets: above and outward
            self.solve_bone_to_world(
                "CON_Elbow_Target.L", "CON_Elbow_Target.L",
                Vector((-0.55, 1.07, 0.78))
            )
            self.solve_bone_to_world(
                "CON_Elbow_Target.R", "CON_Elbow_Target.R",
                Vector((0.55, 1.07, 0.78))
            )
        elif orientation == "supine":
            # Supine: knees point up, elbows point down
            self.solve_bone_to_world(
                "CON_Knee_Target.L", "CON_Knee_Target.L",
                Vector((-0.12, 0.40, 0.37))
            )
            self.solve_bone_to_world(
                "CON_Knee_Target.R", "CON_Knee_Target.R",
                Vector((0.12, 0.40, 0.37))
            )
            self.solve_bone_to_world(
                "CON_Elbow_Target.L", "CON_Elbow_Target.L",
                Vector((-0.55, 1.07, -0.78))
            )
            self.solve_bone_to_world(
                "CON_Elbow_Target.R", "CON_Elbow_Target.R",
                Vector((0.55, 1.07, -0.78))
            )
        elif orientation == "standing":
            # Standing: knees forward, elbows backward
            self.solve_bone_to_world(
                "CON_Knee_Target.L", "CON_Knee_Target.L",
                Vector((-0.12, 0.20, 0.40))
            )
            self.solve_bone_to_world(
                "CON_Knee_Target.R", "CON_Knee_Target.R",
                Vector((0.12, 0.20, 0.40))
            )
            self.solve_bone_to_world(
                "CON_Elbow_Target.L", "CON_Elbow_Target.L",
                Vector((-0.55, -0.20, 1.06))
            )
            self.solve_bone_to_world(
                "CON_Elbow_Target.R", "CON_Elbow_Target.R",
                Vector((0.55, -0.20, 1.06))
            )
        else:
            logger.warning(
                f"solve_pole_targets: no preset for '{orientation}', skipping"
            )

    def solve_body_on_surface(self, surface_z: float):
        """Position body so that Hip rests on a surface at given Z height.
        Used for bench press, seated exercises, etc.

        Adjusts CON_Global.location.Z so Hip world Z ≈ surface_z.
        """
        pb = _require_bone(self.pose_bones, "CON_Global")

        self.update()
        current_hip_z = self.get_world_pos("Hip").z
        offset = surface_z - current_hip_z
        pb.location.z += offset
        self.update()

        # Verify
        new_hip_z = self.get_world_pos("Hip").z
        logger.info(
            f"solve_body_on_surface: target={surface_z:.4f}, "
            f"hip_z={new_hip_z:.4f}"
        )

    # =======================================================================
    # Rotations
    # =======================================================================

    def set_hand_rotation(self, side: str, pronation_deg: float,
                          flexion_deg: float, curl_deg: float):
        """Set wrist orientation.

        Hand_Carpal.Z = pronation (87° for palm-down on floor, ~0° for bar grip)
        Hand_Carpal.X = flexion (<10° for flat palm, 30° = fingers through floor!)
        CON_Fingers_Bend.X = curl (14° = slight bend)

        For R side: Z and Y change sign (mirroring).
        """
        carpal = _require_bone(self.pose_bones, f"Hand_Carpal{side}")
        fingers = _require_bone(self.pose_bones, f"CON_Fingers_Bend{side}")

        if side == ".R":
            carpal.rotation_euler.x = radians(flexion_deg)
            carpal.rotation_euler.y = radians(0)  # blocked by constraint
            carpal.rotation_euler.z = radians(-pronation_deg)  # mirror Z
        else:
            carpal.rotation_euler.x = radians(flexion_deg)
            carpal.rotation_euler.y = radians(0)
            carpal.rotation_euler.z = radians(pronation_deg)

        fingers.rotation_euler.x = radians(curl_deg)
        self.update()

    def set_foot_rotation(self, side: str, plantarflexion_deg: float,
                          toe_curl_deg: float):
        """Set foot orientation.

        Foot_Tarsals.X = plantarflexion (20° push-up top, 30° bottom)
        CON_Foot_Toes_Bend.X = toe curl (33° for floor grip)
        """
        tarsals = _require_bone(self.pose_bones, f"Foot_Tarsals{side}")
        toes = _require_bone(self.pose_bones, f"CON_Foot_Toes_Bend{side}")

        tarsals.rotation_euler.x = radians(plantarflexion_deg)
        toes.rotation_euler.x = radians(toe_curl_deg)
        self.update()

    # =======================================================================
    # Utilities
    # =======================================================================

    def mirror_lr(self):
        """Mirror ALL L-side control bones to R-side.

        Location: R = (-L.x, L.y, L.z)
        Rotation: depends on bone (Z and Y flip for Hand_Carpal)

        ALWAYS solve L side first, then mirror. Guarantees perfect symmetry.
        """
        for bone_base in CONTROL_BONES:
            if not bone_base.endswith(".L"):
                continue
            r_name = bone_base[:-2] + ".R"
            if r_name not in self.pose_bones:
                continue

            l_bone = self.pose_bones[bone_base]
            r_bone = self.pose_bones[r_name]

            # Mirror location: negate X
            r_bone.location = Vector((-l_bone.location.x,
                                       l_bone.location.y,
                                       l_bone.location.z))

            # Mirror rotation
            if l_bone.rotation_mode == 'QUATERNION':
                q = l_bone.rotation_quaternion
                # Mirror quaternion across YZ plane: negate Y and Z components
                r_bone.rotation_quaternion = Quaternion((q.w, -q.x, q.y, q.z))
            else:
                e = l_bone.rotation_euler
                # Get mirror rule for this bone prefix
                prefix = bone_base.split(".")[0]
                neg_x, neg_y, neg_z = EULER_MIRROR_NEGATE.get(
                    prefix, EULER_MIRROR_DEFAULT
                )
                r_bone.rotation_euler.x = -e.x if neg_x else e.x
                r_bone.rotation_euler.y = -e.y if neg_y else e.y
                r_bone.rotation_euler.z = -e.z if neg_z else e.z

        self.update()

    def snapshot(self) -> dict:
        """Save current state of ALL control bones.

        Returns: {
            'bones': {bone_name: {location, rotation, mode}},
            'world': {key_point: Vector},
            'measurements': {measure_name: float}
        }
        """
        self.update()
        bones_data = {}

        for name in CONTROL_BONES:
            if name not in self.pose_bones:
                continue
            pb = self.pose_bones[name]
            bone_data = {
                'location': list(pb.location),
                'mode': pb.rotation_mode,
            }
            if pb.rotation_mode == 'QUATERNION':
                bone_data['rotation_quaternion'] = list(pb.rotation_quaternion)
            else:
                bone_data['rotation_euler'] = list(pb.rotation_euler)
            bones_data[name] = bone_data

        # Key world positions
        world = {}
        for name in ["CON_Global", "Hip", "Head",
                      "Hand_Carpal.L", "Hand_Carpal.R",
                      "Foot_Tarsals.L", "Foot_Tarsals.R",
                      "CON_Arm_IK.L", "CON_Arm_IK.R",
                      "CON_Leg_IK.L", "CON_Leg_IK.R"]:
            if name in self.pose_bones:
                world[name] = list(self.get_world_pos(name))

        return {
            'bones': bones_data,
            'world': world,
            'measurements': self.measure_all(),
        }

    def restore(self, snap: dict):
        """Restore state from snapshot."""
        bones_data = snap.get('bones', {})

        for name, data in bones_data.items():
            if name not in self.pose_bones:
                continue
            pb = self.pose_bones[name]
            pb.location = Vector(data['location'])

            if data['mode'] == 'QUATERNION' and 'rotation_quaternion' in data:
                pb.rotation_quaternion = Quaternion(data['rotation_quaternion'])
            elif 'rotation_euler' in data:
                pb.rotation_euler = Euler(data['rotation_euler'])

        self.update()

    def measure_all(self) -> dict:
        """Measure everything that can be verified:
        - lowest_z_hand L/R
        - lowest_z_foot L/R
        - arm_angle L/R
        - hip_z, head_z, tilt (head_z - hip_z)
        - hand_width (|hand_L.x - hand_R.x|)
        - symmetry (|left_z - right_z| for hands and feet)
        """
        self.update()
        m = {}

        # Hand floor contact
        try:
            m['lowest_z_hand_L'] = self.lowest_z_hand('.L')
            m['lowest_z_hand_R'] = self.lowest_z_hand('.R')
        except RuntimeError:
            m['lowest_z_hand_L'] = None
            m['lowest_z_hand_R'] = None

        # Foot floor contact
        try:
            m['lowest_z_foot_L'] = self.lowest_z_foot('.L')
            m['lowest_z_foot_R'] = self.lowest_z_foot('.R')
        except RuntimeError:
            m['lowest_z_foot_L'] = None
            m['lowest_z_foot_R'] = None

        # Arm angles
        try:
            m['arm_angle_L'] = self.arm_angle('.L')
            m['arm_angle_R'] = self.arm_angle('.R')
        except (KeyError, RuntimeError):
            m['arm_angle_L'] = None
            m['arm_angle_R'] = None

        # Key heights
        try:
            m['hip_z'] = self.get_world_pos("Hip").z
            m['head_z'] = self.get_world_pos("Head").z
            m['body_tilt'] = m['head_z'] - m['hip_z']
        except KeyError:
            m['hip_z'] = None
            m['head_z'] = None
            m['body_tilt'] = None

        # Hand width
        try:
            hand_l = self.get_world_pos("Hand_Carpal.L")
            hand_r = self.get_world_pos("Hand_Carpal.R")
            m['hand_width'] = abs(hand_l.x - hand_r.x)
        except KeyError:
            m['hand_width'] = None

        # Symmetry
        if m.get('lowest_z_hand_L') is not None and m.get('lowest_z_hand_R') is not None:
            m['symmetry_hand_z'] = abs(m['lowest_z_hand_L'] - m['lowest_z_hand_R'])
        else:
            m['symmetry_hand_z'] = None

        if m.get('lowest_z_foot_L') is not None and m.get('lowest_z_foot_R') is not None:
            m['symmetry_foot_z'] = abs(m['lowest_z_foot_L'] - m['lowest_z_foot_R'])
        else:
            m['symmetry_foot_z'] = None

        return m

    def reset_pose(self):
        """Reset ALL bones to rest position (location=0, rotation=identity).
        Uses select_all + transforms_clear.
        """
        # Ensure pose mode
        if self.arm.mode != 'POSE':
            bpy.ops.object.mode_set(mode='POSE')

        bpy.ops.pose.select_all(action='SELECT')
        bpy.ops.pose.transforms_clear()
        self.update()

    # =======================================================================
    # Keyframing
    # =======================================================================

    def keyframe_bone(self, bone_name: str, frame: int):
        """Insert keyframe for a bone at the specified frame.

        Auto-detects what to keyframe by rotation_mode:
        - QUATERNION → 'rotation_quaternion'
        - XYZ → 'rotation_euler'
        - Always keyframes 'location'

        TRAP: call frame_set(frame) BEFORE inserting!
        """
        # Check against never-keyframe list
        for prefix in NEVER_KEYFRAME_PREFIXES:
            if prefix.endswith("*"):
                if bone_name.startswith(prefix[:-1]):
                    raise ValueError(
                        f"Bone '{bone_name}' is in NEVER_KEYFRAME list "
                        f"(matches {prefix})"
                    )
            elif bone_name.startswith(prefix):
                raise ValueError(
                    f"Bone '{bone_name}' is in NEVER_KEYFRAME list"
                )

        pb = _require_bone(self.pose_bones, bone_name)

        bpy.context.scene.frame_set(frame)

        pb.keyframe_insert(data_path='location', frame=frame)

        if pb.rotation_mode == 'QUATERNION':
            pb.keyframe_insert(data_path='rotation_quaternion', frame=frame)
        else:
            pb.keyframe_insert(data_path='rotation_euler', frame=frame)

    def keyframe_all_controls(self, frame: int):
        """Keyframe ALL control bones at the given frame.
        Used for dense keyframing.
        """
        bpy.context.scene.frame_set(frame)

        for bone_name in CONTROL_BONES:
            if bone_name not in self.pose_bones:
                continue
            try:
                self.keyframe_bone(bone_name, frame)
            except ValueError as e:
                logger.debug(f"Skipped keyframe for {bone_name}: {e}")

    def smooth_fcurves(self, action_name: str = None):
        """Apply AUTO_CLAMPED bezier handles to all keyframes.

        If action_name is None, uses the active action.
        """
        if action_name:
            action = bpy.data.actions.get(action_name)
        else:
            action = self.arm.animation_data.action if self.arm.animation_data else None

        if not action:
            logger.warning("No action found for smoothing")
            return

        for fc in action.fcurves:
            for kf in fc.keyframe_points:
                kf.interpolation = 'BEZIER'
                kf.handle_left_type = 'AUTO_CLAMPED'
                kf.handle_right_type = 'AUTO_CLAMPED'

        logger.info(
            f"Smoothed {len(action.fcurves)} fcurves in '{action.name}'"
        )
