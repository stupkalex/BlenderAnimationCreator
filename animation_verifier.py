"""
AnimationVerifier — Checks ALL frames of an animation, not just keyframes.

Catches mid-frame drift, floor penetration, and constraint violations
across the entire animation timeline. Used after dense keyframing
to ensure quality.

Dependencies: ecorche_rig.py, pose_verifier.py, bpy
"""

import bpy
from dataclasses import dataclass, field
from typing import Optional
import logging

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result structures
# ---------------------------------------------------------------------------

@dataclass
class FrameResult:
    """Result for a single frame."""
    frame: int
    score: int
    passed: bool
    hand_z_L: Optional[float] = None
    hand_z_R: Optional[float] = None
    foot_z_L: Optional[float] = None
    foot_z_R: Optional[float] = None
    hard_fails: list = field(default_factory=list)


@dataclass
class AnimVerifyResult:
    """Aggregated animation verification result."""
    passed: bool               # True if worst_score >= threshold
    worst_frame: Optional[int] # Frame with lowest score
    worst_score: int           # Lowest score across all frames
    avg_score: float           # Average score across all frames
    total_frames: int
    frame_results: list        # list[FrameResult]

    # Drift metrics
    max_hand_drift_L: float    # Max |hand_z| across frames for L
    max_hand_drift_R: float    # Max |hand_z| across frames for R
    max_foot_drift_L: float    # Max |foot_z| across frames for L
    max_foot_drift_R: float    # Max |foot_z| across frames for R

    # Frames with hard failures
    hard_fail_frames: list     # list[int] — frame numbers with HARD fails

    def summary(self) -> str:
        """Human-readable summary."""
        status = "PASS" if self.passed else "FAIL"
        lines = [
            f"Animation Verify: {status}",
            f"  Frames: {self.total_frames}, "
            f"Avg score: {self.avg_score:.1f}, "
            f"Worst: frame {self.worst_frame} (score {self.worst_score})",
            f"  Max hand drift L: {self.max_hand_drift_L:.4f}m, "
            f"R: {self.max_hand_drift_R:.4f}m",
            f"  Max foot drift L: {self.max_foot_drift_L:.4f}m, "
            f"R: {self.max_foot_drift_R:.4f}m",
        ]
        if self.hard_fail_frames:
            lines.append(
                f"  Hard fail frames ({len(self.hard_fail_frames)}): "
                f"{self.hard_fail_frames[:10]}{'...' if len(self.hard_fail_frames) > 10 else ''}"
            )
        return "\n".join(lines)

    def to_dict(self) -> dict:
        """Serializable dict for agent consumption."""
        return {
            'passed': self.passed,
            'worst_frame': self.worst_frame,
            'worst_score': self.worst_score,
            'avg_score': round(self.avg_score, 1),
            'total_frames': self.total_frames,
            'max_hand_drift_L': round(self.max_hand_drift_L, 4),
            'max_hand_drift_R': round(self.max_hand_drift_R, 4),
            'max_foot_drift_L': round(self.max_foot_drift_L, 4),
            'max_foot_drift_R': round(self.max_foot_drift_R, 4),
            'hard_fail_frames': self.hard_fail_frames,
            'per_frame_scores': [
                {'frame': fr.frame, 'score': fr.score}
                for fr in self.frame_results
            ],
        }


# ---------------------------------------------------------------------------
# AnimationVerifier
# ---------------------------------------------------------------------------

# Default threshold: worst frame score must be >= this to pass
DEFAULT_THRESHOLD = 70


def verify_animation(rig, verifier, constraints: dict = None,
                     start: int = 1, end: int = 60,
                     threshold: int = DEFAULT_THRESHOLD) -> AnimVerifyResult:
    """Verify ALL frames of an animation.

    Args:
        rig: EcorcheRig instance
        verifier: PoseVerifier instance
        constraints: optional Exercise Spec constraints dict
        start: first frame to check
        end: last frame to check (inclusive)
        threshold: minimum worst-frame score for PASS

    Returns:
        AnimVerifyResult with per-frame data and aggregate metrics.
    """
    frame_results = []
    worst_frame = None
    worst_score = 100
    total_score = 0

    max_hand_L = 0.0
    max_hand_R = 0.0
    max_foot_L = 0.0
    max_foot_R = 0.0
    hard_fail_frames = []

    total_frames = end - start + 1

    logger.info(f"Verifying animation: frames {start}..{end} ({total_frames} frames)")

    for frame in range(start, end + 1):
        bpy.context.scene.frame_set(frame)
        bpy.context.view_layer.update()

        measurements = rig.measure_all()
        result = verifier.verify(measurements, constraints)

        # Extract floor contact values
        hand_z_L = measurements.get('lowest_z_hand_L')
        hand_z_R = measurements.get('lowest_z_hand_R')
        foot_z_L = measurements.get('lowest_z_foot_L')
        foot_z_R = measurements.get('lowest_z_foot_R')

        fr = FrameResult(
            frame=frame,
            score=result.score,
            passed=result.passed,
            hand_z_L=hand_z_L,
            hand_z_R=hand_z_R,
            foot_z_L=foot_z_L,
            foot_z_R=foot_z_R,
            hard_fails=[c.name for c in result.hard_fails],
        )
        frame_results.append(fr)

        total_score += result.score

        if result.score < worst_score:
            worst_score = result.score
            worst_frame = frame

        if result.hard_fails:
            hard_fail_frames.append(frame)

        # Track max drift
        if hand_z_L is not None:
            max_hand_L = max(max_hand_L, abs(hand_z_L))
        if hand_z_R is not None:
            max_hand_R = max(max_hand_R, abs(hand_z_R))
        if foot_z_L is not None:
            max_foot_L = max(max_foot_L, abs(foot_z_L))
        if foot_z_R is not None:
            max_foot_R = max(max_foot_R, abs(foot_z_R))

    avg_score = total_score / total_frames if total_frames > 0 else 0

    anim_result = AnimVerifyResult(
        passed=(worst_score >= threshold),
        worst_frame=worst_frame,
        worst_score=worst_score,
        avg_score=avg_score,
        total_frames=total_frames,
        frame_results=frame_results,
        max_hand_drift_L=max_hand_L,
        max_hand_drift_R=max_hand_R,
        max_foot_drift_L=max_foot_L,
        max_foot_drift_R=max_foot_R,
        hard_fail_frames=hard_fail_frames,
    )

    logger.info(anim_result.summary())

    return anim_result


def find_drift_peaks(anim_result: AnimVerifyResult,
                     drift_threshold: float = 0.01) -> list:
    """Find frames where floor contact drift exceeds threshold.

    Returns list of dicts: [{'frame': N, 'type': 'hand_L', 'drift': 0.023}, ...]
    Useful for Animator to know which frames need extra attention.
    """
    peaks = []

    for fr in anim_result.frame_results:
        if fr.hand_z_L is not None and abs(fr.hand_z_L) > drift_threshold:
            peaks.append({
                'frame': fr.frame,
                'type': 'hand_L',
                'drift': fr.hand_z_L,
            })
        if fr.hand_z_R is not None and abs(fr.hand_z_R) > drift_threshold:
            peaks.append({
                'frame': fr.frame,
                'type': 'hand_R',
                'drift': fr.hand_z_R,
            })
        if fr.foot_z_L is not None and abs(fr.foot_z_L) > drift_threshold:
            peaks.append({
                'frame': fr.frame,
                'type': 'foot_L',
                'drift': fr.foot_z_L,
            })
        if fr.foot_z_R is not None and abs(fr.foot_z_R) > drift_threshold:
            peaks.append({
                'frame': fr.frame,
                'type': 'foot_R',
                'drift': fr.foot_z_R,
            })

    # Sort by absolute drift descending
    peaks.sort(key=lambda p: abs(p['drift']), reverse=True)

    return peaks
