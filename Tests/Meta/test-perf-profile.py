#!/usr/bin/env python3

# Copyright (c) 2026-present, the Ladybird developers.
# SPDX-License-Identifier: BSD-2-Clause

import os
from pathlib import Path
import runpy
import unittest


SCRIPT = Path(os.environ["LADYBIRD_SOURCE_DIR"]) / "Meta" / "analyze-perf-profile.py"
summarize = runpy.run_path(str(SCRIPT))["summarize"]

RECORDING = """Style worker  5/7  10.000000001: task-clock:u:
    1000 [unknown] (/lib.so)
    1001 layout() (/lib with spaces.so)
    1002 layout() (/lib with spaces.so)

Style worker  5/7  10.000000002: task-clock:u: 1000 [unknown] ([unknown])

Other  6/6  10.000000003: task-clock:u: 1000 ignored() (/other.so)

Style worker  5/7  10.000000004: task-clock:u: 1001 outside() (/lib.so)
"""


class TestPerfProfile(unittest.TestCase):
    def test_keeps_unknown_samples_in_the_selected_window(self):
        result = summarize(RECORDING.splitlines(), pid=5, tid=7, start_ns=10_000_000_001, end_ns=10_000_000_004)
        self.assertEqual(result["samples"], 2)
        self.assertEqual(result["samples_by_tid"], {7: 2})
        self.assertEqual(result["samples_outside_interval"], 1)
        self.assertEqual(result["unknown_leaf_samples"], 2)
        self.assertEqual(result["unknown_stack_samples"], 1)
        self.assertEqual(result["top_leaf"], [])
        self.assertEqual(result["top_inclusive"], [{"symbol": "layout()", "module": "/lib with spaces.so", "samples": 1}])

    def test_keeps_parentheses_in_symbols_and_module_paths(self):
        symbol = "AK::Function<void ()>::Wrapper<void (Argument)>::call()"
        module = "/opt/Release (with symbols)/Compositor"
        rows = ["Compositor 5/7 10.000000001: task-clock:u:", f"    1000 {symbol} ({module})"]
        result = summarize(rows, pid=5)
        self.assertEqual(result["top_leaf"], [{"symbol": symbol, "module": module, "samples": 1}])

    def test_rejects_an_empty_selection_and_lost_records(self):
        with self.assertRaisesRegex(ValueError, "No matching CPU samples"):
            summarize(RECORDING.splitlines(), pid=42)
        with self.assertRaisesRegex(ValueError, "Unexpected perf output"):
            summarize((RECORDING + "PERF_RECORD_LOST lost 8\n").splitlines(), pid=5)

    def test_rejects_multiple_clock_events(self):
        with self.assertRaisesRegex(ValueError, "multiple clock events"):
            summarize((RECORDING + "Style worker 5/7 11.000000000: cpu-clock:u: 1000 leaf (/lib.so)\n").splitlines(), pid=5)


if __name__ == "__main__":
    unittest.main()
