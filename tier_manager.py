"""
Tier Manager — manages the 3-tier skill file hierarchy.

Responsibilities:
  - Read / write / compress YAML skill files (T1 core, T2 category, T3 exercise)
  - Enforce token-budget guard rails per tier
  - Track principle provenance (source exercise, date, confidence)
  - Promote / demote principles between tiers
  - Periodic compression via Opus when approaching limits

File layout (relative to skills_root):
  skills/
  ├── tier1_core/
  │   ├── rig_architecture.yaml
  │   ├── solver_strategies.yaml
  │   ├── known_traps.yaml
  │   └── code_standards.yaml
  ├── tier2_categories/
  │   ├── prone.yaml
  │   ├── supine.yaml
  │   ├── standing.yaml
  │   └── seated.yaml
  └── tier3_exercises/
      ├── push_up_standard.yaml
      ├── bench_press_flat.yaml
      └── ...

Dependencies: pyyaml (standard), anthropic SDK (for compression calls)
"""

from __future__ import annotations

import os
import re
import json
import time
import logging
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Optional
from datetime import datetime, timezone

try:
    import yaml
except ImportError:
    yaml = None  # deferred — Blender may not have it

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TOKEN_LIMITS = {
    "tier1": 3000,
    "tier2": 2000,  # per category
    "tier3": 1000,  # per exercise
}

# Rough chars-per-token estimate for YAML content
CHARS_PER_TOKEN = 4

COMPRESS_THRESHOLD = 0.85  # trigger compression at 85 % capacity

TIER_DIRS = {
    "tier1": "tier1_core",
    "tier2": "tier2_categories",
    "tier3": "tier3_exercises",
}

VALID_CATEGORIES = {"prone", "supine", "standing", "seated", "hanging"}

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class Principle:
    """A single learned principle."""
    id: str                          # unique slug, e.g. "pole_target_jacobian"
    text: str                        # human-readable principle (NOT a number!)
    tier: str                        # "tier1" | "tier2" | "tier3"
    category: Optional[str] = None   # e.g. "prone" (required for tier2)
    exercise: Optional[str] = None   # e.g. "push_up_standard" (required for tier3)
    source_exercises: list = field(default_factory=list)  # exercises that confirmed this
    confidence: float = 1.0          # 0..1, increases with confirmations
    created: str = ""                # ISO timestamp
    updated: str = ""                # ISO timestamp

    def __post_init__(self):
        now = datetime.now(timezone.utc).isoformat()
        if not self.created:
            self.created = now
        if not self.updated:
            self.updated = now


@dataclass
class SkillFile:
    """In-memory representation of a tier YAML file."""
    path: Path
    tier: str
    name: str                         # filename stem
    principles: list[Principle] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    @property
    def estimated_tokens(self) -> int:
        """Rough token count of the serialized content."""
        text = self._serialize()
        return len(text) // CHARS_PER_TOKEN

    @property
    def token_limit(self) -> int:
        return TOKEN_LIMITS.get(self.tier, 1000)

    @property
    def utilization(self) -> float:
        limit = self.token_limit
        return self.estimated_tokens / limit if limit > 0 else 0.0

    def _serialize(self) -> str:
        data = {
            "metadata": {
                **self.metadata,
                "tier": self.tier,
                "name": self.name,
                "principle_count": len(self.principles),
                "estimated_tokens": self.estimated_tokens if self.principles else 0,
                "last_updated": datetime.now(timezone.utc).isoformat(),
            },
            "principles": [asdict(p) for p in self.principles],
        }
        if yaml:
            return yaml.dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False)
        return json.dumps(data, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Tier Manager
# ---------------------------------------------------------------------------

class TierManager:
    """
    Manages the 3-tier skill file hierarchy.

    Usage:
        tm = TierManager("/path/to/skills")
        tm.load_all()

        # Add a new principle
        p = Principle(id="foot_binary_search_z", text="...", tier="tier2", category="prone")
        tm.add_principle(p)

        # Promote if confirmed across 3+ exercises in same category
        tm.check_promotions()

        # Save
        tm.save_all()
    """

    def __init__(self, skills_root: str, anthropic_client=None, model: str = "claude-sonnet-4-20250514"):
        self.skills_root = Path(skills_root)
        self.client = anthropic_client  # for compression calls
        self.model = model
        self.files: dict[str, SkillFile] = {}  # keyed by relative path stem
        self._ensure_dirs()

    # ------------------------------------------------------------------
    # Directory management
    # ------------------------------------------------------------------

    def _ensure_dirs(self):
        for tier_dir in TIER_DIRS.values():
            (self.skills_root / tier_dir).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Load / Save
    # ------------------------------------------------------------------

    def load_all(self):
        """Load all YAML skill files from the hierarchy."""
        self.files.clear()
        for tier, dirname in TIER_DIRS.items():
            dirpath = self.skills_root / dirname
            if not dirpath.exists():
                continue
            for fpath in sorted(dirpath.glob("*.yaml")):
                sf = self._load_file(fpath, tier)
                self.files[sf.name] = sf
        logger.info("Loaded %d skill files", len(self.files))

    def _load_file(self, fpath: Path, tier: str) -> SkillFile:
        sf = SkillFile(path=fpath, tier=tier, name=fpath.stem)
        if not fpath.exists():
            return sf
        try:
            raw = fpath.read_text(encoding="utf-8")
            if yaml:
                data = yaml.safe_load(raw) or {}
            else:
                data = json.loads(raw)
        except Exception as e:
            logger.warning("Failed to parse %s: %s", fpath, e)
            return sf

        sf.metadata = data.get("metadata", {})
        for pdata in data.get("principles", []):
            try:
                p = Principle(**{k: v for k, v in pdata.items() if k in Principle.__dataclass_fields__})
                sf.principles.append(p)
            except Exception as e:
                logger.warning("Skipping malformed principle in %s: %s", fpath, e)
        return sf

    def save_all(self):
        """Write all modified skill files back to disk."""
        for sf in self.files.values():
            self._save_file(sf)

    def _save_file(self, sf: SkillFile):
        content = sf._serialize()
        sf.path.parent.mkdir(parents=True, exist_ok=True)
        sf.path.write_text(content, encoding="utf-8")
        logger.info("Saved %s (%d principles, ~%d tokens)",
                     sf.path.name, len(sf.principles), sf.estimated_tokens)

    # ------------------------------------------------------------------
    # Principle management
    # ------------------------------------------------------------------

    def add_principle(self, p: Principle) -> str:
        """
        Add a principle to the appropriate skill file.

        Returns:
            "added" | "updated" | "rejected_duplicate" | "rejected_limit"
        """
        # Validate tier
        self._validate_principle(p)

        # Determine target file
        sf = self._get_or_create_file(p)

        # Check for duplicate by id
        existing = next((x for x in sf.principles if x.id == p.id), None)
        if existing:
            # Update: merge source_exercises, bump confidence
            for ex in p.source_exercises:
                if ex not in existing.source_exercises:
                    existing.source_exercises.append(ex)
            existing.confidence = min(1.0, existing.confidence + 0.1)
            existing.updated = datetime.now(timezone.utc).isoformat()
            logger.info("Updated principle '%s' in %s (confidence=%.2f)",
                        p.id, sf.name, existing.confidence)
            return "updated"

        # Check token budget
        test_sf = SkillFile(path=sf.path, tier=sf.tier, name=sf.name,
                            principles=sf.principles + [p], metadata=sf.metadata)
        if test_sf.estimated_tokens > sf.token_limit:
            logger.warning("Principle '%s' would exceed token limit for %s (%d > %d)",
                           p.id, sf.name, test_sf.estimated_tokens, sf.token_limit)
            # Try compression first
            if self.client and sf.utilization >= COMPRESS_THRESHOLD:
                self._compress_file(sf)
                # Re-check after compression
                test_sf2 = SkillFile(path=sf.path, tier=sf.tier, name=sf.name,
                                     principles=sf.principles + [p], metadata=sf.metadata)
                if test_sf2.estimated_tokens > sf.token_limit:
                    return "rejected_limit"
            else:
                return "rejected_limit"

        sf.principles.append(p)
        logger.info("Added principle '%s' to %s", p.id, sf.name)
        return "added"

    def remove_principle(self, principle_id: str, file_name: str) -> bool:
        """Remove a principle by ID from a specific file."""
        sf = self.files.get(file_name)
        if not sf:
            return False
        before = len(sf.principles)
        sf.principles = [p for p in sf.principles if p.id != principle_id]
        removed = len(sf.principles) < before
        if removed:
            logger.info("Removed principle '%s' from %s", principle_id, file_name)
        return removed

    # ------------------------------------------------------------------
    # Promotion / demotion
    # ------------------------------------------------------------------

    def check_promotions(self) -> list[dict]:
        """
        Check if any principles should be promoted or demoted.

        Rules:
          - T3 → T2: if principle confirmed in 3+ exercises of same category
          - T2 → T1: if principle confirmed in ALL categories
          - T2 → T3: if principle disproven in another exercise of same category

        Returns list of actions taken.
        """
        actions = []

        # T3 → T2 promotion
        for sf in self._get_files_by_tier("tier3"):
            for p in list(sf.principles):
                if len(p.source_exercises) >= 3 and p.category:
                    # Check if all source exercises are in the same category
                    action = self._promote_t3_to_t2(p, sf)
                    if action:
                        actions.append(action)

        # T2 → T1 promotion
        for sf in self._get_files_by_tier("tier2"):
            for p in list(sf.principles):
                if self._confirmed_in_all_categories(p):
                    action = self._promote_t2_to_t1(p, sf)
                    if action:
                        actions.append(action)

        return actions

    def _promote_t3_to_t2(self, p: Principle, source_file: SkillFile) -> Optional[dict]:
        """Promote a T3 principle to T2."""
        if not p.category:
            return None

        new_p = Principle(
            id=p.id,
            text=p.text,
            tier="tier2",
            category=p.category,
            source_exercises=p.source_exercises.copy(),
            confidence=min(1.0, p.confidence + 0.2),
        )

        result = self.add_principle(new_p)
        if result in ("added", "updated"):
            source_file.principles = [x for x in source_file.principles if x.id != p.id]
            logger.info("Promoted '%s' from T3 to T2 (%s)", p.id, p.category)
            return {"action": "promote", "from": "tier3", "to": "tier2",
                    "principle_id": p.id, "category": p.category}
        return None

    def _promote_t2_to_t1(self, p: Principle, source_file: SkillFile) -> Optional[dict]:
        """Promote a T2 principle to T1."""
        new_p = Principle(
            id=p.id,
            text=p.text,
            tier="tier1",
            source_exercises=p.source_exercises.copy(),
            confidence=min(1.0, p.confidence + 0.3),
        )

        result = self.add_principle(new_p)
        if result in ("added", "updated"):
            source_file.principles = [x for x in source_file.principles if x.id != p.id]
            logger.info("Promoted '%s' from T2 to T1", p.id)
            return {"action": "promote", "from": "tier2", "to": "tier1",
                    "principle_id": p.id}
        return None

    def _confirmed_in_all_categories(self, p: Principle) -> bool:
        """Check if a principle has been confirmed across ALL active categories."""
        active_categories = set()
        for sf in self._get_files_by_tier("tier3"):
            # Infer category from exercise name (first part before underscore)
            # or from metadata
            cat = sf.metadata.get("category")
            if cat:
                active_categories.add(cat)
        if len(active_categories) < 2:
            return False  # need at least 2 categories to promote
        # Check if principle's source exercises span all active categories
        # This is a simplification — in practice the orchestrator tracks category per exercise
        return len(p.source_exercises) >= len(active_categories) * 2

    # ------------------------------------------------------------------
    # Compression
    # ------------------------------------------------------------------

    def _compress_file(self, sf: SkillFile):
        """
        Use Opus to compress a skill file that's approaching its token limit.
        Merges redundant principles, removes outdated ones, tightens wording.
        """
        if not self.client:
            logger.warning("No Anthropic client for compression of %s", sf.name)
            return

        content = sf._serialize()
        prompt = f"""You are maintaining a skill file for a Blender animation pipeline.
This file is at {sf.utilization:.0%} of its {sf.token_limit} token budget.

CURRENT CONTENT:
{content}

TASK:
1. Merge any redundant or overlapping principles into single, cleaner entries.
2. Remove principles that are subsumed by more general ones.
3. Tighten wording — every word must earn its place. No fluff.
4. Keep principle IDs stable where possible.
5. NEVER add concrete numbers (angles, coordinates) to T1/T2 files — those belong in T3.
6. Return ONLY the compressed YAML, nothing else.

TARGET: reduce to under {int(sf.token_limit * 0.7)} estimated tokens."""

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=4000,
                messages=[{"role": "user", "content": prompt}],
            )
            compressed_yaml = response.content[0].text.strip()
            # Strip markdown fences if present
            compressed_yaml = re.sub(r'^```(?:yaml)?\n?', '', compressed_yaml)
            compressed_yaml = re.sub(r'\n?```$', '', compressed_yaml)

            if yaml:
                data = yaml.safe_load(compressed_yaml)
            else:
                data = json.loads(compressed_yaml)

            if not data or "principles" not in data:
                logger.warning("Compression returned invalid data for %s", sf.name)
                return

            old_count = len(sf.principles)
            sf.principles.clear()
            for pdata in data.get("principles", []):
                try:
                    p = Principle(**{k: v for k, v in pdata.items()
                                     if k in Principle.__dataclass_fields__})
                    sf.principles.append(p)
                except Exception:
                    pass
            sf.metadata = data.get("metadata", sf.metadata)
            logger.info("Compressed %s: %d → %d principles, ~%d tokens",
                        sf.name, old_count, len(sf.principles), sf.estimated_tokens)

        except Exception as e:
            logger.error("Compression failed for %s: %s", sf.name, e)

    def compress_all_if_needed(self):
        """Check all files and compress those above threshold."""
        for sf in self.files.values():
            if sf.utilization >= COMPRESS_THRESHOLD:
                logger.info("Compressing %s (%.0f%% utilization)", sf.name, sf.utilization * 100)
                self._compress_file(sf)

    # ------------------------------------------------------------------
    # Querying
    # ------------------------------------------------------------------

    def get_context_for_exercise(self, exercise: str, category: str) -> str:
        """
        Build the loaded skill context for an agent working on a specific exercise.
        Returns: T1 core + T2 category + T3 exercise content (~3.5K tokens).
        """
        parts = []

        # T1: all core files
        for sf in self._get_files_by_tier("tier1"):
            if sf.principles:
                parts.append(f"# Tier 1: {sf.name}\n{sf._serialize()}")

        # T2: matching category
        for sf in self._get_files_by_tier("tier2"):
            if sf.name == category and sf.principles:
                parts.append(f"# Tier 2: {sf.name}\n{sf._serialize()}")

        # T3: matching exercise
        exercise_key = exercise.replace("-", "_").replace(" ", "_").lower()
        for sf in self._get_files_by_tier("tier3"):
            if sf.name == exercise_key and sf.principles:
                parts.append(f"# Tier 3: {sf.name}\n{sf._serialize()}")

        return "\n\n---\n\n".join(parts) if parts else "(No skill data available yet)"

    def get_stats(self) -> dict:
        """Return utilization stats for all tiers."""
        stats = {}
        for sf in self.files.values():
            stats[sf.name] = {
                "tier": sf.tier,
                "principles": len(sf.principles),
                "tokens": sf.estimated_tokens,
                "limit": sf.token_limit,
                "utilization": f"{sf.utilization:.0%}",
            }
        return stats

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _validate_principle(self, p: Principle):
        if p.tier not in ("tier1", "tier2", "tier3"):
            raise ValueError(f"Invalid tier: {p.tier}")
        if p.tier == "tier2" and not p.category:
            raise ValueError("Tier 2 principles require a category")
        if p.tier == "tier2" and p.category not in VALID_CATEGORIES:
            raise ValueError(f"Invalid category: {p.category}. Must be one of {VALID_CATEGORIES}")
        if p.tier == "tier3" and not p.exercise:
            raise ValueError("Tier 3 principles require an exercise name")

    def _get_or_create_file(self, p: Principle) -> SkillFile:
        """Get the target SkillFile for a principle, creating if needed."""
        if p.tier == "tier1":
            # All T1 principles go to known_traps.yaml (or a general file)
            name = "learned_principles"
        elif p.tier == "tier2":
            name = p.category
        else:
            name = p.exercise.replace("-", "_").replace(" ", "_").lower()

        if name not in self.files:
            tier_dir = TIER_DIRS[p.tier]
            fpath = self.skills_root / tier_dir / f"{name}.yaml"
            sf = SkillFile(path=fpath, tier=p.tier, name=name)
            if p.tier == "tier2":
                sf.metadata["category"] = p.category
            elif p.tier == "tier3":
                sf.metadata["exercise"] = p.exercise
            self.files[name] = sf

        return self.files[name]

    def _get_files_by_tier(self, tier: str) -> list[SkillFile]:
        return [sf for sf in self.files.values() if sf.tier == tier]


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        tm = TierManager(tmp)
        tm.load_all()

        # Add some test principles
        p1 = Principle(
            id="floor_contact_scan_all",
            text="Floor contact = lowest bone point across ALL child bones (head AND tail), "
                 "not just bone.head. CON_Fingers_Bend.tail is the true hand contact.",
            tier="tier1",
            source_exercises=["push_up_standard"],
        )
        r1 = tm.add_principle(p1)
        print(f"Add T1 principle: {r1}")

        p2 = Principle(
            id="prone_leg_search_z",
            text="In prone orientation, binary search for leg floor contact uses CON_Leg_IK.loc.Z, "
                 "NOT loc.Y. loc.Y actually increases foot height in prone.",
            tier="tier2",
            category="prone",
            source_exercises=["push_up_standard"],
        )
        r2 = tm.add_principle(p2)
        print(f"Add T2 principle: {r2}")

        p3 = Principle(
            id="pushup_hand_carpal_z_pronation",
            text="Full pronation near constraint limit for palm-flat-on-floor.",
            tier="tier3",
            exercise="push_up_standard",
            category="prone",
            source_exercises=["push_up_standard"],
        )
        r3 = tm.add_principle(p3)
        print(f"Add T3 principle: {r3}")

        tm.save_all()

        # Reload and verify
        tm2 = TierManager(tmp)
        tm2.load_all()
        stats = tm2.get_stats()
        print(f"\nStats: {json.dumps(stats, indent=2)}")

        ctx = tm2.get_context_for_exercise("push_up_standard", "prone")
        print(f"\nContext for push_up_standard:\n{ctx[:500]}...")
