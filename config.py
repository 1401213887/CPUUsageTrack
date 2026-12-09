"""配置管理模块"""
from dataclasses import dataclass, field


@dataclass
class AppConfig:
    """应用配置"""
    # 采样间隔（秒）
    interval: float = 1.0
    # 告警阈值（百分比）
    threshold: float = 90.0
    # 数据窗口大小（最多保留多少个数据点）
    max_data_points: int = 300
    # 日志最小间隔（秒），防刷机制
    log_cooldown: float = 10.0
    # 连续多少次采样都超阈值才告警（防单点毛刺误报）
    alert_consecutive: int = 2
    # 日志输出目录
    log_dir: str = "logs"
    # 帧率监控目标：固定监控这个进程，界面上不提供选择
    # 需要换目标时改这里（或改 CPUUsageTrack.spec 里的默认值）
    fps_target: str = "S1Game-Win64-Shipping.exe"


def default_config() -> AppConfig:
    """返回默认配置"""
    return AppConfig()
