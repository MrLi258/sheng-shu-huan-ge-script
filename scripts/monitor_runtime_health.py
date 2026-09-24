"""只读运行时健康采样（长稳监控）。

通过工作台 GET /api/v1/runtime/health 采集帧源与常驻触控后端指标，逐行追加到 JSONL；
采满 expected-samples 后输出汇总。不注入任何设备动作。

token 从不入库的本地文件读取（默认 logs/.workbench_token），不接受命令行明文传入。
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path


def _percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def fetch(base_url, token):
    req = urllib.request.Request(base_url, headers={"X-Workbench-Token": token})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.load(resp)


def normalize(data):
    runtimes = data.get("runtimes") or []
    rt = runtimes[0] if runtimes else {}
    fstats = (rt.get("frame") or {}).get("stats") or {}
    fhealth = (rt.get("frame") or {}).get("health") or {}
    tstats = (rt.get("touch") or {}).get("stats") or {}
    thealth = (rt.get("touch") or {}).get("health") or {}
    return {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": rt.get("source"),
        "frame_state": fhealth.get("state"),
        "frame_age_ms": fstats.get("last_frame_age_ms"),
        "capture_p50_ms": fstats.get("capture_ms_p50"),
        "capture_p95_ms": fstats.get("capture_ms_p95"),
        "captures": fstats.get("captures"),
        "reuses": fstats.get("reuses"),
        "frame_reconnects": fhealth.get("reconnects"),
        "bad_frames": fhealth.get("bad_frames"),
        "frame_fallback": fhealth.get("fallback_count"),
        "touch_state": thealth.get("state"),
        "touch_commands": tstats.get("command_count"),
        "touch_fallback": tstats.get("fallback_count"),
        "touch_uncertain": tstats.get("uncertain_count"),
        "touch_reconnects": tstats.get("reconnect_count"),
    }


def summarize(records):
    ages = [r["frame_age_ms"] for r in records if isinstance(r.get("frame_age_ms"), (int, float))]
    p95s = [r["capture_p95_ms"] for r in records if isinstance(r.get("capture_p95_ms"), (int, float))]

    def delta(key):
        vals = [r.get(key) for r in records if isinstance(r.get(key), (int, float))]
        return (vals[-1] - vals[0]) if len(vals) >= 2 else 0

    return {
        "samples": len(records),
        "started": records[0]["ts"],
        "ended": records[-1]["ts"],
        "frame_age_ms_max": round(max(ages), 1) if ages else None,
        "frame_age_ms_p95": round(_percentile(ages, 0.95), 1) if ages else None,
        "capture_p95_ms_max": round(max(p95s), 1) if p95s else None,
        "frame_reconnects_delta": delta("frame_reconnects"),
        "bad_frames_delta": delta("bad_frames"),
        "frame_fallback_delta": delta("frame_fallback"),
        "touch_fallback_delta": delta("touch_fallback"),
        "touch_uncertain_delta": delta("touch_uncertain"),
        "touch_reconnects_delta": delta("touch_reconnects"),
        "touch_commands_delta": delta("touch_commands"),
    }


def run_watch(args):
    """后台循环：每 interval 秒采一次、共 expected-samples 次，最后输出汇总。"""
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():  # 全新一轮，避免混入历史
        out.unlink()
    records = []
    for i in range(args.expected_samples):
        try:
            token = Path(args.token_file).read_text(encoding="utf-8").strip()
            sample = normalize(fetch(args.base_url, token))
        except Exception as exc:
            sample = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "error": str(exc)[:200]}
        sample["index"] = i + 1
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(sample, ensure_ascii=False) + "\n")
        records.append(sample)
        print(json.dumps(sample, ensure_ascii=False), flush=True)
        if i < args.expected_samples - 1:
            time.sleep(args.interval)
    valid = [r for r in records if "error" not in r]
    print("SUMMARY:", flush=True)
    print(json.dumps(summarize(valid), ensure_ascii=False, indent=2), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:1418/api/v1/runtime/health")
    ap.add_argument("--token-file", default="logs/.workbench_token")
    ap.add_argument("--out", default="logs/runtime-health-samples.jsonl")
    ap.add_argument("--expected-samples", type=int, default=10)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--interval", type=int, default=180)
    args = ap.parse_args()

    if args.watch:
        run_watch(args)
        return

    token = Path(args.token_file).read_text(encoding="utf-8").strip()
    sample = normalize(fetch(args.base_url, token))

    if args.dry_run:
        print("DRY-RUN (not appended):")
        print(json.dumps(sample, ensure_ascii=False, indent=2))
        return

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    prior = out.read_text(encoding="utf-8").splitlines() if out.exists() else []
    records = [json.loads(line) for line in prior]
    sample["index"] = len(records) + 1
    with out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(sample, ensure_ascii=False) + "\n")
    print(json.dumps(sample, ensure_ascii=False, indent=2))

    if sample["index"] >= args.expected_samples:
        records.append(sample)
        print("SUMMARY:")
        print(json.dumps(summarize(records), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
