"""Run the offline Windows suites, each in a fresh interpreter and temporary profile."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=2, help="implementations in the end-to-end suite")
    options = parser.parse_args()
    if os.name != "nt" or options.rounds < 2:
        parser.error("Requires Windows and at least two rounds")
    tests = Path(__file__).resolve().parent
    suites = sorted(tests.glob("test_*.py"))
    if not suites or not (tests / "test_end_to_end.py").is_file():
        parser.error("Extract the complete source archive first.")
    failed = []
    start = time.monotonic()
    for script in suites:
        print(f"\n--- {script.name} ---", flush=True)
        args = [sys.executable, "-I", "-B", "-X", "utf8", str(script)]
        if script.name == "test_end_to_end.py":
            args.extend(("--rounds", str(options.rounds)))
        with tempfile.TemporaryDirectory(prefix="tri-agent-suite-") as tmp:
            profile = Path(tmp)
            env = dict(
                os.environ,
                USERPROFILE=tmp,
                HOME=tmp,
                LOCALAPPDATA=str(profile / "local"),
                APPDATA=str(profile / "roaming"),
                CODEX_HOME=str(profile / "codex"),
                DSH_HOME=str(profile / ".dsh"),
                TEMP=tmp,
                TMP=tmp,
                NODE_PATH="",
                NODE_OPTIONS="",
                TRI_AGENT_DSH_EXE="",
                ANTIGRAVITY_EXECUTABLE_DATA_DIR="",
            )
            proc = subprocess.run(
                args,
                cwd=profile,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf8",
                errors="replace",
            )
            print(proc.stdout, end="", flush=True)
        if proc.returncode:
            failed.append(script.name)
    print(f"\n{len(suites)-len(failed)}/{len(suites)} suites passed in {time.monotonic()-start:.1f}s")
    if failed:
        sys.exit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    main()
