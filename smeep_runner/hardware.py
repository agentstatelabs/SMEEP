"""Best-effort hardware fingerprinting.

The fingerprint is a deterministic slug like
    orin-nano-super-8gb-cuda12-6
that two users on equivalent hardware will both produce, so their results
aggregate. Detection is best-effort and intentionally conservative — if we
can't read a field, we leave it out rather than guess.

`smeep submit` confirms the fingerprint with the user before publishing.
"""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, asdict


@dataclass
class Hardware:
    fingerprint: str
    board: str = ""
    cpu: str = ""
    gpu: str = ""
    ram_gb: float = 0.0
    os: str = ""
    kernel: str = ""
    accelerator: str = ""

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v}


def _run(cmd: list[str], timeout: int = 3) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


def _slug(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return re.sub(r"-+", "-", s).strip("-")


# Words that make board names long without telling boards apart.
_BOARD_NOISE = {"nvidia", "engineering", "reference", "developer", "kit", "devkit", "board", "platform"}

# Sizes RAM is sold in. The OS reports less than that (a Jetson Orin Nano
# 8 GB shows 7.4), and the fingerprint should name the board as sold.
_RAM_SIZES = [1, 2, 3, 4, 6, 8, 12, 16, 18, 24, 32, 36, 48, 64, 96, 128, 192, 256, 512]


def _board_slug(board: str) -> str:
    slug = re.sub(r"-rev-[0-9a-z-]*$", "", _slug(board))
    return "-".join(w for w in slug.split("-") if w not in _BOARD_NOISE)


def _nominal_gb(ram: float) -> int:
    for size in _RAM_SIZES:
        if 0.85 * size <= ram <= size:
            return size
    return int(round(ram))


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _detect_linux_board() -> str:
    model = _read("/proc/device-tree/model").rstrip("\x00").strip()
    if model:
        return model
    for line in _read("/sys/class/dmi/id/product_name").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _detect_linux_cpu() -> str:
    # On ARM, /proc/cpuinfo says "ARMv8 Processor rev 1"; lscpu names the core.
    lscpu = _run(["lscpu"])
    name = re.search(r"^Model name:\s*(.+)$", lscpu, re.M)
    count = re.search(r"^CPU\(s\):\s*(\d+)$", lscpu, re.M)
    if name and not name.group(1).strip().startswith("-"):
        n = f" ({count.group(1)} cores)" if count else ""
        return name.group(1).strip() + n
    for line in _read("/proc/cpuinfo").splitlines():
        if line.startswith("model name") or line.startswith("Model"):
            return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def _detect_linux_ram_gb() -> float:
    for line in _read("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            kb = int(line.split()[1])
            return round(kb / 1024 / 1024, 1)
    return 0.0


def _detect_nvidia_gpu() -> tuple[str, str]:
    """Return (gpu_name, accelerator_tag) or ('', '')."""
    if not shutil.which("nvidia-smi"):
        return "", ""
    name = _run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
    cuda = _run(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"])
    if not name:
        return "", ""
    # Older drivers (Jetson's included) have no --version; the plain header
    # still says "CUDA Version: 12.6".
    cuda_v = _run(["nvidia-smi", "--version"]) + _run(["nvidia-smi"])
    m = re.search(r"CUDA Version\s*:\s*([\d.]+)", cuda_v)
    accel = f"cuda{m.group(1)}" if m else (f"nvidia-{cuda}" if cuda else "nvidia")
    return name.splitlines()[0].strip(), accel


def _detect_darwin_board() -> str:
    return _run(["sysctl", "-n", "hw.model"])


def _detect_darwin_cpu() -> str:
    cpu = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
    return cpu or platform.processor() or platform.machine()


def _detect_darwin_ram_gb() -> float:
    out = _run(["sysctl", "-n", "hw.memsize"])
    if out and out.isdigit():
        return round(int(out) / 1024**3, 1)
    return 0.0


# ── Windows ───────────────────────────────────────────────────────────────────


def _ps(script: str) -> str:
    """Run a PowerShell one-liner; return stdout or empty string."""
    return _run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        timeout=8,
    )


def _detect_windows_board() -> str:
    out = _ps(
        "(Get-CimInstance Win32_ComputerSystem | "
        "Select-Object -ExpandProperty Manufacturer) + ' ' + "
        "(Get-CimInstance Win32_ComputerSystem | "
        "Select-Object -ExpandProperty Model)"
    )
    return out.strip()


def _detect_windows_cpu() -> str:
    out = _ps(
        "Get-CimInstance Win32_Processor | "
        "Select-Object -First 1 -ExpandProperty Name"
    )
    return out.strip() or platform.processor()


def _detect_windows_ram_gb() -> float:
    out = _ps(
        "[math]::Round((Get-CimInstance Win32_ComputerSystem)."
        "TotalPhysicalMemory / 1GB, 1)"
    )
    try:
        return float(out)
    except ValueError:
        return 0.0


def _detect_windows_gpu() -> tuple[str, str]:
    """Return (gpu_name, accelerator_tag). Prefers nvidia-smi if present."""
    nv_name, nv_accel = _detect_nvidia_gpu()
    if nv_name:
        return nv_name, nv_accel
    out = _ps(
        "Get-CimInstance Win32_VideoController | "
        "Select-Object -First 1 -ExpandProperty Name"
    )
    name = out.strip()
    if not name:
        return "", ""
    low = name.lower()
    if "radeon" in low or "amd" in low:
        accel = "rocm" if shutil.which("rocm-smi") else "amd"
    elif "intel" in low:
        accel = "intel"
    else:
        accel = ""
    return name, accel


def detect() -> Hardware:
    system = platform.system()
    kernel = platform.release()

    if system == "Linux":
        board = _detect_linux_board()
        cpu = _detect_linux_cpu()
        ram = _detect_linux_ram_gb()
        gpu, accel = _detect_nvidia_gpu()
        os_name = _read("/etc/os-release").split("PRETTY_NAME=")[-1].split("\n")[0].strip().strip('"')
        l4t = re.search(r"R(\d+) \(release\), REVISION: ([\d.]+)", _read("/etc/nv_tegra_release"))
        if l4t:
            os_name += f" (L4T R{l4t.group(1)}.{l4t.group(2)})"
    elif system == "Darwin":
        board = _detect_darwin_board()
        cpu = _detect_darwin_cpu()
        ram = _detect_darwin_ram_gb()
        gpu, accel = ("", "metal") if platform.machine() == "arm64" else ("", "")
        os_name = f"macOS {platform.mac_ver()[0]}".strip()
    elif system == "Windows":
        board = _detect_windows_board()
        cpu = _detect_windows_cpu()
        ram = _detect_windows_ram_gb()
        gpu, accel = _detect_windows_gpu()
        os_name = f"Windows {platform.release()} ({platform.version()})"
    else:
        board = ""
        cpu = platform.processor() or platform.machine()
        ram = 0.0
        gpu, accel = "", ""
        os_name = f"{system} {platform.release()}"

    parts = []
    if board:
        parts.append(_board_slug(board))
    elif cpu:
        parts.append(_slug(cpu)[:32])
    if ram >= 1:
        parts.append(f"{_nominal_gb(ram)}gb")
    if accel:
        parts.append(_slug(accel))
    fingerprint = "-".join(p for p in parts if p) or "unknown"

    return Hardware(
        fingerprint=fingerprint,
        board=board,
        cpu=cpu,
        gpu=gpu,
        ram_gb=ram,
        os=os_name,
        kernel=kernel,
        accelerator=accel,
    )


if __name__ == "__main__":
    print(json.dumps(detect().to_dict(), indent=2))
