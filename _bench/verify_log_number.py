"""验证：告警日志里显示的 CPUUsageTrack.exe 数字，与真实值是否一致

告警时刻应用会遍历全部进程两次（_collect_top_processes），
这一步本身要耗 CPU，而且会被算进「应用自身」的 CPU 里。
本脚本对比：
  1. 稳态真实值（外部回归测量）
  2. 告警采集瞬间、按 monitor.py 同一套算法算出的应用自身值
"""
import subprocess
import sys
import time

import psutil

sys.path.insert(0, r"d:\CPUUsageTrack")

PY = r"C:\Python314\python.exe"
HOME = r"d:\CPUUsageTrack"
CORES = psutil.cpu_count(logical=True)

print("=" * 72)
print("告警日志中「应用自身 CPU」的口径验证")
print("=" * 72)
print(f"逻辑核数: {CORES}\n")

p = subprocess.Popen([PY, "-u", r"d:\CPUUsageTrack\_bench\driver2.py"],
                     cwd=HOME, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="ignore")
# 等 READY
t0 = time.time()
while time.time() - t0 < 30:
    line = p.stdout.readline()
    if not line:
        break
    if "READY" in line:
        break

try:
    app_proc = psutil.Process(p.pid)
except psutil.NoSuchProcess:
    print("driver 未启动")
    sys.exit(1)

time.sleep(1.5)
# 开启 CPU 监控，让应用进入正常工作状态
p.stdin.write("START_CPU\n"); p.stdin.flush()
time.sleep(3)

# ---------- 1) 稳态真实值（回归） ----------
pts = []
t0 = time.time()
while time.time() - t0 < 12:
    t = app_proc.cpu_times()
    pts.append((time.time() - t0, t.user + t.system))
    time.sleep(0.5)
n = len(pts)
sx = sum(a for a, b in pts); sy = sum(b for a, b in pts)
sxx = sum(a*a for a, b in pts); sxy = sum(a*b for a, b in pts)
d = n*sxx - sx*sx
slope = (n*sxy - sx*sy)/d
steady_one = slope * 100
print(f"【稳态】外部回归实测（仅 CPU 监控，未开 FPS）")
print(f"  应用本体: 单核 {steady_one:.4f} %  ->  总体口径 {steady_one/CORES:.5f} %\n")

# ---------- 2) 模拟告警瞬间，用 monitor.py 的算法算自身 ----------
print(f"【告警瞬间】复现 _collect_top_processes 的算法（两次遍历 + 按比例分配）")

# 完全复刻 monitor.py 的逻辑
psutil.cpu_percent(interval=None)
for _ in psutil.process_iter(attrs=['cpu_percent']):
    pass

t_a = time.time()
c_a = app_proc.cpu_times()
time.sleep(1.0)
psu_time = psutil.cpu_percent(interval=None)
total_cpu = psu_time
c_b = app_proc.cpu_times()
t_b = time.time()

# 这一次采集本身消耗的 CPU
collect_cpu = (c_b.user + c_b.system) - (c_a.user + c_a.system)
collect_wall = t_b - t_a
print(f"  采集动作本身耗时 {collect_wall:.3f}s，消耗 CPU {collect_cpu:.4f}s")
print(f"  该瞬间应用占单核: {collect_cpu/collect_wall*100:.2f} %")

raw_procs = []
raw_sum = 0.0
self_raw = None
for proc in psutil.process_iter(attrs=['pid', 'name', 'cpu_percent']):
    try:
        info = proc.info
        if info['cpu_percent'] is None:
            continue
        if info['pid'] == 0:
            continue
        name = info['name'] or f"[PID:{info['pid']}]"
        if name in ('System Idle Process', 'Idle', 'kernel_task'):
            continue
        raw_pct = info['cpu_percent'] / CORES
        raw_sum += raw_pct
        if info['pid'] == app_proc.pid:
            self_raw = raw_pct
        raw_procs.append((info['pid'], name, raw_pct))
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        continue

print(f"  本轮 raw_sum（所有进程单核口径之和）= {raw_sum:.2f}")
print(f"  应用自身 raw_pct（已除以核数）        = {self_raw:.4f}" if self_raw is not None else "  未找到自身")

if self_raw is not None and raw_sum > 0.01:
    adjusted = self_raw / raw_sum * total_cpu
    print(f"  psutil 总体值 total_cpu              = {total_cpu:.2f}")
    print(f"  -> 按比例分配后写入日志的值           = {adjusted:.2f} %")

# 排序看它排第几
raw_procs.sort(key=lambda x: x[2], reverse=True)
rank = next((i+1 for i, r in enumerate(raw_procs) if r[0] == app_proc.pid), None)
print(f"  应用在本次快照中排名: 第 {rank} 位 / 共 {len(raw_procs)} 个进程")
print(f"  （Top 10 之外就不会出现在告警日志表格里）")

p.stdin.write("QUIT\n"); p.stdin.flush()
try:
    p.wait(timeout=15)
except Exception:
    p.kill()

print("\n" + "=" * 72)
print("说明")
print("=" * 72)
print("""
告警日志表格里的「CPU 占用率」= raw_pct / raw_sum × total_cpu。
这是「占系统总 CPU 的百分比」，与任务管理器一致。
因为经过按比例分配，单个进程的数字会随系统整体负载浮动 ——
系统空闲时被放大，系统繁忙时被压缩，不能当作稳态精确值。
要评估工具自身开销，应看外部回归测量的长期均值。
""")
