#!/usr/bin/env python3
"""卫戍协议·规程轻量级 ADB 设备连接、截屏与安全操作桥接工具。

借鉴 MAA（MaaAssistantArknights）的 ADB 命令模板与设备兼容逻辑，
仅使用 Python 3 标准库，便于 Agent 通过“截屏 -> 读图分析 -> 执行点击/拖拽 -> 重观察”
形成安全操作闭环。

注意：原生 `adb shell input swipe` 在命令结束时即已抬指，严禁在终点追加二次滑动，
以免造成二次误触。干员部署、拉朝向或拖拽出售请使用慢速单段滑动（如 duration 600~800ms）；
如需不抬指连续防惯性微调，请走 MAA `MaaTouch` / `Minitouch` 通道。
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys

# 禁止在 Skill 脚本目录生成 __pycache__/*.pyc
sys.dont_write_bytecode = True

BASE_WIDTH = 1280
BASE_HEIGHT = 720
DEFAULT_TIMEOUT = 15.0
ASPECT_RATIO_TOLERANCE = 0.02
_ASPECT_WARNING_EMITTED = False


def configure_utf8_stdio() -> None:
    """确保 Windows 控制台 UTF-8 输出。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def find_adb_executable(explicit_path: str | None = None) -> str:
    """解析 adb 可执行文件路径（优先使用显式参数，其次查找 PATH）。"""
    if explicit_path:
        candidate = Path(explicit_path)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(explicit_path)
        if found:
            return found
        raise FileNotFoundError(f"找不到指定的 adb 可执行文件：{explicit_path}")

    found_in_path = shutil.which("adb")
    if found_in_path:
        return found_in_path
    raise FileNotFoundError(
        "当前 PATH 中未找到 adb。请安装 Android Platform Tools 或通过 --adb-path 指定路径。"
    )


def run_adb(
    adb_bin: str,
    args: list[str],
    serial: str | None = None,
    capture_binary: bool = False,
    timeout: float | None = DEFAULT_TIMEOUT,
) -> subprocess.CompletedProcess:
    """执行单条 adb 命令并返回结果（带超时兜底防止挂起）。"""
    cmd = [adb_bin]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    effective_timeout = timeout if (timeout is not None and timeout > 0) else None
    try:
        return subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=not capture_binary,
            encoding=None if capture_binary else "utf-8",
            errors=None if capture_binary else "replace",
            timeout=effective_timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"ADB 命令执行超时（>{effective_timeout}s）：{' '.join(cmd)}。"
            "请检查模拟器是否卡死或设备是否处于 offline 状态。"
        ) from exc


def list_devices(
    adb_bin: str, timeout: float | None = DEFAULT_TIMEOUT
) -> list[tuple[str, str]]:
    """获取当前已连接的 ADB 设备列表 [(serial, status), ...]。"""
    proc = run_adb(adb_bin, ["devices"], timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "adb devices 执行失败")

    devices: list[tuple[str, str]] = []
    for line in proc.stdout.splitlines()[1:]:
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) >= 2:
            devices.append((parts[0], parts[1]))
    return devices


def query_display_size(
    adb_bin: str, serial: str | None, timeout: float | None = DEFAULT_TIMEOUT
) -> tuple[int, int]:
    """查询设备当前分辨率 (width, height)，自动考虑常见输出格式。"""
    proc = run_adb(adb_bin, ["shell", "wm", "size"], serial=serial, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "获取屏幕分辨率失败")

    # 优先读取 Override size，若无则读取 Physical size
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    target_line = lines[-1] if lines else ""
    for ln in lines:
        if "Override size" in ln:
            target_line = ln
            break

    nums = re.findall(r"\d+", target_line)
    if len(nums) < 2:
        raise RuntimeError(f"无法解析分辨率输出：{proc.stdout.strip()}")
    w, h = int(nums[0]), int(nums[1])
    # 游戏通常为横屏运行，确保宽 >= 高（若需要可按方向再校验）
    return (max(w, h), min(w, h))


def parse_scale_base(scale_from: str | None) -> tuple[int, int] | None:
    """解析基准分辨率字符串（如 '1280x720'）。"""
    if not scale_from:
        return None
    match = re.fullmatch(r"(\d+)[xX×](\d+)", scale_from.strip())
    if not match:
        raise ValueError(f"无效的基准分辨率格式 '{scale_from}'，预期示例：1280x720")
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        raise ValueError("基准分辨率的宽度和高度必须为正整数。")
    return width, height


def warn_if_aspect_mismatch(
    base_size: tuple[int, int], device_size: tuple[int, int]
) -> None:
    """检查目标设备与基准分辨率宽高比差异；超过 2% 时发出偏移警告。"""
    global _ASPECT_WARNING_EMITTED
    if _ASPECT_WARNING_EMITTED:
        return
    bw, bh = base_size
    dw, dh = device_size
    if bw <= 0 or bh <= 0 or dw <= 0 or dh <= 0:
        return
    base_ratio = bw / bh
    dev_ratio = dw / dh
    if abs(dev_ratio - base_ratio) / base_ratio > ASPECT_RATIO_TOLERANCE:
        _ASPECT_WARNING_EMITTED = True
        print(
            f"警告：设备分辨率 {dw}x{dh}（宽高比 {dev_ratio:.3f}）与基准 {bw}x{bh}（{base_ratio:.3f}）"
            "偏差超过 2%。非 16:9 屏幕下游戏 UI 按高对齐留边，独立等比拉伸坐标可能偏移，"
            "建议优先以当前实测截图上的真实坐标为准。",
            file=sys.stderr,
        )


def scale_point(
    x: int,
    y: int,
    base_size: tuple[int, int] | None,
    device_size: tuple[int, int] | None,
) -> tuple[int, int]:
    """按基准分辨率等比缩放坐标至设备实际分辨率（非 16:9 会触发偏移警告）。"""
    if not base_size or not device_size:
        return x, y
    warn_if_aspect_mismatch(base_size, device_size)
    bw, bh = base_size
    dw, dh = device_size
    return round(x * dw / bw), round(y * dh / bh)


def cmd_devices(adb_bin: str, args: argparse.Namespace) -> int:
    """处理 devices / connect 子命令。"""
    if args.connect:
        proc = run_adb(adb_bin, ["connect", args.connect], timeout=args.timeout)
        print((proc.stdout or proc.stderr).strip())
        if proc.returncode != 0:
            return proc.returncode

    devices = list_devices(adb_bin, timeout=args.timeout)
    if not devices:
        print("当前未检测到在线 ADB 设备。可尝试：--connect 127.0.0.1:16384 (MuMu12) 或 127.0.0.1:5555 (BlueStacks)。")
        return 0

    print(f"检测到 {len(devices)} 个 ADB 设备：")
    for serial, status in devices:
        print(f"  - {serial} ({status})")
    return 0


def cmd_info(adb_bin: str, args: argparse.Namespace) -> int:
    """获取设备分辨率、缩放比与方向信息。"""
    w, h = query_display_size(adb_bin, args.serial, timeout=args.timeout)
    # 直接在 Python 侧匹配 dumpsys input 输出，避免精简版镜像缺少 grep 导致失败
    orient_proc = run_adb(
        adb_bin,
        ["shell", "dumpsys", "input"],
        serial=args.serial,
        timeout=args.timeout,
    )
    orient_matches = re.findall(r"SurfaceOrientation:\s*(\d+)", orient_proc.stdout or "")
    orientation = orient_matches[-1] if orient_matches else "未知"

    print(f"设备序列号: {args.serial or '默认设备'}")
    print(f"横屏分辨率: {w}x{h}")
    print(f"相对 1280x720 缩放: X={w / BASE_WIDTH:.4f}, Y={h / BASE_HEIGHT:.4f}")
    warn_if_aspect_mismatch((BASE_WIDTH, BASE_HEIGHT), (w, h))
    print(f"SurfaceOrientation: {orientation}")
    return 0


def cmd_screencap(adb_bin: str, args: argparse.Namespace) -> int:
    """通过 exec-out screencap -p 截取当前画面保存至指定 PNG 文件。"""
    out_path: Path = args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = run_adb(
        adb_bin,
        ["exec-out", "screencap", "-p"],
        serial=args.serial,
        capture_binary=True,
        timeout=args.timeout,
    )
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="replace") if proc.stderr else "空输出"
        print(f"截屏失败：{err}", file=sys.stderr)
        return 1

    # 验证 PNG 文件头，兼容少数会输出 \r\n 的老旧 adb/设备
    png_data: bytes = proc.stdout
    png_magic = b"\x89PNG\r\n\x1a\n"
    if not png_data.startswith(png_magic):
        fixed = png_data.replace(b"\r\n", b"\n")
        if fixed.startswith(png_magic):
            png_data = fixed
        else:
            print("警告：返回数据未匹配标准 PNG 文件头，可能需切换截图通道。", file=sys.stderr)

    out_path.write_bytes(png_data)
    print(f"截图已保存至：{out_path} ({len(png_data)} bytes)")
    return 0


def cmd_tap(adb_bin: str, args: argparse.Namespace) -> int:
    """执行单点点击（支持基准分辨率自动等比缩放）。"""
    base_size = parse_scale_base(args.scale_from)
    device_size = (
        query_display_size(adb_bin, args.serial, timeout=args.timeout)
        if base_size
        else None
    )
    tx, ty = scale_point(args.x, args.y, base_size, device_size)

    proc = run_adb(
        adb_bin,
        ["shell", "input", "tap", str(tx), str(ty)],
        serial=args.serial,
        timeout=args.timeout,
    )
    if proc.returncode != 0:
        print(f"点击失败：{proc.stderr.strip()}", file=sys.stderr)
        return 1
    print(f"已点击坐标: ({tx}, {ty})")
    return 0


def cmd_drag(adb_bin: str, args: argparse.Namespace) -> int:
    """执行单段平稳滑动／拖拽（禁止在终点追加二次滑动以防误触）。"""
    base_size = parse_scale_base(args.scale_from)
    device_size = (
        query_display_size(adb_bin, args.serial, timeout=args.timeout)
        if base_size
        else None
    )
    sx1, sy1 = scale_point(args.x1, args.y1, base_size, device_size)
    sx2, sy2 = scale_point(args.x2, args.y2, base_size, device_size)
    effective_duration = max(100, args.duration)

    proc = run_adb(
        adb_bin,
        [
            "shell",
            "input",
            "swipe",
            str(sx1),
            str(sy1),
            str(sx2),
            str(sy2),
            str(effective_duration),
        ],
        serial=args.serial,
        timeout=args.timeout,
    )
    if proc.returncode != 0:
        print(f"滑动失败：{proc.stderr.strip()}", file=sys.stderr)
        return 1

    print(f"已滑动: ({sx1}, {sy1}) -> ({sx2}, {sy2}) [实际耗时 {effective_duration}ms]")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description="《卫戍协议·规程》ADB 设备连接、截屏与安全操作桥接工具。"
    )
    parser.add_argument("--adb-path", help="显式指定 adb.exe 路径（默认从 PATH 查找）。")
    parser.add_argument("-s", "--serial", help="指定目标 ADB 设备序列号（如 127.0.0.1:16384）。")
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"ADB 命令超时秒数（默认 {DEFAULT_TIMEOUT:g} 秒，<=0 表示不设超时）。",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    dev_p = subparsers.add_parser("devices", help="查看在线设备或连接指定 ADB 地址。")
    dev_p.add_argument("--connect", help="尝试连接指定地址端口（如 127.0.0.1:16384）。")

    subparsers.add_parser("info", help="查询设备屏幕分辨率、方向与 1280x720 缩放比例。")

    cap_p = subparsers.add_parser("screencap", help="截取当前设备画面保存为 PNG 文件。")
    cap_p.add_argument("--out", type=Path, required=True, help="输出 PNG 图片路径。")

    tap_p = subparsers.add_parser("tap", help="点击指定坐标（支持 --scale-from 自动缩放）。")
    tap_p.add_argument("--x", type=int, required=True)
    tap_p.add_argument("--y", type=int, required=True)
    tap_p.add_argument("--scale-from", help="传入坐标所属基准分辨率（如 1280x720）。")

    drag_p = subparsers.add_parser(
        "drag",
        help="单段平滑拖拽或滑动（部署/朝向/出售建议 duration 600~800ms 防松手滑飞）。",
    )
    drag_p.add_argument("--x1", type=int, required=True)
    drag_p.add_argument("--y1", type=int, required=True)
    drag_p.add_argument("--x2", type=int, required=True)
    drag_p.add_argument("--y2", type=int, required=True)
    drag_p.add_argument(
        "--duration",
        type=int,
        default=650,
        help="滑动耗时毫秒（默认 650，最低钳位 100；部署/朝向建议 600~800ms）。",
    )
    drag_p.add_argument("--scale-from", help="传入坐标所属基准分辨率（如 1280x720）。")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口。"""
    configure_utf8_stdio()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        adb_bin = find_adb_executable(args.adb_path)
        if args.command == "devices":
            return cmd_devices(adb_bin, args)
        if args.command == "info":
            return cmd_info(adb_bin, args)
        if args.command == "screencap":
            return cmd_screencap(adb_bin, args)
        if args.command == "tap":
            return cmd_tap(adb_bin, args)
        if args.command == "drag":
            return cmd_drag(adb_bin, args)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
