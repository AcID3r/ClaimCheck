"""Paced synthetic loopback test of the real authenticated /v1/checks endpoint."""
import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import secrets
from tempfile import TemporaryDirectory
from time import perf_counter as monotonic, process_time

import httpx
import psutil
from api import create_app
from api_demo import LocalServer
from revisions import RevisionStore, BUILD

ROOT = Path(__file__).resolve().parent
RATE = 10
FILES = ["api.py", "claimcheck.py", "policy_rules.py", "revisions.py", "monitoring.py",
         "service_store.py", "load_check.py", "api_demo.py", "requirements-api.txt"]


def fingerprint():
    return {f: sha256((ROOT/f).read_bytes()).hexdigest() for f in FILES}


def clock():
    return datetime.now(timezone.utc).isoformat()


def hardware():
    cpu = platform.processor()
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    return dict(os=platform.platform(), python=platform.python_version(), cpu=cpu,
                logical_cpus=os.cpu_count(), physical_cores=psutil.cpu_count(logical=False),
                ram_gib=round(psutil.virtual_memory().total/2**30, 1))


def percentiles(data):
    ordered = sorted(data)
    return {f"p{p}_ms": round(ordered[math.ceil(p*len(data)/100)-1]*1000, 3)
            for p in (50, 95, 99, 100)}


async def exercise(url, token, revision, seconds, progress):
    proc = psutil.Process()
    rows, samples, seen = [], [], set()
    active = peak = 0
    headers = {"Authorization": "Bearer " + token}
    async with httpx.AsyncClient(base_url=url, headers=headers, timeout=4, trust_env=False,
                                 limits=httpx.Limits(max_connections=48)) as client:
        async def request(i, due):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            started = monotonic()
            sentence = "The return window is 30 days from delivery."
            fee = "Return shipping costs $5." if i % 2 else "Return shipping costs $8."
            answer = ((sentence + " " + fee + " ") * 14 + "Pickup is included.").ljust(1000)
            assert len(answer) == 1000
            payload = dict(policy_id="load", policy_revision=revision, answer=answer, draft_revision=f"d{i}")
            status = "incomplete"
            try:
                response = await client.post("/v1/checks", json=payload)
                if response.status_code == 200:
                    body = response.json()
                    claims = body["result"]["claims"]
                    expected = ["supported", "supported" if i % 2 else "contradicted"]*14 + ["not_supported"]
                    if (body["check_id"] not in seen and body["draft_revision"] == payload["draft_revision"]
                            and body["policy_revision"] == revision and body["checker_build"] == BUILD
                            and [c["verdict"] for c in claims] == expected
                            and all(c["reason"] and answer[c["start"]:c["end"]] == c["text"] for c in claims)):
                        seen.add(body["check_id"])
                        status = "complete"
                else:
                    status = "timeout" if response.status_code == 504 else f"http_{response.status_code}"
            except httpx.TimeoutException:
                status = "timeout"
            except httpx.HTTPError:
                status = "transport_error"
            except (KeyError, TypeError, IndexError, ValueError):
                status = "incomplete"
            rows.append((monotonic()-started, started-due, status))
            active -= 1

        initial_cpu, start = process_time(), monotonic()
        proc.cpu_percent()
        pending = set()
        for i in range(seconds*RATE):
            due = start + i/RATE
            await asyncio.sleep(max(0, due-monotonic()))
            if monotonic()-due > 2:
                await asyncio.gather(*pending)
                raise RuntimeError("Load generator missed its schedule by over two seconds. Discard this interrupted run.")
            pending.add(asyncio.create_task(request(i, due)))
            if i % RATE == 0:
                samples.append((proc.memory_info().rss, proc.cpu_percent()))
                done = {t for t in pending if t.done()}
                for task in done:
                    task.result()
                pending -= done
                if i and i % 600 == 0:
                    line = dict(seconds=i//RATE, counts=dict(Counter(r[2] for r in rows)),
                                **percentiles([r[0] for r in rows]))
                    print(json.dumps(line), flush=True)
                    progress.write_text(json.dumps(line), encoding="utf-8")
        await asyncio.gather(*pending)
        await asyncio.sleep(max(0, start+seconds-monotonic()))
        elapsed = monotonic()-start
        cpu = process_time()-initial_cpu
    return dict(elapsed_s=round(elapsed, 3), scheduled=seconds*RATE, attempts=len(rows),
                counts=dict(Counter(r[2] for r in rows)),
                latency=percentiles([r[0] for r in rows]),
                start_lag=percentiles([r[1] for r in rows]),
                peak_in_flight=peak, cpu_seconds=round(cpu, 3),
                peak_process_cpu_percent_one_core=max(s[1] for s in samples),
                peak_rss_mib=round(max(s[0] for s in samples)/2**20, 2))


def main(seconds):
    info = dict(hardware=hardware(), source=fingerprint(), build=BUILD, requests_per_second=RATE,
                duration_s=seconds, policy_chars=10000, answer_chars=1000)
    with TemporaryDirectory() as folder:
        path = Path(folder)/"load.sqlite3"
        store = RevisionStore(path, "synthetic", "load")
        reference = "The return window is 30 days from delivery. Return shipping costs $5. "
        reference += "".join(f"Section {i} covers exchange terms. " for i in range(300))
        reference = reference[:10000].ljust(10000)
        revision = store.create(reference)
        report = store.compare(revision, {"fee": "Return shipping costs $8."})
        store.approve(revision, report["report_id"], actor="synthetic")
        store.activate(revision, expected_seq=0, actor="synthetic")
        token = secrets.token_urlsafe(32)
        app = create_app(path, {sha256(token.encode()).hexdigest():dict(
            workspace="synthetic", actor="load", roles=["agent"])})
        with LocalServer(app) as server:
            port = server.socket.getsockname()[1]
            info["started_utc"] = clock()
            info.update(asyncio.run(exercise(f"http://127.0.0.1:{port}", token, revision, seconds,
                                             ROOT/"__pycache__"/"load-progress.json")))
            info["finished_utc"] = clock()
            info["service"] = app.state.monitor.snapshot()
            info["db_bytes"] = path.stat().st_size
    info["unchanged_sources"] = info["source"] == fingerprint()
    print(json.dumps(info, indent=2))
    if seconds == 900:
        (ROOT/"documents"/"load-results.json").write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8")
    return int(info["counts"].get("complete") != seconds*RATE or info["latency"]["p95_ms"] >= 1000
               or abs(info["elapsed_s"] - seconds) > 4
               or not info["unchanged_sources"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=900, choices=range(1, 901), metavar="1..900")
    raise SystemExit(main(parser.parse_args().seconds))
