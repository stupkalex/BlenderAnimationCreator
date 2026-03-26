"""
PoseVerifier — Checks pose against constraints from Exercise Specification.

Returns structured results with fix hints that map directly to EcorcheRig
API calls. This allows the Poser agent to receive actionable fix instructions
rather than vague descriptions.

Dependencies: ecorche_rig.py (for EcorcheRig.measure_all() output format)
"""

from dataclasses import dataclass, field
from typing import Optional
import logging

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result structures
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    """Result of a single constraint check."""
    name: str           # "hand_floor_L", "arm_angle", etc.
    passed: bool
    severity: str       # "HARD" | "SOFT"
    value: float        # actual measured value
    target: float       # expected value
    tolerance: float    # acceptable deviation
    fix_hint: str       # "call rig.solve_hand_floor('.L')" or ""
    deviation: float = 0.0  # abs(value - target)

    def __post_init__(self):
        if self.value is not None and self.target is not None:
            self.deviation = abs(self.value - self.target)


@dataclass
class VerifyResult:
    """Aggregated verification result."""
    passed: bool          # True only if ALL HARD checks pass
    score: int            # 0-100
    checks: list          # list[CheckResult]
    hard_fails: list      # list[CheckResult] — only HARD failures
    soft_fails: list      # list[CheckResult] — only SOFT failures

    def summary(self) -> str:
        """Human-readable summary."""
        lines = [f"Score: {self.score}/100 — {'PASS' if self.passed else 'FAIL'}"]
        if self.hard_fails:
            lines.append(f"HARD fails ({len(self.hard_fails)}):")
            for c in self.hard_fails:
                lines.append(
                    f"  - {c.name}: {c.value:.4f} vs target {c.target:.4f} "
                    f"(±{c.tolerance}) → {c.fix_hint}"
                )
        if self.soft_fails:
            lines.append(f"SOFT fails ({len(self.soft_fails)}):")
            for c in self.soft_fails:
                lines.append(
                    f"  - {c.name}: {c.value:.4f} vs target {c.target:.4f} "
                    f"(±{c.tolerance})"
                )
        return "\n".join(lines)

    def to_dict(self) -> dict:
        """Serializable dict for agent consumption."""
        return {
            'passed': self.passed,
            'score': self.score,
            'hard_fails': [
                {
                    'name': c.name,
                    'value': round(c.value, 4) if c.value is not None else None,
                    'target': round(c.target, 4),
                    'tolerance': round(c.tolerance, 4),
                    'fix_hint': c.fix_hint,
                }
                for c in self.hard_fails
            ],
            'soft_fails': [
                {
                    'name': c.name,
                    'value': round(c.value, 4) if c.value is not None else None,
                    'target': round(c.target, 4),
                    'tolerance': round(c.tolerance, 4),
                    'fix_hint': c.fix_hint,
                }
                for c in self.soft_fails
            ],
            'all_checks': [
                {
                    'name': c.name,
                    'passed': c.passed,
                    'severity': c.severity,
                    'value': round(c.value, 4) if c.value is not None else None,
                    'target': round(c.target, 4),
                }
                for c in self.checks
            ],
        }


# ---------------------------------------------------------------------------
# Fix hint mapping
# ---------------------------------------------------------------------------

CONSTRAINT_FIX_MAP = {
    "hand_floor": "rig.solve_hand_floor('{side}')",
    "foot_floor": "rig.solve_leg_floor('{side}')",
    "symmetry_hand": "rig.mirror_lr()",
    "symmetry_foot": "rig.mirror_lr()",
    "body_tilt": "rig.solve_body_tilt({target})",
    "arm_angle": (
        "Adjust CON_Global.Z (higher = straighter arms), "
        "then re-solve hand_floor and leg_floor"
    ),
    "hand_width": (
        "Adjust CON_Arm_IK.L/R lateral offset, "
        "then re-solve hand_floor"
    ),
}


def _get_fix_hint(check_type: str, **kwargs) -> str:
    """Get fix hint for a constraint type, with parameter substitution."""
    template = CONSTRAINT_FIX_MAP.get(check_type, "")
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError):
        return template


# ---------------------------------------------------------------------------
# PoseVerifier
# ---------------------------------------------------------------------------

class PoseVerifier:
    """Verifies a pose snapshot against constraints from an Exercise Spec.

    Usage:
        verifier = PoseVerifier()
        measurements = rig.measure_all()
        result = verifier.verify(measurements, constraints)
    """

    # Default tolerances for built-in HARD checks
    FLOOR_TOLERANCE = 0.015       # 1.5cm from floor = acceptable
    SYMMETRY_TOLERANCE = 0.01     # 1cm side-to-side difference

    def verify(self, measurements: dict, constraints: dict = None) -> VerifyResult:
        """Run all checks against measurements.

        Args:
            measurements: dict from EcorcheRig.measure_all()
            constraints: optional dict from Exercise Spec phase constraints.
                         Format: {
                             "arm_angle": {"target": 170, "tolerance": 10},
                             "body_tilt": {"target": 0, "tolerance": 0.05},
                             "hand_width": {"target": 0.44, "tolerance": 0.05},
                             ...custom constraints...
                         }

        Returns:
            VerifyResult with all check results, score, and pass/fail.
        """
        checks = []

        # ---- Built-in HARD checks (always run) ----
        checks.extend(self._check_floor_contact(measurements))
        checks.extend(self._check_symmetry(measurements))

        # ---- Dynamic checks from Exercise Spec ----
        if constraints:
            checks.extend(self._check_spec_constraints(measurements, constraints))

        # ---- Aggregate ----
        hard_fails = [c for c in checks if not c.passed and c.severity == "HARD"]
        soft_fails = [c for c in checks if not c.passed and c.severity == "SOFT"]
        passed = len(hard_fails) == 0

        # Score: each check contributes equally.
        # HARD fail = 0 for that check. SOFT fail = proportional.
        # Passed check = 100.
        if checks:
            total_score = 0
            for c in checks:
                if c.passed:
                    total_score += 100
                elif c.severity == "HARD":
                    total_score += 0
                else:
                    # Proportional: 0 at 2x tolerance, 100 at 0 deviation
                    if c.tolerance > 0:
                        ratio = min(c.deviation / (2 * c.tolerance), 1.0)
                        total_score += int(100 * (1 - ratio))
                    else:
                        total_score += 0
            score = int(total_score / len(checks))
        else:
            score = 100

        result = VerifyResult(
            passed=passed,
            score=score,
            checks=checks,
            hard_fails=hard_fails,
            soft_fails=soft_fails,
        )

        logger.info(f"Verify result: score={score}, passed={passed}, "
                     f"hard_fails={len(hard_fails)}, soft_fails={len(soft_fails)}")

        return result

    # ------------------------------------------------------------------
    # Built-in HARD checks
    # ------------------------------------------------------------------

    def _check_floor_contact(self, m: dict) -> list:
        """Check that hands and feet are at floor level (z ≈ 0)."""
        checks = []

        for side_label, side_key in [("L", ".L"), ("R", ".R")]:
            # Hand floor
            val = m.get(f'lowest_z_hand_{side_label}')
            if val is not None:
                checks.append(CheckResult(
                    name=f"hand_floor_{side_label}",
                    passed=abs(val) < self.FLOOR_TOLERANCE,
                    severity="HARD",
                    value=val,
                    target=0.0,
                    tolerance=self.FLOOR_TOLERANCE,
                    fix_hint=_get_fix_hint("hand_floor", side=side_key),
                ))

            # Foot floor
            val = m.get(f'lowest_z_foot_{side_label}')
            if val is not None:
                checks.append(CheckResult(
                    name=f"foot_floor_{side_label}",
                    passed=abs(val) < self.FLOOR_TOLERANCE,
                    severity="HARD",
                    value=val,
                    target=0.0,
                    tolerance=self.FLOOR_TOLERANCE,
                    fix_hint=_get_fix_hint("foot_floor", side=side_key),
                ))

        return checks

    def _check_symmetry(self, m: dict) -> list:
        """Check L/R symmetry for hands and feet."""
        checks = []

        sym_hand = m.get('symmetry_hand_z')
        if sym_hand is not None:
            checks.append(CheckResult(
                name="symmetry_hand",
                passed=sym_hand < self.SYMMETRY_TOLERANCE,
                severity="HARD",
                value=sym_hand,
                target=0.0,
                tolerance=self.SYMMETRY_TOLERANCE,
                fix_hint=_get_fix_hint("symmetry_hand"),
            ))

        sym_foot = m.get('symmetry_foot_z')
        if sym_foot is not None:
            checks.append(CheckResult(
                name="symmetry_foot",
                passed=sym_foot < self.SYMMETRY_TOLERANCE,
                severity="HARD",
                value=sym_foot,
                target=0.0,
                tolerance=self.SYMMETRY_TOLERANCE,
                fix_hint=_get_fix_hint("symmetry_foot"),
            ))

        return checks

    # ------------------------------------------------------------------
    # Dynamic checks from Exercise Spec
    # ------------------------------------------------------------------

    def _check_spec_constraints(self, m: dict, constraints: dict) -> list:
        """Check constraints defined in the Exercise Spec.

        Supported constraint keys and their measurement mapping:
        - "arm_angle":  m['arm_angle_L'] (checked for L only, R via mirror)
        - "body_tilt":  m['body_tilt'] (head_z - hip_z)
        - "hand_width": m['hand_width']
        - Any key matching a measurement name → direct check
        """
        checks = []

        # Mapping from constraint key → measurement key + severity + fix
        SPEC_MAP = {
            "arm_angle": {
                "measure_key": "arm_angle_L",
                "severity": "SOFT",
                "fix_type": "arm_angle",
            },
            "body_tilt": {
                "measure_key": "body_tilt",
                "severity": "SOFT",
                "fix_type": "body_tilt",
            },
            "hand_width": {
                "measure_key": "hand_width",
                "severity": "SOFT",
                "fix_type": "hand_width",
            },
        }

        for key, spec in constraints.items():
            if not isinstance(spec, dict):
                continue

            target = spec.get("target")
            tolerance = spec.get("tolerance", 0)

            if target is None:
                continue

            # Look up measurement
            mapping = SPEC_MAP.get(key)
            if mapping:
                measure_key = mapping["measure_key"]
                severity = spec.get("severity", mapping["severity"])
                fix_type = mapping["fix_type"]
            else:
                # Direct measurement name match
                measure_key = key
                severity = spec.get("severity", "SOFT")
                fix_type = key

            val = m.get(measure_key)
            if val is None:
                logger.debug(f"Constraint '{key}': measurement '{measure_key}' not available")
                continue

            passed = abs(val - target) <= tolerance

            fix_kwargs = {"target": target, "side": ".L"}
            fix_hint = _get_fix_hint(fix_type, **fix_kwargs)

            checks.append(CheckResult(
                name=key,
                passed=passed,
                severity=severity,
                value=val,
                target=target,
                tolerance=tolerance,
                fix_hint=fix_hint,
            ))

        return checks


# ---------------------------------------------------------------------------
# Convenience function
# ---------------------------------------------------------------------------

def verify_pose(rig, constraints: dict = None) -> VerifyResult:
    """One-call convenience: measure + verify.

    Args:
        rig: EcorcheRig instance
        constraints: optional Exercise Spec constraints dict

    Returns:
        VerifyResult
    """
    measurements = rig.measure_all()
    verifier = PoseVerifier()
    return verifier.verify(measurements, constraints)
