"""
Phase 4 Integration — Orchestrator patches.

This module provides the integration points between Phase 4 components
and the existing Phase 2 Orchestrator. It adds:

  1. LEARNING state handling (post-FBX export → experience extraction)
  2. render_views calls in RENDERING state
  3. TierManager initialization and skill context loading for agents

USAGE:
  Apply these as patches to orchestrator.py, or import and call directly
  from the orchestrator's state transition handlers.

  # In orchestrator.py __init__:
  from phase4.orchestrator_integration import Phase4Integration
  self.phase4 = Phase4Integration(skills_root, anthropic_client, blender_bridge)

  # In RENDERING state handler:
  renders = self.phase4.render_pose(orientation, frame)

  # After EXPORTING → before DONE:
  self.phase4.run_learning_cycle(job, category)
"""

from __future__ import annotations

import logging
import json
from pathlib import Path
from typing import Any, Optional

from .tier_manager import TierManager
from .experience_extractor import ExperienceExtractor, ExtractorResult

logger = logging.getLogger(__name__)


class Phase4Integration:
    """
    Bridges Phase 4 components (learning cycle + render views) into
    the Orchestrator's state machine.
    """

    def __init__(
        self,
        skills_root: str,
        anthropic_client,
        blender_bridge=None,
        render_module_path: str = "render_views",
    ):
        """
        Args:
            skills_root: path to skills/ directory for TierManager
            anthropic_client: Anthropic SDK client (for Opus/Sonnet calls)
            blender_bridge: BlenderBridge instance (for headless rendering)
            render_module_path: Python module path for render_views (must be in Blender's sys.path)
        """
        self.client = anthropic_client
        self.bridge = blender_bridge
        self.render_module = render_module_path

        # Initialize TierManager
        self.tier_manager = TierManager(skills_root, anthropic_client=anthropic_client)
        self.tier_manager.load_all()

        # Initialize ExperienceExtractor
        self.extractor = ExperienceExtractor(
            anthropic_client=anthropic_client,
            tier_manager=self.tier_manager,
        )

        logger.info("Phase4Integration initialized (skills_root=%s)", skills_root)

    # ------------------------------------------------------------------
    # Skill context for agents
    # ------------------------------------------------------------------

    def get_skill_context(self, exercise: str, category: str) -> str:
        """
        Load the relevant skill context for an agent.
        Called by the Poser and Trainer agents to get T1+T2+T3 context.

        Returns:
            Combined YAML content (~3.5K tokens) for the agent's system prompt.
        """
        return self.tier_manager.get_context_for_exercise(exercise, category)

    # ------------------------------------------------------------------
    # RENDERING state: diagnostic renders
    # ------------------------------------------------------------------

    def render_pose(
        self,
        orientation: str = "standing",
        frame: Optional[int] = None,
        custom_cameras: Optional[dict] = None,
    ) -> dict[str, str]:
        """
        Render 4 diagnostic views via headless Blender.

        Returns:
            dict mapping camera name → base64 JPEG
        """
        if not self.bridge:
            logger.error("No BlenderBridge available for rendering")
            return {}

        script = self._build_render_script(
            func="render_pose_views",
            kwargs={
                "orientation": orientation,
                "frame": frame,
                "custom_cameras": custom_cameras,
            },
        )

        try:
            stdout = self.bridge.run_script(script, timeout=60)
            result = self._parse_json_output(stdout)
            images = result.get("images", {})
            error = result.get("error")
            if error:
                logger.warning("Render returned error: %s", error)
            logger.info("Rendered %d views", len(images))
            return images
        except Exception as e:
            logger.error("Render failed: %s", e)
            return {}

    def render_animation_review(
        self,
        orientation: str = "standing",
        start_frame: int = 1,
        end_frame: int = 60,
        sample_count: int = 5,
        custom_cameras: Optional[dict] = None,
    ) -> dict[int, dict[str, str]]:
        """
        Render diagnostic views at sampled animation frames.

        Returns:
            dict mapping frame number → {camera_name → base64 JPEG}
        """
        if not self.bridge:
            logger.error("No BlenderBridge available for rendering")
            return {}

        script = self._build_render_script(
            func="render_animation_review",
            kwargs={
                "orientation": orientation,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "sample_count": sample_count,
                "custom_cameras": custom_cameras,
            },
        )

        try:
            stdout = self.bridge.run_script(script, timeout=120)
            return self._parse_json_output(stdout)
        except Exception as e:
            logger.error("Animation render failed: %s", e)
            return {}

    def render_scene_only(
        self,
        orientation: str = "standing",
        custom_cameras: Optional[dict] = None,
    ) -> dict[str, str]:
        """
        Render scene without character (for spec writing).
        Returns: camera_name → base64 JPEG
        """
        if not self.bridge:
            return {}

        script = self._build_render_script(
            func="render_scene_only",
            kwargs={
                "orientation": orientation,
                "custom_cameras": custom_cameras,
            },
        )

        try:
            stdout = self.bridge.run_script(script, timeout=60)
            return self._parse_json_output(stdout)
        except Exception as e:
            logger.error("Scene render failed: %s", e)
            return {}

    # ------------------------------------------------------------------
    # LEARNING state: experience extraction
    # ------------------------------------------------------------------

    def run_learning_cycle(self, job: Any, category: str) -> ExtractorResult:
        """
        Post-production learning cycle.
        Called after EXPORTING state succeeds, before transitioning to DONE.

        Analyzes the complete job log, extracts principles, classifies them,
        and updates the skill file hierarchy.

        Args:
            job: completed AnimationJob
            category: exercise category (prone/supine/standing/seated)

        Returns:
            ExtractorResult with summary of principles added/updated/rejected
        """
        logger.info("Starting learning cycle for %s (%s)",
                     getattr(job, "exercise", "?"), category)

        result = self.extractor.extract(job, category=category)

        if result.error:
            logger.error("Learning cycle error: %s", result.error)
        else:
            logger.info(
                "Learning cycle complete: %d extracted, %d added, %d updated, "
                "%d rejected, %d promotions, %d tokens",
                result.principles_extracted,
                result.principles_added,
                result.principles_updated,
                result.principles_rejected,
                len(result.promotions),
                result.tokens_used,
            )

        # Periodic compression check (every 10 exercises)
        total_runs = sum(
            sf.metadata.get("production_runs", 0)
            for sf in self.tier_manager.files.values()
        )
        if total_runs > 0 and total_runs % 10 == 0:
            logger.info("Triggering periodic compression (run #%d)", total_runs)
            self.tier_manager.compress_all_if_needed()
            self.tier_manager.save_all()

        return result

    # ------------------------------------------------------------------
    # Orchestrator state machine patch
    # ------------------------------------------------------------------

    def patch_orchestrator_transitions(self, orchestrator) -> None:
        """
        Monkey-patch the orchestrator to include Phase 4 states.

        Adds:
          - SAVING_SPEC → LEARNING → DONE (instead of SAVING_SPEC → DONE)
          - render_views calls in the RENDERING handler

        NOTE: This is provided as a reference. In practice, you may want to
        integrate these changes directly into orchestrator.py.
        """
        original_transition = getattr(orchestrator, "_transition", None)
        phase4 = self

        def patched_transition(job, new_status):
            # Intercept: after EXPORTING, add LEARNING before DONE
            if new_status == "DONE" and hasattr(job, "_learning_done") and not job._learning_done:
                logger.info("Intercepting DONE → running LEARNING first")
                job.status = "LEARNING"

                category = getattr(job, "category", "standing")
                result = phase4.run_learning_cycle(job, category)

                # Log result to job
                if not hasattr(job, "learning_result"):
                    job.learning_result = None
                job.learning_result = result
                job._learning_done = True

                # Now proceed to DONE
                if original_transition:
                    return original_transition(job, "DONE")
                job.status = "DONE"
                return

            if original_transition:
                return original_transition(job, new_status)
            job.status = new_status

        orchestrator._transition = patched_transition
        logger.info("Orchestrator patched with Phase 4 transitions")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_render_script(self, func: str, kwargs: dict) -> str:
        """Build a Python script string that calls a render_views function."""
        # Filter None values from kwargs
        clean_kwargs = {k: v for k, v in kwargs.items() if v is not None}
        kwargs_str = json.dumps(clean_kwargs)

        return f"""
import sys, json
# Ensure render_views is importable
sys.path.insert(0, '.')
from {self.render_module} import {func}

result = {func}(**{kwargs_str})
print("===JSON_OUTPUT===")
print(json.dumps(result, default=str))
print("===END_JSON===")
"""

    @staticmethod
    def _parse_json_output(stdout: str) -> dict:
        """Parse JSON output from a Blender script's stdout."""
        marker_start = "===JSON_OUTPUT==="
        marker_end = "===END_JSON==="

        start_idx = stdout.find(marker_start)
        end_idx = stdout.find(marker_end)

        if start_idx == -1 or end_idx == -1:
            logger.warning("No JSON markers in output, attempting raw parse")
            try:
                return json.loads(stdout.strip())
            except json.JSONDecodeError:
                logger.error("Failed to parse output: %s...", stdout[:200])
                return {}

        json_str = stdout[start_idx + len(marker_start):end_idx].strip()
        try:
            return json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.error("JSON parse error: %s", e)
            return {}
