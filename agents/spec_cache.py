"""
Exercise Spec Cache — Phase 3.5
================================
Save/load Exercise Specifications to disk.
Skips expensive Opus spec writing (~10K tokens) on repeat runs.

Usage:
    from spec_cache import SpecCache
    cache = SpecCache("specs")
    
    # Save after successful pipeline
    cache.save(spec, "push_up", "standard", score=90)
    
    # Load on next run
    spec = cache.load("push_up", "standard")  # dict or None
"""

import json
import logging
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger("spec_cache")


class SpecCache:
    """
    File-based cache for Exercise Specifications.
    
    Stores specs as JSON in {cache_dir}/{exercise}_{variant}.json.
    Tracks metadata: version, creation date, score, production run count.
    """

    def __init__(self, cache_dir: str = "specs"):
        self.cache_dir = Path(cache_dir)

    def save(self, spec: dict, exercise: str, variant: str,
             score: int = 0, description: dict = None,
             muscles: dict = None) -> Path:
        """
        Save Exercise Specification to cache.
        
        If file already exists, increments production_runs counter
        and updates last_score.
        
        Args:
            spec: Full Exercise Specification dict.
            exercise: Exercise name (e.g. "push_up").
            variant: Variant name (e.g. "standard").
            score: Final trainer score (0-100).
            description: Optional {"ru": "...", "en": "..."}.
            muscles: Optional muscle engagement map.
            
        Returns:
            Path to saved file.
        """
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(exercise, variant)

        cache_data = {
            "spec_version": 1,
            "exercise": exercise,
            "variant": variant,
            "created": time.strftime("%Y-%m-%d"),
            "last_score": score,
            "production_runs": 1,
            "spec": spec,
        }

        if description:
            cache_data["description"] = description
        if muscles:
            cache_data["muscles"] = muscles

        # If file exists, preserve creation date and increment run count
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    old = json.load(f)
                cache_data["created"] = old.get("created", cache_data["created"])
                cache_data["production_runs"] = old.get("production_runs", 0) + 1
                # Preserve description/muscles if not provided
                if not description and "description" in old:
                    cache_data["description"] = old["description"]
                if not muscles and "muscles" in old:
                    cache_data["muscles"] = old["muscles"]
            except (json.JSONDecodeError, IOError):
                pass

        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, indent=2, ensure_ascii=False)

        logger.info(f"Spec cached: {path} (score={score}, runs={cache_data['production_runs']})")
        return path

    def load(self, exercise: str, variant: str) -> Optional[dict]:
        """
        Load cached Exercise Specification.
        
        Returns:
            The spec dict, or None if not cached.
        """
        path = self._path(exercise, variant)
        if not path.exists():
            return None

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            logger.info(f"Spec loaded from cache: {path}")
            return data.get("spec", data)
        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Failed to load cached spec {path}: {e}")
            return None

    def load_full(self, exercise: str, variant: str) -> Optional[dict]:
        """
        Load full cache entry (spec + metadata + description + muscles).
        
        Returns:
            Full cache dict with spec, description, muscles, etc. Or None.
        """
        path = self._path(exercise, variant)
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Failed to load cached spec {path}: {e}")
            return None

    def exists(self, exercise: str, variant: str) -> bool:
        """Check if a spec is cached."""
        return self._path(exercise, variant).exists()

    def list_all(self) -> list[dict]:
        """List all cached specs with metadata (no full spec body)."""
        if not self.cache_dir.exists():
            return []
        results = []
        for path in sorted(self.cache_dir.glob("*.json")):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                results.append({
                    "exercise": data.get("exercise", ""),
                    "variant": data.get("variant", ""),
                    "created": data.get("created", ""),
                    "last_score": data.get("last_score", 0),
                    "production_runs": data.get("production_runs", 0),
                    "path": str(path),
                })
            except (json.JSONDecodeError, IOError):
                continue
        return results

    def delete(self, exercise: str, variant: str) -> bool:
        """Delete a cached spec. Returns True if deleted."""
        path = self._path(exercise, variant)
        if path.exists():
            path.unlink()
            logger.info(f"Spec deleted: {path}")
            return True
        return False

    def _path(self, exercise: str, variant: str) -> Path:
        return self.cache_dir / f"{exercise}_{variant}.json"
