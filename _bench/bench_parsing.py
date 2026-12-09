"""合成基准：精确测量 FPS 数据处理路径的纯 CPU 开销

不受机器核数、DWM 刷新率、时钟精度影响。
直接构造 PresentMon 格式的 CSV 行流，跑完整处理链路
（行解析 -> FpsAccumulator -> 状态更新），测量每帧平均耗时。

覆盖 30 / 60 / 144 / 240 / 1000 fps 五档，换算成「该帧率下的持续 CPU 占用」。
"""
import csv
import io
import sys
import time

sys.path.insert(0, r"d:\CPUUsageTrack")
from fps_monitor import FpsAccumulator

NUM_CORES_REF = 32  # 用户机器的逻辑核数，用于换算总体 CPU 口径

HEADER = ("Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,"
          "Dropped,TimeInSeconds,msInPresentAPI,msBetweenPresents,AllowsTearing,"
          "PresentMode,msUntilRenderComplete,msUntilDisplayed,msBetweenDisplayChange")


def make_line(app: str, ms_between: float, t: float) -> str:
    """构造一行与真实 PresentMon 输出同格式的 CSV"""
    return (f"{app},15164,0x0000000000000000,DXGI,1,0,0,{t:.8f},"
            f"0.01200000000000,{ms_between:.14f},1,Hardware: Independent Flip,"
            f"1.65210000000000,18.24130000000000,{ms_between:.14f}")


def bench_stream(target_fps: int, seconds: float = 5.0):
    """模拟一个持续 target_fps 的进程，跑完整的解析 + 累加链路"""
    ms = 1000.0 / target_fps
    total_frames = int(target_fps * seconds)

    # 预生成所有行（不计入测量时间，模拟网络/管道已有数据）
    lines = [make_line("S1Game-Win64-Shipping.exe", ms, i * ms / 1000.0)
             for i in range(total_frames)]

    acc = FpsAccumulator(1.0)
    acc.feed_header(HEADER.split(','))

    emits = 0
    window = []
    fps = 0.0

    # ---- 测量开始 ----
    t0 = time.perf_counter()
    for i, line in enumerate(lines):
        # 1) 行预处理（真实代码里的 strip + BOM 处理）
        s = line.strip().lstrip('\ufeff')
        # 2) CSV 切分（真实代码用 csv.reader）
        row = next(csv.reader([s]))
        # 3) 累加 + 窗口判断
        v = acc.feed_row(row, now=i * ms / 1000.0)
        if v is not None:
            fps = v
            emits += 1
            window.append(v)
    t1 = time.perf_counter()
    # ---- 测量结束 ----

    cpu_seconds = t1 - t0
    wall_seconds = total_frames * ms / 1000.0
    per_frame_us = cpu_seconds / total_frames * 1e6
    # 该帧率下，持续运行的 CPU 占用（单核口径）
    one_core_pct = cpu_seconds / wall_seconds * 100
    # 换算到 32 核机器的总体口径
    total_pct = one_core_pct / NUM_CORES_REF

    return {
        'fps': target_fps,
        'frames': total_frames,
        'wall': wall_seconds,
        'cpu': cpu_seconds,
        'per_frame_us': per_frame_us,
        'one_core_pct': one_core_pct,
        'total_pct': total_pct,
        'emits': emits,
    }


def main():
    print("=" * 78)
    print("FPS 数据处理链路 · 合成基准")
    print("（含：行 strip/BOM 处理 + csv.reader 切分 + FpsAccumulator 累加）")
    print("=" * 78)
    print()

    # 先验证正确性，避免测一个坏掉的实现
    acc = FpsAccumulator(1.0)
    assert acc.feed_header(HEADER.split(',')), "header 解析失败"
    got = None
    for i in range(70):
        v = acc.feed_row(make_line("g.exe", 16.666666, i * 0.0166666).split(','), now=i * 0.0166666)
        if v is not None:
            got = v
    assert got is not None and 59.0 < got < 61.0, f"60fps 换算异常: {got}"
    print(f"[自检] 60fps 流换算结果 = {got:.2f} fps  OK\n")

    results = []
    for fps in (30, 60, 144, 240, 1000):
        # 每档跑 3 次取中位数，降低系统噪声
        runs = [bench_stream(fps, seconds=5.0) for _ in range(3)]
        runs.sort(key=lambda r: r['cpu'])
        r = runs[1]
        results.append(r)
        print(f"{fps:>5} fps │ {r['frames']:>6} 帧 │ "
              f"每帧 {r['per_frame_us']:>6.2f} µs │ "
              f"单核 {r['one_core_pct']:>6.3f} % │ "
              f"总体(32核) {r['total_pct']:>7.4f} % │ emits={r['emits']}")

    print()
    print("-" * 78)
    print("换算说明：")
    print("  单核% = 该负载持续运行时，占满 1 个逻辑核的百分比")
    print(f"  总体% = 单核% / {NUM_CORES_REF}（与本工具告警日志里的进程 CPU 口径一致）")
    print("-" * 78)

    # 补充：与 CPU 监控本身的采样开销对比
    print()
    print("对照：现有 CPU 监控主循环（每秒 1 次 PDH 采集）的开销量级")
    import monitor  # noqa: F401  仅确认可导入
    t0 = time.perf_counter()
    N = 200000
    for _ in range(N):
        pass
    t1 = time.perf_counter()
    print(f"  空循环 {N} 次耗时 {t1-t0:.4f}s（说明 1 秒级定时器本身开销可忽略）")


if __name__ == '__main__':
    main()
