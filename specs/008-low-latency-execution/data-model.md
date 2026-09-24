# 数据模型：低延迟执行（spec 008）

## TouchBackend（触控后端，抽象）

**职责**：在设备端常驻一个触控注入进程，提供 tap/swipe；独立部署、保活、重连与统计。

**字段（MaaTouchBackend）**：

| 字段 | 类型 | 说明 |
|------|------|------|
| serial | str | 设备序列号 |
| adb_path | str | adb 路径 |
| width / height | int | 屏幕逻辑尺寸（720/1280） |
| assets_dir | Path | 本地 MaaTouch 目录（assets/runtime/maatouch） |
| _proc | subprocess.Popen \| None | 持久 app_process 进程（stdin 写、stdout 读） |
| _cap | TouchCapability \| None | 握手得到的触控能力 |
| _lock | threading.RLock | 串行化动作与状态 |
| _health | TouchHealth | 健康状态 |
| _stats | TouchStats | 计数统计 |
| _stop_watchdog | threading.Event | 看门狗停止信号 |
| _watchdog | Thread \| None | 进程存活看门狗 |

**生命周期**：

| 操作 | 行为 |
|------|------|
| start | push APK → Popen app_process → 读 stdout 握手解析能力 → 启动看门狗 |
| tap / swipe | 写入前检测进程；构建指令写 stdin 并 flush |
| close | 关 stdin → terminate/kill 进程 → `pkill -f MaaTouch.App`；停看门狗 |

**不变量**：
- 进程未运行时写入前必抛 TouchUnavailable（可回退）。
- write/flush 中途失败必抛 TouchInjectionError（不重试）。
- 健康/统计读取线程安全。

## TouchCapability

| 字段 | 类型 | 说明 |
|------|------|------|
| max_contacts | int | 最大触点数（实测 10） |
| max_x / max_y | int | 触控坐标尺寸量（实测 720/1280） |
| max_pressure | int | 最大压力（实测 255） |

## TouchHealth / TouchStats

| 模型 | 字段 |
|------|------|
| TouchHealth | state(stopped/healthy/reconnecting/fallback)、connected、reconnect_count、fallback_count、last_command_at |
| TouchStats | command_count、fallback_count、uncertain_count、reconnect_count |

## FastTouchDevice（设备装饰器）

| 字段 | 类型 | 说明 |
|------|------|------|
| device | AndroidDevice | 被装饰设备（AdbDevice） |
| backend | TouchBackend \| None | 触控后端；None 等同 inner |

tap/swipe 三分支：成功（不调 inner）/ TouchUnavailable（回退 inner）/ TouchInjectionError（上抛）。其余方法委托 inner。

## 配置（DeviceConfig 扩展）

| 字段 | 默认 | 说明 |
|------|------|------|
| touch_source | "adb" | adb \| maatouch（兼容写 minitouch） |
| touch_assets | assets/runtime/maatouch | MaaTouch 本地目录 |

## wait-until（US2，无新数据模型）

仅默认 poll_interval_seconds 0.5 → 0.2；节点结构不变。
