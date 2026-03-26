"""
Headless Blender Bridge — Phase 2.1
====================================
Runs bpy scripts inside Blender headless (--background) without GUI or MCP.
Production pipeline component: all Blender interaction goes through this bridge.

Usage:
    bridge = BlenderBridge("/path/to/ecorche.blend")
    result = bridge.run_script("import bpy; print(bpy.data.objects.keys())")
    data = bridge.run_function("ecorche_rig", "EcorcheRig().measure_all")
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class BridgeResult:
    """Result of a Blender script execution."""
    success: bool
    stdout: str
    stderr: str
    return_value: Any = None
    elapsed_sec: float = 0.0
    script_path: str = ""


class BlenderBridgeError(Exception):
    """Raised when Blender script execution fails."""
    def __init__(self, message: str, result: Optional[BridgeResult] = None):
        super().__init__(message)
        self.result = result


class BlenderBridge:
    """
    Runs Python scripts inside Blender headless process.
    
    All rig manipulation happens through this bridge:
    Orchestrator -> BlenderBridge -> Blender --background -> ecorche_rig.py -> bpy
    
    Args:
        blend_file: Path to .blend file with the Ecorche model.
        blender_path: Path to Blender executable (default: auto-detect).
        lib_dir: Directory containing ecorche_rig.py and other libraries.
                 Added to sys.path inside Blender scripts.
        default_timeout: Default timeout for script execution (seconds).
    """

    def __init__(
        self,
        blend_file: str,
        blender_path: str = "",
        lib_dir: str = "",
        default_timeout: int = 120,
    ):
        self.blend_file = Path(blend_file).resolve()
        self.blender_path = blender_path or self._find_blender()
        self.lib_dir = Path(lib_dir).resolve() if lib_dir else self.blend_file.parent
        self.default_timeout = default_timeout

        # Validate paths
        if not self.blend_file.exists():
            raise FileNotFoundError(f"Blend file not found: {self.blend_file}")
        if not Path(self.blender_path).exists() and not shutil.which(self.blender_path):
            raise FileNotFoundError(
                f"Blender executable not found: {self.blender_path}. "
                f"Set blender_path explicitly or add Blender to PATH."
            )

    # ─── Public API ───────────────────────────────────────────────

    def run_script(self, script: str, timeout: Optional[int] = None) -> BridgeResult:
        """
        Run a Python script inside Blender headless.
        
        The script can import ecorche_rig.py if it's in lib_dir.
        stdout is captured and returned.
        
        Args:
            script: Python source code to execute.
            timeout: Max execution time in seconds (default: self.default_timeout).
            
        Returns:
            BridgeResult with stdout, stderr, success flag.
            
        Raises:
            BlenderBridgeError: On timeout or non-zero exit code.
        """
        timeout = timeout or self.default_timeout

        # Wrap script with sys.path setup and error handling
        wrapped = self._wrap_script(script)

        # Write to temp file
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, prefix="blender_bridge_"
        )
        try:
            tmp.write(wrapped)
            tmp.flush()
            tmp.close()

            # Execute in Blender
            cmd = [
                self.blender_path,
                "--background",
                str(self.blend_file),
                "--python",
                tmp.name,
            ]

            start = time.monotonic()
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    env=self._blender_env(),
                )
            except subprocess.TimeoutExpired as e:
                elapsed = time.monotonic() - start
                result = BridgeResult(
                    success=False,
                    stdout=e.stdout or "",
                    stderr=e.stderr or "",
                    elapsed_sec=elapsed,
                    script_path=tmp.name,
                )
                raise BlenderBridgeError(
                    f"Blender script timed out after {timeout}s", result
                ) from e

            elapsed = time.monotonic() - start

            # Extract only user output (filter Blender startup noise)
            user_stdout = self._extract_user_output(proc.stdout)

            result = BridgeResult(
                success=(proc.returncode == 0),
                stdout=user_stdout,
                stderr=proc.stderr,
                elapsed_sec=elapsed,
                script_path=tmp.name,
            )

            if proc.returncode != 0:
                # Try to extract Python error from stderr
                error_msg = self._extract_python_error(proc.stderr) or proc.stderr[-500:]
                raise BlenderBridgeError(
                    f"Blender script failed (exit {proc.returncode}): {error_msg}",
                    result,
                )

            return result

        finally:
            # Clean up temp file
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

    def run_function(
        self,
        module: str,
        func_expr: str,
        timeout: Optional[int] = None,
        **kwargs,
    ) -> dict:
        """
        Call a specific function from a module and return its JSON result.
        
        Generates a wrapper script that imports the module, calls the function,
        and prints the result as JSON.
        
        Args:
            module: Module name (e.g. "ecorche_rig").
            func_expr: Function call expression (e.g. "EcorcheRig().measure_all").
                       Can reference kwargs via {key} placeholders.
            timeout: Max execution time in seconds.
            **kwargs: Arguments serialized as JSON and available in the script.
            
        Returns:
            Parsed JSON dict from the function's return value.
            
        Example:
            bridge.run_function("ecorche_rig", "EcorcheRig().measure_all")
            bridge.run_function(
                "ecorche_rig",
                "EcorcheRig().solve_arm_ik(side, target)",
                side=".L",
                target=[0.22, 1.38, 0.13],
            )
        """
        # Build the wrapper script
        kwargs_json = json.dumps(kwargs, default=str)
        script = self._build_function_wrapper(module, func_expr, kwargs_json)

        result = self.run_script(script, timeout=timeout)

        # Parse JSON from stdout
        json_str = self._extract_json(result.stdout)
        if json_str is None:
            raise BlenderBridgeError(
                f"No JSON output found in stdout:\n{result.stdout[:500]}",
                result,
            )

        try:
            parsed = json.loads(json_str)
        except json.JSONDecodeError as e:
            raise BlenderBridgeError(
                f"Invalid JSON in output: {e}\nRaw: {json_str[:300]}",
                result,
            ) from e

        result.return_value = parsed
        return parsed

    def run_calls(
        self,
        calls: list[tuple[str, dict]],
        module: str = "ecorche_rig",
        class_name: str = "EcorcheRig",
        timeout: Optional[int] = None,
    ) -> dict:
        """
        Execute a sequence of rig library calls in a single Blender session.
        
        This is the primary interface used by the Orchestrator to execute
        Poser-generated call sequences efficiently (one Blender launch).
        
        Args:
            calls: List of (method_name, kwargs) tuples.
                   e.g. [("set_orientation", {"orientation": "prone"}),
                         ("solve_body_tilt", {"target_head_hip_delta_z": 0})]
            module: Module containing the rig class.
            class_name: Name of the rig class to instantiate.
            timeout: Max execution time.
            
        Returns:
            Dict with:
                - "results": list of per-call results (or None if no return)
                - "snapshot": final rig snapshot
                - "measurements": final measure_all() output
                - "errors": list of any per-call errors (empty if all ok)
        """
        calls_json = json.dumps(calls, default=str)

        script = f'''
import json
import sys
import traceback

# --- Execute call sequence ---
from {module} import {class_name}

rig = {class_name}()
calls = json.loads({calls_json!r})

results = []
errors = []

for i, (method_name, kwargs) in enumerate(calls):
    try:
        method = getattr(rig, method_name)
        ret = method(**kwargs)
        # Convert Vector/Matrix to list for JSON
        if hasattr(ret, '__iter__') and not isinstance(ret, (str, dict)):
            ret = list(ret)
        results.append({{"call": method_name, "index": i, "result": ret}})
    except Exception as e:
        err = {{"call": method_name, "index": i, "error": str(e), 
               "traceback": traceback.format_exc()}}
        errors.append(err)
        results.append(err)

# Final state
try:
    snapshot = rig.snapshot()
except Exception as e:
    snapshot = {{"error": str(e)}}

try:
    measurements = rig.measure_all()
except Exception as e:
    measurements = {{"error": str(e)}}

output = {{
    "results": results,
    "snapshot": snapshot,
    "measurements": measurements,
    "errors": errors,
}}

print("###BRIDGE_JSON_START###")
print(json.dumps(output, default=str))
print("###BRIDGE_JSON_END###")
'''
        result = self.run_script(script, timeout=timeout)
        json_str = self._extract_json(result.stdout)
        if json_str is None:
            raise BlenderBridgeError(
                f"No JSON output from call sequence:\n{result.stdout[:500]}",
                result,
            )
        return json.loads(json_str)

    def check_scene(self, timeout: int = 30) -> dict:
        """
        Quick health check: verify blend file loads and armature exists.
        
        Returns:
            Dict with scene info: objects, armature_found, bone_count, etc.
        """
        script = '''
import bpy, json

armature = bpy.data.objects.get("Armature_Ecorche")
objects = [o.name for o in bpy.data.objects]

info = {
    "objects": objects,
    "armature_found": armature is not None,
    "bone_count": len(armature.data.bones) if armature else 0,
    "blend_file": bpy.data.filepath,
    "blender_version": list(bpy.app.version),
}

print("###BRIDGE_JSON_START###")
print(json.dumps(info))
print("###BRIDGE_JSON_END###")
'''
        result = self.run_script(script, timeout=timeout)
        json_str = self._extract_json(result.stdout)
        if json_str is None:
            raise BlenderBridgeError("Scene check failed — no output", result)
        return json.loads(json_str)

    # ─── Private helpers ──────────────────────────────────────────

    def _find_blender(self) -> str:
        """Auto-detect Blender executable."""
        # Check PATH first
        which = shutil.which("blender")
        if which:
            return which

        # Common install locations
        candidates = []
        if sys.platform == "win32":
            import glob
            candidates = glob.glob(
                r"C:\Program Files\Blender Foundation\Blender *\blender.exe"
            )
            candidates.sort(reverse=True)  # newest first
        elif sys.platform == "darwin":
            candidates = ["/Applications/Blender.app/Contents/MacOS/Blender"]
        else:
            candidates = ["/usr/bin/blender", "/snap/bin/blender"]

        for c in candidates:
            if os.path.exists(c):
                return c

        return "blender"  # fallback, hope it's in PATH

    def _blender_env(self) -> dict:
        """Environment for Blender subprocess."""
        env = os.environ.copy()
        # Ensure lib_dir is in PYTHONPATH so imports work
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{self.lib_dir}{os.pathsep}{existing}" if existing else str(self.lib_dir)
        return env

    def _wrap_script(self, script: str) -> str:
        """Wrap user script with sys.path setup and delimiters."""
        return f'''
import sys
import os

# Add library directory to path
lib_dir = {str(self.lib_dir)!r}
if lib_dir not in sys.path:
    sys.path.insert(0, lib_dir)

# Ensure we're in a usable state
import bpy
bpy.context.view_layer.update()

# === USER SCRIPT START ===
{script}
# === USER SCRIPT END ===
'''

    def _build_function_wrapper(
        self, module: str, func_expr: str, kwargs_json: str
    ) -> str:
        """Build a script that calls a function and prints JSON result."""
        return f'''
import json

kwargs = json.loads({kwargs_json!r})

from {module} import *

# Make kwargs available as local variables
locals().update(kwargs)

result = {func_expr}

# Convert non-serializable types
if hasattr(result, '__iter__') and not isinstance(result, (str, dict, list)):
    result = list(result)

print("###BRIDGE_JSON_START###")
print(json.dumps(result, default=str))
print("###BRIDGE_JSON_END###")
'''

    @staticmethod
    def _extract_user_output(stdout: str) -> str:
        """Filter Blender startup noise, keep user prints."""
        lines = stdout.splitlines()
        user_lines = []
        in_blender_header = True

        for line in lines:
            # Blender header lines (skip)
            if in_blender_header and (
                line.startswith("Blender ")
                or line.startswith("Read prefs:")
                or line.startswith("Read blend:")
                or line.startswith("Info:")
                or "found bundled python" in line.lower()
                or line.strip() == ""
            ):
                continue
            in_blender_header = False
            user_lines.append(line)

        return "\n".join(user_lines)

    @staticmethod
    def _extract_json(stdout: str) -> Optional[str]:
        """Extract JSON between delimiters from stdout."""
        start_marker = "###BRIDGE_JSON_START###"
        end_marker = "###BRIDGE_JSON_END###"

        start_idx = stdout.find(start_marker)
        if start_idx == -1:
            return None

        start_idx += len(start_marker)
        end_idx = stdout.find(end_marker, start_idx)
        if end_idx == -1:
            return None

        return stdout[start_idx:end_idx].strip()

    @staticmethod
    def _extract_python_error(stderr: str) -> Optional[str]:
        """Extract the most relevant Python error from stderr."""
        lines = stderr.splitlines()
        # Find last Traceback block
        last_tb_start = -1
        for i, line in enumerate(lines):
            if line.startswith("Traceback"):
                last_tb_start = i

        if last_tb_start >= 0:
            return "\n".join(lines[last_tb_start:])
        return None
