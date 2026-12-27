"""Read-only local comparison. Do not import a host plugin or execute its configured command."""
import argparse
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import autodispatch as auto

BUNDLED = HERE / "receivers"
NAMES = {"dsh": "deepseek", "agy": "antigravity"}
REQUIRED = {
    "dsh": ("package.json", "cordis.patch.yml", "index.mjs", "receiver.mjs"),
    "agy": ("sidecar.json", "sidecar.mjs", "receiver.mjs"),
}


def read_small(path):
    with path.open("rb") as stream:
        data = stream.read(262145)
    if len(data) > 262144:
        raise ValueError("接收器文件超出预期大小")
    return data.decode("utf-8-sig").replace("\r\n", "\n").rstrip()


def local(path):
    return path.is_absolute() and len(path.drive) == 2 and path.drive[1] == ":"


def check_install(key, dest):
    missing, mismatched = [], []
    for name in REQUIRED[key]:
        try:
            if not local(dest):
                raise ValueError("需要本地绝对路径")
            actual = read_small(dest / name)
        except FileNotFoundError:
            missing.append(name)
            continue
        except (OSError, ValueError):
            mismatched.append(name)
            continue
        expected = read_small(BUNDLED / NAMES[key] / name)
        try:
            if name == "sidecar.json":
                config = json.loads(actual)
                if not isinstance(config, dict) or config.get("args") != json.loads(expected)["args"]:
                    raise ValueError("sidecar")
                node = Path(config["command"])
                if not local(node) or node.name.casefold() != "node.exe" or not node.is_file():
                    mismatched.append("node")
            elif name == "package.json":
                if json.loads(actual) != json.loads(expected):
                    mismatched.append(name)
            elif actual != expected:
                mismatched.append(name)
        except (KeyError, ValueError, TypeError, OSError, RecursionError):
            mismatched.append(name)
    return {"installed": not (missing or mismatched), "missing": missing, "mismatched": mismatched}


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description="检查双端接收器文件与运行版本，不读取对话或发送任务")
    parser.add_argument("--offline", action="store_true", help="只核对磁盘文件")
    parser.add_argument(
        "--dsh-dir",
        type=Path,
        default=Path.home() / ".dsh/profiles/desktop/node_modules/tri-agent-desktop",
    )
    parser.add_argument(
        "--agy-dir", type=Path, default=Path.home() / ".gemini/config/sidecars/tri-agent-desktop"
    )
    opt = parser.parse_args()
    version = json.loads(read_small(BUNDLED / "deepseek/package.json"))["version"]
    result = {"package_version": version, "hosts": {}, "published": False}
    for key, folder in (("dsh", opt.dsh_dir), ("agy", opt.agy_dir)):
        entry = check_install(key, folder)
        result["hosts"][key] = entry
        entry["runtime"] = "not_checked"
        if not opt.offline:
            pulse = auto.health(key)
            if pulse["ready"]:
                loaded = pulse.get("receiver_version")
                entry["loaded_version"] = loaded
                entry["runtime"] = (
                    "ready" if loaded == version.partition("-")[0] else "version_mismatch"
                )
                if entry["runtime"] == "version_mismatch":
                    entry["reason"] = "接收器未报告目标版本。请确认启用的目录，并在宿主下次启动后复查。"
            else:
                entry.update(runtime=pulse["code"], reason=pulse["reason"])
    hosts = result["hosts"].values()
    installed = all(entry["installed"] for entry in hosts)
    ready = None if opt.offline else installed and all(entry["runtime"] == "ready" for entry in hosts)
    result.update(installed=installed, ready=ready)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not installed or ready is False)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, TypeError, RecursionError):
        sys.exit("无法核验本地插件，请检查插件目录和清单格式")
