
#!/usr/bin/env python3
"""
Week 19 - Atlas Operating System Simulator

An educational operating-system kernel simulator.

Subsystems:
    1. Process manager and PCB
    2. CPU scheduler: Round Robin and Priority
    3. Context switching
    4. Virtual memory with FIFO and LRU page replacement
    5. Simulated filesystem
    6. System call interface
    7. Resource allocation and deadlock detection
    8. Kernel event logging
    9. Interactive shell

Run:
    python Week19_AtlasOperatingSystem.py

Example shell commands:
    help
    process create worker 8 2
    process create compiler 12 1
    process list
    scheduler algorithm rr
    scheduler tick 10
    memory allocate 1 4
    memory access 1 2
    memory stats
    fs mkdir /home
    fs write /home/notes.txt "Hello Atlas"
    fs read /home/notes.txt
    resource define printer 1
    resource acquire 1 printer
    resource release 1 printer
    deadlock
    kernel status
    kernel log
    exit
"""

from __future__ import annotations

import argparse
import shlex
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePosixPath
from typing import Any


# ============================================================
# Exceptions
# ============================================================

class KernelError(Exception):
    """Base exception for kernel operations."""


class ProcessError(KernelError):
    pass


class MemoryError(KernelError):
    pass


class FileSystemError(KernelError):
    pass


class ResourceError(KernelError):
    pass


# ============================================================
# Kernel event logger
# ============================================================

@dataclass
class KernelEvent:
    timestamp: float
    category: str
    message: str


class EventLogger:
    def __init__(self, max_events: int = 1000):
        self.events: deque[KernelEvent] = deque(maxlen=max_events)

    def log(self, category: str, message: str):
        self.events.append(
            KernelEvent(time.time(), category.upper(), message)
        )

    def show(self, limit: int = 30, category: str | None = None):
        selected = list(self.events)

        if category:
            selected = [
                event for event in selected
                if event.category == category.upper()
            ]

        for event in selected[-limit:]:
            timestamp = time.strftime(
                "%H:%M:%S",
                time.localtime(event.timestamp),
            )
            print(
                f"[{timestamp}] "
                f"[{event.category:<8}] {event.message}"
            )

        if not selected:
            print("No matching kernel events.")


# ============================================================
# Process management
# ============================================================

class ProcessState(Enum):
    NEW = "NEW"
    READY = "READY"
    RUNNING = "RUNNING"
    BLOCKED = "BLOCKED"
    TERMINATED = "TERMINATED"


@dataclass
class PCB:
    pid: int
    name: str
    total_burst: int
    remaining_burst: int
    priority: int
    state: ProcessState = ProcessState.NEW
    executed: int = 0
    waiting_time: int = 0
    turnaround_time: int = 0
    arrival_time: int = 0
    finish_time: int | None = None
    memory_pages: set[int] = field(default_factory=set)
    held_resources: dict[str, int] = field(default_factory=dict)
    waiting_for: str | None = None


class ProcessManager:
    def __init__(self, logger: EventLogger):
        self.logger = logger
        self.processes: dict[int, PCB] = {}
        self.next_pid = 1
        self.clock = 0

    def create(self, name: str, burst: int, priority: int = 5) -> PCB:
        if burst <= 0:
            raise ProcessError("CPU burst must be positive.")

        if priority < 1 or priority > 10:
            raise ProcessError("Priority must be between 1 and 10.")

        if any(
            process.name == name
            and process.state != ProcessState.TERMINATED
            for process in self.processes.values()
        ):
            raise ProcessError(f"Active process named '{name}' already exists.")

        process = PCB(
            pid=self.next_pid,
            name=name,
            total_burst=burst,
            remaining_burst=burst,
            priority=priority,
            arrival_time=self.clock,
        )

        self.processes[process.pid] = process
        self.next_pid += 1

        process.state = ProcessState.READY
        self.logger.log(
            "PROCESS",
            f"Created PID {process.pid}: {name}, burst={burst}, priority={priority}",
        )

        return process

    def get(self, pid: int) -> PCB:
        if pid not in self.processes:
            raise ProcessError(f"Unknown PID: {pid}")
        return self.processes[pid]

    def terminate(self, pid: int):
        process = self.get(pid)

        if process.state == ProcessState.TERMINATED:
            raise ProcessError(f"PID {pid} is already terminated.")

        process.state = ProcessState.TERMINATED
        process.finish_time = self.clock
        process.turnaround_time = (
            process.finish_time - process.arrival_time
        )

        self.logger.log("PROCESS", f"PID {pid} terminated.")

    def block(self, pid: int, reason: str):
        process = self.get(pid)

        if process.state not in (
            ProcessState.READY,
            ProcessState.RUNNING,
        ):
            raise ProcessError(
                f"Cannot block PID {pid} from state {process.state.value}."
            )

        process.state = ProcessState.BLOCKED
        process.waiting_for = reason

        self.logger.log(
            "PROCESS",
            f"PID {pid} blocked: {reason}",
        )

    def unblock(self, pid: int):
        process = self.get(pid)

        if process.state != ProcessState.BLOCKED:
            raise ProcessError(f"PID {pid} is not blocked.")

        process.state = ProcessState.READY
        process.waiting_for = None

        self.logger.log("PROCESS", f"PID {pid} became READY.")

    def list_processes(self):
        print(
            f"{'PID':<5} {'NAME':<16} {'STATE':<12} "
            f"{'BURST':<8} {'LEFT':<7} {'PRIORITY':<9}"
        )
        print("-" * 70)

        for process in self.processes.values():
            print(
                f"{process.pid:<5} "
                f"{process.name:<16} "
                f"{process.state.value:<12} "
                f"{process.total_burst:<8} "
                f"{process.remaining_burst:<7} "
                f"{process.priority:<9}"
            )

    def ready_processes(self) -> list[PCB]:
        return [
            process
            for process in self.processes.values()
            if process.state == ProcessState.READY
        ]


# ============================================================
# CPU scheduler
# ============================================================

class Scheduler:
    def __init__(
        self,
        manager: ProcessManager,
        logger: EventLogger,
        quantum: int = 3,
    ):
        self.manager = manager
        self.logger = logger
        self.quantum = quantum
        self.algorithm = "rr"
        self.current_pid: int | None = None
        self.quantum_used = 0
        self.context_switches = 0
        self.total_cpu_ticks = 0
        self.idle_ticks = 0
        self.round_robin_queue: deque[int] = deque()

    def set_algorithm(self, algorithm: str):
        algorithm = algorithm.lower()

        if algorithm not in ("rr", "priority", "fcfs"):
            raise KernelError(
                "Supported algorithms: rr, priority, fcfs."
            )

        self.algorithm = algorithm
        self.current_pid = None
        self.quantum_used = 0
        self.round_robin_queue.clear()

        self.logger.log(
            "SCHEDULER",
            f"Scheduling algorithm changed to {algorithm.upper()}",
        )

    def set_quantum(self, quantum: int):
        if quantum <= 0:
            raise KernelError("Quantum must be positive.")

        self.quantum = quantum
        self.logger.log(
            "SCHEDULER",
            f"Round Robin quantum set to {quantum}",
        )

    def enqueue_ready_processes(self):
        known = set(self.round_robin_queue)

        if self.current_pid is not None:
            known.add(self.current_pid)

        for process in self.manager.ready_processes():
            if process.pid not in known:
                self.round_robin_queue.append(process.pid)

    def choose_next(self) -> PCB | None:
        ready = self.manager.ready_processes()

        if not ready:
            return None

        if self.algorithm == "priority":
            return min(
                ready,
                key=lambda process: (
                    process.priority,
                    process.arrival_time,
                    process.pid,
                ),
            )

        if self.algorithm == "fcfs":
            return min(
                ready,
                key=lambda process: (
                    process.arrival_time,
                    process.pid,
                ),
            )

        self.enqueue_ready_processes()

        while self.round_robin_queue:
            pid = self.round_robin_queue.popleft()

            process = self.manager.processes.get(pid)

            if process and process.state == ProcessState.READY:
                return process

        return None

    def dispatch(self):
        if self.current_pid is not None:
            current = self.manager.get(self.current_pid)

            if current.state == ProcessState.RUNNING:
                return current

        next_process = self.choose_next()

        if next_process is None:
            self.current_pid = None
            return None

        self.current_pid = next_process.pid
        self.quantum_used = 0
        next_process.state = ProcessState.RUNNING
        self.context_switches += 1

        self.logger.log(
            "SCHEDULER",
            f"Context switch -> PID {next_process.pid} ({next_process.name})",
        )

        return next_process

    def tick(self, count: int = 1):
        if count <= 0:
            raise KernelError("Tick count must be positive.")

        for _ in range(count):
            process = self.dispatch()

            self.manager.clock += 1
            self.total_cpu_ticks += 1

            for other in self.manager.ready_processes():
                other.waiting_time += 1

            if process is None:
                self.idle_ticks += 1
                self.logger.log("CPU", "CPU idle.")
                continue

            process.remaining_burst -= 1
            process.executed += 1
            self.quantum_used += 1

            self.logger.log(
                "CPU",
                f"Executed PID {process.pid}; "
                f"remaining={process.remaining_burst}",
            )

            if process.remaining_burst <= 0:
                process.state = ProcessState.TERMINATED
                process.finish_time = self.manager.clock
                process.turnaround_time = (
                    process.finish_time - process.arrival_time
                )

                self.logger.log(
                    "PROCESS",
                    f"PID {process.pid} completed execution.",
                )

                self.current_pid = None
                self.quantum_used = 0
                continue

            if (
                self.algorithm == "rr"
                and self.quantum_used >= self.quantum
            ):
                process.state = ProcessState.READY
                self.round_robin_queue.append(process.pid)

                self.logger.log(
                    "SCHEDULER",
                    f"Quantum expired for PID {process.pid}.",
                )

                self.current_pid = None
                self.quantum_used = 0

            elif self.algorithm == "priority":
                higher_priority = [
                    candidate
                    for candidate in self.manager.ready_processes()
                    if candidate.priority < process.priority
                ]

                if higher_priority:
                    process.state = ProcessState.READY
                    self.current_pid = None
                    self.quantum_used = 0

    def show_stats(self):
        completed = [
            process
            for process in self.manager.processes.values()
            if process.state == ProcessState.TERMINATED
            and process.finish_time is not None
        ]

        print(f"Algorithm:        {self.algorithm.upper()}")
        print(f"Clock:            {self.manager.clock}")
        print(f"CPU ticks:        {self.total_cpu_ticks}")
        print(f"Idle ticks:       {self.idle_ticks}")
        print(f"Context switches: {self.context_switches}")

        if completed:
            average_waiting = sum(
                process.waiting_time for process in completed
            ) / len(completed)

            average_turnaround = sum(
                process.turnaround_time for process in completed
            ) / len(completed)

            print(f"Average waiting:  {average_waiting:.2f}")
            print(f"Average turnaround: {average_turnaround:.2f}")

        else:
            print("No completed processes yet.")


# ============================================================
# Virtual memory manager
# ============================================================

@dataclass
class Page:
    pid: int
    page_number: int
    loaded_at: int
    last_access: int
    dirty: bool = False


class VirtualMemory:
    def __init__(
        self,
        logger: EventLogger,
        frame_count: int = 8,
        page_size: int = 4096,
        algorithm: str = "lru",
    ):
        if frame_count <= 0:
            raise MemoryError("Frame count must be positive.")

        self.logger = logger
        self.frame_count = frame_count
        self.page_size = page_size
        self.algorithm = algorithm.lower()

        if self.algorithm not in ("fifo", "lru"):
            raise MemoryError("Replacement policy must be FIFO or LRU.")

        self.frames: list[Page | None] = [None] * frame_count
        self.clock = 0

        self.page_faults = 0
        self.page_hits = 0
        self.evictions = 0

    def page_key(self, pid: int, page_number: int):
        return pid, page_number

    def find_frame(self, pid: int, page_number: int) -> int | None:
        for index, page in enumerate(self.frames):
            if (
                page is not None
                and page.pid == pid
                and page.page_number == page_number
            ):
                return index

        return None

    def allocate(self, pid: int, page_count: int):
        if page_count <= 0:
            raise MemoryError("Page count must be positive.")

        allocated = []

        for page_number in range(page_count):
            frame = self.access(pid, page_number)
            allocated.append(frame)

        return allocated

    def choose_victim(self) -> int:
        candidates = [
            (index, page)
            for index, page in enumerate(self.frames)
            if page is not None
        ]

        if not candidates:
            raise MemoryError("No page available for replacement.")

        if self.algorithm == "fifo":
            return min(
                candidates,
                key=lambda item: item[1].loaded_at,
            )[0]

        return min(
            candidates,
            key=lambda item: item[1].last_access,
        )[0]

    def access(
        self,
        pid: int,
        page_number: int,
        write: bool = False,
    ) -> int:
        if page_number < 0:
            raise MemoryError("Page number cannot be negative.")

        self.clock += 1
        frame_index = self.find_frame(pid, page_number)

        if frame_index is not None:
            self.page_hits += 1
            page = self.frames[frame_index]
            page.last_access = self.clock

            if write:
                page.dirty = True

            self.logger.log(
                "MEMORY",
                f"Page hit: PID {pid}, page {page_number}, frame {frame_index}",
            )

            return frame_index

        self.page_faults += 1

        free_frames = [
            index
            for index, page in enumerate(self.frames)
            if page is None
        ]

        if free_frames:
            frame_index = free_frames[0]
        else:
            frame_index = self.choose_victim()
            victim = self.frames[frame_index]

            self.evictions += 1

            self.logger.log(
                "MEMORY",
                f"Evicted PID {victim.pid}, page {victim.page_number} "
                f"from frame {frame_index}",
            )

        self.frames[frame_index] = Page(
            pid=pid,
            page_number=page_number,
            loaded_at=self.clock,
            last_access=self.clock,
            dirty=write,
        )

        self.logger.log(
            "MEMORY",
            f"Page fault: loaded PID {pid}, page {page_number} "
            f"into frame {frame_index}",
        )

        return frame_index

    def free_process(self, pid: int):
        freed = 0

        for index, page in enumerate(self.frames):
            if page is not None and page.pid == pid:
                self.frames[index] = None
                freed += 1

        self.logger.log(
            "MEMORY",
            f"Released {freed} frame(s) belonging to PID {pid}",
        )

    def show_frames(self):
        print(
            f"{'FRAME':<8} {'PID':<8} {'PAGE':<8} "
            f"{'DIRTY':<8} {'LAST ACCESS'}"
        )
        print("-" * 55)

        for index, page in enumerate(self.frames):
            if page is None:
                print(f"{index:<8} {'FREE':<8}")
            else:
                print(
                    f"{index:<8} "
                    f"{page.pid:<8} "
                    f"{page.page_number:<8} "
                    f"{str(page.dirty):<8} "
                    f"{page.last_access}"
                )

    def show_stats(self):
        total = self.page_hits + self.page_faults
        hit_ratio = self.page_hits / total if total else 0

        print(f"Frames:       {self.frame_count}")
        print(f"Policy:       {self.algorithm.upper()}")
        print(f"Page hits:    {self.page_hits}")
        print(f"Page faults:  {self.page_faults}")
        print(f"Evictions:    {self.evictions}")
        print(f"Hit ratio:    {hit_ratio:.2%}")


# ============================================================
# Simulated filesystem
# ============================================================

@dataclass
class FileNode:
    name: str
    is_directory: bool
    content: str = ""
    children: dict[str, "FileNode"] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)

    @property
    def size(self) -> int:
        if self.is_directory:
            return 0
        return len(self.content.encode("utf-8"))


class VirtualFileSystem:
    def __init__(self, logger: EventLogger):
        self.logger = logger
        self.root = FileNode("/", True)

    def normalize(self, path: str) -> list[str]:
        if not path:
            raise FileSystemError("Path cannot be empty.")

        if not path.startswith("/"):
            path = "/" + path

        parts = []

        for part in PurePosixPath(path).parts:
            if part in ("/", ".", ""):
                continue

            if part == "..":
                if parts:
                    parts.pop()
                continue

            if "\0" in part:
                raise FileSystemError("Invalid null character in path.")

            parts.append(part)

        return parts

    def resolve(
        self,
        path: str,
        create_parent: bool = False,
    ) -> tuple[FileNode, str]:
        parts = self.normalize(path)

        if not parts:
            return self.root, ""

        node = self.root

        for part in parts[:-1]:
            if part not in node.children:
                raise FileSystemError(
                    f"Directory does not exist: {part}"
                )

            node = node.children[part]

            if not node.is_directory:
                raise FileSystemError(
                    f"'{part}' is not a directory."
                )

        return node, parts[-1]

    def mkdir(self, path: str):
        parent, name = self.resolve(path)

        if not name:
            raise FileSystemError("Root directory already exists.")

        if name in parent.children:
            raise FileSystemError(f"Path already exists: {path}")

        parent.children[name] = FileNode(name, True)

        self.logger.log("FILESYSTEM", f"Created directory {path}")

    def write(self, path: str, content: str, append: bool = False):
        parent, name = self.resolve(path)

        if not name:
            raise FileSystemError("Cannot write to root directory.")

        existing = parent.children.get(name)

        if existing and existing.is_directory:
            raise FileSystemError("Cannot write to a directory.")

        if existing is None:
            existing = FileNode(name, False)
            parent.children[name] = existing

        existing.content = (
            existing.content + content
            if append
            else content
        )
        existing.modified_at = time.time()

        self.logger.log(
            "FILESYSTEM",
            f"Wrote {existing.size} bytes to {path}",
        )

    def read(self, path: str) -> str:
        parent, name = self.resolve(path)

        if not name:
            raise FileSystemError("Cannot read root directory.")

        node = parent.children.get(name)

        if node is None:
            raise FileSystemError(f"File not found: {path}")

        if node.is_directory:
            raise FileSystemError("Cannot read a directory as a file.")

        return node.content

    def ls(self, path: str = "/"):
        parts = self.normalize(path)
        node = self.root

        for part in parts:
            if part not in node.children:
                raise FileSystemError(f"Path not found: {path}")
            node = node.children[part]

        if not node.is_directory:
            print(f"{node.name} ({node.size} bytes)")
            return

        print(f"Directory: {path}")

        for name, child in sorted(node.children.items()):
            marker = "<DIR>" if child.is_directory else "FILE"
            size = "-" if child.is_directory else str(child.size)
            print(f"{marker:<8} {size:>8}  {name}")

    def remove(self, path: str, recursive: bool = False):
        parent, name = self.resolve(path)

        if not name:
            raise FileSystemError("Cannot remove root directory.")

        node = parent.children.get(name)

        if node is None:
            raise FileSystemError(f"Path not found: {path}")

        if node.is_directory and node.children and not recursive:
            raise FileSystemError(
                "Directory is not empty. Use recursive removal."
            )

        del parent.children[name]
        self.logger.log("FILESYSTEM", f"Removed {path}")

    def tree(self, node: FileNode | None = None, prefix: str = ""):
        node = node or self.root

        for index, (name, child) in enumerate(
            sorted(node.children.items())
        ):
            last = index == len(node.children) - 1
            connector = "└── " if last else "├── "

            suffix = "/" if child.is_directory else ""
            print(prefix + connector + name + suffix)

            if child.is_directory:
                extension = "    " if last else "│   "
                self.tree(child, prefix + extension)

    def usage(self, node: FileNode | None = None) -> int:
        node = node or self.root

        if not node.is_directory:
            return node.size

        return sum(
            self.usage(child)
            for child in node.children.values()
        )


# ============================================================
# Resource manager and deadlock detection
# ============================================================

class ResourceManager:
    """
    Resource allocation graph.

    Each process can hold resources and wait for additional units.
    The detector builds a wait-for graph and searches for cycles.
    """

    def __init__(
        self,
        manager: ProcessManager,
        logger: EventLogger,
    ):
        self.manager = manager
        self.logger = logger
        self.capacity: dict[str, int] = {}
        self.available: dict[str, int] = {}
        self.allocations: dict[int, dict[str, int]] = {}
        self.requests: dict[int, dict[str, int]] = {}

    def define(self, name: str, units: int):
        if units <= 0:
            raise ResourceError("Resource capacity must be positive.")

        if name in self.capacity:
            raise ResourceError(f"Resource already defined: {name}")

        self.capacity[name] = units
        self.available[name] = units

        self.logger.log(
            "RESOURCE",
            f"Defined resource '{name}' with {units} unit(s)",
        )

    def acquire(self, pid: int, name: str, units: int = 1):
        process = self.manager.get(pid)

        if process.state == ProcessState.TERMINATED:
            raise ResourceError("Terminated processes cannot acquire resources.")

        if name not in self.capacity:
            raise ResourceError(f"Unknown resource: {name}")

        if units <= 0:
            raise ResourceError("Requested units must be positive.")

        if units > self.capacity[name]:
            raise ResourceError(
                "Request exceeds total resource capacity."
            )

        if self.available[name] >= units:
            self.available[name] -= units

            allocation = self.allocations.setdefault(pid, {})
            allocation[name] = allocation.get(name, 0) + units

            process.held_resources[name] = (
                process.held_resources.get(name, 0) + units
            )

            self.logger.log(
                "RESOURCE",
                f"PID {pid} acquired {units} unit(s) of {name}",
            )

            return True

        request = self.requests.setdefault(pid, {})
        request[name] = request.get(name, 0) + units

        if process.state != ProcessState.BLOCKED:
            self.manager.block(pid, f"resource:{name}")

        self.logger.log(
            "RESOURCE",
            f"PID {pid} waiting for {units} unit(s) of {name}",
        )

        return False

    def release(self, pid: int, name: str, units: int = 1):
        allocation = self.allocations.get(pid, {})
        held = allocation.get(name, 0)

        if units <= 0 or units > held:
            raise ResourceError(
                f"PID {pid} does not hold {units} unit(s) of {name}."
            )

        allocation[name] -= units
        self.available[name] += units

        if allocation[name] == 0:
            del allocation[name]

        process = self.manager.get(pid)
        process.held_resources[name] = (
            process.held_resources.get(name, 0) - units
        )

        if process.held_resources[name] <= 0:
            process.held_resources.pop(name, None)

        self.logger.log(
            "RESOURCE",
            f"PID {pid} released {units} unit(s) of {name}",
        )

        self.try_grant_waiting()

    def try_grant_waiting(self):
        for pid in sorted(list(self.requests)):
            request = self.requests.get(pid, {})

            for name, units in list(request.items()):
                if self.available.get(name, 0) < units:
                    continue

                self.available[name] -= units

                allocation = self.allocations.setdefault(pid, {})
                allocation[name] = allocation.get(name, 0) + units

                process = self.manager.get(pid)
                process.held_resources[name] = (
                    process.held_resources.get(name, 0) + units
                )

                del request[name]

                if not request:
                    self.requests.pop(pid, None)

                    if process.state == ProcessState.BLOCKED:
                        self.manager.unblock(pid)

                self.logger.log(
                    "RESOURCE",
                    f"Granted waiting request: PID {pid}, {name}",
                )

    def release_all(self, pid: int):
        allocation = self.allocations.pop(pid, {})

        for name, units in allocation.items():
            self.available[name] += units

        self.requests.pop(pid, None)

        process = self.manager.get(pid)
        process.held_resources.clear()
        process.waiting_for = None

        self.try_grant_waiting()

    def wait_for_graph(self) -> dict[int, set[int]]:
        graph: dict[int, set[int]] = {}

        for waiting_pid, requests in self.requests.items():
            graph.setdefault(waiting_pid, set())

            for resource_name, requested_units in requests.items():
                holders = []

                for holder_pid, allocation in self.allocations.items():
                    if allocation.get(resource_name, 0) > 0:
                        holders.append(holder_pid)

                for holder_pid in holders:
                    if holder_pid != waiting_pid:
                        graph[waiting_pid].add(holder_pid)

        return graph

    def detect_deadlocks(self) -> list[list[int]]:
        graph = self.wait_for_graph()

        visited = set()
        active = set()
        stack = []
        cycles = []

        def dfs(node: int):
            visited.add(node)
            active.add(node)
            stack.append(node)

            for neighbor in graph.get(node, set()):
                if neighbor not in visited:
                    dfs(neighbor)

                elif neighbor in active:
                    start = stack.index(neighbor)
                    cycle = stack[start:] + [neighbor]

                    normalized = tuple(cycle)

                    if normalized not in {
                        tuple(existing) for existing in cycles
                    }:
                        cycles.append(cycle)

            stack.pop()
            active.remove(node)

        for node in graph:
            if node not in visited:
                dfs(node)

        return cycles

    def show(self):
        print("Resource capacities:")

        for name in self.capacity:
            print(
                f"  {name}: "
                f"{self.available[name]} available / "
                f"{self.capacity[name]} total"
            )

        print("\nAllocations:")

        if not self.allocations:
            print("  None")

        for pid, allocation in self.allocations.items():
            print(f"  PID {pid}: {allocation}")

        print("\nPending requests:")

        if not self.requests:
            print("  None")

        for pid, request in self.requests.items():
            print(f"  PID {pid}: {request}")


# ============================================================
# Kernel
# ============================================================

class AtlasKernel:
    def __init__(
        self,
        frame_count: int = 8,
        quantum: int = 3,
        memory_policy: str = "lru",
    ):
        self.logger = EventLogger()

        self.processes = ProcessManager(self.logger)

        self.scheduler = Scheduler(
            self.processes,
            self.logger,
            quantum,
        )

        self.memory = VirtualMemory(
            self.logger,
            frame_count,
            algorithm=memory_policy,
        )

        self.filesystem = VirtualFileSystem(self.logger)

        self.resources = ResourceManager(
            self.processes,
            self.logger,
        )

        self.boot_time = time.time()
        self.syscall_count = 0

        self.logger.log(
            "KERNEL",
            "Atlas kernel initialized successfully.",
        )

    def syscall(self, name: str, *args):
        self.syscall_count += 1

        self.logger.log(
            "SYSCALL",
            f"{name}({', '.join(map(str, args))})",
        )

        if name == "process_create":
            return self.processes.create(*args)

        if name == "memory_access":
            return self.memory.access(*args)

        if name == "file_read":
            return self.filesystem.read(*args)

        if name == "file_write":
            return self.filesystem.write(*args)

        if name == "resource_acquire":
            return self.resources.acquire(*args)

        if name == "resource_release":
            return self.resources.release(*args)

        raise KernelError(f"Unknown system call: {name}")

    def terminate_process(self, pid: int):
        self.processes.terminate(pid)
        self.memory.free_process(pid)
        self.resources.release_all(pid)

    def status(self):
        uptime = time.time() - self.boot_time

        print("\nATLAS KERNEL STATUS")
        print("=" * 50)
        print(f"Uptime:             {uptime:.2f} seconds")
        print(f"Kernel clock:       {self.processes.clock}")
        print(f"Total processes:    {len(self.processes.processes)}")
        print(
            f"Running processes:  "
            f"{sum(p.state == ProcessState.RUNNING for p in self.processes.processes.values())}"
        )
        print(
            f"Ready processes:    "
            f"{sum(p.state == ProcessState.READY for p in self.processes.processes.values())}"
        )
        print(
            f"Blocked processes:  "
            f"{sum(p.state == ProcessState.BLOCKED for p in self.processes.processes.values())}"
        )
        print(f"System calls:       {self.syscall_count}")
        print(f"Scheduler:          {self.scheduler.algorithm.upper()}")
        print(f"Memory policy:      {self.memory.algorithm.upper()}")
        print(f"Memory frames:      {self.memory.frame_count}")
        print(f"Filesystem usage:   {self.filesystem.usage()} bytes")
        print("=" * 50)


# ============================================================
# Command shell
# ============================================================

HELP_TEXT = """
ATLAS OPERATING SYSTEM SIMULATOR
================================

PROCESS MANAGEMENT
  process create NAME BURST [PRIORITY]
  process list
  process terminate PID
  process block PID REASON
  process unblock PID

CPU SCHEDULER
  scheduler algorithm rr|priority|fcfs
  scheduler quantum NUMBER
  scheduler tick NUMBER
  scheduler stats

VIRTUAL MEMORY
  memory allocate PID PAGE_COUNT
  memory access PID PAGE [write]
  memory free PID
  memory frames
  memory stats
  memory policy fifo|lru

FILESYSTEM
  fs mkdir PATH
  fs write PATH "CONTENT"
  fs append PATH "CONTENT"
  fs read PATH
  fs ls [PATH]
  fs rm PATH
  fs rm -r PATH
  fs tree
  fs usage

RESOURCES
  resource define NAME UNITS
  resource acquire PID NAME [UNITS]
  resource release PID NAME [UNITS]
  resource list

KERNEL
  kernel status
  kernel log [LIMIT]
  kernel log CATEGORY LIMIT
  deadlock
  help
  exit

EXAMPLES
  process create browser 10 3
  process create compiler 15 1
  scheduler algorithm rr
  scheduler tick 12
  memory allocate 1 4
  memory access 1 2
  fs mkdir /home
  fs write /home/test.txt "Hello Atlas"
  fs read /home/test.txt
  resource define printer 1
  resource acquire 1 printer
  deadlock
"""


class AtlasShell:
    def __init__(self, kernel: AtlasKernel):
        self.kernel = kernel

    @staticmethod
    def integer(value: str, label: str) -> int:
        try:
            return int(value)
        except ValueError:
            raise KernelError(f"{label} must be an integer.")

    def require(self, args: list[str], count: int, usage: str):
        if len(args) < count:
            raise KernelError(f"Usage: {usage}")

    def execute(self, line: str):
        try:
            args = shlex.split(line)

        except ValueError as error:
            raise KernelError(f"Invalid command syntax: {error}")

        if not args:
            return

        command = args[0].lower()

        if command == "help":
            print(HELP_TEXT)
            return

        if command in ("exit", "quit"):
            raise SystemExit

        if command == "process":
            self.process_command(args[1:])
            return

        if command == "scheduler":
            self.scheduler_command(args[1:])
            return

        if command == "memory":
            self.memory_command(args[1:])
            return

        if command == "fs":
            self.filesystem_command(args[1:])
            return

        if command == "resource":
            self.resource_command(args[1:])
            return

        if command == "deadlock":
            self.deadlock_command()
            return

        if command == "kernel":
            self.kernel_command(args[1:])
            return

        raise KernelError(f"Unknown command: {command}")

    def process_command(self, args: list[str]):
        self.require(args, 1, "process <create|list|terminate|block|unblock>")

        action = args[0]

        if action == "create":
            self.require(args, 3, "process create NAME BURST [PRIORITY]")

            name = args[1]
            burst = self.integer(args[2], "Burst")
            priority = (
                self.integer(args[3], "Priority")
                if len(args) >= 4
                else 5
            )

            process = self.kernel.syscall(
                "process_create",
                name,
                burst,
                priority,
            )

            print(f"Created PID {process.pid}.")

        elif action == "list":
            self.kernel.processes.list_processes()

        elif action == "terminate":
            self.require(args, 2, "process terminate PID")
            pid = self.integer(args[1], "PID")
            self.kernel.terminate_process(pid)
            print(f"PID {pid} terminated.")

        elif action == "block":
            self.require(args, 3, "process block PID REASON")
            pid = self.integer(args[1], "PID")
            reason = " ".join(args[2:])
            self.kernel.processes.block(pid, reason)

        elif action == "unblock":
            self.require(args, 2, "process unblock PID")
            pid = self.integer(args[1], "PID")
            self.kernel.processes.unblock(pid)

        else:
            raise KernelError(f"Unknown process action: {action}")

    def scheduler_command(self, args: list[str]):
        self.require(args, 1, "scheduler <algorithm|quantum|tick|stats>")

        action = args[0]

        if action == "algorithm":
            self.require(args, 2, "scheduler algorithm rr|priority|fcfs")
            self.kernel.scheduler.set_algorithm(args[1])
            print(f"Algorithm: {args[1].upper()}")

        elif action == "quantum":
            self.require(args, 2, "scheduler quantum NUMBER")
            quantum = self.integer(args[1], "Quantum")
            self.kernel.scheduler.set_quantum(quantum)

        elif action == "tick":
            self.require(args, 2, "scheduler tick NUMBER")
            count = self.integer(args[1], "Tick count")
            self.kernel.scheduler.tick(count)
            print(f"Executed {count} scheduler tick(s).")

        elif action == "stats":
            self.kernel.scheduler.show_stats()

        else:
            raise KernelError(f"Unknown scheduler action: {action}")

    def memory_command(self, args: list[str]):
        self.require(args, 1, "memory <allocate|access|free|frames|stats|policy>")

        action = args[0]

        if action == "allocate":
            self.require(args, 3, "memory allocate PID PAGE_COUNT")
            pid = self.integer(args[1], "PID")
            count = self.integer(args[2], "Page count")

            self.kernel.processes.get(pid)
            frames = self.kernel.memory.allocate(pid, count)

            print(f"Pages loaded into frames: {frames}")

        elif action == "access":
            self.require(args, 3, "memory access PID PAGE [write]")
            pid = self.integer(args[1], "PID")
            page = self.integer(args[2], "Page")
            write = len(args) > 3 and args[3].lower() == "write"

            self.kernel.processes.get(pid)

            frame = self.kernel.syscall(
                "memory_access",
                pid,
                page,
                write,
            )

            print(f"PID {pid}, page {page} -> frame {frame}")

        elif action == "free":
            self.require(args, 2, "memory free PID")
            pid = self.integer(args[1], "PID")
            self.kernel.memory.free_process(pid)

        elif action == "frames":
            self.kernel.memory.show_frames()

        elif action == "stats":
            self.kernel.memory.show_stats()

        elif action == "policy":
            self.require(args, 2, "memory policy fifo|lru")
            policy = args[1].lower()

            if policy not in ("fifo", "lru"):
                raise KernelError("Policy must be fifo or lru.")

            self.kernel.memory.algorithm = policy
            print(f"Memory policy: {policy.upper()}")

        else:
            raise KernelError(f"Unknown memory action: {action}")

    def filesystem_command(self, args: list[str]):
        self.require(args, 1, "fs <mkdir|write|append|read|ls|rm|tree|usage>")

        action = args[0]

        if action == "mkdir":
            self.require(args, 2, "fs mkdir PATH")
            self.kernel.filesystem.mkdir(args[1])

        elif action in ("write", "append"):
            self.require(args, 3, f"fs {action} PATH CONTENT")
            content = " ".join(args[2:])

            self.kernel.syscall(
                "file_write",
                args[1],
                content,
                action == "append",
            )

        elif action == "read":
            self.require(args, 2, "fs read PATH")
            content = self.kernel.syscall("file_read", args[1])
            print(content)

        elif action == "ls":
            path = args[1] if len(args) > 1 else "/"
            self.kernel.filesystem.ls(path)

        elif action == "rm":
            self.require(args, 2, "fs rm [-r] PATH")

            if args[1] == "-r":
                self.require(args, 3, "fs rm -r PATH")
                self.kernel.filesystem.remove(args[2], recursive=True)
            else:
                self.kernel.filesystem.remove(args[1])

        elif action == "tree":
            self.kernel.filesystem.tree()

        elif action == "usage":
            print(
                f"Filesystem usage: "
                f"{self.kernel.filesystem.usage()} bytes"
            )

        else:
            raise KernelError(f"Unknown filesystem action: {action}")

    def resource_command(self, args: list[str]):
        self.require(args, 1, "resource <define|acquire|release|list>")

        action = args[0]

        if action == "define":
            self.require(args, 3, "resource define NAME UNITS")
            units = self.integer(args[2], "Units")
            self.kernel.resources.define(args[1], units)

        elif action == "acquire":
            self.require(args, 3, "resource acquire PID NAME [UNITS]")
            pid = self.integer(args[1], "PID")
            units = (
                self.integer(args[3], "Units")
                if len(args) >= 4
                else 1
            )

            granted = self.kernel.syscall(
                "resource_acquire",
                pid,
                args[2],
                units,
            )

            print("Resource granted." if granted else "Process blocked.")

        elif action == "release":
            self.require(args, 3, "resource release PID NAME [UNITS]")
            pid = self.integer(args[1], "PID")
            units = (
                self.integer(args[3], "Units")
                if len(args) >= 4
                else 1
            )

            self.kernel.syscall(
                "resource_release",
                pid,
                args[2],
                units,
            )

        elif action == "list":
            self.kernel.resources.show()

        else:
            raise KernelError(f"Unknown resource action: {action}")

    def deadlock_command(self):
        cycles = self.kernel.resources.detect_deadlocks()

        if not cycles:
            print("No deadlock cycles detected.")
            return

        print(f"Detected {len(cycles)} potential deadlock cycle(s):")

        for cycle in cycles:
            print("  " + " -> ".join(map(str, cycle)))

    def kernel_command(self, args: list[str]):
        self.require(args, 1, "kernel <status|log>")

        action = args[0]

        if action == "status":
            self.kernel.status()

        elif action == "log":
            if len(args) == 1:
                self.kernel.logger.show()
            elif len(args) == 2:
                limit = self.integer(args[1], "Limit")
                self.kernel.logger.show(limit)
            else:
                limit = self.integer(args[2], "Limit")
                self.kernel.logger.show(limit, args[1])

        else:
            raise KernelError(f"Unknown kernel action: {action}")


# ============================================================
# Main
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="Atlas educational operating-system simulator."
    )

    parser.add_argument(
        "--frames",
        type=int,
        default=8,
        help="Number of physical memory frames.",
    )

    parser.add_argument(
        "--quantum",
        type=int,
        default=3,
        help="Round Robin time quantum.",
    )

    parser.add_argument(
        "--memory-policy",
        choices=("fifo", "lru"),
        default="lru",
        help="Virtual memory replacement policy.",
    )

    args = parser.parse_args()

    if args.frames <= 0 or args.quantum <= 0:
        parser.error("--frames and --quantum must be positive.")

    kernel = AtlasKernel(
        frame_count=args.frames,
        quantum=args.quantum,
        memory_policy=args.memory_policy,
    )

    shell = AtlasShell(kernel)

    print("=" * 55)
    print("             ATLAS OPERATING SYSTEM")
    print("                  Simulator v1.0")
    print("=" * 55)
    print("Kernel initialized successfully.")
    print("Type 'help' to inspect available commands.")
    print()

    while True:
        try:
            line = input("atlas> ")

            if not line.strip():
                continue

            shell.execute(line)

        except SystemExit:
            print("Atlas kernel shutting down.")
            break

        except KernelError as error:
            print(f"KERNEL ERROR: {error}")

        except KeyboardInterrupt:
            print("\nUse 'exit' to shut down Atlas.")

        except EOFError:
            print("\nAtlas kernel shutting down.")
            break


if __name__ == "__main__":
    main()
