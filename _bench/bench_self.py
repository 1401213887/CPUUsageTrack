"""应用自身 CPU 开销测量（线性回归法）

Windows 的进程 CPU 时间精度约 15.6ms（一个时钟 tick），单点差值在低负载下
噪声极大。这里改用多点采样 + 最小二乘拟合斜率，把量化噪声平均掉。

三场景对比：
  A. 启动后空闲（不点任何按钮）
  B. 仅 CPU 监控
  C. CPU 监控 + FPS 监控（目标为持续 Present 的 loadgen）

注意：C 场景中被测对象是「应用进程树」（应用本体 + PresentMon 子进程），
loadgen 负载源本身不计入。
"""
import subprocess
import sys
import time

import psutil

PY = r"C:\Python314\python.exe"
HOME = r"d:\CPUUsageTrack"
CORES = psutil.cpu_count(logical=True)
PHASE_SEC = 40.0
SAMPLE_DT = 0.5


def fit_slope(pts):
    """最小二乘拟合 y = a + b*x，返回斜率 b（CPU 秒 / 墙钟秒）"""
    n = len(pts)
    if n < 2:
        return None
    sx = sum(p[0] for p in pts)
    sy = sum(p[1] for p in pts)
    sxx = sum(p[0] * p[0] for p in pts)
    sxy = sum(p[0] * p[1] for p in pts)
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-12:
        return None
    return (n * sxy - sx * sy) / denom


def tree_cpu(proc):
    """进程树累计 CPU 时间"""
    total = 0.0
    try:
        t = proc.cpu_times()
        total += t.user + t.system
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None
    try:
        kids = proc.children(recursive=True)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        kids = []
    for k in kids:
        try:
            kt = k.cpu_times()
            total += kt.user + kt.system
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total


def pm_cpu(proc):
    """进程树中 PresentMon 子进程的累计 CPU（无则返回 None）"""
    tot = 0.0
    found = False
    try:
        for k in proc.children(recursive=True):
            try:
                if 'presentmon' in k.name().lower():
                    kt = k.cpu_times()
                    tot += kt.user + kt.system
                    found = True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return tot if found else None


class Ctl:
    """通过 stdin 给 driver 发指令"""

    def __init__(self):
        self.p = subprocess.Popen(
            [PY, "-u", r"d:\CPUUsageTrack\_bench\driver2.py"],
            cwd=HOME, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="ignore",
        )

    def cmd(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def wait_ready(self, timeout=30):
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = self.p.stdout.readline()
            if not line:
                break
            if "READY" in line:
                return True
        return False


def measure_phase(proc, label, seconds=PHASE_SEC):
    pts = []
    pm_pts = []
    t0 = time.time()
    while time.time() - t0 < seconds:
        c = tree_cpu(proc)
        p = pm_cpu(proc)
        if c is None:
            break
        pts.append((time.time() - t0, c))
        pm_pts.append((time.time() - t0, p))
        time.sleep(SAMPLE_DT)
    if len(pts) < 5:
        print(f"  {label}: 采样不足")
        return None
    slope = fit_slope(pts)
    wall = pts[-1][0] - pts[0][0]
    one_core = slope * 100
    total = one_core / CORES

    pm_one = 0.0
    pm_valid = [x for x in pm_pts if x[1] is not None]
    if len(pm_valid) >= 5:
        pm_slope = fit_slope(pm_valid)
        if pm_slope:
            pm_one = pm_slope * 100

    print(f"  【{label}】 {len(pts)} 点 / {wall:.0f}s")
    print(f"    应用进程树合计: 单核 {one_core:.3f} %  |  总体({CORES}核) {total:.4f} %")
    if pm_valid:
        print(f"      其中 PresentMon: 单核 {pm_one:.3f} %  |  总体 {pm_one/CORES:.4f} %")
        print(f"      应用本体      : 单核 {one_core-pm_one:.3f} %  |  总体 {(one_core-pm_one)/CORES:.4f} %")
    return {'one': one_core, 'total': total, 'pm_one': pm_one,
            'self_one': one_core - pm_one, 'wall': wall}


def main():
    print("=" * 74)
    print(f"应用自身 CPU 开销 · 回归法测量（{CORES} 逻辑核，每阶段 {PHASE_SEC:.0f}s）")
    print("=" * 74)

    # 先拉起负载源（C 场景要用），让它先跑着
    loadgen = subprocess.Popen(
        [PY, "-u", r"d:\CPUUsageTrack\_bench\loadgen.py", "120", "200"],
        cwd=HOME, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)

    ctl = Ctl()
    if not ctl.wait_ready():
        print("driver 未就绪")
        loadgen.kill()
        return

    try:
        proc = psutil.Process(ctl.p.pid)
    except psutil.NoSuchProcess:
        print("无法获取 driver 进程")
        loadgen.kill()
        return

    time.sleep(1.5)
    ra = measure_phase(proc, "A. 空闲（未点任何按钮）")

    ctl.cmd("START_CPU")
    time.sleep(2.0)
    rb = measure_phase(proc, "B. 仅 CPU 监控")

    ctl.cmd("START_FPS")
    time.sleep(3.5)   # 等 PresentMon 起来 + 首个 FPS 窗口
    rc = measure_phase(proc, "C. CPU + FPS 监控")

    ctl.cmd("QUIT")
    try:
        ctl.p.wait(timeout=15)
    except Exception:
        ctl.p.kill()
    loadgen.kill()

    # ---------- 结论 ----------
    print("\n" + "=" * 74)
    print("结论")
    print("=" * 74)
    if ra and rb:
        print(f"\n开 FPS 前（仅 CPU 监控）: 单核 {rb['one']:.3f} % / 总体 {rb['total']:.4f} %")
    if rb and rc:
        delta = rc['one'] - rb['one']
        print(f"开 FPS 后（含 PresentMon）: 单核 {rc['one']:.3f} % / 总体 {rc['total']:.4f} %")
        print(f"\n增量: 单核 {delta:+.3f} 个百分点 / 总体 {delta/CORES:+.4f} 个百分点")
        if rb['one'] > 0:
            print(f"相对增幅: {delta/rb['one']*100:+.1f} %")
        print(f"\n拆分: 应用本体 {rc['self_one']:.3f} % (单核) + "
              f"PresentMon {rc['pm_one']:.3f} % (单核)")


if __name__ == '__main__':
    main()
