"""系统指标采集层。

一次采样 = 一个 0.35s 的测量窗口 + 一轮 psutil 读数，整理成 :class:`Snapshot`。
所有阻塞调用都放在这里，调用方用 ``asyncio.to_thread`` 丢到线程池即可，不会卡住
AstrBot 的事件循环。

进程列表单独交给后台线程轮转采样：Windows 上逐个进程取 ``memory_info`` /
``cpu_times`` 可能每次要十几毫秒（受安全软件影响），全量遍历动辄数秒，
放在请求路径上会明显拖慢回复。

采集本身不依赖 AstrBot，可以脱离框架单独跑（见 ``.tools/preview.py``）。
"""

from __future__ import annotations

import os
import platform
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import psutil

#: CPU 占用率的测量窗口（秒）。太短读数会抖，太长指令响应会变慢。
SAMPLE_WINDOW = 0.35

#: Top 进程列表长度。
TOP_PROCESSES = 5

#: 后台进程采样的轮询间隔与单轮时间预算（秒）。
PROCESS_INTERVAL = 10.0
PROCESS_BUDGET = 2.0

#: 首轮预热：连续快跑几轮，尽快覆盖全部进程并拿到 CPU 基准。
PROCESS_WARMUP = 1.0
PROCESS_WARMUP_ROUNDS = 3

#: 进程数据超过这个时间未更新就不再展示。
PROCESS_STALE = 300.0

#: Top 列表里只统计最近这么久更新过的进程。
PROCESS_FRESH = 120.0

#: 这些名字不是真正的业务进程，不参与 Top 排名。
_IDLE_NAMES = {"system idle process", "idle", "system idle"}


@dataclass(slots=True)
class DiskUsage:
    """单个分区的占用情况。"""

    device: str
    mountpoint: str
    fstype: str
    total: int
    used: int
    free: int
    percent: float

    @property
    def label(self) -> str:
        """给卡片用的短标签，Windows 下就是盘符。"""
        if platform.system() == "Windows":
            return self.mountpoint.rstrip("\\/") or self.mountpoint
        return self.mountpoint


@dataclass(slots=True)
class ProcessInfo:
    """Top 进程条目。"""

    pid: int
    name: str
    memory: int
    memory_percent: float
    cpu_percent: float


@dataclass(slots=True)
class _ProcStat:
    """后台线程里保存的单个进程统计。"""

    name: str
    memory: int
    cpu: float
    stamp: float
    cpu_total: float


@dataclass(slots=True)
class Snapshot:
    """一次采样的完整结果。"""

    timestamp: datetime
    sample_ms: float

    hostname: str
    os_name: str
    os_version: str
    arch: str
    boot_time: datetime
    uptime: float

    cpu_model: str
    cpu_cores: int
    cpu_threads: int
    cpu_percent: float
    cpu_per_core: list[float]
    cpu_freq: float | None
    cpu_temp: float | None

    mem_total: int
    mem_used: int
    mem_available: int
    mem_percent: float
    swap_total: int
    swap_used: int
    swap_percent: float

    disks: list[DiskUsage]
    disk_read_speed: float
    disk_write_speed: float
    disk_read_total: int
    disk_write_total: int

    net_iface: str
    net_down_speed: float
    net_up_speed: float
    net_recv_total: int
    net_sent_total: int
    ip_addresses: list[str]

    load_avg: tuple[float, float, float] | None
    processes: list[ProcessInfo]

    astrbot_pid: int
    astrbot_mem: int
    astrbot_mem_percent: float
    astrbot_cpu: float
    astrbot_threads: int
    astrbot_uptime: float
    astrbot_version: str

    battery: dict[str, Any] | None
    history: list[tuple[float, float, float]] = field(default_factory=list)

    @property
    def system_disk(self) -> DiskUsage | None:
        """系统盘：优先取 AstrBot 当前工作目录所在的盘，其次取根分区。"""
        if platform.system() == "Windows":
            work_drive = os.path.splitdrive(os.getcwd())[0].upper()
            for disk in self.disks:
                if disk.label.upper().startswith(work_drive) and work_drive:
                    return disk
        for disk in self.disks:
            if disk.mountpoint in ("/", "/System/Volumes/Data"):
                return disk
        return self.disks[0] if self.disks else None


class _ProcessSampler:
    """后台轮转采样进程内存 / CPU。

    每轮最多花 ``budget`` 秒，从上次中断的位置继续，几轮之后覆盖全部进程；
    进程 CPU 用两次 ``cpu_times`` 的差值除以真实间隔算出，采样间隔较长也不会失真。
    """

    def __init__(self, cpu_threads: int, interval: float = PROCESS_INTERVAL, budget: float = PROCESS_BUDGET) -> None:
        self._threads = max(1, cpu_threads)
        self._interval = interval
        self._budget = budget
        self._stats: dict[int, _ProcStat] = {}
        self._lock = threading.Lock()
        self._cursor = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="azuresysinfo-procs", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        rounds = 0
        while not self._stop.is_set():
            try:
                self._collect_round()
            except Exception:  # noqa: BLE001 - 后台线程不能因为单次异常退出
                pass
            rounds += 1
            delay = PROCESS_WARMUP if rounds < PROCESS_WARMUP_ROUNDS else self._interval
            self._stop.wait(delay)

    def _collect_round(self) -> None:
        try:
            procs = list(psutil.process_iter(["pid", "name"]))
        except Exception:  # noqa: BLE001
            return
        total = len(procs)
        if not total:
            return

        # 上一轮的内存/CPU 头部进程先测，保证热点进程每轮都有新鲜读数；
        # 其余进程从上次中断的位置轮转，几轮覆盖一次全量。
        with self._lock:
            hot = {
                pid
                for pid, _ in sorted(
                    self._stats.items(),
                    key=lambda item: (item[1].cpu, item[1].memory),
                    reverse=True,
                )[:40]
            }
        hot_procs = [p for p in procs if p.info.get("pid") in hot]
        rest = [p for p in procs if p.info.get("pid") not in hot]
        start = self._cursor % len(rest) if rest else 0
        ordered = hot_procs + rest[start:] + rest[:start]

        deadline = time.perf_counter() + self._budget
        rest_pids = {p.info.get("pid") for p in rest}
        rest_consumed = 0
        for proc in ordered:
            if time.perf_counter() > deadline:
                break
            pid = proc.info.get("pid")
            if pid in rest_pids:
                rest_consumed += 1
            name = (proc.info.get("name") or "").removesuffix(".exe")
            if pid is None or pid in (0, 4) or not name or name.lower() in _IDLE_NAMES:
                continue
            try:
                memory = proc.memory_info().rss
                times = proc.cpu_times()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

            now = time.monotonic()
            total_cpu = times.user + times.system
            with self._lock:
                previous = self._stats.get(pid)
                if previous is not None:
                    span = now - previous.stamp
                    delta = total_cpu - previous.cpu_total
                    cpu = (delta / span * 100 / self._threads) if span > 0.5 else previous.cpu
                else:
                    cpu = 0.0
                self._stats[pid] = _ProcStat(
                    name=name or f"pid {pid}",
                    memory=memory,
                    cpu=max(0.0, min(100.0, cpu)),
                    stamp=now,
                    cpu_total=total_cpu,
                )

        with self._lock:
            if rest:
                self._cursor = (start + rest_consumed) % len(rest)
            # 进程已退出就把旧记录清掉，避免列表越积越多
            cutoff = time.monotonic() - PROCESS_STALE
            self._stats = {
                pid: stat for pid, stat in self._stats.items() if stat.stamp >= cutoff
            }

    def top(self, mem_total: int, limit: int = TOP_PROCESSES) -> list[ProcessInfo]:
        """按内存占用排序取前几名；CPU 占用相同时作为次序，并在列表中单独展示。"""
        cutoff = time.monotonic() - PROCESS_FRESH
        with self._lock:
            stats = [
                (pid, stat)
                for pid, stat in self._stats.items()
                if stat.stamp >= cutoff
            ]
        if not stats:
            return []
        stats.sort(key=lambda item: (item[1].memory, item[1].cpu), reverse=True)
        result: list[ProcessInfo] = []
        for pid, stat in stats[:limit]:
            result.append(
                ProcessInfo(
                    pid=pid,
                    name=stat.name,
                    memory=stat.memory,
                    memory_percent=stat.memory / mem_total * 100 if mem_total else 0.0,
                    cpu_percent=stat.cpu,
                )
            )
        return result


def _clean_cpu_name(raw: str) -> str:
    """把 WMI / cpuinfo 里的冗长 CPU 名整理成一行。"""
    text = " ".join(str(raw).split())
    for noise in ("(R)", "(TM)", "(tm)", "(r)"):
        text = text.replace(noise, "")
    text = text.replace(" CPU ", " ").replace(" Processor", "").strip()
    return text or "Unknown CPU"


def _read_cpu_model() -> str:
    """跨平台读取 CPU 型号。"""
    system = platform.system()
    try:
        if system == "Windows":
            import winreg

            key_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            return _clean_cpu_name(value)
        if system == "Linux":
            with open("/proc/cpuinfo", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.lower().startswith("model name"):
                        return _clean_cpu_name(line.split(":", 1)[1])
        if system == "Darwin":
            import subprocess

            out = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=3
            )
            return _clean_cpu_name(out)
    except Exception:  # noqa: BLE001 - 读不到就退回 platform.processor()
        pass
    return _clean_cpu_name(platform.processor() or platform.machine() or "Unknown CPU")


def _read_os() -> tuple[str, str]:
    """返回 (系统名, 版本号)。Windows 11 的 build 号映射成人话。"""
    system = platform.system()
    if system == "Windows":
        version = platform.version()
        build = 0
        try:
            build = int(version.split(".")[-1])
        except (ValueError, IndexError):
            pass
        name = "Windows 11" if build >= 22000 else "Windows 10"
        return name, f"Build {build}" if build else version
    if system == "Linux":
        pretty = ""
        try:
            with open("/etc/os-release", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("PRETTY_NAME="):
                        pretty = line.split("=", 1)[1].strip().strip('"')
                        break
        except OSError:
            pass
        return pretty or "Linux", platform.release()
    if system == "Darwin":
        return "macOS", platform.mac_ver()[0] or platform.release()
    return system or "Unknown", platform.release()


def _read_cpu_temp() -> float | None:
    """读取 CPU 温度；Windows / 多数虚拟机没有传感器时返回 None。"""
    getter = getattr(psutil, "sensors_temperatures", None)
    if getter is None:
        return None
    try:
        sensors = getter()
    except Exception:  # noqa: BLE001
        return None
    for entries in (sensors or {}).values():
        for entry in entries:
            if entry.current and 0 < entry.current < 150:
                return float(entry.current)
    return None


def _read_battery() -> dict[str, Any] | None:
    """读取电池状态，台式机返回 None。"""
    getter = getattr(psutil, "sensors_battery", None)
    if getter is None:
        return None
    try:
        battery = getter()
    except Exception:  # noqa: BLE001
        return None
    if battery is None:
        return None
    seconds = battery.secsleft
    if seconds in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
        seconds = None
    return {
        "percent": float(battery.percent),
        "plugged": bool(battery.power_plugged),
        "seconds_left": seconds,
    }


class SystemCollector:
    """带缓存与历史记录的采样器。

    缓存窗口内的重复请求直接复用上一次结果；历史记录供卡片底部趋势折线使用。
    """

    def __init__(self, history_points: int = 30) -> None:
        self._history: deque[tuple[float, float, float]] = deque(
            maxlen=max(6, history_points)
        )
        self._cache: dict[bool, tuple[float, Snapshot]] = {}
        self._lock = threading.Lock()

        self._cpu_model = _read_cpu_model()
        self._os_name, self._os_version = _read_os()
        self._cpu_cores = psutil.cpu_count(logical=False) or 1
        self._cpu_threads = psutil.cpu_count(logical=True) or self._cpu_cores
        self._boot_time = float(psutil.boot_time())
        self._astrbot = psutil.Process(os.getpid())
        self._astrbot_created = self._astrbot.create_time()
        self._astrbot_version = self._read_astrbot_version()

        self._processes = _ProcessSampler(self._cpu_threads)
        self._processes.start()

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _read_astrbot_version() -> str:
        try:
            from astrbot import __version__  # 只在框架内可用

            return str(__version__)
        except Exception:  # noqa: BLE001
            return ""

    def close(self) -> None:
        """停止后台采样线程。"""
        self._processes.stop()

    @staticmethod
    def _net_counters() -> dict[str, tuple[int, int]]:
        """{网卡名: (接收字节, 发送字节)}，跳过回环。"""
        result: dict[str, tuple[int, int]] = {}
        try:
            for name, counters in psutil.net_io_counters(pernic=True).items():
                if name.lower().startswith("loopback") or name == "lo":
                    continue
                result[name] = (counters.bytes_recv, counters.bytes_sent)
        except Exception:  # noqa: BLE001
            pass
        return result

    @staticmethod
    def _disk_counters() -> tuple[int, int]:
        try:
            io = psutil.disk_io_counters()
        except Exception:  # noqa: BLE001
            return (0, 0)
        if io is None:
            return (0, 0)
        return (io.read_bytes, io.write_bytes)

    @staticmethod
    def _partitions() -> list[DiskUsage]:
        disks: list[DiskUsage] = []
        try:
            partitions = psutil.disk_partitions(all=False)
        except Exception:  # noqa: BLE001
            return disks
        seen: set[str] = set()
        for part in partitions:
            if "cdrom" in part.opts or not part.fstype:
                continue
            if part.mountpoint in seen:
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except (PermissionError, OSError):
                continue
            if usage.total <= 0:
                continue
            seen.add(part.mountpoint)
            disks.append(
                DiskUsage(
                    device=part.device,
                    mountpoint=part.mountpoint,
                    fstype=part.fstype,
                    total=usage.total,
                    used=usage.used,
                    free=usage.free,
                    percent=float(usage.percent),
                )
            )
        disks.sort(key=lambda d: d.mountpoint)
        return disks

    @staticmethod
    def _ip_addresses(primary_iface: str) -> list[str]:
        """取主网卡的 IPv4，跳过 127.x / 169.254.x 这类无意义地址。"""
        addresses: list[str] = []
        try:
            for name, infos in psutil.net_if_addrs().items():
                if name != primary_iface:
                    continue
                for info in infos:
                    if info.family != socket.AF_INET:
                        continue
                    if info.address.startswith(("127.", "169.254.")):
                        continue
                    addresses.append(info.address)
        except Exception:  # noqa: BLE001
            pass
        if not addresses:
            try:
                host = socket.gethostbyname(socket.gethostname())
                if not host.startswith(("127.", "169.254.")):
                    addresses.append(host)
            except OSError:
                pass
        return addresses[:4]

    @staticmethod
    def _load_avg() -> tuple[float, float, float] | None:
        """Windows 没有真正的 load average（psutil 的实现还会慢几百毫秒），直接跳过。"""
        if platform.system() == "Windows":
            return None
        try:
            return tuple(round(v, 2) for v in psutil.getloadavg())  # type: ignore[return-value]
        except (AttributeError, OSError):
            return None

    # ------------------------------------------------------------------ 采样
    def sample(self, include_processes: bool = False, cache_ttl: float = 2.0) -> Snapshot:
        """采集一次。

        Args:
            include_processes: 是否附带 Top 进程列表（读后台采样缓存，本身不耗时）。
            cache_ttl: 该模式下的结果缓存秒数。
        """
        with self._lock:
            now = time.monotonic()
            cached = self._cache.get(include_processes)
            if cached is not None and now - cached[0] < cache_ttl:
                return cached[1]

            started = time.perf_counter()

            # 先读一次基线，让随后的读数代表这一个 0.35s 窗口
            psutil.cpu_percent(interval=None, percpu=True)
            self._astrbot.cpu_percent(None)
            net_before = self._net_counters()
            disk_before = self._disk_counters()

            time.sleep(SAMPLE_WINDOW)
            elapsed = max(0.05, time.perf_counter() - started)

            per_core = psutil.cpu_percent(interval=None, percpu=True)
            cpu_percent = sum(per_core) / len(per_core) if per_core else 0.0
            astrbot_cpu = self._astrbot.cpu_percent(None) / max(1, self._cpu_threads)

            net_after = self._net_counters()
            disk_after = self._disk_counters()

            primary = ""
            down_speed = up_speed = 0.0
            recv_total = sent_total = 0
            if net_after:
                primary = max(
                    net_after,
                    key=lambda name: net_after[name][0] + net_after[name][1],
                )
                recv_total, sent_total = net_after[primary]
                if primary in net_before:
                    down_speed = max(
                        0.0, (net_after[primary][0] - net_before[primary][0]) / elapsed
                    )
                    up_speed = max(
                        0.0, (net_after[primary][1] - net_before[primary][1]) / elapsed
                    )

            read_speed = max(0.0, (disk_after[0] - disk_before[0]) / elapsed)
            write_speed = max(0.0, (disk_after[1] - disk_before[1]) / elapsed)

            memory = psutil.virtual_memory()
            swap = psutil.swap_memory()

            try:
                freq = psutil.cpu_freq()
                cpu_freq = float(freq.current) if freq and freq.current else None
            except Exception:  # noqa: BLE001
                cpu_freq = None

            astrbot_mem = 0
            astrbot_threads = 0
            try:
                astrbot_mem = self._astrbot.memory_info().rss
                astrbot_threads = self._astrbot.num_threads()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

            boot = datetime.fromtimestamp(self._boot_time)
            now_ts = datetime.now()
            self._history.append((now_ts.timestamp(), cpu_percent, memory.percent))

            snapshot = Snapshot(
                timestamp=now_ts,
                sample_ms=(time.perf_counter() - started) * 1000,
                hostname=platform.node() or "localhost",
                os_name=self._os_name,
                os_version=self._os_version,
                arch=platform.machine(),
                boot_time=boot,
                uptime=max(0.0, time.time() - self._boot_time),
                cpu_model=self._cpu_model,
                cpu_cores=self._cpu_cores,
                cpu_threads=self._cpu_threads,
                cpu_percent=cpu_percent,
                cpu_per_core=[round(v, 1) for v in per_core],
                cpu_freq=cpu_freq,
                cpu_temp=_read_cpu_temp(),
                mem_total=memory.total,
                mem_used=memory.total - memory.available,
                mem_available=memory.available,
                mem_percent=float(memory.percent),
                swap_total=swap.total,
                swap_used=swap.used,
                swap_percent=float(swap.percent) if swap.total else 0.0,
                disks=self._partitions(),
                disk_read_speed=read_speed,
                disk_write_speed=write_speed,
                disk_read_total=disk_after[0],
                disk_write_total=disk_after[1],
                net_iface=primary,
                net_down_speed=down_speed,
                net_up_speed=up_speed,
                net_recv_total=recv_total,
                net_sent_total=sent_total,
                ip_addresses=self._ip_addresses(primary),
                load_avg=self._load_avg(),
                processes=(
                    self._processes.top(memory.total) if include_processes else []
                ),
                astrbot_pid=os.getpid(),
                astrbot_mem=astrbot_mem,
                astrbot_mem_percent=astrbot_mem / memory.total * 100
                if memory.total
                else 0.0,
                astrbot_cpu=max(0.0, astrbot_cpu),
                astrbot_threads=astrbot_threads,
                astrbot_uptime=max(0.0, time.time() - self._astrbot_created),
                astrbot_version=self._astrbot_version,
                battery=_read_battery(),
                history=list(self._history),
            )

            self._cache[include_processes] = (now, snapshot)
            return snapshot
