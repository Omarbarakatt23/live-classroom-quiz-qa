"""Multi-threaded load test script for local or AWS ALB demo spikes.

Example:
    python load_test.py --url http://your-alb-dns.us-east-1.elb.amazonaws.com --room LOAD01 --students 50
"""

import argparse
import random
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def _simulate_student(
    idx: int,
    run_tag: str,
    base_url: str,
    room_code: str,
    extra_polls: int,
    post_qa: bool,
    timeout: float,
) -> dict:
    """Simulate one student joining, polling, voting, and optionally asking a Q&A question."""
    display_name = f"LoadStudent-{run_tag}-{idx:03d}"
    session = requests.Session()
    latencies_ms: list[float] = []
    instances: list[str] = []
    requests_made = 0
    voted = False
    qa_posted = False

    def record(resp: requests.Response, elapsed_ms: float) -> None:
        nonlocal requests_made
        requests_made += 1
        latencies_ms.append(elapsed_ms)
        inst = resp.headers.get("X-Instance-Id", "unknown")
        az = resp.headers.get("X-Availability-Zone", "unknown")
        instances.append(f"{inst} ({az})")

    try:
        # 1. Join the room with a unique display name & isolated session cookie jar.
        t0 = time.perf_counter()
        join_resp = session.post(
            f"{base_url}/join",
            json={"room_code": room_code, "display_name": display_name},
            timeout=timeout,
        )
        record(join_resp, (time.perf_counter() - t0) * 1000)
        if join_resp.status_code not in (200, 201):
            return {
                "ok": False,
                "error": f"join HTTP {join_resp.status_code}: {join_resp.text[:120]}",
                "requests": requests_made,
                "latencies_ms": latencies_ms,
                "instances": instances,
                "voted": False,
                "qa_posted": False,
            }

        # 2. Fetch room state to find the active question.
        t0 = time.perf_counter()
        state_resp = session.get(f"{base_url}/api/rooms/{room_code}/state", timeout=timeout)
        record(state_resp, (time.perf_counter() - t0) * 1000)
        if state_resp.status_code != 200:
            return {
                "ok": False,
                "error": f"state HTTP {state_resp.status_code}",
                "requests": requests_made,
                "latencies_ms": latencies_ms,
                "instances": instances,
                "voted": False,
                "qa_posted": False,
            }

        state_data = state_resp.json()
        active_q = state_data.get("active_question")

        # 3. Vote if a question is currently active.
        if active_q and active_q.get("options"):
            choice = random.choice(list(active_q["options"].keys()))
            t0 = time.perf_counter()
            vote_resp = session.post(
                f"{base_url}/api/rooms/{room_code}/vote",
                json={"question_id": active_q["id"], "selected_option": choice},
                timeout=timeout,
            )
            record(vote_resp, (time.perf_counter() - t0) * 1000)
            if vote_resp.status_code in (200, 201):
                voted = True
            elif vote_resp.status_code != 409:
                return {
                    "ok": False,
                    "error": f"vote HTTP {vote_resp.status_code}: {vote_resp.text[:120]}",
                    "requests": requests_made,
                    "latencies_ms": latencies_ms,
                    "instances": instances,
                    "voted": False,
                    "qa_posted": False,
                }

        # 4. Optionally post a sample Q&A question (every 10th student).
        if post_qa and idx % 10 == 0:
            t0 = time.perf_counter()
            qa_resp = session.post(
                f"{base_url}/api/rooms/{room_code}/qa",
                json={
                    "content": f"Load test question #{idx} ({run_tag}): how is ALB balancing traffic?",
                    "is_anonymous": idx % 20 == 0,
                },
                timeout=timeout,
            )
            record(qa_resp, (time.perf_counter() - t0) * 1000)
            qa_posted = qa_resp.status_code == 201

        # 5. Extra polling calls to generate ALB/CloudWatch RequestCount traffic.
        for _ in range(max(0, extra_polls)):
            t0 = time.perf_counter()
            poll_resp = session.get(f"{base_url}/api/rooms/{room_code}/state", timeout=timeout)
            record(poll_resp, (time.perf_counter() - t0) * 1000)
            if poll_resp.status_code != 200:
                return {
                    "ok": False,
                    "error": f"poll HTTP {poll_resp.status_code}",
                    "requests": requests_made,
                    "latencies_ms": latencies_ms,
                    "instances": instances,
                    "voted": voted,
                    "qa_posted": qa_posted,
                }

        return {
            "ok": True,
            "error": None,
            "requests": requests_made,
            "latencies_ms": latencies_ms,
            "instances": instances,
            "voted": voted,
            "qa_posted": qa_posted,
        }
    except requests.RequestException as exc:
        return {
            "ok": False,
            "error": str(exc),
            "requests": requests_made,
            "latencies_ms": latencies_ms,
            "instances": instances,
            "voted": voted,
            "qa_posted": qa_posted,
        }
    finally:
        session.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simulate concurrent classroom students joining, voting, and polling."
    )
    parser.add_argument("--url", default="http://127.0.0.1:5000", help="Target base URL or ALB DNS")
    parser.add_argument("--room", default="CLOUD1", help="6-character Room Code to stress-test")
    parser.add_argument("--students", type=int, default=50, help="Number of concurrent students")
    parser.add_argument("--workers", type=int, default=25, help="ThreadPool worker count")
    parser.add_argument("--polls", type=int, default=3, help="Extra /state polls per student")
    parser.add_argument("--qa", action="store_true", help="Also post Q&A questions (every 10th student)")
    parser.add_argument("--timeout", type=float, default=10.0, help="Per-request timeout in seconds")
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    room_code = args.room.strip().upper()
    run_tag = uuid.uuid4().hex[:6]

    print(
        f"Starting load test -> {base_url} | room={room_code} | "
        f"students={args.students} | workers={args.workers} | polls={args.polls}"
    )

    started = time.perf_counter()
    results = []
    lock = threading.Lock()
    done_count = 0

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [
            pool.submit(
                _simulate_student,
                idx,
                run_tag,
                base_url,
                room_code,
                args.polls,
                args.qa,
                args.timeout,
            )
            for idx in range(1, args.students + 1)
        ]
        for fut in as_completed(futures):
            res = fut.result()
            results.append(res)
            with lock:
                done_count += 1

    elapsed = time.perf_counter() - started
    succeeded = sum(1 for r in results if r["ok"])
    failed = len(results) - succeeded
    total_requests = sum(r["requests"] for r in results)
    votes_cast = sum(1 for r in results if r["voted"])
    qa_count = sum(1 for r in results if r["qa_posted"])
    all_latencies = [ms for r in results for ms in r["latencies_ms"]]
    instance_counts = Counter(inst for r in results for inst in r["instances"])

    avg_ms = sum(all_latencies) / len(all_latencies) if all_latencies else 0.0
    p95_ms = _percentile(all_latencies, 95)
    rps = total_requests / elapsed if elapsed > 0 else 0.0

    print("\n=== Load Test Summary ===")
    print(f"Elapsed Time:    {elapsed:.2f}s")
    print(f"Total Requests:  {total_requests} ({rps:.1f} req/s)")
    print(f"Students OK:     {succeeded}/{args.students} (failed: {failed})")
    print(f"Votes Cast:      {votes_cast}")
    if args.qa:
        print(f"Q&A Posted:      {qa_count}")
    print(f"Latency Avg/P95: {avg_ms:.1f}ms / {p95_ms:.1f}ms")

    print("\n=== Backend Instance Distribution (X-Instance-Id) ===")
    for inst, count in instance_counts.most_common():
        pct = (count / total_requests) * 100 if total_requests else 0
        print(f"  {inst}: {count} requests ({pct:.1f}%)")

    if failed:
        print("\n=== Sample Errors ===")
        for err in [r["error"] for r in results if r["error"]][:5]:
            print(f"  - {err}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
