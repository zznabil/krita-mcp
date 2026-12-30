#!/usr/bin/env python3
"""Release gate. Run before committing or releasing.

    python check.py            # offline tests, then live tests in a fresh Krita
    python check.py --offline  # offline tests only

The live run installs the plugin and restarts Krita, so save your work first: it
stops if a document is open. A fresh Krita matters, because some faults only
show in a session that has done nothing yet.
"""

import json
import os
import subprocess
import sys
import time

import mcp_server

HERE = os.path.dirname(os.path.abspath(__file__))
OFFLINE = ("test_fork.py", "test_schema.py")
LIVE = ("test_mcp.py", "test_diagram.py", "test_art.py")


def call(name):
    return json.loads(mcp_server.call_tool(name, {})[0]["text"])


def restart_krita():
    try:
        # The tests leave scratch drawings behind; only other ones matter.
        open_documents = [
            d for d in call("status")["documents"]
            if d["file_name"] or not d["name"].startswith("mcp vector test")
        ]
    except mcp_server.BridgeError:
        open_documents = []  # Krita is not running
    if open_documents:
        sys.exit("Krita has open documents. Save and close them first.")
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/IM", "krita.exe"], capture_output=True)
        install = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-File", "install.ps1"]
    else:
        subprocess.run(["pkill", "-x", "krita"], capture_output=True)
        install = ["bash", "install.sh"]
    time.sleep(2)
    subprocess.run(install, cwd=HERE, check=True, capture_output=True)
    call("start_krita")


def main():
    os.environ.pop("PYTHONPATH", None)
    tests = OFFLINE
    if "--offline" not in sys.argv:
        restart_krita()
        tests = OFFLINE + LIVE
    failed = []
    for test in tests:
        print("==", test, flush=True)
        run = subprocess.run([sys.executable, test], cwd=HERE, timeout=600,
                             capture_output=True, text=True, errors="replace")
        lines = (run.stdout + run.stderr).strip().splitlines()
        print("\n".join(lines[-(3 if run.returncode == 0 else 25):]))
        if run.returncode:
            failed.append(test)
    print("FAILED: " + ", ".join(failed) if failed else "All checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
