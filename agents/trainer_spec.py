"""
Trainer Spec Writer — Phase 3.1
================================
Opus vision agent that writes Exercise Specifications.
This is the "brain" that defines what correct form looks like.

The spec serves dual purpose:
1. Blueprint for animation generation (poses, constraints, timing)
2. Rubric for technique assessment (future video analysis)

Input:  Exercise name + variant + scene renders + muscle table
Output: Full Exercise Specification JSON (biomechanics, equipment, animation, muscles)

Usage:
    from agents.trainer_spec import TrainerSpecWriter
    writer = TrainerSpecWriter(api_key="sk-...")
    spec, tokens = writer.write_spec("push_up", "standard")
"""

import base64
import json
import logging
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger("trainer_spec")


# ═══════════════════════════════════════════════════════════════
# Muscle table (24 muscles — MUST match Blender mesh names exactly)
# ═══════════════════════════════════════════════════════════════

MUSCLE_TABLE = [
    {"en": "Sternocleidomastoid", "ru": "Грудино-ключично-сосцевидная"},
    {"en": "Pectoralis Major (Mid/Low)", "ru": "Середина и низ груди"},
    {"en": "Upper Chest (Clavicular)", "ru": "Верх груди"},
    {"en": "Trapezius (Upper)", "ru": "Трапеция, верх"},
    {"en": "Teres muscle", "ru": "круглые мышцы спины"},
    {"en": "Latissimus Dorsi", "ru": "Широчайшие / Крылья"},
    {"en": "Erector Spinae", "ru": "Поясница / Разгибатели"},
    {"en": "Rectus Abdominis", "ru": "Прямая мышца / Кубики"},
    {"en": "Obliques", "ru": "Косые мышцы"},
    {"en": "Serratus Anterior", "ru": "Зубчатые / Мышцы боксера"},
    {"en": "Middle Deltoid", "ru": "Средняя дельта"},
    {"en": "Front Deltoid", "ru": "Передняя дельта"},
    {"en": "Rear Deltoid", "ru": "Задняя дельта"},
    {"en": "Biceps Brachii", "ru": "Бицепс"},
    {"en": "Triceps Brachii", "ru": "Трицепс"},
    {"en": "Forearms", "ru": "Предплечья"},
    {"en": "Gluteus Maximus", "ru": "Большая ягодичная"},
    {"en": "Gluteus Medius", "ru": "Средняя ягодичная / Верх бока"},
    {"en": "Quadriceps", "ru": "Квадрицепс / Перед бедра"},
    {"en": "Hamstrings", "ru": "Бицепс бедра / Зад бедра"},
    {"en": "Adductors", "ru": "Приводящие / Внутр. бедра"},
    {"en": "Calves", "ru": "Икры"},
    {"en": "Tibialis Anterior", "ru": "Передняя большеберцовая"},
]

MUSCLE_NAMES_EN = [m["en"] for m in MUSCLE_TABLE]
MUSCLE_TABLE_STR = "\n".join(
    f"- {m['en']} ({m['ru']})" for m in MUSCLE_TABLE
)


# ═══════════════════════════════════════════════════════════════
# System prompt
# ═══════════════════════════════════════════════════════════════

SYSTEM_PROMPT = f"""You are a professional fitness trainer and biomechanics expert writing a technical specification for an exercise animation system.

Your task: Given an exercise name, variant, and optional scene images, produce a complete Exercise Specification in JSON format.

## Output Format

Respond with ONLY valid JSON (no markdown, no explanation). The JSON must have this exact structure:

{{
  "exercise": "exercise_name",
  "variant": "variant_name",

  "description": {{
    "ru": "Описание на русском (2-3 предложения)",
    "en": "Description in English (2-3 sentences)"
  }},

  "part1_biomechanics": {{
    "base_orientation": "prone|supine|standing|seated",
    "phases": [
      {{
        "name": "phase_name",
        "constraints": {{
          "arm_angle": {{"target": 170, "tolerance": 10}},
          "body_tilt": {{"target": 0, "tolerance": 5}}
        }},
        "common_errors_to_reject": ["error1", "error2"],
        "visual_cues_2d": {{
          "side_view": ["cue1", "cue2"],
          "front_view": ["cue1"]
        }}
      }}
    ],
    "scoring_rubric": {{
      "90+": "Professional form",
      "70-89": "Good, minor issues",
      "50-69": "Functional but visible errors",
      "<50": "Reject"
    }},
    "diagnostic_cameras": ["side", "front"]
  }},

  "part2_equipment": {{
  }},

  "part3_animation": {{
    "total_frames": 120,
    "fps": 24,
    "tempo": "2s down, 1s pause, 2s up",
    "phases": [
      {{"name": "top", "start_frame": 1, "end_frame": 1}},
      {{"name": "down", "start_frame": 2, "end_frame": 48}},
      {{"name": "pause", "start_frame": 49, "end_frame": 72}},
      {{"name": "up", "start_frame": 73, "end_frame": 120}}
    ],
    "per_frame_constraints": ["constraint1", "constraint2"]
  }},

  "muscles": {{
    "agonists": [
      {{
        "name": "Exact English Name From Table",
        "name_ru": "Точное русское имя из таблицы",
        "role": "primary|secondary",
        "peak_frame": 48,
        "peak_phase": "description of when peak occurs"
      }}
    ],
    "antagonists": [...],
    "stabilizers": [...]
  }}
}}

## Critical Rules

1. **Muscle names** must be EXACTLY from this table (no modifications):
{MUSCLE_TABLE_STR}

2. **peak_frame** must be a concrete frame number from part3_animation, NOT a description.
   - Eccentric phase (lowering): agonist peak at bottom (max stretch)
   - Concentric phase (lifting): depends on muscle — chest peaks early, triceps peaks at lockout
   - Stabilizers: peak at point of maximum instability (usually bottom)
   - Antagonists: peak at maximum eccentric control (usually bottom)

3. **Phases**: minimum 2 key poses (e.g. "top" and "bottom"). Include constraints with numeric targets and tolerances.

4. **base_orientation**: must be one of: prone, supine, standing, seated

5. **part2_equipment**: leave empty {{}} for bodyweight exercises. For equipment exercises, specify grip_points, grip_type, constraints.

6. **Animation timing**: calculate frame numbers from tempo at given fps.
   Example: "2s down, 1s pause, 2s up" at 24fps = 48 + 24 + 48 = 120 total frames.

7. **Constraints** must have numeric "target" and "tolerance" where applicable.
"""


# ═══════════════════════════════════════════════════════════════
# Trainer Spec Writer
# ═══════════════════════════════════════════════════════════════

class TrainerSpecWriter:
    """
    Opus-powered Exercise Specification writer.
    
    Args:
        api_key: Anthropic API key.
        model: Model to use (default: Opus).
        max_tokens: Max output tokens.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "claude-opus-4-20250514",
        max_tokens: int = 4096,
    ):
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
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

    def write_spec(
        self,
        exercise: str,
        variant: str,
        scene_info: dict = None,
        render_paths: list[str] = None,
        skill_context: str = "",
    ) -> tuple[dict, int]:
        """
        Generate Exercise Specification.
        
        Args:
            exercise: Exercise name (e.g. "push_up").
            variant: Variant (e.g. "standard").
            scene_info: Scene geometry from BlenderBridge.check_scene().
            render_paths: Paths to 4 scene render JPEGs (optional).
            skill_context: Additional skill file content for context.
            
        Returns:
            (full_metadata_dict, tokens_used)
            
        The returned dict contains:
            - "spec": the Exercise Specification
            - "description": RU/EN descriptions
            - "muscles": muscle engagement map
            - "exercise", "variant", etc.
        """
        # Build user message content
        content = self._build_user_content(
            exercise, variant, scene_info, render_paths, skill_context
        )

        logger.info(f"Writing spec for {exercise}/{variant} ({self.model})")

        response = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=0.0,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": content}],
        )

        tokens_used = response.usage.input_tokens + response.usage.output_tokens
        raw_text = response.content[0].text

        # Parse JSON response
        spec_data = self._parse_response(raw_text)

        # Validate muscle names
        self._validate_muscles(spec_data)

        logger.info(f"Spec written: {tokens_used} tokens, "
                     f"{len(spec_data.get('muscles', {}).get('agonists', []))} agonists")

        return spec_data, tokens_used

    # ─── Message building ─────────────────────────────────────

    def _build_user_content(
        self,
        exercise: str,
        variant: str,
        scene_info: dict,
        render_paths: list[str],
        skill_context: str,
    ) -> list:
        """Build multimodal user message content."""
        parts = []

        # Text prompt
        text = f"Write a complete Exercise Specification for:\n\n"
        text += f"Exercise: {exercise}\n"
        text += f"Variant: {variant}\n"

        if scene_info:
            text += f"\nScene info:\n```json\n{json.dumps(scene_info, indent=2)}\n```\n"

        if skill_context:
            text += f"\nAdditional context:\n{skill_context}\n"

        parts.append({"type": "text", "text": text})

        # Attach scene renders as images (if available)
        if render_paths:
            for path in render_paths:
                image_data = self._load_image_base64(path)
                if image_data:
                    parts.append({
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": image_data,
                        }
                    })

        return parts

    @staticmethod
    def _load_image_base64(path: str) -> Optional[str]:
        """Load image file as base64 string."""
        try:
            with open(path, "rb") as f:
                return base64.b64encode(f.read()).decode("utf-8")
        except (IOError, OSError) as e:
            logger.warning(f"Failed to load image {path}: {e}")
            return None

    # ─── Response parsing ─────────────────────────────────────

    def _parse_response(self, raw_text: str) -> dict:
        """Parse Opus JSON response with error recovery."""
        text = raw_text.strip()

        # Strip markdown fences
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
        text = text.strip()

        # Find JSON object
        start = text.find('{')
        end = text.rfind('}')
        if start == -1 or end == -1:
            raise ValueError(f"No JSON object in spec writer response: {text[:200]}")

        json_str = text[start:end + 1]

        # Remove trailing commas
        json_str = re.sub(r',\s*([}\]])', r'\1', json_str)

        try:
            return json.loads(json_str)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON from spec writer: {e}\nRaw: {json_str[:500]}")

    def _validate_muscles(self, spec_data: dict):
        """Warn if muscle names don't match the official table."""
        muscles = spec_data.get("muscles", {})
        all_entries = (
            muscles.get("agonists", []) +
            muscles.get("antagonists", []) +
            muscles.get("stabilizers", [])
        )

        for entry in all_entries:
            name = entry.get("name", "")
            if name and name not in MUSCLE_NAMES_EN:
                logger.warning(
                    f"Muscle name '{name}' not in official table. "
                    f"Closest match may be needed."
                )
                # Try to find closest match
                for official in MUSCLE_NAMES_EN:
                    if official.lower() in name.lower() or name.lower() in official.lower():
                        logger.warning(f"  Did you mean: '{official}'?")
                        break
