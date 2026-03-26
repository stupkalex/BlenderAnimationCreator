"""
Poser Agent — Phase 2.3
=======================
Wraps Anthropic Sonnet API to generate rig library call sequences.
The Poser NEVER writes math or bpy code — it calls EcorcheRig methods only.

Architecture:
    Orchestrator → PoserAgent.generate_pose(spec_phase, spec, previous_result)
    PoserAgent   → Sonnet API → structured call list
    Orchestrator → BlenderBridge.run_calls(calls) → Blender

The Poser receives:
    - System prompt with rig API reference (method signatures)
    - Exercise Spec (the specific phase to pose)
    - Previous snapshot + error report (if retry)

The Poser returns:
    - Ordered list of (method_name, kwargs) tuples
    - Orchestrator executes them via BlenderBridge

Usage:
    from agents.poser import PoserAgent
    poser = PoserAgent(api_key="sk-...")
    calls, tokens = poser.generate_pose(spec_phase, full_spec)
"""

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger("poser_agent")


# ═══════════════════════════════════════════════════════════════
# Rig API Reference — injected into Sonnet's system prompt
# ═══════════════════════════════════════════════════════════════

RIG_API_REFERENCE = """
# EcorcheRig API Reference

You are a pose builder. Call these rig library functions to build the pose.
NEVER write IK math yourself. NEVER call bpy directly.
Return ONLY a JSON array of method calls.

## Available Methods

### Orientation
- set_orientation(orientation: str)
  Sets CON_Global orientation. Values: "prone" | "supine" | "standing"
  Also resets location to (0,0,0). Call first!

### IK Solvers (deterministic, one-step)
- solve_arm_ik(side: str, hand_world_target: list[float])
  Positions hand via Jacobian. side: ".L" or ".R"
  hand_world_target: [x, y, z] world coordinates
  
- solve_hand_floor(side: str, target_z: float = 0.0, tol: float = 0.001)
  Binary search: adjusts CON_Arm_IK until lowest hand point ≈ target_z.
  Call AFTER solve_arm_ik. Handles axis sensitivity flip automatically.
  
- solve_leg_floor(side: str, target_z: float = 0.0, tol: float = 0.001)
  Binary search: adjusts CON_Leg_IK.Z until lowest foot point ≈ target_z.
  NOTE: Uses Z axis, NOT Y! Call AFTER setting orientation.
  
- solve_body_tilt(target_head_hip_delta_z: float = 0.0, tol: float = 0.003)
  Binary search: tilts CON_Global so that head_z - hip_z ≈ target.
  For push-up prone: target=0 gives horizontal body (~-18° tilt).

- solve_pole_targets(orientation: str)
  Recomputes pole targets (elbows/knees) for given orientation.
  ALWAYS call after set_orientation and before arm/leg solves.

### Rotations
- set_hand_rotation(side: str, pronation_deg: float, flexion_deg: float, curl_deg: float)
  Hand_Carpal.Z = pronation (87° for palm-down on floor)
  Hand_Carpal.X = flexion (<10° for flat palm; >20° = fingers through floor!)
  CON_Fingers_Bend.X = curl (14° = slight natural bend)
  For R side: Z and Y signs are auto-mirrored.

- set_foot_rotation(side: str, plantarflexion_deg: float, toe_curl_deg: float)
  Foot_Tarsals.X = plantarflexion (20° push-up top, 30° bottom)
  CON_Foot_Toes_Bend.X = toe_curl (33° for floor contact)

### Utilities
- mirror_lr()
  Mirrors ALL L-side bones to R-side. ALWAYS solve L first, then mirror.
  Guarantees perfect symmetry. Call as LAST step before verify.

- reset_pose()
  Resets ALL bones to rest position. Call at start of new pose.

- snapshot() -> dict
  Saves current state of all control bones.
  
- measure_all() -> dict
  Returns: lowest_z_hand L/R, lowest_z_foot L/R, arm_angle L/R,
  hip_z, head_z, tilt, hand_width, symmetry metrics.

## Critical Order of Operations
1. reset_pose()
2. set_orientation(...)
3. Spine/hand/foot rotations
4. solve_body_tilt(...)
5. solve_pole_targets(...)
6. solve_arm_ik('L', target)   — left side first!
7. solve_hand_floor('.L')
8. solve_leg_floor('.L')
9. mirror_lr()                  — copies L→R

## Rules
- ALWAYS solve Left side first, then mirror_lr() for Right.
- ALWAYS call update/floor solvers after IK solves.
- NEVER set raw bone positions — use solvers.
- NEVER skip mirror_lr() — it guarantees symmetry.
""".strip()


# ═══════════════════════════════════════════════════════════════
# System prompts
# ═══════════════════════════════════════════════════════════════

SYSTEM_PROMPT_TEMPLATE = """You are a precise pose builder for a 3D anatomical rig (Armature_Ecorche).

Your job: Given an exercise phase description and constraints, produce an ordered sequence of rig library method calls that will create the correct pose.

{rig_api}

## Response Format
Respond with ONLY a JSON array of method calls. No explanation, no markdown, no comments.
Each call is an object with "method" (string) and "args" (object with kwargs).

Example response:
[
  {{"method": "reset_pose", "args": {{}}}},
  {{"method": "set_orientation", "args": {{"orientation": "prone"}}}},
  {{"method": "set_hand_rotation", "args": {{"side": ".L", "pronation_deg": 87, "flexion_deg": 5, "curl_deg": 14}}}},
  {{"method": "set_foot_rotation", "args": {{"side": ".L", "plantarflexion_deg": 20, "toe_curl_deg": 33}}}},
  {{"method": "solve_body_tilt", "args": {{"target_head_hip_delta_z": 0}}}},
  {{"method": "solve_pole_targets", "args": {{"orientation": "prone"}}}},
  {{"method": "solve_arm_ik", "args": {{"side": ".L", "hand_world_target": [0.22, 1.38, 0.0]}}}},
  {{"method": "solve_hand_floor", "args": {{"side": ".L"}}}},
  {{"method": "solve_leg_floor", "args": {{"side": ".L"}}}},
  {{"method": "mirror_lr", "args": {{}}}}
]
"""

RETRY_CONTEXT_TEMPLATE = """
## Previous Attempt Failed

The previous pose attempt did not pass verification. Here is what went wrong:

### Verification Result
- Passed: {passed}
- Score: {score}/100
- Hard failures: {hard_fails_count}

### Failed Checks
{failed_checks}

### Fix Hints
{fix_hints}

### Previous Measurements
{measurements}

Please generate a corrected call sequence addressing these issues.
Focus on the fix hints — they tell you exactly which solver to call.
"""


# ═══════════════════════════════════════════════════════════════
# Poser Agent
# ═══════════════════════════════════════════════════════════════

@dataclass
class PoserConfig:
    """Configuration for the Poser agent."""
    model: str = "claude-sonnet-4-20250514"
    max_tokens: int = 2000
    temperature: float = 0.0  # deterministic output
    api_base_url: str = "https://api.anthropic.com"
    api_version: str = "2023-06-01"


class PoserAgent:
    """
    Sonnet-powered pose generation agent.
    
    Generates ordered rig library call sequences from Exercise Spec phases.
    Does NOT call bpy or write math — only calls EcorcheRig methods.
    
    Args:
        api_key: Anthropic API key.
        config: PoserConfig with model settings.
        extra_context: Additional context (skill files, etc.) to include.
    """

    def __init__(
        self,
        api_key: str,
        config: Optional[PoserConfig] = None,
        extra_context: str = "",
    ):
        self.api_key = api_key
        self.config = config or PoserConfig()
        self.extra_context = extra_context
        self._client = None

    @property
    def client(self):
        """Lazy-init Anthropic client."""
        if self._client is None:
            try:
                import anthropic
                self._client = anthropic.Anthropic(api_key=self.api_key)
            except ImportError:
                raise ImportError(
                    "anthropic package required. Install with: pip install anthropic"
                )
        return self._client

    def generate_pose(
        self,
        spec_phase: dict,
        spec: dict,
        previous_result: Optional[dict] = None,
    ) -> tuple[list[tuple[str, dict]], int]:
        """
        Generate rig library calls for a pose phase.
        
        Args:
            spec_phase: Phase constraints from Exercise Spec.
                        e.g. {"name": "top", "constraints": {...}, ...}
            spec: Full Exercise Spec for global context.
            previous_result: Previous VerifyResult dict if retry.
            
        Returns:
            (calls, tokens_used)
            calls: [(method_name, kwargs_dict), ...]
            tokens_used: total input + output tokens
        """
        # Build messages
        system = self._build_system_prompt()
        user_msg = self._build_user_message(spec_phase, spec, previous_result)

        logger.info(
            f"Generating pose for phase '{spec_phase.get('name', '?')}' "
            f"(retry={previous_result is not None})"
        )

        # Call Sonnet API
        response = self.client.messages.create(
            model=self.config.model,
            max_tokens=self.config.max_tokens,
            temperature=self.config.temperature,
            system=system,
            messages=[{"role": "user", "content": user_msg}],
        )

        # Extract tokens
        tokens_used = (
            response.usage.input_tokens + response.usage.output_tokens
        )

        # Parse response into call list
        raw_text = response.content[0].text
        calls = self._parse_calls(raw_text)

        logger.info(f"Generated {len(calls)} rig calls ({tokens_used} tokens)")

        return calls, tokens_used

    # ─── Prompt building ──────────────────────────────────────

    def _build_system_prompt(self) -> str:
        """Build the system prompt with rig API reference."""
        prompt = SYSTEM_PROMPT_TEMPLATE.format(rig_api=RIG_API_REFERENCE)
        if self.extra_context:
            prompt += f"\n\n## Additional Context\n{self.extra_context}"
        return prompt

    def _build_user_message(
        self,
        spec_phase: dict,
        spec: dict,
        previous_result: Optional[dict],
    ) -> str:
        """Build the user message with spec + optional retry context."""
        parts = []

        # Exercise context
        exercise = spec.get("exercise", "unknown")
        variant = spec.get("variant", "")
        orientation = (
            spec.get("part1_biomechanics", spec)
            .get("base_orientation", "unknown")
            if isinstance(spec.get("part1_biomechanics", spec), dict)
            else "unknown"
        )

        parts.append(f"## Exercise: {exercise} ({variant})")
        parts.append(f"Base orientation: {orientation}")
        parts.append("")

        # Phase spec
        parts.append("## Phase to Pose")
        parts.append(f"```json\n{json.dumps(spec_phase, indent=2)}\n```")
        parts.append("")

        # Equipment info if present
        equipment = spec.get("part2_equipment", {})
        if equipment:
            parts.append("## Equipment")
            parts.append(f"```json\n{json.dumps(equipment, indent=2)}\n```")
            parts.append("")

        # Retry context
        if previous_result:
            parts.append(self._build_retry_context(previous_result))

        return "\n".join(parts)

    def _build_retry_context(self, result: dict) -> str:
        """Build retry context from previous VerifyResult."""
        # Format failed checks
        hard_fails = result.get("hard_fails", [])
        soft_fails = result.get("soft_fails", [])

        failed_lines = []
        for check in hard_fails:
            failed_lines.append(
                f"  [HARD] {check.get('name', '?')}: "
                f"value={check.get('value', '?')}, "
                f"target={check.get('target', '?')} "
                f"(tol={check.get('tolerance', '?')})"
            )
        for check in soft_fails:
            failed_lines.append(
                f"  [SOFT] {check.get('name', '?')}: "
                f"value={check.get('value', '?')}, "
                f"target={check.get('target', '?')} "
                f"(tol={check.get('tolerance', '?')})"
            )

        # Format fix hints
        fix_lines = []
        for check in hard_fails + soft_fails:
            hint = check.get("fix_hint", "")
            if hint:
                fix_lines.append(f"  - {check.get('name', '?')}: {hint}")

        # Format measurements
        measurements = result.get("measurements", {})
        meas_lines = []
        for key, val in measurements.items():
            if isinstance(val, float):
                meas_lines.append(f"  {key}: {val:.4f}")
            else:
                meas_lines.append(f"  {key}: {val}")

        return RETRY_CONTEXT_TEMPLATE.format(
            passed=result.get("passed", False),
            score=result.get("score", 0),
            hard_fails_count=len(hard_fails),
            failed_checks="\n".join(failed_lines) or "  (none)",
            fix_hints="\n".join(fix_lines) or "  (none)",
            measurements="\n".join(meas_lines) or "  (not available)",
        )

    # ─── Response parsing ─────────────────────────────────────

    def _parse_calls(self, raw_text: str) -> list[tuple[str, dict]]:
        """
        Parse Sonnet's JSON response into a list of (method, kwargs) tuples.
        
        Handles common LLM quirks:
        - Markdown code fences around JSON
        - Trailing commas
        - Extra text before/after JSON
        """
        # Strip markdown fences
        text = raw_text.strip()
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
        text = text.strip()

        # Find JSON array
        start = text.find('[')
        end = text.rfind(']')
        if start == -1 or end == -1:
            logger.error(f"No JSON array in Sonnet response: {text[:200]}")
            raise ValueError(f"Poser response is not a JSON array: {text[:200]}")

        json_str = text[start:end + 1]

        # Remove trailing commas (common LLM mistake)
        json_str = re.sub(r',\s*([}\]])', r'\1', json_str)

        try:
            raw_calls = json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.error(f"JSON parse error: {e}\nRaw: {json_str[:300]}")
            raise ValueError(f"Invalid JSON from Poser: {e}")

        if not isinstance(raw_calls, list):
            raise ValueError(f"Poser response is not a list: {type(raw_calls)}")

        # Convert to (method, kwargs) tuples
        calls = []
        for i, call in enumerate(raw_calls):
            if not isinstance(call, dict):
                logger.warning(f"Skipping non-dict call at index {i}: {call}")
                continue

            method = call.get("method", "")
            args = call.get("args", {})

            if not method:
                logger.warning(f"Skipping call with no method at index {i}")
                continue

            # Validate method name (only allow known methods)
            if not self._is_valid_method(method):
                logger.warning(f"Unknown method '{method}' at index {i}, skipping")
                continue

            # Ensure args is a dict
            if not isinstance(args, dict):
                args = {}

            calls.append((method, args))

        if not calls:
            raise ValueError("Poser generated zero valid rig calls")

        return calls

    @staticmethod
    def _is_valid_method(method: str) -> bool:
        """Check if method name is a known EcorcheRig method."""
        VALID_METHODS = {
            "reset_pose",
            "set_orientation",
            "set_hand_rotation",
            "set_foot_rotation",
            "solve_arm_ik",
            "solve_hand_floor",
            "solve_leg_floor",
            "solve_body_tilt",
            "solve_pole_targets",
            "mirror_lr",
            "snapshot",
            "measure_all",
            "keyframe_bone",
            "keyframe_all_controls",
        }
        return method in VALID_METHODS


# ═══════════════════════════════════════════════════════════════
# Manual Poser — for Phase 2 testing without API calls
# ═══════════════════════════════════════════════════════════════

class ManualPoser(PoserAgent):
    """
    A PoserAgent that uses predefined call sequences instead of LLM.
    
    For Phase 2 end-to-end testing when you want to validate the pipeline
    without making API calls. You provide the calls directly.
    
    Usage:
        calls = [
            ("set_orientation", {"orientation": "prone"}),
            ("set_hand_rotation", {"side": ".L", "pronation_deg": 87, ...}),
            ...
        ]
        poser = ManualPoser(calls)
        result_calls, tokens = poser.generate_pose(spec_phase, spec)
        # result_calls == calls, tokens == 0
    """

    def __init__(self, calls: list[tuple[str, dict]]):
        self._manual_calls = calls
        # Don't need API key
        self.api_key = ""
        self.config = PoserConfig()
        self.extra_context = ""
        self._client = None

    def generate_pose(
        self,
        spec_phase: dict,
        spec: dict,
        previous_result: Optional[dict] = None,
    ) -> tuple[list[tuple[str, dict]], int]:
        """Return predefined calls. tokens_used = 0."""
        logger.info(f"ManualPoser: returning {len(self._manual_calls)} predefined calls")
        return list(self._manual_calls), 0


# ═══════════════════════════════════════════════════════════════
# Preset call sequences for common exercises (Phase 2 testing)
# ═══════════════════════════════════════════════════════════════

PUSH_UP_TOP_CALLS = [
    ("reset_pose", {}),
    ("set_orientation", {"orientation": "prone"}),
    ("set_hand_rotation", {
        "side": ".L", "pronation_deg": 87,
        "flexion_deg": 5, "curl_deg": 14,
    }),
    ("set_foot_rotation", {
        "side": ".L", "plantarflexion_deg": 20,
        "toe_curl_deg": 33,
    }),
    ("solve_body_tilt", {"target_head_hip_delta_z": 0}),
    ("solve_pole_targets", {"orientation": "prone"}),
    ("solve_arm_ik", {
        "side": ".L",
        "hand_world_target": [0.22, 1.38, 0.0],
    }),
    ("solve_hand_floor", {"side": ".L"}),
    ("solve_leg_floor", {"side": ".L"}),
    ("mirror_lr", {}),
]

PUSH_UP_BOTTOM_CALLS = [
    ("reset_pose", {}),
    ("set_orientation", {"orientation": "prone"}),
    ("set_hand_rotation", {
        "side": ".L", "pronation_deg": 87,
        "flexion_deg": 5, "curl_deg": 14,
    }),
    ("set_foot_rotation", {
        "side": ".L", "plantarflexion_deg": 30,
        "toe_curl_deg": 33,
    }),
    ("solve_body_tilt", {"target_head_hip_delta_z": 0}),
    ("solve_pole_targets", {"orientation": "prone"}),
    ("solve_arm_ik", {
        "side": ".L",
        "hand_world_target": [0.22, 1.38, 0.13],
    }),
    ("solve_hand_floor", {"side": ".L"}),
    ("solve_leg_floor", {"side": ".L"}),
    ("mirror_lr", {}),
]


def create_manual_poser_pushup(phase: str = "top") -> ManualPoser:
    """Quick factory for push-up testing."""
    calls = PUSH_UP_TOP_CALLS if phase == "top" else PUSH_UP_BOTTOM_CALLS
    return ManualPoser(calls)
