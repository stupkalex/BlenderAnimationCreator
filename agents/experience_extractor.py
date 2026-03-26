"""
Experience Extractor — Phase 4.1: Learning Cycle.

Post-production agent that:
  1. Receives the full log of an AnimationJob (all iterations, errors, fixes, reviews)
  2. Calls Opus to analyze what went wrong → how it was fixed → what principle follows
  3. Classifies each principle into T1 (rig-general) / T2 (category-pattern) / T3 (exercise-specific)
  4. Writes principles to the appropriate skill files via TierManager

This runs AFTER a successful FBX export and spec caching, as the final step
in the production cycle (see Architecture v3 → Section 3: Post-cycle).

Dependencies:
  - anthropic SDK
  - tier_manager.py (TierManager, Principle)
  - orchestrator.py types (AnimationJob, JobStatus) — import only for type hints

Usage:
    extractor = ExperienceExtractor(
        anthropic_client=client,
        tier_manager=tier_manager,
    )
    results = extractor.extract(job)
    # results = ExtractorResult with list of principles added/updated/rejected
"""

from __future__ import annotations

import json
import re
import logging
from dataclasses import dataclass, field, asdict
from typing import Optional, Any

# Local imports — keep them lazy so this module can be imported outside Blender
try:
    from tier_manager import TierManager, Principle
except ImportError:
    TierManager = None
    Principle = None

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EXTRACTOR_MODEL = "claude-opus-4-20250514"   # Opus for expert-level analysis
CLASSIFIER_MODEL = "claude-sonnet-4-20250514"  # Sonnet for classification (cheaper)

MAX_LOG_TOKENS = 8000   # truncate job log if too long
MAX_PRINCIPLES = 10     # don't extract more than this per run

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ExtractedPrinciple:
    """Raw principle as extracted by Opus, before tier classification."""
    id: str
    text: str
    error_description: str     # what went wrong
    fix_description: str       # how it was fixed
    suggested_tier: str        # Opus's suggestion: "tier1" | "tier2" | "tier3"
    suggested_category: Optional[str] = None  # for tier2
    confidence: float = 1.0
    source_iteration: Optional[str] = None  # e.g. "pose_top_num_3"


@dataclass
class ExtractorResult:
    """Result of the full extraction cycle."""
    exercise: str
    variant: str
    category: str
    principles_extracted: int = 0
    principles_added: int = 0
    principles_updated: int = 0
    principles_rejected: int = 0
    promotions: list = field(default_factory=list)
    details: list[dict] = field(default_factory=list)
    tokens_used: int = 0
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Log Formatter
# ---------------------------------------------------------------------------

class JobLogFormatter:
    """
    Formats an AnimationJob's history into a structured text log
    suitable for Opus analysis.
    """

    @staticmethod
    def format(job: Any) -> str:
        """
        Format job data into a readable log.

        Expects job to have attributes:
          - exercise, variant
          - status (current)
          - num_iterations: dict[str, int]
          - reviews: list[Review]
          - poses: dict[str, PoseData]
          - event_log: list[dict] (if available)
        """
        sections = []

        # Header
        sections.append(f"# Production Log: {job.exercise} ({job.variant})")
        sections.append(f"Status: {job.status}")
        sections.append(f"Iterations: {json.dumps(getattr(job, 'num_iterations', {}), indent=2)}")
        sections.append(f"Tokens used: {getattr(job, 'tokens_used', 'N/A')}")

        # Iteration history (from event_log if available)
        event_log = getattr(job, "event_log", [])
        if event_log:
            sections.append("\n## Event Log")
            for i, event in enumerate(event_log):
                ts = event.get("timestamp", "")
                stage = event.get("stage", "")
                etype = event.get("type", "")
                msg = event.get("message", "")
                data = event.get("data", {})

                entry = f"[{i+1}] {ts} | {stage} | {etype}: {msg}"
                if data:
                    # Include relevant data but truncate large snapshots
                    data_str = json.dumps(data, indent=2)
                    if len(data_str) > 500:
                        data_str = data_str[:500] + "... (truncated)"
                    entry += f"\n    Data: {data_str}"
                sections.append(entry)

        # Verification results
        poses = getattr(job, "poses", {})
        if poses:
            sections.append("\n## Pose Verification Results")
            for pose_name, pose_data in poses.items():
                verify_result = getattr(pose_data, "verify_result", None)
                if verify_result:
                    sections.append(f"\n### {pose_name}")
                    sections.append(f"Score: {getattr(verify_result, 'score', 'N/A')}")
                    sections.append(f"Passed: {getattr(verify_result, 'passed', 'N/A')}")
                    hard_fails = getattr(verify_result, "hard_fails", [])
                    if hard_fails:
                        sections.append("Hard fails:")
                        for hf in hard_fails:
                            sections.append(f"  - {getattr(hf, 'name', '?')}: "
                                            f"value={getattr(hf, 'value', '?')}, "
                                            f"target={getattr(hf, 'target', '?')}, "
                                            f"fix={getattr(hf, 'fix_hint', '?')}")
                    soft_fails = getattr(verify_result, "soft_fails", [])
                    if soft_fails:
                        sections.append("Soft fails:")
                        for sf_item in soft_fails:
                            sections.append(f"  - {getattr(sf_item, 'name', '?')}: "
                                            f"value={getattr(sf_item, 'value', '?')}, "
                                            f"target={getattr(sf_item, 'target', '?')}")

        # Reviews
        reviews = getattr(job, "reviews", [])
        if reviews:
            sections.append("\n## Trainer Reviews")
            for i, review in enumerate(reviews):
                sections.append(f"\n### Review {i+1}")
                review_data = review if isinstance(review, dict) else getattr(review, "__dict__", {})
                sections.append(f"Overall: {review_data.get('overall', 'N/A')}")
                sections.append(f"Score: {review_data.get('score', 'N/A')}")
                issues = review_data.get("issues", [])
                if issues:
                    sections.append("Issues:")
                    for issue in issues:
                        if isinstance(issue, dict):
                            sections.append(
                                f"  - [{issue.get('severity', '?')}/{issue.get('confidence', '?')}] "
                                f"{issue.get('category', '?')}: {issue.get('description', '?')} "
                                f"→ Fix: {issue.get('fix', '?')}"
                            )
                approved = review_data.get("approved", [])
                if approved:
                    sections.append(f"Approved: {', '.join(approved)}")

        # Animation verification
        anim_result = getattr(job, "anim_verify_result", None)
        if anim_result:
            sections.append("\n## Animation Verification")
            sections.append(f"Passed: {getattr(anim_result, 'passed', 'N/A')}")
            sections.append(f"Worst frame: {getattr(anim_result, 'worst_frame', 'N/A')}")
            sections.append(f"Worst score: {getattr(anim_result, 'worst_score', 'N/A')}")
            sections.append(f"Max hand drift: {getattr(anim_result, 'max_hand_drift', 'N/A')}")
            sections.append(f"Max foot drift: {getattr(anim_result, 'max_foot_drift', 'N/A')}")

        full_log = "\n".join(sections)

        # Truncate if too long
        if len(full_log) > MAX_LOG_TOKENS * 4:
            half = (MAX_LOG_TOKENS * 4) // 2
            full_log = full_log[:half] + "\n\n... (log truncated) ...\n\n" + full_log[-half:]

        return full_log


# ---------------------------------------------------------------------------
# Experience Extractor
# ---------------------------------------------------------------------------

EXTRACTION_SYSTEM_PROMPT = """You are an expert analyzing production logs from a Blender animation pipeline.
The pipeline animates exercise movements on the Armature_Ecorche rig using IK solvers, binary search floor contact, and verification loops.

Your task: analyze the error log and extract PRINCIPLES — not numbers, not specific fixes, but general rules that would prevent similar errors in future exercises.

RULES FOR PRINCIPLES:
1. Each principle must be a GENERAL RULE or PATTERN, not a specific number or coordinate.
   BAD: "Hand_Carpal.Z = 87° for push-up"
   GOOD: "For prone hand-on-floor: full pronation, Z near constraint limit"

2. Each principle must follow from a specific error → fix cycle in the log.

3. Classify each principle:
   - tier1 (rig-general): True for ANY exercise on this rig. E.g., "Bone head ≠ floor contact point"
   - tier2 (category-pattern): True for all exercises in this ORIENTATION. E.g., "In prone: leg binary search uses loc.Z, not loc.Y"
   - tier3 (exercise-specific): True ONLY for this exercise. E.g., "Push-up top: needs slight finger curl for natural look"

4. For tier2: specify the category (prone/supine/standing/seated/hanging)

5. Give each principle a unique snake_case ID that describes the rule.

6. If no errors occurred (clean pass), extract 0 principles — don't invent problems.

Respond in JSON format:
```json
{
  "analysis_summary": "Brief summary of what happened in this production cycle",
  "error_count": 3,
  "clean_passes": ["pose_top_numerical", "animation"],
  "principles": [
    {
      "id": "unique_snake_case_id",
      "text": "The general principle/rule",
      "error_description": "What went wrong",
      "fix_description": "How it was fixed",
      "suggested_tier": "tier1|tier2|tier3",
      "suggested_category": "prone|supine|standing|seated|null",
      "confidence": 0.9
    }
  ]
}
```

If there are no meaningful principles to extract, return:
```json
{
  "analysis_summary": "Clean production cycle with no novel errors",
  "error_count": 0,
  "clean_passes": ["all"],
  "principles": []
}
```"""


TIER_CLASSIFICATION_PROMPT = """You are classifying a principle extracted from a Blender animation production cycle.

PRINCIPLE:
{principle_text}

CONTEXT:
- Error: {error_description}
- Fix: {fix_description}
- Suggested tier: {suggested_tier}
- Exercise: {exercise} ({variant})
- Category: {category}

EXISTING PRINCIPLES (to avoid duplicates):
{existing_principles}

CLASSIFICATION RULES:
1. Does this principle apply to ANY exercise on this rig? → tier1
2. Does it apply to all exercises in the {category} orientation? → tier2  
3. Does it apply ONLY to {exercise}? → tier3
4. Is it a duplicate of an existing principle? → "duplicate" (include the existing ID)

Return JSON:
```json
{{
  "final_tier": "tier1|tier2|tier3",
  "category": "prone|supine|standing|seated|null",
  "is_duplicate": false,
  "duplicate_of": null,
  "reasoning": "Brief explanation"
}}
```"""


class ExperienceExtractor:
    """
    Analyzes completed AnimationJob logs and extracts principles
    for the skill file hierarchy.
    """

    def __init__(
        self,
        anthropic_client,
        tier_manager: TierManager,
        extraction_model: str = EXTRACTOR_MODEL,
        classification_model: str = CLASSIFIER_MODEL,
    ):
        self.client = anthropic_client
        self.tier_manager = tier_manager
        self.extraction_model = extraction_model
        self.classification_model = classification_model
        self.tokens_used = 0

    def extract(self, job: Any, category: str = "") -> ExtractorResult:
        """
        Full extraction cycle:
          1. Format job log
          2. Call Opus to extract principles
          3. Classify each principle (confirm tier)
          4. Add to tier manager
          5. Check for promotions
          6. Save

        Args:
            job: AnimationJob instance (or any object with the expected attributes)
            category: exercise category (prone/supine/standing/seated)

        Returns:
            ExtractorResult with summary of actions taken.
        """
        exercise = getattr(job, "exercise", "unknown")
        variant = getattr(job, "variant", "standard")
        exercise_key = f"{exercise}_{variant}".replace("-", "_").replace(" ", "_").lower()

        result = ExtractorResult(
            exercise=exercise,
            variant=variant,
            category=category,
        )

        try:
            # Step 1: Format log
            log_text = JobLogFormatter.format(job)
            logger.info("Formatted job log: %d chars", len(log_text))

            # Step 2: Extract principles via Opus
            raw_principles = self._call_extractor(log_text, exercise, variant, category)
            result.principles_extracted = len(raw_principles)

            if not raw_principles:
                logger.info("No principles extracted — clean production cycle")
                return result

            # Step 3: Classify and add each principle
            for rp in raw_principles:
                detail = self._process_principle(rp, exercise, variant, category, exercise_key)
                result.details.append(detail)

                if detail["action"] == "added":
                    result.principles_added += 1
                elif detail["action"] == "updated":
                    result.principles_updated += 1
                else:
                    result.principles_rejected += 1

            # Step 4: Check for promotions
            promotions = self.tier_manager.check_promotions()
            result.promotions = promotions

            # Step 5: Save
            self.tier_manager.save_all()

            result.tokens_used = self.tokens_used
            logger.info(
                "Extraction complete: %d extracted, %d added, %d updated, %d rejected, %d promotions",
                result.principles_extracted, result.principles_added,
                result.principles_updated, result.principles_rejected, len(promotions),
            )

        except Exception as e:
            logger.error("Experience extraction failed: %s", e, exc_info=True)
            result.error = str(e)

        return result

    # ------------------------------------------------------------------
    # Internal: extraction
    # ------------------------------------------------------------------

    def _call_extractor(
        self, log_text: str, exercise: str, variant: str, category: str
    ) -> list[ExtractedPrinciple]:
        """Call Opus to analyze the log and extract principles."""
        user_message = (
            f"Exercise: {exercise} ({variant})\n"
            f"Category: {category}\n\n"
            f"PRODUCTION LOG:\n{log_text}"
        )

        try:
            response = self.client.messages.create(
                model=self.extraction_model,
                max_tokens=4000,
                system=EXTRACTION_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_message}],
            )
            self.tokens_used += response.usage.input_tokens + response.usage.output_tokens

            raw_text = response.content[0].text.strip()
            data = self._parse_json_response(raw_text)

            if not data or "principles" not in data:
                logger.warning("Extractor returned no parseable data")
                return []

            principles = []
            for pd in data["principles"][:MAX_PRINCIPLES]:
                try:
                    principles.append(ExtractedPrinciple(
                        id=pd["id"],
                        text=pd["text"],
                        error_description=pd.get("error_description", ""),
                        fix_description=pd.get("fix_description", ""),
                        suggested_tier=pd.get("suggested_tier", "tier3"),
                        suggested_category=pd.get("suggested_category"),
                        confidence=pd.get("confidence", 0.8),
                    ))
                except (KeyError, TypeError) as e:
                    logger.warning("Skipping malformed principle: %s", e)

            summary = data.get("analysis_summary", "")
            logger.info("Extraction summary: %s (%d principles)", summary, len(principles))
            return principles

        except Exception as e:
            logger.error("Opus extraction call failed: %s", e)
            return []

    # ------------------------------------------------------------------
    # Internal: classification + storage
    # ------------------------------------------------------------------

    def _process_principle(
        self,
        rp: ExtractedPrinciple,
        exercise: str,
        variant: str,
        category: str,
        exercise_key: str,
    ) -> dict:
        """Classify a single principle and add it to the tier manager."""

        # Gather existing principles for dedup check
        existing_ctx = self._get_existing_principles_context()

        # Classify via Sonnet
        final_tier = rp.suggested_tier
        final_category = rp.suggested_category or category
        is_duplicate = False
        duplicate_of = None

        try:
            classification = self._call_classifier(
                rp, exercise, variant, category, existing_ctx
            )
            if classification:
                final_tier = classification.get("final_tier", rp.suggested_tier)
                final_category = classification.get("category") or category
                is_duplicate = classification.get("is_duplicate", False)
                duplicate_of = classification.get("duplicate_of")
        except Exception as e:
            logger.warning("Classification failed for '%s', using suggested tier: %s", rp.id, e)

        if is_duplicate and duplicate_of:
            logger.info("Principle '%s' is duplicate of '%s'", rp.id, duplicate_of)
            return {
                "principle_id": rp.id,
                "action": "rejected_duplicate",
                "duplicate_of": duplicate_of,
                "tier": final_tier,
            }

        # Build Principle object
        principle = Principle(
            id=rp.id,
            text=rp.text,
            tier=final_tier,
            category=final_category if final_tier in ("tier2", "tier3") else None,
            exercise=exercise_key if final_tier == "tier3" else None,
            source_exercises=[exercise_key],
            confidence=rp.confidence,
        )

        # Add to tier manager
        action = self.tier_manager.add_principle(principle)
        return {
            "principle_id": rp.id,
            "action": action,
            "tier": final_tier,
            "category": final_category,
            "text": rp.text,
        }

    def _call_classifier(
        self,
        rp: ExtractedPrinciple,
        exercise: str,
        variant: str,
        category: str,
        existing_ctx: str,
    ) -> Optional[dict]:
        """Call Sonnet to confirm/adjust tier classification."""
        prompt = TIER_CLASSIFICATION_PROMPT.format(
            principle_text=rp.text,
            error_description=rp.error_description,
            fix_description=rp.fix_description,
            suggested_tier=rp.suggested_tier,
            exercise=exercise,
            variant=variant,
            category=category,
            existing_principles=existing_ctx,
        )

        response = self.client.messages.create(
            model=self.classification_model,
            max_tokens=1000,
            messages=[{"role": "user", "content": prompt}],
        )
        self.tokens_used += response.usage.input_tokens + response.usage.output_tokens

        raw_text = response.content[0].text.strip()
        return self._parse_json_response(raw_text)

    def _get_existing_principles_context(self) -> str:
        """Build a summary of existing principles for dedup checking."""
        lines = []
        for sf in self.tier_manager.files.values():
            for p in sf.principles:
                lines.append(f"[{p.tier}] {p.id}: {p.text[:100]}")
        return "\n".join(lines) if lines else "(none yet)"

    # ------------------------------------------------------------------
    # JSON parsing helper
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_json_response(text: str) -> Optional[dict]:
        """Parse JSON from LLM response, handling markdown fences."""
        # Strip markdown code fences
        text = re.sub(r'^```(?:json)?\s*\n?', '', text, flags=re.MULTILINE)
        text = re.sub(r'\n?```\s*$', '', text, flags=re.MULTILINE)
        text = text.strip()

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Try to find JSON object in the text
            match = re.search(r'\{[\s\S]*\}', text)
            if match:
                try:
                    return json.loads(match.group())
                except json.JSONDecodeError:
                    pass
            logger.warning("Failed to parse JSON from response: %s...", text[:200])
            return None


# ---------------------------------------------------------------------------
# Convenience: standalone extraction from a job log file
# ---------------------------------------------------------------------------

def extract_from_log_file(
    log_path: str,
    skills_root: str,
    api_key: str,
    exercise: str,
    variant: str,
    category: str,
) -> ExtractorResult:
    """
    Convenience function to run extraction from a saved JSON job log.

    Args:
        log_path: path to JSON file containing serialized AnimationJob
        skills_root: path to skills/ directory
        api_key: Anthropic API key
        exercise, variant, category: job metadata
    """
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    tm = TierManager(skills_root, anthropic_client=client)
    tm.load_all()

    extractor = ExperienceExtractor(
        anthropic_client=client,
        tier_manager=tm,
    )

    # Load job log as a simple namespace
    with open(log_path, "r", encoding="utf-8") as f:
        job_data = json.load(f)

    class SimpleJob:
        pass

    job = SimpleJob()
    for k, v in job_data.items():
        setattr(job, k, v)

    return extractor.extract(job, category=category)


# ---------------------------------------------------------------------------
# Standalone test with mock data
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    print("Experience Extractor — Phase 4.1")
    print("=" * 50)
    print()
    print("This module requires an Anthropic API client to function.")
    print("It integrates with the Orchestrator's post-cycle flow.")
    print()
    print("Usage:")
    print("  from experience_extractor import ExperienceExtractor")
    print("  from tier_manager import TierManager")
    print()
    print("  tm = TierManager('/path/to/skills', anthropic_client=client)")
    print("  tm.load_all()")
    print("  extractor = ExperienceExtractor(client, tm)")
    print("  result = extractor.extract(completed_job, category='prone')")
    print()

    # Demonstrate JobLogFormatter with mock data
    class MockJob:
        exercise = "push_up"
        variant = "standard"
        status = "DONE"
        tokens_used = 45000
        num_iterations = {"pose_top_num": 3, "pose_top_vis": 1, "pose_bottom_num": 2, "anim": 1}
        event_log = [
            {"timestamp": "00:00", "stage": "POSING", "type": "error",
             "message": "hand_floor_L HARD FAIL: lowest_z=-0.045",
             "data": {"fix_hint": "rig.solve_hand_floor('.L')"}},
            {"timestamp": "00:02", "stage": "POSING", "type": "fix",
             "message": "Applied solve_hand_floor, lowest_z now 0.002"},
            {"timestamp": "00:15", "stage": "REVIEWING", "type": "review",
             "message": "Trainer: GOOD (score 88)", "data": {"approved": ["hand placement", "symmetry"]}},
        ]
        poses = {}
        reviews = [{"overall": "GOOD", "score": 88, "issues": [], "approved": ["hand placement", "symmetry"]}]

    log = JobLogFormatter.format(MockJob())
    print("Sample formatted log:")
    print("-" * 50)
    print(log)
