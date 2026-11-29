"""Check plugin discovery with a native client and a disposable profile."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import tempfile
from threading import Thread


PLUGIN = "universal-developer@universal-developer-releases"
MARKETPLACE = "universal-developer-releases"
SKILLS = {f"universal-developer:ud-{name}" for name in ("onboard", "resume", "deliver", "learn")}


def cli(client, project, environment, *args):
    result = subprocess.run([client, *args], cwd=project, env=environment, capture_output=True,
                            text=True, encoding="utf-8", timeout=30)
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"The native client exited with {result.returncode}.")
    return result.stdout


def discover(client, project, environment, runtime_log):
    with runtime_log.open("wb") as stream:
        process = subprocess.Popen([client, "app-server", "--listen", "stdio://"], cwd=project,
                                   env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stream)
        responses = Queue()

        def read_output():
            for line in process.stdout:
                responses.put(line)
            responses.put(None)

        Thread(target=read_output, daemon=True).start()

        def request(method, params=None, request_id=None):
            data = {"method": method}
            if params is not None:
                data["params"] = params
            if request_id is not None:
                data["id"] = request_id
            process.stdin.write(json.dumps(data).encode("utf-8") + b"\n")
            process.stdin.flush()
            if request_id is None:
                return None
            while True:
                line = responses.get(timeout=30)
                if line is None:
                    raise ValueError("The native client closed its discovery pipe.")
                response = json.loads(line)
                if response.get("id") == request_id:
                    if "error" in response:
                        raise ValueError(f"Native discovery failed: {response['error']}")
                    return response["result"]

        try:
            request("initialize", {"clientInfo": {"name": "ud-plugin-check", "version": "1.0"},
                                   "capabilities": {"experimentalApi": True}}, 1)
            request("initialized")
            skills = request("skills/list", {"cwds": [str(project)], "forceReload": True}, 2)
            hooks = request("hooks/list", {"cwds": [str(project)]}, 3)
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=4)
    return skills["data"][0]["skills"], hooks["data"][0]["hooks"]


def verify(client, marketplace, scratch):
    source = marketplace / "plugins/universal-developer"
    metadata = json.loads((source / "BUILD.json").read_text(encoding="utf-8"))
    # Host helpers can hold a Windows profile handle briefly after the last probe.
    with tempfile.TemporaryDirectory(prefix="ud-plugin-check-", dir=scratch, ignore_cleanup_errors=True) as temporary:
        lab = Path(temporary)
        profile, project, runtime_temp = (lab / name for name in ("profile", "project", "runtime-temp"))
        for path in (profile, project, runtime_temp):
            path.mkdir()
        environment = {**os.environ, "CODEX_HOME": str(profile), "TEMP": str(runtime_temp),
                       "TMP": str(runtime_temp), "TMPDIR": str(runtime_temp)}
        def run(*args):
            return cli(client, project, environment, *args)
        version = run("--version").strip()
        run("plugin", "marketplace", "add", marketplace, "--json")
        installed = json.loads(run("plugin", "add", PLUGIN, "--json"))
        root = Path(installed["installedPath"]).resolve(strict=True)
        listing = json.loads(run("plugin", "list", "--marketplace", MARKETPLACE, "--json"))["installed"]
        if not any(item["pluginId"] == PLUGIN and item["enabled"] for item in listing):
            raise ValueError("The native client has not enabled the plugin.")
        binary = root / metadata["artifact"]["path"]
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        if digest != metadata["artifact"]["sha256"] or installed["version"] != metadata["version"]:
            raise ValueError("The installed package identity differs from BUILD.json.")
        expected_events = json.loads((source / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
        skills, hooks = discover(client, project, environment, lab / "native.log")
        selected_skills = [row for row in skills if row.get("pluginId") == PLUGIN and row["enabled"]]
        selected_hooks = [row for row in hooks if row.get("pluginId") == PLUGIN and row["enabled"]]
        names = sorted(row["name"] for row in selected_skills)
        events = sorted(row["eventName"] for row in selected_hooks)
        if (set(names) != SKILLS or set(events) != {name[0].lower() + name[1:] for name in expected_events}
                or any(not Path(row["path"]).resolve().is_relative_to(root) for row in selected_skills)
                or any(not Path(row["sourcePath"]).resolve().is_relative_to(root) for row in selected_hooks)):
            raise ValueError("The native client did not discover the expected local skills and hooks.")
        run("plugin", "remove", PLUGIN, "--json")
        if binary.exists():
            raise ValueError("The native plugin cache remained after removal.")
        run("plugin", "marketplace", "remove", MARKETPLACE, "--json")
        return {"client": version, "source_revision": metadata["source_revision"],
                "plugin_version": metadata["version"], "installed_cli_sha256": digest,
                "skills": names, "hooks": [{"event": row["eventName"], "trust": row["trustStatus"]}
                                          for row in selected_hooks],
                "scope": "native discovery and cache identity, without model calls or hook trust"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", type=Path, help="Path to the native client binary, such as codex.exe")
    parser.add_argument("marketplace", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    payload = verify(args.client.resolve(strict=True), args.marketplace.resolve(strict=True), args.output.resolve().parent)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"Verified {len(payload['skills'])} skills and {len(payload['hooks'])} hook declarations.")


if __name__ == "__main__":
    main()
