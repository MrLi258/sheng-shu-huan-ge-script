# 契约：常驻触控通道（spec 008 US1）

本契约描述主机与设备端 MaaTouch 进程之间的部署、启动、握手与指令交互。

## 1. 部署

- 主机产物：`assets/runtime/maatouch/maatouch`（dex/APK，跨 ABI，随包入库）。
- 安装：`adb push <local> /data/local/tmp/maatouch`。
- dex 经 CLASSPATH 加载、只需可读，无需 chmod 可执行权限。

## 2. 启动

以持久子进程运行（命令作为 `adb shell` 的单个参数）：

```text
adb shell "CLASSPATH=/data/local/tmp/maatouch app_process / com.shxyke.MaaTouch.App"
```

- 主机：subprocess.Popen，stdin/stdout/stderr 为管道。
- 独立线程读 stdout（启动取握手两行，之后持续 drain）。
- 无需 adb forward、不占本地端口。

## 3. 握手（stdout）

启动后设备端输出（真机实测）：

```text
^ 10 720 1280 255
$ 255
```

- 解析 `^ <contacts> <max_x> <max_y> <max_pressure>` 与 `$` 行。
- 无 `v` 行；`$` 后数值为占位（非 pid）。
- 握手必须在超时（20s）内完成，否则视为不可用。

坐标映射：`tx = round(x * max_x / screen_w)`，夹紧 `[0, max_x-1]`；y 同理。

## 4. 指令（stdin，文本行）

| 指令 | 含义 |
|------|------|
| `c` | 提交批次 |
| `r` | 重置 |
| `d id x y pressure` | 按下 |
| `m id x y pressure` | 移动 |
| `u id` | 抬起 |
| `w ms` | 设备端等待 |
| `k key d/u/o` | 按键 |
| `t text` | 文本 |

tap：

```text
d 0 x y 1
u 0
c
```

swipe（设备端按 w 节奏，整批一个 c）：

```text
d 0 x1 y1 1
m 0 xi yi 1
w <step>
...
u 0
c
```

## 5. 失败语义契约

| 情形 | 判定 | 异常 | 调用方义务 |
|------|------|------|-----------|
| A 成功 | write+flush 成功 | — | 不再调用 adb |
| B 写入前不可用 | proc None / poll() 非 None | TouchUnavailable | 可回退 adb，仅注入一次 |
| C 写入中途失败 | write/flush OSError | TouchInjectionError | 禁止回退/重试，上抛处置 |

进程退出由看门狗检测并自动重连；重连期间动作回退 adb；连续 5 次重连失败进入 fallback。

## 6. 关闭

关 stdin → terminate（超时则 kill）→ `adb shell pkill -f com.shxyke.MaaTouch.App`。
