# 共用前端的台架复验

## 已完成的 STM32 内部参考采集

2026-12-10，CubeProgrammer 在用户测试板上识别到 `0x414`，即 STM32F101/F103 高容量系列，容量寄存器读回 256 KiB。测试固件写入 `0x20000800` 起的 SRAM，逐块读回验证后启动。ADC1 的通道 17 采集 VREFINT，UART 回传 120 帧。根据板上时钟，帧周期为 9999–10001 µs，帧号连续，12 位原始码范围 1486–1489。操作前后完整读回 Flash，SHA-256 一致。

[原始 CSV](../examples/evidence/f103-vrefint.csv)、[采集元数据](../examples/evidence/f103-vrefint.metadata.json)、[Flash 核对记录](../examples/evidence/f103-flash-check.json) 可独立检查。测量范围是内部 ADC、板上计时和串口。外部三路采集的测量偏差、换主控后的实板表现、设备时钟对外部时基的绝对误差仍待复验。

本项只需要 3.3 V 逻辑的串口。PA9 接适配器 RX，PA10 接适配器 TX，GND 共地。断电将 `BOOT0` 设为 `1`、`BOOT1` 设为 `0` 后上电进入 ROM 串口下载器。以下 `COM9` 为本次测试端口。完成后断电将 `BOOT0` 设回 `0`，再上电启动原固件。

```bash
python -m pip install pyserial
python firmware/stm32f103/build.py --ram-internal --out build/f103-ram
python firmware/f103_ram_smoke.py --port COM9 --firmware build/f103-ram/acq-f103.bin --out capture-vrefint.csv
```

启动和执行协议见 [ST AN3155](https://www.st.com/resource/en/application_note/cd00264342-stm32-microcontroller-system-memory-boot-mode-stmicroelectronics.pdf)。内部参考电压参数见 [STM32F103xC/D/E 数据手册](https://www.st.com/resource/en/datasheet/stm32f103zd.pdf)。

## 接线和参考

用共地的、可独立测量的三个低压直流源接 J1。三路为 0 到 2.65 V 范围，整个测试前端保持原电路。原始示例为 R1 220 Ω、R2 39 kΩ、R3 10 kΩ，C1–C3 为 100 pF。

| 信号 | 前端输出 | STM32F103C8 | ESP32-S3-DevKitC-1 | Raspberry Pi Pico | ADS1115 |
|---|---|---|---|---|---|
| A | J2.1 | PA0 | GPIO4 | GP26 | AIN0 |
| B | J2.2 | PA1 | GPIO5 | GP27 | AIN1 |
| C | J2.3 | PA2 | GPIO6 | GP28 | AIN2 |
| 地 | J2.4 | GND | GND | GND | GND |

Pico + ADS1115 连 GP4 SDA、GP5 SCL，模块电源 3.3 V，共地，地址 0x48，确认上拉接 3.3 V。Pico 裸板自身 ADC 与外置 ADC 用不同固件。不同开发板更换时保持输入电压、接地与环境条件一致。量程以板端允许输入为准，先用万用表核对电压。用于高阻节点的参考测量应考虑仪表输入阻抗带来的加载。记录参考读数和合理的不确定度，尤其是 B 路。

F103 的串行输出为 PA9，Pico 为 GP0，均使用 3.3 V 逻辑串口，波特率 115200。ESP32-S3 使用开发板的 UART0 转 USB 接口。三套固件每次复位输出 120 帧，三路同一帧共享时间戳。Pico 和 ESP32-S3 的时间戳是保留块的结束时间，适合估算帧周期和有效率。

## 构建

F103 包含裸机启动与链接文件。基线：

```bash
python firmware/stm32f103/build.py --gcc arm-none-eabi-gcc --out build/f103
```

用 `plan --emit-header build/profile.h` 生成新头文件后可加 `--profile build/profile.h` 构建修改版。对固件的烧录使用你选中的测试板，基地址是 STM32F103 的 `0x08000000`。其他 MCU 或量产工程使用各自 SDK，不复用此裸机配置头。

ESP32-S3 用 PlatformIO 和 ESP-IDF，项目在 `firmware/esp32s3`。运行 `pio run -d firmware/esp32s3`。Windows 深路径若触发 IDF 命令长度限制，把工作区和构建缓存映射到较短的路径，再重跑同一配置。

Pico 用 Pico SDK 2.2.0、CMake、Ninja 和 Arm GNU Toolchain。将 `PICO_SDK_PATH` 指向 SDK：

```bash
cmake -S firmware/pico -B build/pico -G Ninja -DPICO_BOARD=pico -DCMAKE_BUILD_TYPE=Release
cmake --build build/pico
cmake -S firmware/pico -B build/pico-ads -G Ninja -DPICO_BOARD=pico -DACQ_ADS1115=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build/pico-ads
```

## 采集与验收

安装 `pyserial`。选定对应测试板的端口，启动采集助手后复位板子。下面的串口和文件名是示例：

```bash
python firmware/capture_serial.py --port COM5 --firmware build/f103/acq-f103.bin --board F103-test-A --stimulus bench-input-v1 --reference-note "万用表已测得三路参考电压，参考表见 bench-case.json" --out bench.csv
```

复制对应的例子 case JSON，改为 `origin: bench`，将 stimulus、实测参考、参考不确定度、采样配置和硬件接线填完整。如用线性编码标度，F103/Pico 要写实际 ADC 参考满量程；ESP32-S3 固件提供校准后的毫伏。ADS1115 的 PGA 设置为 ±4.096 V，此项是编码量程而非允许输入超过供电。

```bash
python acquisition-verify/scripts/acq.py diagnose --case bench-case.json --capture bench.csv --metadata bench.metadata.json --enet examples/design/front-end.enet --out reports/bench
```

测试建议先用三路明显不同的稳定电压（例如 2.54 V、0.34 V、1.575 V），再重排或改变输入并重复采集。参考值由实测填入。预先锁定要求：每路至少 98 Hz，绝对误差上限 12 mV，允许丢帧 0。修改前后使用同组参考值和阈值。保留原始 CSV、板型号、固件 SHA-256、参考仪表和不确定度、连接样例和完整报告。若电路/导线实装与原理图不一样，也把实际接法记录下来。
