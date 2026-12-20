"""Run the UI tests against the hosted app on a temporary port."""
import os
import subprocess
from api_demo import LocalServer
from public_demo import app

if __name__ == "__main__":
    with LocalServer(app) as server:
        for script in ("review", "browser"):
            subprocess.run(["node", f"tests/{script}.cjs"], check=True,
                           env=dict(os.environ, CLAIMCHECK_TRIAL_PORT=str(server.socket.getsockname()[1])))
