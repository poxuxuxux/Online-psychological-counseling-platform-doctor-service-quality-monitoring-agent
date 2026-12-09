"""Optional, bounded DeepFace worker. Never imported into the scoring engine."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from app.infrastructure.asr import MAX_UPLOAD, VIDEO


def unavailable(code):
    return {"status": "unavailable", "reason": code, "samples": []}


async def analyze_video(content, suffix, region):
    if os.getenv("VISUAL_ANALYSIS_ENABLED", "false").lower() != "true":
        return unavailable("disabled")
    if suffix not in VIDEO or not content or len(content) > MAX_UPLOAD:
        return unavailable("invalid_video")
    with tempfile.TemporaryDirectory(prefix="xinjian-visual-") as folder:
        source, output = Path(folder) / ("source" + suffix), Path(folder) / "result.json"
        source.write_bytes(content)
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                os.getenv("VISUAL_PYTHON_PATH") or sys.executable,
                "-m", "app.infrastructure.visual_worker", str(source), str(output), region,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            await asyncio.wait_for(process.wait(), timeout=120)
            if process.returncode or not output.exists():
                return unavailable("worker_failed")
            if output.stat().st_size > 150_000:
                return unavailable("invalid_result")
            result = json.loads(output.read_text(encoding="utf-8"))
            return result
        except asyncio.TimeoutError:
            return unavailable("timeout")
        except (OSError, ValueError):
            return unavailable("worker_failed")
        finally:
            if process is not None and process.returncode is None:
                process.kill()
                await process.wait()
