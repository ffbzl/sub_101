"""Run the model-feature Chrome E2E against a fresh temporary gateway."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT))
sys.path.insert(0, str(GROUP_ROOT / "src"))

from tests.support import GatewayProcess  # noqa: E402


def main() -> int:
    playwright_core = GROUP_ROOT / "tests" / "node_modules" / "playwright-core"
    if not playwright_core.is_dir():
        print(
            "playwright-core is missing. Run: npm install --prefix groups/frontend/tests",
            file=sys.stderr,
        )
        return 2
    with tempfile.TemporaryDirectory(
        prefix="lab-monitor-model-features-e2e-", ignore_cleanup_errors=True
    ) as tmp:
        gateway = GatewayProcess(tmp, services=True, timeout=45)
        try:
            env = os.environ.copy()
            env["LAB_MONITOR_URL"] = gateway.url
            env["PLAYWRIGHT_CORE"] = str(playwright_core)
            command = ["node", str(GROUP_ROOT / "tests" / "model_features_e2e.mjs")]
            completed = subprocess.run(command, cwd=str(GROUP_ROOT), env=env, check=False)
            return completed.returncode
        finally:
            gateway.close()


if __name__ == "__main__":
    raise SystemExit(main())
