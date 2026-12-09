"""控制窗口可见性后的自身 CPU 开销测量

前两次测量结果差 10 倍以上，根因是窗口可见性：
- 窗口被遮挡/最小化 -> Windows 暂停重绘 -> 测得接近 0
- 窗口在前台可见   -> Qt 持续重绘    -> 开销明显上升

本脚本通过 win32 API 精确控制窗口状态，测两个真实场景：
  V. 窗口前台可见（用户正在看着监控界面）
  B. 窗口在后台（被遮挡 / 最小化，用户干别的事）

这才是用户实际会遇到的两种情形。
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import time

import psutil

PY = r"C:\Python314\python.exe"
HOME = r"d:\CPUUsageTrack"
CORES = psutil.cpu_count(logical=True)
user32 = ctypes.windll.user32


def find_main_window(pid):
    """按 pid 找带标题的顶层窗口"""
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, lparam):
        wpid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return found


def fit_slope(pts):
    n = len(pts)
    if n < 2:
        return None
    sx = sum(p[0] for p in pts); sy = sum(p[1] for p in pts)
    sxx = sum(p[0]*p[0] for p in pts); sxy = sum(p[0]*p[1] for p in pts)
    d = n*sxx - sx*sx
    return (n*sxy - sx*sy)/d if abs(d) > 1e-12 else None


def tree_cpu(proc):
    tot = 0.0
    try:
        t = proc.cpu_times(); tot += t.user + t.system
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None
    try:
        kids = proc.children(recursive=True)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        kids = []
    for k in kids:
        try:
            kt = k.cpu_times(); tot += kt.user + kt.system
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return tot


def measure(proc, label, seconds):
    pts = []
    t0 = time.time()
    while time.time() - t0 < seconds:
        c = tree_cpu(proc)
        if c is None:
            break
        pts.append((time.time() - t0, c))
        time.sleep(0.5)
    s = fit_slope(pts)
    if s is None:
        print(f"  {label}: 失败")
        return None
    one = s * 100
    print(f"  【{label}】 {len(pts)} 点 / {pts[-1][0]:.0f}s")
    print(f"    单核 {one:.3f} %   总体({CORES}核) {one/CORES:.4f} %")
    return one


def main():
    print("=" * 72)
    print(f"窗口可见性对自身 CPU 的影响（{CORES} 核）")
    print("=" * 72)

    p = subprocess.Popen([PY, "-u", r"d:\CPUUsageTrack\_bench\driver2.py"],
                         cwd=HOME, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="ignore")
    t0 = time.time()
    while time.time() - t0 < 40:
        line = p.stdout.readline()
        if not line:
            break
        if "READY" in line:
            break

    time.sleep(3)
    wins = find_main_window(p.pid)
    print(f"\n找到窗口: {wins}")
    if not wins:
        print("未找到窗口，退出")
        p.kill()
        return
    hwnd = wins[0][0]
    sw_minimize, sw_restore = 6, 9

    proc = psutil.Process(p.pid)
    p.stdin.write("START_CPU\n"); p.stdin.flush()
    time.sleep(3)

    results = {}

    # ---- 场景 V：前台可见 ----
    print("\n[V] 窗口前台可见")
    user32.ShowWindow(hwnd, sw_restore)
    user32.SetForegroundWindow(hwnd)
    time.sleep(2.5)   # 等重绘稳定
    results['V_cpu'] = measure(proc, "仅 CPU 监控 · 前台可见", 30)

    # ---- 场景 B：最小化 ----
    print("\n[B] 窗口最小化（模拟用户在干别的事）")
    user32.ShowWindow(hwnd, sw_minimize)
    time.sleep(2.5)
    results['B_cpu'] = measure(proc, "仅 CPU 监控 · 最小化", 30)

    # ---- 场景 V+FPS ----
    print("\n[V+FPS] 恢复前台 + 开启 FPS 监控")
    user32.ShowWindow(hwnd, sw_restore)
    user32.SetForegroundWindow(hwnd)
    time.sleep(1.5)
    p.stdin.write("START_FPS\n"); p.stdin.flush()
    time.sleep(5)     # 等 PresentMon 起来
    user32.ShowWindow(hwnd, sw_restore)
    user32.SetForegroundWindow(hwnd)
    time.sleep(1.5)
    results['VF_cpu'] = measure(proc, "CPU + FPS · 前台可见", 32)

    # ---- 场景 B+FPS ----
    print("\n[B+FPS] 最小化 + FPS 监控继续")
    user32.ShowWindow(hwnd, sw_minimize)
    time.sleep(2.5)
    results['BF_cpu'] = measure(proc, "CPU + FPS · 最小化", 30)

    p.stdin.write("QUIT\n"); p.stdin.flush()
    try:
        p.wait(timeout=15)
    except Exception:
        p.kill()

    print("\n" + "=" * 72)
    print("汇总")
    print("=" * 72)
    print(f"{'场景':<28} {'单核%':>10} {'总体%(32核)':>14}")
    print("-" * 56)
    for k, label in [('B_cpu', '仅CPU · 最小化'),
                     ('V_cpu', '仅CPU · 前台可见'),
                     ('BF_cpu', 'CPU+FPS · 最小化'),
                     ('VF_cpu', 'CPU+FPS · 前台可见')]:
        if results.get(k) is not None:
            print(f"{label:<28} {results[k]:>10.3f} {results[k]/CORES:>14.4f}")
    if results.get('V_cpu') and results.get('VF_cpu'):
        d = results['VF_cpu'] - results['V_cpu']
        print(f"\n前台可见时，开 FPS 带来的增量: +{d:.3f} 单核 / +{d/CORES:.4f} 总体")
    if results.get('B_cpu') and results.get('BF_cpu'):
        d = results['BF_cpu'] - results['B_cpu']
        print(f"最小化时，开 FPS 带来的增量:   +{d:.3f} 单核 / +{d/CORES:.4f} 总体")


if __name__ == '__main__':
    main()
