#!/usr/bin/env python3

# Copyright (c) 2026-present, the Ladybird developers.
# SPDX-License-Identifier: BSD-2-Clause

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess


HEADER = re.compile(r"\s*.+?\s+(\d+)\s*/\s*(\d+)\s+(\d+)\.(\d{9}):\s+((?:task-clock|cpu-clock)(?::u)?):\s*(.*?)\s*$")
FRAME = re.compile(r"\s*(?:=>\s+)?[0-9a-fA-F]+\s+(.+\))\s*$")
UNKNOWN = {"[unknown]", "unknown", "??"}


def parse_frame(line):
    match = FRAME.fullmatch(line)
    if not match:
        return None
    label = match[1]
    # C++ symbols and module paths can both contain parentheses.
    depth = 1
    for index in range(len(label) - 2, 0, -1):
        if label[index] == ")":
            depth += 1
        elif label[index] == "(":
            depth -= 1
            if depth == 0:
                if label[index - 1] == " ":
                    return label[:index - 1], label[index + 1:-1]
                return None
    return None


def samples(lines):
    sample = None
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        header = HEADER.fullmatch(line)
        if header:
            if sample is not None:
                yield sample
            pid, tid, seconds, nanoseconds, event, leaf = header.groups()
            stack = []
            sample = (int(pid), int(tid), int(seconds) * 10**9 + int(nanoseconds), event, stack)
            if not leaf:
                continue
            line = leaf
        frame = parse_frame(line)
        if sample is None or frame is None:
            raise ValueError(f"Unexpected perf output on line {number} (unsupported event, lost record, or invalid stack)")
        stack.append(frame)
    if sample is not None:
        yield sample


def summarize(lines, pid, tid=None, start_ns=None, end_ns=None, limit=15):
    threads, leaves, inclusive = Counter(), Counter(), Counter()
    unknown_leaf = unknown_stack = outside = 0
    event = first_ns = last_ns = None
    for process, thread, time_ns, kind, stack in samples(lines):
        if process != pid or (tid is not None and thread != tid):
            continue
        if start_ns is not None and not start_ns <= time_ns < end_ns:
            outside += 1
            continue
        if event is not None and event != kind:
            raise ValueError("Selected samples contain multiple clock events")
        event = kind
        first_ns = time_ns if first_ns is None else min(first_ns, time_ns)
        last_ns = time_ns if last_ns is None else max(last_ns, time_ns)
        threads[thread] += 1
        known = {(symbol, module) for symbol, module in stack if symbol not in UNKNOWN}
        if not known:
            unknown_stack += 1
        if not stack or stack[0][0] in UNKNOWN:
            unknown_leaf += 1
        else:
            leaves[stack[0]] += 1
        inclusive.update(sorted(known))

    if not threads:
        raise ValueError("No matching CPU samples for the selected process, thread, and interval")

    def top(counts):
        return [{"symbol": symbol, "module": module, "samples": count}
                for (symbol, module), count in counts.most_common(limit)]

    return {
        "pid": pid, "tid": tid, "start_ns": start_ns, "end_ns": end_ns,
        "first_sample_ns": first_ns, "last_sample_ns": last_ns, "event": event,
        "samples": sum(threads.values()), "samples_by_tid": dict(sorted(threads.items())),
        "samples_outside_interval": outside, "unknown_leaf_samples": unknown_leaf,
        "unknown_stack_samples": unknown_stack, "top_leaf": top(leaves), "top_inclusive": top(inclusive),
    }


def main():
    parser = argparse.ArgumentParser(description="Summarize an existing Linux perf CPU-clock or task-clock recording")
    parser.add_argument("recording", type=Path)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--tid", type=int)
    parser.add_argument("--start-ns", type=int, help="Inclusive timestamp on the recording's clock")
    parser.add_argument("--end-ns", type=int, help="Exclusive timestamp on the recording's clock")
    parser.add_argument("--top", type=int, default=15)
    args = parser.parse_args()
    if args.pid <= 0 or (args.tid is not None and args.tid <= 0) or args.top <= 0:
        parser.error("PID, TID, and top count must be positive")
    if (args.start_ns is not None or args.end_ns is not None) and (
        args.start_ns is None or args.end_ns is None or not 0 <= args.start_ns < args.end_ns
    ):
        parser.error("Specify both bounds with 0 <= start < end")
    if not args.recording.is_file():
        parser.error("Recording must be an existing regular file")

    env = dict(os.environ, LC_ALL="C", DEBUGINFOD_URLS="")
    command = ["perf", "script", "--ns", "--no-inline", "--show-lost-events", "-F",
               "comm,pid,tid,time,event,ip,sym,dso", "-i", str(args.recording)]
    try:
        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, encoding="utf-8", errors="replace") as perf:
            try:
                result = summarize(perf.stdout, args.pid, args.tid, args.start_ns, args.end_ns, args.top)
            except ValueError:
                perf.stdout.close()
                raise
            if perf.wait():
                raise ValueError("perf script failed")
        digest = sha256()
        with args.recording.open("rb") as recording:
            for block in iter(lambda: recording.read(1024 * 1024), b""):
                digest.update(block)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    result["recording_sha256"] = digest.hexdigest()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
