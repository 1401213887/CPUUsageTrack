"""验证 PresentMon 开销是否随事件量（帧率）线性增长

loadgen 单窗口在本机受 DWM 合成限制只能到 ~30fps，
因此用「N 个窗口 × 30fps」叠加来模拟 N×30 的总事件量（120fps / 240fps）。

对比：1/2/4/8 个负载窗口下 PresentMon 的 CPU 占用，拟合每帧成本。
"""
import os
import subprocess
import sys
import time

import psutil

PY = r"C:\Python314\python.exe"
HOME = r"d:\CPUUsageTrack"
PM = os.path.join(HOME, "tools", "PresentMon-1.10.0-x64.exe")
CORES = psutil.cpu_count(logical=True)
PHASE = 30.0


def fit_slope(pts):
    n = len(pts)
    if n < 2:
        return None
    sx = sum(p[0] for p in pts); sy = sum(p[1] for p in pts)
    sxx = sum(p[0]*p[0] for p in pts); sxy = sum(p[0]*p[1] for p in pts)
    d = n*sxx - sx*sx
    return (n*sxy - sx*sy)/d if abs(d) > 1e-12 else None


def spawn_loadgens(n):
    procs = []
    for _ in range(n):
        p = subprocess.Popen([PY, "-u", os.path.join(HOME, "_bench", "loadgen.py"), "60", "400"],
                             cwd=HOME, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        time.sleep(0.35)
    return procs


def measure_pm(fps_label):
    """启动 PresentMon 捕获 python.exe，回归法测其 CPU"""
    p = subprocess.Popen(
        [PM, "-process_name", "python.exe", "-output_stdout", "-no_top",
         "-session_name", "BenchPM2", "-stop_existing_session"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(2.5)
    try:
        proc = psutil.Process(p.pid)
    except psutil.NoSuchProcess:
        return None

    pts = []
    t0 = time.time()
    while time.time() - t0 < PHASE:
        try:
            t = proc.cpu_times()
            pts.append((time.time() - t0, t.user + t.system))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            break
        time.sleep(0.5)

    subprocess.run([PM, "-terminate_existing", "-session_name", "BenchPM2"],
                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        p.wait(timeout=5)
    except Exception:
        p.kill()

    if len(pts) < 5:
        return None
    slope = fit_slope(pts)
    return slope * 100  # 单核百分比


def main():
    print("=" * 70)
    print(f"PresentMon 开销 vs 事件量（{CORES} 核，每档 {PHASE:.0f}s）")
    print("=" * 70)

    results = []
    for n in (0, 1, 2, 4, 8):
        if n == 0:
            print(f"\n[{n} 窗口] 无负载（基线）")
            procs = []
        else:
            print(f"\n[{n} 窗口 ≈ {n*30} fps 总事件量]")
            procs = spawn_loadgens(n)
            time.sleep(4)

        one_core = measure_pm(f"{n*30}fps")
        if one_core is not None:
            print(f"  PresentMon: 单核 {one_core:.4f} %  |  总体 {one_core/CORES:.5f} %")
            results.append((n * 30, one_core))
        else:
            print("  测量失败")

        for p in procs:
            try:
                p.kill()
            except Exception:
                pass
        time.sleep(2.5)  # 等窗口彻底消失

    print("\n" + "=" * 70)
    print("线性拟合")
    print("=" * 70)
    if len(results) >= 3:
        base = results[0][1]
        print(f"\n{'总帧率':>8} │ {'PresentMon 单核':>16} │ {'总体(32核)':>14}")
        print("-" * 44)
        for fps, one in results:
            print(f"{fps:>6}fps │ {one:>15.4f}% │ {one/CORES:>13.5f}%")

        # 用非零事件量的点拟合（去掉基线，或含基线做截距）
        pts = [(f, o) for f, o in results]
        n = len(pts)
        sx = sum(p[0] for p in pts); sy = sum(p[1] for p in pts)
        sxx = sum(p[0]**2 for p in pts); sxy = sum(p[0]*p[1] for p in pts)
        d = n*sxx - sx*sx
        if abs(d) > 1e-12:
            k = (n*sxy - sx*sy)/d
            b = (sy - k*sx)/n
            print(f"\n拟合: 单核% = {b:.4f} + {k*1000:.6f} × fps   (每 1000 帧: {k*1000:.3f}%)")
            print(f"\n外推（单核 / 总体）:")
            for fps in (30, 60, 120, 144, 240):
                v = b + k*fps
                print(f"  {fps:>4}fps -> {v:.4f}% / {v/CORES:.5f}%")


if __name__ == '__main__':
    main()
