"""Synthetic screen-read benchmark. Never calls a real Herdr server."""
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pane_refresh import scan
from test_refresh import FakeHerdr, pane


for size, tabs in ((50, 5), (50, 50), (100, 10), (100, 100)):
    entries = [pane(f"wA:p{i}", str(UUID(int=i+1)), tab_id=f"wA:t{i % tabs}") for i in range(size)]
    h = FakeHerdr(entries, delay=0.012)
    results = {}
    for workers in (1, 8):
        durations = []
        for _ in range(3):
            start = perf_counter()
            rows = scan(h, workers=workers)
            durations.append(perf_counter() - start)
            assert [row.pane["pane_id"] for row in rows] == [entry["pane_id"] for entry in entries]
            assert all(row.eligible for row in rows)
        results[workers] = median(durations)
    print(f"{size:3} panes / {tabs:3} tabs: serial {results[1]:.3f}s, 8 readers {results[8]:.3f}s")
    assert not h.calls
