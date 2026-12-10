"""Compare cached application deployments with the same data and HTTP workload."""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra/performance"))
from benchmark import batch, fixture  # noqa: E402


def run(command, *, data=None, env=None, timeout=100):
    result = subprocess.run(
        command, cwd=ROOT, input=data, env=env, capture_output=True, timeout=timeout, check=False
    )
    if result.returncode:
        detail = result.stderr.decode(errors="replace")[-2000:].strip()
        raise RuntimeError(f"{command[0]} exited with status {result.returncode}. {detail}")
    return result.stdout.decode()


def wait_http(endpoint):
    with httpx.Client(trust_env=False, timeout=1) as client:
        deadline = monotonic() + 30
        while monotonic() < deadline:
            try:
                if client.get(endpoint + "/readyz").is_success:
                    return
            except httpx.TransportError:
                pass
            sleep(0.1)
    raise RuntimeError("Timed out waiting for application readiness")


@contextmanager
def deployment(args, scratch):
    name = "idea-opt-" + uuid4().hex[:10]
    if args.backend == "compose":
        env = os.environ | {
            "IDEA_FINDER_IMAGE": args.image,
            "IDEA_FINDER_PORT": "0",
            "IDEA_FINDER_APP_CPUS": str(args.cpus),
            "IDEA_FINDER_APP_MEMORY": f"{args.memory}m",
            "COMPOSE_PROFILES": "",
        }
        compose = [
            "docker",
            "compose",
            "-f",
            "compose.yaml",
            "-f",
            "compose.minimal.yaml",
            "-p",
            name,
        ]
        if run([*compose, "ps", "--all", "--quiet"], env=env).strip():
            raise RuntimeError("Disposable Compose project name is already in use")
        start = monotonic()
        try:
            run([*compose, "up", "-d", "--no-build", "--pull", "never", "app"], env=env)
            endpoint = "http://" + run([*compose, "port", "app", "8000"], env=env).strip()
            wait_http(endpoint)
            yield endpoint, [*compose, "exec", "-T", "app"], env, monotonic() - start
        finally:
            run([*compose, "down", "--volumes", "--timeout", "2"], env=env)
    else:
        if not args.context.startswith("kind-idea-dr-opt"):
            raise ValueError("Use an isolated Kind context starting with kind-idea-dr-opt")
        connection = ["--kubeconfig", args.kubeconfig]
        kube = ["kubectl", *connection, "--context", args.context, "-n", name]
        helm = ["helm", *connection, "--kube-context", args.context, "-n", name]
        start = monotonic()
        run([*kube, "create", "namespace", name])
        try:
            run(
                [
                    *helm,
                    "install",
                    "idea",
                    "infra/kubernetes/chart",
                    "-f",
                    "infra/kubernetes/profiles/minimal.yaml",
                    "--set-string",
                    f"app.image={args.image}",
                    "--set",
                    "app.imagePullPolicy=Never",
                    "--set-string",
                    f"app.resources.limits.cpu={args.cpus}",
                    "--set-string",
                    f"app.resources.limits.memory={args.memory}Mi",
                    "--set-string",
                    f"app.resources.requests.memory={min(64, args.memory)}Mi",
                ]
            )
            run([*kube, "rollout", "status", "deployment/idea-app", "--timeout=70s"])

            # kubectl port-forward uses a local port. Include it in readiness and latency.
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            endpoint = f"http://127.0.0.1:{port}"
            with (scratch / "port-forward.log").open("w") as log:
                process = subprocess.Popen(
                    [
                        *kube,
                        "port-forward",
                        "--address",
                        "127.0.0.1",
                        "deployment/idea-app",
                        f"{port}:8000",
                    ],
                    stdout=log,
                    stderr=log,
                )
                try:
                    wait_http(endpoint)
                    yield (
                        endpoint,
                        [*kube, "exec", "-i", "deployment/idea-app", "--"],
                        None,
                        (monotonic() - start),
                    )
                finally:
                    process.terminate()
                    process.wait(timeout=5)
        finally:
            run([*kube, "delete", "namespace", name, "--ignore-not-found", "--timeout=80s"])


def counters(exec_in, env):
    root = "/sys/fs/cgroup"
    lines = run(
        [
            *exec_in,
            "cat",
            f"{root}/memory.current",
            f"{root}/memory.stat",
            f"{root}/cpu.stat",
            f"{root}/memory.events",
            "/proc/1/stat",
        ],
        env=env,
    ).splitlines()
    stats = dict(line.split(maxsplit=1) for line in lines[1:-1])
    init_start = int(lines[-1].rsplit(")", 1)[1].split()[19])
    return {
        "working_bytes": int(lines[0]) - int(stats["inactive_file"]),
        "cpu_seconds": int(stats["usage_usec"]) / 1e6,
        "oom_kills": int(stats["oom_kill"]),
        "init_start_ticks": init_start,
    }


def measure(args, scratch):
    database = scratch / "fixture.sqlite3"
    fixture(database, args.rows)
    with deployment(args, scratch) as (endpoint, exec_in, env, ready_seconds):
        load = (
            "import os, sqlite3, sys; from pathlib import Path; "
            "p = Path('/tmp/fixture.sqlite3'); p.write_bytes(sys.stdin.buffer.read()); "
            "src = sqlite3.connect(p); target = sqlite3.connect(os.environ['IDEA_FINDER_DB']); "
            "src.backup(target); p.unlink(); "
            "print(target.execute('SELECT COUNT(*) FROM results').fetchone()[0])"
        )
        actual = run([*exec_in, "python", "-c", load], data=database.read_bytes(), env=env)
        if int(actual) != args.rows:
            raise RuntimeError("Unexpected fixture row count")

        def request(client, sequence):
            path = ("/", "/?lang=he", "/?q=pothole", "/?q=missing")[sequence % 4]
            response = client.get(endpoint + path)
            return str(response.status_code), len(response.content)

        batch(1, 12, request)
        idle = counters(exec_in, env)
        stages = []
        for _ in range(args.repetitions):
            before = counters(exec_in, env)
            started = monotonic()
            stage = batch(2, args.requests, request)
            elapsed = monotonic() - started
            after = counters(exec_in, env)
            restarted = after["init_start_ticks"] != idle["init_start_ticks"]
            cpu = after["cpu_seconds"] - before["cpu_seconds"]
            stage.update(
                app_cpu_seconds=None if restarted else cpu,
                mean_app_cores=None if restarted else cpu / elapsed,
                container_restarted=restarted,
                app_working_bytes=after["working_bytes"],
                oom_kills=after["oom_kills"],
            )
            stages.append(stage)
        inspect = ["docker", "image", "inspect", "--format", "{{.Size}}", args.image]
        return {
            "backend": args.backend,
            "image": args.image,
            "cpus": args.cpus,
            "limit_mib": args.memory,
            "rows": args.rows,
            "fixture_bytes": database.stat().st_size,
            "sqlite_volume_bytes": int(
                run(
                    [
                        *exec_in,
                        "python",
                        "-c",
                        "from pathlib import Path; import os; "
                        "p = Path(os.environ['IDEA_FINDER_DB']); "
                        "print(sum(f.stat().st_size for f in p.parent.glob(p.name + '*')))",
                    ],
                    env=env,
                )
            ),
            "image_bytes": int(run(inspect)),
            "ready_seconds": ready_seconds,
            "idle": idle,
            "stages": stages,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=["compose", "kubernetes"])
    parser.add_argument("image")
    parser.add_argument("--context", default="")
    parser.add_argument("--kubeconfig", default="")
    parser.add_argument("--memory", type=int, default=128)
    parser.add_argument("--cpus", type=float, default=0.5)
    parser.add_argument("--rows", type=int, default=400)
    parser.add_argument("--requests", type=int, default=120)
    parser.add_argument("--repetitions", type=int, default=3)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as directory:
            result = measure(args, Path(directory))
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
        parser.exit(1, f"Benchmark failed: {error}\n")
    print(json.dumps(result, indent=2))
    return int(
        any(
            stage["error_rate"] or stage["oom_kills"] or stage["container_restarted"]
            for stage in result["stages"]
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
