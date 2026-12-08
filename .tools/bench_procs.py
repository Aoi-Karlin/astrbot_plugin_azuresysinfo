"""拆解 process_iter 各步骤耗时。"""

import time

import psutil


def bench(label, fn, repeat=1):
    best = 1e9
    for _ in range(repeat):
        start = time.perf_counter()
        result = fn()
        best = min(best, time.perf_counter() - start)
    count = len(result) if hasattr(result, "__len__") else "-"
    print(f"{label:44s} {best * 1000:8.1f} ms  n={count}")
    return result


procs = bench("list(process_iter())", lambda: list(psutil.process_iter()))
bench("list(process_iter(['pid','name']))", lambda: list(psutil.process_iter(["pid", "name"])))
bench(
    "list(process_iter(['pid','name','memory_info']))",
    lambda: list(psutil.process_iter(["pid", "name", "memory_info"])),
)

sample = procs[:40]
start = time.perf_counter()
for p in sample:
    try:
        p.cpu_percent(None)
    except Exception:
        pass
print(f"{'cpu_percent on 40 procs':44s} {(time.perf_counter() - start) * 1000:8.1f} ms")

start = time.perf_counter()
for p in sample:
    try:
        p.memory_info()
    except Exception:
        pass
print(f"{'memory_info on 40 procs':44s} {(time.perf_counter() - start) * 1000:8.1f} ms")

# 找出最慢的单个进程
worst = []
for p in procs[:60]:
    t0 = time.perf_counter()
    try:
        p.name()
        p.memory_info()
        p.cpu_percent(None)
    except Exception:
        pass
    worst.append(((time.perf_counter() - t0) * 1000, p.pid))
worst.sort(reverse=True)
print("slowest procs (ms, pid):", [(round(ms, 1), pid) for ms, pid in worst[:8]])
print("pid 0 exists:", any(p.pid == 0 for p in procs))
