"""给采集流程的每一步计时，定位慢调用。"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402

from core import collector as col  # noqa: E402


def timed(label, fn):
    start = time.perf_counter()
    value = fn()
    print(f"{label:28s} {(time.perf_counter() - start) * 1000:8.1f} ms")
    return value


c = col.SystemCollector()
timed("cpu_percent prime", lambda: psutil.cpu_percent(interval=None, percpu=True))
timed("process_iter prime", lambda: [p.cpu_percent(None) for p in psutil.process_iter()])
timed("partitions", c._partitions)
timed("net_counters", c._net_counters)
timed("disk_io", c._disk_counters)
timed("cpu_freq", psutil.cpu_freq)
timed("getloadavg", psutil.getloadavg)
timed("sensors_temperatures", col._read_cpu_temp)
timed("sensors_battery", col._read_battery)
timed("top_processes", c._top_processes)
timed("sample (full)", lambda: c.sample(cache_ttl=0))
timed("sample (cached)", lambda: c.sample(cache_ttl=60))
