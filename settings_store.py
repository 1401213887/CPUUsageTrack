"""用户偏好持久化

用 QSettings 写入注册表 `HKCU\\Software\\CPUUsageTrack\\CPUUsageTrack`：
- 不需要在 exe 同级写文件，打包后也不受目录权限影响
- 卸载/迁移机器时清注册表即可

只存「下次打开还想沿用」的东西：上次监控的进程、采样参数、窗口大小位置。
"""

from PyQt5.QtCore import QByteArray, QSettings

_ORG = "CPUUsageTrack"
_APP = "CPUUsageTrack"


class UserPrefs:
    """读写用户偏好，读取时都带 fallback，方便首次运行"""

    def __init__(self):
        self._s = QSettings(_ORG, _APP)

    # ── 帧率监控目标（核心）───────────────────────────
    def fps_target(self, default: str = "") -> str:
        """上次监控的进程名；没有记录时返回 default"""
        value = self._s.value("fps/target", "")
        text = str(value).strip() if value is not None else ""
        return text or default

    def set_fps_target(self, name: str) -> None:
        self._s.setValue("fps/target", (name or "").strip())

    # ── CPU 采样参数 ─────────────────────────────────
    def interval(self, default: float) -> float:
        return self._read_float("cpu/interval", default)

    def set_interval(self, value: float) -> None:
        self._s.setValue("cpu/interval", float(value))

    def threshold(self, default: float) -> float:
        return self._read_float("cpu/threshold", default)

    def set_threshold(self, value: float) -> None:
        self._s.setValue("cpu/threshold", float(value))

    def cooldown(self, default: float) -> float:
        return self._read_float("cpu/cooldown", default)

    def set_cooldown(self, value: float) -> None:
        self._s.setValue("cpu/cooldown", float(value))

    # ── 界面状态 ────────────────────────────────────
    def chart_enabled(self, default: bool = False) -> bool:
        value = self._s.value("ui/chart_enabled", None)
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        return str(value).lower() in ("1", "true", "yes")

    def set_chart_enabled(self, enabled: bool) -> None:
        self._s.setValue("ui/chart_enabled", bool(enabled))

    def window_geometry(self):
        """返回上次的窗口几何（QByteArray），没有则 None"""
        value = self._s.value("ui/geometry", None)
        return value if isinstance(value, QByteArray) else None

    def set_window_geometry(self, geometry) -> None:
        if geometry is not None:
            self._s.setValue("ui/geometry", geometry)

    # ── 工具方法 ────────────────────────────────────
    def _read_float(self, key: str, default: float) -> float:
        value = self._s.value(key, None)
        if value is None:
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def clear(self) -> None:
        """清空全部偏好（恢复出厂行为）"""
        self._s.clear()
        self._s.sync()

    def storage_path(self) -> str:
        """返回配置文件在注册表中的位置，便于排查"""
        return self._s.fileName()
