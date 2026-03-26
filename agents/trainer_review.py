"""
Trainer Review Agent — Phase 3.2
=================================
Two-layer visual review:
1. Haiku pre-screen (~0.5K tokens): catches obvious failures cheaply
2. Opus full review (~8K tokens): biomechanics assessment against spec

Key design: fresh eyes every time — reviewer NEVER sees previous reviews.
This eliminates confirmation bias.

Usage:
    from agents.trainer_review import TrainerReviewer
    reviewer = TrainerReviewer(api_key="sk-...")
    
    # Pre-screen (cheap)
    passed, tokens = reviewer.pre_screen(render_paths)
    
    # Full review (expensive, only if pre-screen passed)
    review, tokens = reviewer.review_pose(render_paths, verify_report, spec)
"""

import base64
import json
import logging
import re
from typing import Optional

logger = logging.getLogger("trainer_review")


# ═══════════════════════════════════════════════════════════════
# System prompts
# ═══════════════════════════════════════════════════════════════

PRESCREEN_SYSTEM = """You are a quick visual checker for 3D character poses.

Look at the images and answer ONE question:
Does the body or any limb penetrate through the floor (the gray plane)?

Rules:
- Floor is the gray horizontal surface at z=0.
- "Penetrate" means any body part is BELOW the floor surface.
- Fingers slightly touching the floor is OK.
- Toes slightly touching the floor is OK.
- Hands or feet visibly going THROUGH the floor is a FAIL.

Respond with EXACTLY one word: PASS or FAIL
Nothing else. No explanation."""

REVIEW_SYSTEM = """You are a professional fitness trainer reviewing a 3D character pose.

You will see:
1. Four rendered images of the pose (side, front, top, detail views)
2. Numerical verification data (measurements and check results)
3. The Exercise Specification with constraints and scoring rubric

Your task: Assess the pose quality based on the specification's rubric.

## Critical Rules

1. LOOK AT THE IMAGES — do not trust numbers blindly. The images show the actual visual result.
2. Focus on biomechanical correctness per the exercise specification.
3. For each issue: rate severity (major/minor) and confidence (high/medium/low).
4. Provide concrete fix instructions referencing rig bone names when possible.

## Rig Bone Reference (for fix instructions)
- CON_Global: root position + rotation (higher Z = body higher)
- CON_Arm_IK.L/R: hand IK target (position)
- CON_Leg_IK.L/R: foot IK target (position)  
- Hand_Carpal.L/R: wrist rotation (Z=pronation, X=flexion)
- Foot_Tarsals.L/R: ankle rotation (X=plantarflexion)
- CON_Spine_Lumbar/Thoracic/Cervical: spine bends
- Hip: pelvis offset

## Response Format

Respond with ONLY valid JSON:
{
  "overall": "GOOD" or "NEEDS_WORK",
  "score": 0-100,
  "issues": [
    {
      "severity": "major" or "minor",
      "confidence": "high" or "medium" or "low",
      "category": "body_line|hand_placement|foot_placement|arm_angle|symmetry|other",
      "description": "Clear description of the issue",
      "fix": "Specific fix instruction referencing bone names"
    }
  ],
  "approved": ["aspect1", "aspect2"]
}

Score guide per rubric:
- 90+: Professional form, no visible issues
- 70-89: Good form, only minor issues
- 50-69: Functional but visible errors
- <50: Reject — major biomechanical issues
"""


# ═══════════════════════════════════════════════════════════════
# Trainer Reviewer
# ═══════════════════════════════════════════════════════════════

class TrainerReviewer:
    """
    Two-layer visual review agent.
    
    Layer 1 (pre_screen): Haiku, ~0.5K tokens, catches floor penetration.
    Layer 2 (review_pose): Opus, ~8K tokens, full biomechanics assessment.
    
    Args:
        api_key: Anthropic API key.
        review_model: Model for full review (default: Opus).
        prescreen_model: Model for pre-screen (default: Haiku).
    """

    def __init__(
        self,
        api_key: str,
        review_model: str = "claude-opus-4-20250514",
        prescreen_model: str = "claude-haiku-4-5-20251001",
        review_max_tokens: int = 2048,
        prescreen_max_tokens: int = 64,
    ):
        self.api_key = api_key
        self.review_model = review_model
        self.prescreen_model = prescreen_model
        self.review_max_tokens = review_max_tokens
        self.prescreen_max_tokens = prescreen_max_tokens
        self._client = None

    @property
    def client(self):
        if self._client is None:
            try:
                import anthropic
                self._client = anthropic.Anthropic(api_key=self.api_key)
            except ImportError:
                raise ImportError("anthropic package required: pip install anthropic")
        return self._client

    # ─── Pre-screen (Haiku) ───────────────────────────────────

    def pre_screen(self, render_paths: list[str]) -> tuple[bool, int]:
        """
        Quick check for obvious failures (floor penetration).
        
        Args:
            render_paths: Paths to 4 render JPEGs.
            
        Returns:
            (passed: bool, tokens_used: int)
        """
        content = self._build_image_content(render_paths)
        if not content:
            logger.warning("No images for pre-screen, auto-passing")
            return True, 0

        content.append({
            "type": "text",
            "text": "Does the body penetrate through the floor?",
        })

        logger.info(f"Pre-screen ({self.prescreen_model}): {len(render_paths)} images")

        response = self.client.messages.create(
            model=self.prescreen_model,
            max_tokens=self.prescreen_max_tokens,
            temperature=0.0,
            system=PRESCREEN_SYSTEM,
            messages=[{"role": "user", "content": content}],
        )

        tokens = response.usage.input_tokens + response.usage.output_tokens
        answer = response.content[0].text.strip().upper()

        passed = "PASS" in answer
        logger.info(f"Pre-screen result: {'PASS' if passed else 'FAIL'} ({tokens} tokens)")

        return passed, tokens

    # ─── Full review (Opus) ───────────────────────────────────

    def review_pose(
        self,
        render_paths: list[str],
        verify_report: dict,
        spec: dict,
    ) -> tuple[dict, int]:
        """
        Full biomechanics review of the pose.
        
        Args:
            render_paths: Paths to 4 render JPEGs.
            verify_report: PoseVerifier result (measurements, checks, score).
            spec: Exercise Specification for context.
            
        Returns:
            (review_dict, tokens_used)
            review_dict: {"overall": "GOOD"|"NEEDS_WORK", "score": int, 
                         "issues": [...], "approved": [...]}
        """
        content = self._build_review_content(render_paths, verify_report, spec)

        logger.info(f"Full review ({self.review_model}): {len(render_paths)} images")

        response = self.client.messages.create(
            model=self.review_model,
            max_tokens=self.review_max_tokens,
            temperature=0.0,
            system=REVIEW_SYSTEM,
            messages=[{"role": "user", "content": content}],
        )

        tokens = response.usage.input_tokens + response.usage.output_tokens
        raw_text = response.content[0].text

        review = self._parse_review(raw_text)

        logger.info(
            f"Review result: {review.get('overall')} "
            f"(score={review.get('score')}, "
            f"issues={len(review.get('issues', []))}, "
            f"{tokens} tokens)"
        )

        return review, tokens

    # ─── Content building ─────────────────────────────────────

    def _build_image_content(self, render_paths: list[str]) -> list:
        """Build image content blocks from file paths."""
        content = []
        for path in render_paths:
            data = self._load_image_base64(path)
            if data:
                content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": data,
                    }
                })
        return content

    def _build_review_content(
        self,
        render_paths: list[str],
        verify_report: dict,
        spec: dict,
    ) -> list:
        """Build multimodal content for full review."""
        content = []

        # Images first
        content.extend(self._build_image_content(render_paths))

        # Verification data
        text_parts = []

        text_parts.append("## Numerical Verification Report")
        text_parts.append(f"```json\n{json.dumps(verify_report, indent=2, default=str)}\n```")

        # Spec constraints for the relevant phase
        spec_phases = spec.get("part1_biomechanics", spec).get("phases", [])
        if spec_phases:
            text_parts.append("\n## Exercise Specification (relevant phases)")
            text_parts.append(f"```json\n{json.dumps(spec_phases, indent=2)}\n```")

        # Scoring rubric
        rubric = spec.get("part1_biomechanics", spec).get("scoring_rubric", {})
        if rubric:
            text_parts.append("\n## Scoring Rubric")
            text_parts.append(f"```json\n{json.dumps(rubric, indent=2)}\n```")

        content.append({"type": "text", "text": "\n".join(text_parts)})

        return content

    # ─── Response parsing ─────────────────────────────────────

    def _parse_review(self, raw_text: str) -> dict:
        """Parse Opus review JSON response."""
        text = raw_text.strip()
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
        text = text.strip()

        start = text.find('{')
        end = text.rfind('}')
        if start == -1 or end == -1:
            logger.error(f"No JSON in review response: {text[:200]}")
            return {
                "overall": "NEEDS_WORK",
                "score": 0,
                "issues": [{"severity": "major", "confidence": "low",
                            "category": "other",
                            "description": "Failed to parse review response",
                            "fix": "Check reviewer agent output"}],
                "approved": [],
            }

        json_str = text[start:end + 1]
        json_str = re.sub(r',\s*([}\]])', r'\1', json_str)

        try:
            review = json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.error(f"JSON parse error in review: {e}")
            return {
                "overall": "NEEDS_WORK",
                "score": 0,
                "issues": [{"severity": "major", "confidence": "low",
                            "category": "other",
                            "description": f"JSON parse error: {e}",
                            "fix": "Retry review"}],
                "approved": [],
            }

        # Ensure required fields
        review.setdefault("overall", "NEEDS_WORK")
        review.setdefault("score", 0)
        review.setdefault("issues", [])
        review.setdefault("approved", [])

        return review

    @staticmethod
    def _load_image_base64(path: str) -> Optional[str]:
        """Load image file as base64."""
        try:
            with open(path, "rb") as f:
                return base64.b64encode(f.read()).decode("utf-8")
        except (IOError, OSError) as e:
            logger.warning(f"Failed to load image {path}: {e}")
            return None
