"""
Orchestrator — Phase 2.2
========================
Deterministic Python state machine coordinating all pipeline agents.
No LLM — pure control flow with budgets, stop-gaps, and retry logic.

Status flow:
    INIT → SPEC_WRITING → POSING → VERIFYING → RENDERING →
    REVIEWING → ANIMATING → ANIM_VERIFYING → FINAL_REVIEW →
    EXPORTING → DONE

    From any state → ESCALATED (stop-gap triggered)

Usage:
    bridge = BlenderBridge("/path/to/ecorche.blend")
    orchestrator = Orchestrator(bridge)
    job = orchestrator.create_job("push_up", "standard")
    result = orchestrator.run(job)
"""

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any, Callable, Optional

from blender_bridge import BlenderBridge, BlenderBridgeError

logger = logging.getLogger("orchestrator")


# ═══════════════════════════════════════════════════════════════
# Data structures
# ═══════════════════════════════════════════════════════════════

class JobStatus(Enum):
    INIT = auto()
    SPEC_WRITING = auto()
    POSING = auto()
    VERIFYING = auto()
    RENDERING = auto()
    REVIEWING = auto()
    ANIMATING = auto()
    ANIM_VERIFYING = auto()
    FINAL_REVIEW = auto()
    EXPORTING = auto()
    DONE = auto()
    ESCALATED = auto()


class EscalationReason(Enum):
    MAX_POSE_NUMERICAL = "pose_numerical_iterations_exceeded"
    MAX_POSE_VISUAL = "pose_visual_iterations_exceeded"
    MAX_ANIMATION = "animation_iterations_exceeded"
    TOKEN_BUDGET = "token_budget_exceeded"
    TIME_BUDGET = "time_budget_exceeded"
    BLENDER_ERROR = "blender_persistent_error"
    AGENT_ERROR = "agent_persistent_error"


@dataclass
class PoseData:
    """Stored pose for one phase of an exercise."""
    phase_name: str               # "top", "bottom"
    snapshot: dict = field(default_factory=dict)
    measurements: dict = field(default_factory=dict)
    verify_result: dict = field(default_factory=dict)
    render_paths: list[str] = field(default_factory=list)
    review: dict = field(default_factory=dict)
    approved: bool = False


@dataclass
class AnimationData:
    """Stored animation data."""
    start_frame: int = 1
    end_frame: int = 60
    fps: int = 24
    verify_result: dict = field(default_factory=dict)
    review: dict = field(default_factory=dict)
    approved: bool = False


@dataclass 
class StepLog:
    """Single step in the execution log."""
    timestamp: float
    status: str
    action: str
    detail: str = ""
    tokens_used: int = 0
    elapsed_sec: float = 0.0
    success: bool = True


@dataclass
class AnimationJob:
    """
    Central job object tracking the entire pipeline execution.
    
    The Orchestrator creates one per exercise and updates it through
    each state transition.
    """
    # Identity
    exercise: str
    variant: str
    job_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    
    # State
    status: JobStatus = JobStatus.INIT
    current_phase: str = ""     # which pose phase we're working on
    
    # Spec
    spec: Optional[dict] = None
    
    # Poses (one per phase: "top", "bottom", etc.)
    poses: dict[str, PoseData] = field(default_factory=dict)
    
    # Animation
    animation: Optional[AnimationData] = None
    
    # Export paths
    export_paths: dict[str, str] = field(default_factory=dict)
    
    # Budget tracking
    tokens_used: int = 0
    tokens_max: int = 500_000
    start_time: float = field(default_factory=time.monotonic)
    max_time: float = 1800.0    # 30 minutes
    
    # Iteration counters — {key: count}
    # Keys: "pose_{phase}_num", "pose_{phase}_vis", "anim"
    iterations: dict[str, int] = field(default_factory=dict)
    
    # Limits
    max_pose_numerical: int = 5
    max_pose_visual: int = 3
    max_animation: int = 2
    
    # Execution log
    log: list[StepLog] = field(default_factory=list)
    
    # Escalation info
    escalation_reason: Optional[EscalationReason] = None
    escalation_detail: str = ""

    @property
    def elapsed_sec(self) -> float:
        return time.monotonic() - self.start_time

    @property
    def budget_remaining_tokens(self) -> int:
        return max(0, self.tokens_max - self.tokens_used)

    @property
    def budget_remaining_time(self) -> float:
        return max(0.0, self.max_time - self.elapsed_sec)

    def add_tokens(self, count: int):
        self.tokens_used += count

    def increment_iteration(self, key: str) -> int:
        self.iterations[key] = self.iterations.get(key, 0) + 1
        return self.iterations[key]

    def get_iteration(self, key: str) -> int:
        return self.iterations.get(key, 0)

    def add_log(self, action: str, detail: str = "", tokens: int = 0,
                elapsed: float = 0.0, success: bool = True):
        self.log.append(StepLog(
            timestamp=time.monotonic(),
            status=self.status.name,
            action=action,
            detail=detail,
            tokens_used=tokens,
            elapsed_sec=elapsed,
            success=success,
        ))


# ═══════════════════════════════════════════════════════════════
# Agent Protocol (interfaces)
# ═══════════════════════════════════════════════════════════════

class SpecWriterAgent:
    """
    Interface for the Trainer Spec Writer agent (Phase 3.1).
    Stub implementation for Phase 2 testing.
    """
    def write_spec(self, exercise: str, variant: str,
                   scene_info: dict = None, renders: list = None) -> tuple[dict, int]:
        """
        Generate Exercise Specification.
        
        Returns: (spec_dict, tokens_used)
        """
        raise NotImplementedError("SpecWriterAgent not implemented yet (Phase 3)")


class PoserAgent:
    """
    Interface for the Poser agent.
    Generates a sequence of rig library calls for a given pose.
    """
    def generate_pose(self, spec_phase: dict, spec: dict,
                      previous_result: dict = None) -> tuple[list[tuple[str, dict]], int]:
        """
        Generate rig calls for a pose.
        
        Args:
            spec_phase: The specific phase constraints from Exercise Spec.
            spec: Full Exercise Spec for context.
            previous_result: Previous VerifyResult if this is a retry.
            
        Returns: (calls_list, tokens_used)
                 calls_list: [(method_name, kwargs), ...]
        """
        raise NotImplementedError("PoserAgent not implemented yet")


class ReviewerAgent:
    """
    Interface for the Trainer Review agent (Phase 3.2).
    Stub implementation for Phase 2 testing.
    """
    def review_pose(self, renders: list, verify_report: dict,
                    spec: dict) -> tuple[dict, int]:
        """
        Review rendered pose against spec.
        
        Returns: (review_dict, tokens_used)
                 review_dict has "overall": "GOOD"|"NEEDS_WORK", "score", "issues"
        """
        raise NotImplementedError("ReviewerAgent not implemented yet (Phase 3)")

    def pre_screen(self, renders: list) -> tuple[bool, int]:
        """
        Quick Haiku pre-screen for obvious failures.
        
        Returns: (passed, tokens_used)
        """
        raise NotImplementedError("Pre-screen not implemented yet (Phase 3)")


class AnimatorAgent:
    """
    Interface for the Dense Keyframe Animator (Phase 3.3).
    Stub for Phase 2.
    """
    def animate(self, poses: dict[str, PoseData], spec: dict,
                bridge: "BlenderBridge") -> tuple[AnimationData, int]:
        """
        Create dense keyframe animation from key poses.
        
        Returns: (animation_data, tokens_used)
        """
        raise NotImplementedError("AnimatorAgent not implemented yet (Phase 3)")


# ═══════════════════════════════════════════════════════════════
# Orchestrator
# ═══════════════════════════════════════════════════════════════

class Orchestrator:
    """
    Deterministic state machine orchestrating the animation pipeline.
    
    No LLM calls — all intelligence is in the agents.
    Orchestrator handles: state transitions, budgets, retries, escalation.
    
    Args:
        bridge: BlenderBridge for executing rig scripts.
        poser: PoserAgent (required for posing).
        spec_writer: SpecWriterAgent (optional, Phase 3).
        reviewer: ReviewerAgent (optional, Phase 3).
        animator: AnimatorAgent (optional, Phase 3).
        output_dir: Directory for exported files.
        spec_cache_dir: Directory for cached Exercise Specs.
        on_event: Optional callback for realtime event streaming (Phase 5 Dashboard).
                  Signature: on_event(event_type: str, job_id: str, **data)
                  Called at every key point. If None, events are silently skipped.
    """

    def __init__(
        self,
        bridge: BlenderBridge,
        poser: PoserAgent = None,
        spec_writer: SpecWriterAgent = None,
        reviewer: ReviewerAgent = None,
        animator: AnimatorAgent = None,
        output_dir: str = "output",
        spec_cache_dir: str = "specs",
        on_event: Callable = None,
    ):
        self.bridge = bridge
        self.poser = poser
        self.spec_writer = spec_writer
        self.reviewer = reviewer
        self.animator = animator
        self.output_dir = Path(output_dir)
        self.spec_cache_dir = Path(spec_cache_dir)
        self.on_event = on_event

        # State transition table: status → handler method
        self._transitions: dict[JobStatus, Callable] = {
            JobStatus.INIT: self._handle_init,
            JobStatus.SPEC_WRITING: self._handle_spec_writing,
            JobStatus.POSING: self._handle_posing,
            JobStatus.VERIFYING: self._handle_verifying,
            JobStatus.RENDERING: self._handle_rendering,
            JobStatus.REVIEWING: self._handle_reviewing,
            JobStatus.ANIMATING: self._handle_animating,
            JobStatus.ANIM_VERIFYING: self._handle_anim_verifying,
            JobStatus.FINAL_REVIEW: self._handle_final_review,
            JobStatus.EXPORTING: self._handle_exporting,
        }

    # ─── Event emission (Phase 5 Dashboard) ───────────────────

    def _emit(self, event_type: str, job: AnimationJob, **data):
        """
        Emit a structured event for external consumers (Dashboard, logging).
        
        Safe to call always — silently skips if on_event is None.
        Events are fire-and-forget: errors in the callback never break the pipeline.
        """
        if self.on_event is None:
            return
        try:
            self.on_event(event_type=event_type, job_id=job.job_id, **data)
        except Exception as e:
            logger.debug(f"Event emission error ({event_type}): {e}")

    # ─── Public API ───────────────────────────────────────────

    def create_job(self, exercise: str, variant: str, **overrides) -> AnimationJob:
        """Create a new animation job."""
        job = AnimationJob(exercise=exercise, variant=variant)
        # Apply any overrides (custom budgets, timeouts, etc.)
        for key, val in overrides.items():
            if hasattr(job, key):
                setattr(job, key, val)
        return job

    def run(self, job: AnimationJob) -> AnimationJob:
        """
        Execute the full pipeline for a job.
        
        Runs the state machine until DONE or ESCALATED.
        Each transition checks budgets before proceeding.
        
        Returns:
            The job with final status and all accumulated data.
        """
        logger.info(f"Starting pipeline: {job.exercise}/{job.variant}")
        job.start_time = time.monotonic()
        self._emit("job_started", job,
                    exercise=job.exercise, variant=job.variant)

        while job.status not in (JobStatus.DONE, JobStatus.ESCALATED):
            # Budget check before every transition
            escalation = self._check_budgets(job)
            if escalation:
                self._escalate(job, *escalation)
                break

            handler = self._transitions.get(job.status)
            if handler is None:
                logger.error(f"No handler for status {job.status}")
                self._escalate(
                    job, EscalationReason.AGENT_ERROR,
                    f"No handler for status {job.status}"
                )
                break

            prev_status = job.status
            try:
                handler(job)
            except BlenderBridgeError as e:
                logger.error(f"Blender error in {job.status.name}: {e}")
                job.add_log(
                    f"blender_error_{job.status.name}",
                    str(e), success=False
                )
                self._escalate(job, EscalationReason.BLENDER_ERROR, str(e))
            except NotImplementedError as e:
                logger.warning(f"Agent not implemented: {e}")
                job.add_log(
                    f"not_implemented_{job.status.name}",
                    str(e), success=False
                )
                self._escalate(job, EscalationReason.AGENT_ERROR, str(e))
            except Exception as e:
                logger.exception(f"Unexpected error in {job.status.name}")
                job.add_log(
                    f"error_{job.status.name}",
                    str(e), success=False
                )
                self._escalate(job, EscalationReason.AGENT_ERROR, str(e))

            # Emit status change if status moved
            if job.status != prev_status:
                self._emit("status_change", job,
                           from_status=prev_status.name,
                           to_status=job.status.name,
                           phase=job.current_phase,
                           iteration=job.get_iteration(
                               f"pose_{job.current_phase}_num"),
                           tokens_used=job.tokens_used,
                           elapsed_sec=round(job.elapsed_sec, 1))

        logger.info(
            f"Pipeline finished: {job.status.name} "
            f"({job.elapsed_sec:.1f}s, {job.tokens_used} tokens)"
        )
        self._emit("job_finished", job,
                    status=job.status.name,
                    elapsed_sec=round(job.elapsed_sec, 1),
                    tokens_used=job.tokens_used)
        return job

    def run_pose_only(self, job: AnimationJob, phase_name: str,
                      spec_phase: dict) -> AnimationJob:
        """
        Run only the pose → verify loop for a single phase.
        
        Useful for Phase 2 end-to-end testing without full pipeline.
        Skips spec writing, rendering, reviewing, animation.
        
        Args:
            job: AnimationJob (should be in INIT state).
            phase_name: e.g. "top" or "bottom"
            spec_phase: Phase constraints dict.
            
        Returns:
            Job with pose data populated.
        """
        job.spec = {"phases": [{**spec_phase, "name": phase_name}]}
        job.current_phase = phase_name
        job.status = JobStatus.POSING

        while job.status in (JobStatus.POSING, JobStatus.VERIFYING):
            escalation = self._check_budgets(job)
            if escalation:
                self._escalate(job, *escalation)
                break

            handler = self._transitions[job.status]
            try:
                handler(job)
            except Exception as e:
                logger.error(f"Error in {job.status.name}: {e}")
                self._escalate(job, EscalationReason.AGENT_ERROR, str(e))
                break

        return job

    # ─── State handlers ───────────────────────────────────────

    def _handle_init(self, job: AnimationJob):
        """INIT: Validate scene, check spec cache."""
        job.add_log("init_start", f"{job.exercise}/{job.variant}")

        # Check scene health
        scene_info = self.bridge.check_scene()
        if not scene_info.get("armature_found"):
            raise BlenderBridgeError(
                "Armature_Ecorche not found in blend file"
            )
        job.add_log("scene_check", f"bones={scene_info.get('bone_count')}")

        # Check spec cache
        cached_spec = self._load_cached_spec(job.exercise, job.variant)
        if cached_spec:
            job.spec = cached_spec
            job.add_log("spec_cached", "Loaded from cache, skipping SPEC_WRITING")
            # Determine phases from spec and start posing
            self._setup_phases(job)
            job.status = JobStatus.POSING
        else:
            job.status = JobStatus.SPEC_WRITING

    def _handle_spec_writing(self, job: AnimationJob):
        """SPEC_WRITING: Generate Exercise Specification via Trainer."""
        job.add_log("spec_writing_start")

        if self.spec_writer is None:
            raise NotImplementedError(
                "SpecWriterAgent required for SPEC_WRITING (Phase 3). "
                "Use run_pose_only() with manual spec for Phase 2 testing."
            )

        # Collect scene geometry
        scene_info = self.bridge.check_scene()

        spec, tokens = self.spec_writer.write_spec(
            job.exercise, job.variant, scene_info=scene_info
        )
        job.spec = spec
        job.add_tokens(tokens)
        job.add_log("spec_written", f"tokens={tokens}")

        self._emit("agent_response", job,
                    agent="trainer_spec", model="opus",
                    tokens=tokens)

        self._setup_phases(job)
        job.status = JobStatus.POSING

    def _handle_posing(self, job: AnimationJob):
        """POSING: Generate pose via Poser Agent → execute rig calls."""
        phase = job.current_phase
        iter_key = f"pose_{phase}_num"
        iteration = job.get_iteration(iter_key)

        job.add_log("posing_start", f"phase={phase}, iter={iteration}")

        if self.poser is None:
            raise NotImplementedError("PoserAgent required for POSING")

        # Get spec phase constraints
        spec_phase = self._get_spec_phase(job.spec, phase)

        # Get previous result if this is a retry
        previous = None
        if phase in job.poses and job.poses[phase].verify_result:
            previous = job.poses[phase].verify_result

        # Generate pose calls from Poser agent
        calls, tokens = self.poser.generate_pose(spec_phase, job.spec, previous)
        job.add_tokens(tokens)
        job.add_log("poser_calls", f"{len(calls)} calls, tokens={tokens}")

        self._emit("agent_response", job,
                    agent="poser", model="sonnet",
                    tokens=tokens, num_calls=len(calls),
                    phase=phase, iteration=iteration)

        # Reset pose in Blender before applying
        self.bridge.run_calls([("reset_pose", {})], timeout=30)

        # Execute all calls in single Blender session
        result = self.bridge.run_calls(calls, timeout=120)

        # Store pose data
        pose = PoseData(
            phase_name=phase,
            snapshot=result.get("snapshot", {}),
            measurements=result.get("measurements", {}),
        )

        if result.get("errors"):
            job.add_log(
                "posing_errors",
                json.dumps(result["errors"][:3], default=str),
                success=False,
            )

        job.poses[phase] = pose
        job.status = JobStatus.VERIFYING

    def _handle_verifying(self, job: AnimationJob):
        """VERIFYING: Run PoseVerifier. FAIL → back to POSING (with limit)."""
        phase = job.current_phase
        iter_key = f"pose_{phase}_num"

        job.add_log("verifying_start", f"phase={phase}")

        # Run verification in Blender
        spec_phase = self._get_spec_phase(job.spec, phase)
        constraints_json = json.dumps(spec_phase.get("constraints", {}))

        verify_result = self.bridge.run_function(
            "pose_verifier",
            f"PoseVerifier().verify(measurements, constraints)",
            measurements=job.poses[phase].measurements,
            constraints=spec_phase.get("constraints", {}),
            timeout=30,
        )

        job.poses[phase].verify_result = verify_result
        passed = verify_result.get("passed", False)
        score = verify_result.get("score", 0)

        job.add_log(
            "verify_result",
            f"passed={passed}, score={score}"
        )

        self._emit("verify_result", job,
                    phase=phase, passed=passed, score=score,
                    hard_fails=verify_result.get("hard_fails", []),
                    measurements=job.poses[phase].measurements)

        if passed:
            # Move to next step
            if self.reviewer is not None:
                job.status = JobStatus.RENDERING
            else:
                # No reviewer (Phase 2) — check if more phases
                if self._advance_phase(job):
                    job.status = JobStatus.POSING
                elif self.animator is not None:
                    job.status = JobStatus.ANIMATING
                else:
                    # Phase 2 minimal — mark done after all poses verified
                    job.status = JobStatus.DONE
                    job.add_log("all_poses_verified",
                                f"phases={list(job.poses.keys())}")
        else:
            # FAIL → retry with fix hints
            count = job.increment_iteration(iter_key)
            if count >= job.max_pose_numerical:
                self._escalate(
                    job, EscalationReason.MAX_POSE_NUMERICAL,
                    f"Phase '{phase}' failed verification {count} times. "
                    f"Last score: {score}. Fails: {verify_result.get('hard_fails', [])}"
                )
            else:
                job.add_log(
                    "verify_fail_retry",
                    f"iter={count}/{job.max_pose_numerical}, "
                    f"hard_fails={len(verify_result.get('hard_fails', []))}"
                )
                job.status = JobStatus.POSING

    def _handle_rendering(self, job: AnimationJob):
        """RENDERING: Render 4 views of current pose."""
        phase = job.current_phase
        job.add_log("rendering_start", f"phase={phase}")

        # Run render_views.py in Blender
        render_result = self.bridge.run_function(
            "render_views",
            "render_current_pose()",
            timeout=60,
        )

        render_paths = render_result.get("paths", [])
        job.poses[phase].render_paths = render_paths
        job.add_log("rendering_done", f"{len(render_paths)} views")

        self._emit("render_ready", job,
                    phase=phase, paths=render_paths)

        job.status = JobStatus.REVIEWING

    def _handle_reviewing(self, job: AnimationJob):
        """REVIEWING: Trainer reviews renders. NEEDS_WORK → POSING."""
        phase = job.current_phase
        iter_key = f"pose_{phase}_vis"

        job.add_log("reviewing_start", f"phase={phase}")

        if self.reviewer is None:
            raise NotImplementedError("ReviewerAgent required for REVIEWING (Phase 3)")

        pose = job.poses[phase]

        # Pre-screen with Haiku (cheap obvious fail check)
        pre_passed, pre_tokens = self.reviewer.pre_screen(pose.render_paths)
        job.add_tokens(pre_tokens)

        if not pre_passed:
            count = job.increment_iteration(iter_key)
            job.add_log("pre_screen_fail", f"obvious fail, iter={count}")
            if count >= job.max_pose_visual:
                self._escalate(job, EscalationReason.MAX_POSE_VISUAL,
                               f"Phase '{phase}' failed pre-screen {count} times")
            else:
                job.status = JobStatus.POSING
            return

        # Full Trainer review (Opus)
        review, review_tokens = self.reviewer.review_pose(
            pose.render_paths, pose.verify_result, job.spec
        )
        job.add_tokens(review_tokens)
        pose.review = review
        overall = review.get("overall", "NEEDS_WORK")
        review_score = review.get("score", 0)

        job.add_log("review_result",
                     f"overall={overall}, score={review_score}, tokens={review_tokens}")

        self._emit("agent_response", job,
                    agent="trainer_review", model="opus",
                    tokens=review_tokens, phase=phase,
                    response={"overall": overall, "score": review_score,
                              "issues": review.get("issues", []),
                              "approved": review.get("approved", [])})

        if overall == "GOOD":
            pose.approved = True
            # Check if more phases to pose
            if self._advance_phase(job):
                job.status = JobStatus.POSING
            else:
                job.status = JobStatus.ANIMATING
        else:
            count = job.increment_iteration(iter_key)
            if count >= job.max_pose_visual:
                self._escalate(
                    job, EscalationReason.MAX_POSE_VISUAL,
                    f"Phase '{phase}' rejected by trainer {count} times. "
                    f"Last issues: {review.get('issues', [])}"
                )
            else:
                job.add_log("review_fail_retry",
                            f"iter={count}/{job.max_pose_visual}")
                job.status = JobStatus.POSING

    def _handle_animating(self, job: AnimationJob):
        """ANIMATING: Dense keyframe animation between key poses."""
        job.add_log("animating_start")

        if self.animator is None:
            raise NotImplementedError("AnimatorAgent required for ANIMATING (Phase 3)")

        anim_data, tokens = self.animator.animate(job.poses, job.spec, self.bridge)
        job.add_tokens(tokens)
        job.animation = anim_data

        job.add_log("animating_done",
                     f"frames={anim_data.start_frame}-{anim_data.end_frame}, "
                     f"tokens={tokens}")
        job.status = JobStatus.ANIM_VERIFYING

    def _handle_anim_verifying(self, job: AnimationJob):
        """ANIM_VERIFYING: Check all frames for drift."""
        iter_key = "anim"
        job.add_log("anim_verifying_start")

        anim = job.animation
        spec_constraints = self._get_animation_constraints(job.spec)

        verify_result = self.bridge.run_function(
            "animation_verifier",
            "verify_animation(rig, verifier, constraints, start, end)",
            constraints=spec_constraints,
            start=anim.start_frame,
            end=anim.end_frame,
            timeout=180,
        )

        anim.verify_result = verify_result
        passed = verify_result.get("passed", False)
        worst_score = verify_result.get("worst_score", 0)

        job.add_log("anim_verify_result",
                     f"passed={passed}, worst_score={worst_score}, "
                     f"worst_frame={verify_result.get('worst_frame')}")

        self._emit("anim_verify_result", job,
                    passed=passed, worst_score=worst_score,
                    worst_frame=verify_result.get("worst_frame"),
                    max_hand_drift=verify_result.get("max_hand_drift"),
                    max_foot_drift=verify_result.get("max_foot_drift"))

        if passed:
            if self.reviewer is not None:
                job.status = JobStatus.FINAL_REVIEW
            else:
                job.status = JobStatus.EXPORTING
        else:
            count = job.increment_iteration(iter_key)
            if count >= job.max_animation:
                self._escalate(
                    job, EscalationReason.MAX_ANIMATION,
                    f"Animation failed verification {count} times. "
                    f"Max drift: hand={verify_result.get('max_hand_drift', '?')}, "
                    f"foot={verify_result.get('max_foot_drift', '?')}"
                )
            else:
                job.add_log("anim_verify_retry", f"iter={count}/{job.max_animation}")
                job.status = JobStatus.ANIMATING

    def _handle_final_review(self, job: AnimationJob):
        """FINAL_REVIEW: Trainer reviews full animation."""
        job.add_log("final_review_start")

        if self.reviewer is None:
            raise NotImplementedError("ReviewerAgent required for FINAL_REVIEW (Phase 3)")

        # Render key frames + mid-motion frames
        anim = job.animation
        # ... render logic would go here ...

        review, tokens = self.reviewer.review_pose(
            [],  # renders
            anim.verify_result,
            job.spec,
        )
        job.add_tokens(tokens)
        anim.review = review

        if review.get("overall") == "GOOD":
            anim.approved = True
            job.status = JobStatus.EXPORTING
        else:
            # Back to animation
            count = job.increment_iteration("anim")
            if count >= job.max_animation:
                self._escalate(
                    job, EscalationReason.MAX_ANIMATION,
                    f"Animation rejected by final review."
                )
            else:
                job.status = JobStatus.ANIMATING

    def _handle_exporting(self, job: AnimationJob):
        """EXPORTING: Bake IK → FK, export FBX."""
        job.add_log("exporting_start")

        self.output_dir.mkdir(parents=True, exist_ok=True)
        prefix = f"{job.exercise}_{job.variant}"

        # Export character FBX
        char_path = str(self.output_dir / f"{prefix}_character.fbx")
        self.bridge.run_function(
            "exporter",
            f"export_character(filepath)",
            filepath=char_path,
            timeout=120,
        )
        job.export_paths["character"] = char_path
        job.add_log("exported_character", char_path)

        # Save spec to cache
        self._save_spec_cache(job)

        # Save metadata JSON
        meta_path = str(self.output_dir / f"{prefix}.json")
        meta = self._build_metadata(job)
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
        job.export_paths["metadata"] = meta_path
        job.add_log("exported_metadata", meta_path)

        job.status = JobStatus.DONE
        job.add_log("pipeline_done",
                     f"elapsed={job.elapsed_sec:.1f}s, tokens={job.tokens_used}")

        self._emit("done", job,
                    export_paths=dict(job.export_paths),
                    final_score=self._get_final_score(job),
                    total_tokens=job.tokens_used,
                    total_elapsed=round(job.elapsed_sec, 1))

    # ─── Budget & Escalation ──────────────────────────────────

    def _check_budgets(self, job: AnimationJob) -> Optional[tuple[EscalationReason, str]]:
        """Check all budgets. Returns (reason, detail) if any exceeded, else None."""
        if job.tokens_used >= job.tokens_max:
            return (
                EscalationReason.TOKEN_BUDGET,
                f"Used {job.tokens_used}/{job.tokens_max} tokens"
            )

        elapsed = job.elapsed_sec
        if elapsed >= job.max_time:
            return (
                EscalationReason.TIME_BUDGET,
                f"Elapsed {elapsed:.0f}s / {job.max_time:.0f}s"
            )

        return None

    def _escalate(self, job: AnimationJob, reason: EscalationReason, detail: str):
        """Transition job to ESCALATED state with full context."""
        job.status = JobStatus.ESCALATED
        job.escalation_reason = reason
        job.escalation_detail = detail
        job.add_log("ESCALATED", f"{reason.value}: {detail}", success=False)
        logger.warning(f"ESCALATED {job.exercise}/{job.variant}: {reason.value} — {detail}")
        self._emit("escalated", job, reason=reason.value, detail=detail)

    # ─── Phase management ─────────────────────────────────────

    def _setup_phases(self, job: AnimationJob):
        """Determine pose phases from spec and set first phase."""
        phases = []
        if job.spec and "phases" in job.spec.get("part1_biomechanics", job.spec):
            src = job.spec.get("part1_biomechanics", job.spec)
            phases = [p["name"] for p in src.get("phases", [])]

        if not phases:
            phases = ["top", "bottom"]  # default

        job._phase_queue = list(phases)
        job.current_phase = job._phase_queue.pop(0) if job._phase_queue else "top"

    def _advance_phase(self, job: AnimationJob) -> bool:
        """Move to next phase if available. Returns True if there is a next phase."""
        queue = getattr(job, "_phase_queue", [])
        if queue:
            job.current_phase = queue.pop(0)
            return True
        return False

    def _get_spec_phase(self, spec: dict, phase_name: str) -> dict:
        """Extract phase constraints from spec."""
        if not spec:
            return {}
        src = spec.get("part1_biomechanics", spec)
        for phase in src.get("phases", []):
            if phase.get("name") == phase_name:
                return phase
        return {}

    def _get_animation_constraints(self, spec: dict) -> dict:
        """Extract per-frame animation constraints."""
        if not spec:
            return {}
        return spec.get("part3_animation", {})

    # ─── Spec cache ───────────────────────────────────────────

    def _load_cached_spec(self, exercise: str, variant: str) -> Optional[dict]:
        """Load cached Exercise Spec if exists."""
        path = self.spec_cache_dir / f"{exercise}_{variant}.json"
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return data.get("spec", data)
            except (json.JSONDecodeError, IOError) as e:
                logger.warning(f"Failed to load cached spec: {e}")
        return None

    def _save_spec_cache(self, job: AnimationJob):
        """Save Exercise Spec to cache."""
        if not job.spec:
            return
        self.spec_cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.spec_cache_dir / f"{job.exercise}_{job.variant}.json"

        cache_data = {
            "spec_version": 1,
            "exercise": job.exercise,
            "variant": job.variant,
            "created": time.strftime("%Y-%m-%d"),
            "last_score": self._get_final_score(job),
            "production_runs": 1,
            "spec": job.spec,
        }

        try:
            # If file exists, increment production_runs
            if path.exists():
                with open(path, "r") as f:
                    old = json.load(f)
                cache_data["production_runs"] = old.get("production_runs", 0) + 1
        except (json.JSONDecodeError, IOError):
            pass

        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, indent=2, ensure_ascii=False)

        job.add_log("spec_cached", str(path))

    # ─── Utilities ────────────────────────────────────────────

    def _get_final_score(self, job: AnimationJob) -> int:
        """Get the best score from the final review or last verify."""
        if job.animation and job.animation.review:
            return job.animation.review.get("score", 0)
        # Fallback: average pose scores
        scores = [
            p.verify_result.get("score", 0)
            for p in job.poses.values()
            if p.verify_result
        ]
        return int(sum(scores) / len(scores)) if scores else 0

    def _build_metadata(self, job: AnimationJob) -> dict:
        """Build the full metadata JSON for export."""
        return {
            "spec_version": 1,
            "exercise": job.exercise,
            "variant": job.variant,
            "spec": job.spec,
            "production_meta": {
                "created": time.strftime("%Y-%m-%d"),
                "trainer_score": self._get_final_score(job),
                "tokens_used": job.tokens_used,
                "elapsed_sec": round(job.elapsed_sec, 1),
                "iterations": dict(job.iterations),
            },
        }

    def get_job_summary(self, job: AnimationJob) -> dict:
        """Get a human-readable summary of the job's current state."""
        return {
            "exercise": f"{job.exercise}/{job.variant}",
            "status": job.status.name,
            "elapsed_sec": round(job.elapsed_sec, 1),
            "tokens_used": job.tokens_used,
            "tokens_remaining": job.budget_remaining_tokens,
            "iterations": dict(job.iterations),
            "phases_completed": [
                name for name, pose in job.poses.items() if pose.approved
            ],
            "current_phase": job.current_phase,
            "escalation": (
                f"{job.escalation_reason.value}: {job.escalation_detail}"
                if job.escalation_reason else None
            ),
            "export_paths": dict(job.export_paths) if job.export_paths else None,
        }
