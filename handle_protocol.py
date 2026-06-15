# -*- coding: utf-8 -*-
"""
协议处理模块

包含两个类：
  BLEProtocolHandler   — 项圈BLE协议（A10），用于构建/解析项圈侧帧
  StationProtocolHandler — 基站串口协议（A5），用于构建/解析PC↔基站串口帧，
                           以及将项圈BLE帧包装成透传帧发给基站

通信链路：PC串口 ──[A5]──> 基站 ──[BLE/A10]──> 项圈
"""

import struct
import re
import time
from logger_config import setup_logger

# 创建模块日志记录器
logger = setup_logger(__name__)


class BLEProtocolHandler:
    """项圈BLE协议处理（A10）

    帧格式：
      [5A A5] [PacketFlag 1B] [SeqNum 2B LE] [Opcode 1B] [Length 1B] [Attr_type 2B BE] [Attr_param nB]
    """

    FRAME_HEAD = bytes([0x5A, 0xA5])

    # A10帧字段索引
    IDX_HEAD        = 0   # 2字节
    IDX_PACKET_FLAG = 2   # 1字节
    IDX_SEQ_NUM     = 3   # 2字节
    IDX_OPCODE      = 5   # 1字节
    IDX_LENGTH      = 6   # 1字节（Attr_type + Attr_param 的总长度）
    IDX_ATTR_TYPE   = 7   # 2字节（大端）
    IDX_ATTR_PARAM  = 9   # n字节

    MIN_FRAME_LENGTH = 9  # Head(2)+PacketFlag(1)+SeqNum(2)+Opcode(1)+Length(1)+Attr_type(2)

    # 操作码（A10）
    OPCODE_GET      = 0x00  # 基站→项圈：查询，项圈需回复 STS
    OPCODE_SET      = 0x01  # 基站→项圈：设置，项圈需回复 STS
    OPCODE_SET_NACK = 0x02  # 基站→项圈：设置，项圈不回复
    OPCODE_STS      = 0x03  # 项圈→基站：回复 GET/SET
    OPCODE_IND_NACK = 0x04  # 项圈→基站：主动上报，基站不回复
    OPCODE_IND      = 0x05  # 项圈→基站：主动上报，基站需回复 IND_RSP
    OPCODE_IND_RSP  = 0x06  # 基站→项圈：回复 IND

    OPCODE_NAMES = {
        0x00: "GET",
        0x01: "SET",
        0x02: "SET_NACK",
        0x03: "STS",
        0x04: "IND_NACK",
        0x05: "IND",
        0x06: "IND_RSP",
    }

    # 通用属性
    ATTR_FIRMWARE_VERSION  = 0x0001  # 固件版本（字符串，GET）
    ATTR_FACTORY_RESET     = 0x0002  # 恢复出厂（无参数，SET/SET_NACK）
    ATTR_SYNC_TIME         = 0x0003  # 同步时间（4字节UTC，GET/SET/SET_NACK）
    ATTR_FIND_DEVICE       = 0x0004  # 闪灯（无参数，SET/SET_NACK）
    ATTR_STATION_CONN      = 0x7020  # 基站连接状态（1字节，0=已连接，1=未连接，SET/SET_NACK）

    # 音频属性
    ATTR_AUDIO_MODE            = 0x7000  # 音频工作模式（0-5，GET/SET/SET_NACK）
    ATTR_AUDIO_SAMPLE_RATE     = 0x7001  # 音频采样率（2字节，GET/SET/SET_NACK）
    ATTR_AUDIO_VAD_THRESHOLD   = 0x7002  # VAD阈值（3字节，GET/SET/SET_NACK）
    ATTR_AUDIO_DATA            = 0x7003  # 音频数据（120字节，IND_NACK）
    ATTR_AUDIO_TIMESTAMP       = 0x7004  # 历史音频上报通知（5字节，IND_NACK）
    ATTR_AUDIO_REALTIME_NOTIFY = 0x7011  # 实时音频上报通知（1字节，IND_NACK）
    ATTR_AUDIO_6AXIS_THRESHOLD = 0x700D  # 音频传感器触发阈值（9字节，GET/SET/SET_NACK）
    ATTR_AUDIO_ADC_GAIN        = 0x700E  # 音频ADC增益（2字节，GET/SET/SET_NACK）
    ATTR_AUDIO_VAD_WAIT_TIME   = 0x700F  # VAD等待时间（2字节，GET/SET/SET_NACK）
    ATTR_AUDIO_TIMER_PERIOD    = 0x7010  # 定时采集参数（4字节，GET/SET/SET_NACK）

    # 姿态传感器属性
    ATTR_6AXIS_MODE            = 0x7005  # 传感器上报模式（1字节，GET/SET/SET_NACK）
    ATTR_6AXIS_SAMPLE_RATE     = 0x7006  # 采样频率（2字节，GET/SET/SET_NACK）
    ATTR_6AXIS_THRESHOLD       = 0x7007  # 传感器阈值（3字节，GET/SET/SET_NACK）
    ATTR_6AXIS_DATA            = 0x7008  # 传感器数据包（202字节，IND_NACK）
    ATTR_6AXIS_TIMESTAMP       = 0x7009  # 历史传感器上报通知（5字节，IND_NACK）
    ATTR_6AXIS_REALTIME_NOTIFY = 0x7014  # 实时传感器上报通知（1字节，IND_NACK）
    ATTR_GYRO_RANGE            = 0x7012  # 陀螺仪量程（1字节，GET/SET/SET_NACK）
    ATTR_ACCEL_RANGE           = 0x7013  # 加速度计量程（1字节，GET/SET/SET_NACK）
    ATTR_GYRO_CALIBRATION_CTRL = 0xF000  # 角偏校准控制（1字节，0x00=未校准/0x01=开始，GET/SET/SET_NACK）
    ATTR_GYRO_CALIBRATION      = 0xF001  # 角偏校准值（12字节，GET/IND_NACK/IND）

    # 电源管理属性
    ATTR_BATTERY_STATUS      = 0x700A  # 电池状态（byte0=0未充电/1充电中/2充电过热保护，byte1=电量1-100%，GET/INDICA）
    ATTR_LOW_POWER_STRATEGY  = 0x700B  # 低功耗参数（4字节，GET/SET/SET_NACK）
    ATTR_WORK_STATUS         = 0x700C  # 情绪状态（1字节，0=开心/1=愉悦/2=平静/3=焦虑/4=痛苦，GET/SET/SET_NACK）
    ATTR_OVERHEAT_PROTECTION = 0x9001  # 过热保护状态（3字节，byte0=保护状态/byte1-2=实时温度×100，GET/INDICA）
    ATTR_OVERHEAT_THRESHOLD  = 0x9002  # 充电过热温度上限（2字节有符号大端，×100=℃，GET/SET/SET_NACK）

    # RGB属性
    ATTR_RGB_COLOR = 0x7015  # RGB颜色（3字节，byte0=R/byte1=G/byte2=B，GET/SET/SET_NACK）

    # 电量归零属性
    ATTR_BATTERY_RESET = 0x701A  # 电量读值归零（无参数，SET）

    # 产测属性
    ATTR_PRODUCTION_TEST_MODE = 0x0005  # 产测模式（SET，进入/退出产测模式）
    ATTR_BINDING_STATUS       = 0x0006  # 项圈绑定状态（SET，0x00=解绑）

    # 温度别名（ATTR_OVERHEAT_PROTECTION 的别名，用于充电温度查询）
    ATTR_CHARGING_TEMPERATURE = 0x9001  # 充电温度（与 ATTR_OVERHEAT_PROTECTION 相同）

    # 数据重传属性
    ATTR_RETRANSMIT_ACK      = 0x8001  # 数据重传应答（2字节，bit15-0=包序号，0=不重传/1=需重传，SET_NACK）
    ATTR_AUDIO_RETRANSMIT    = 0x8002  # 音频数据包丢包通知（1字节，0=无丢包/1=需从头重传，SET/SET_NACK）
    ATTR_6AXIS_RETRANSMIT    = 0x8003  # 姿态数据包丢包通知（1字节，0=无丢包/1=需从头重传，SET/SET_NACK）

    ATTR_TYPE_NAMES = {
        0x0001: "FIRMWARE_VERSION",
        0x0002: "FACTORY_RESET",
        0x0003: "SYNC_TIME",
        0x0004: "FIND_DEVICE",
        0x7020: "STATION_CONN",
        0x7000: "AUDIO_MODE",
        0x7001: "AUDIO_SAMPLE_RATE",
        0x7002: "AUDIO_VAD_THRESHOLD",
        0x7003: "AUDIO_DATA",
        0x7004: "AUDIO_TIMESTAMP",
        0x7011: "AUDIO_REALTIME_NOTIFY",
        0x700D: "AUDIO_6AXIS_THRESHOLD",
        0x700E: "AUDIO_ADC_GAIN",
        0x700F: "AUDIO_VAD_WAIT_TIME",
        0x7010: "AUDIO_TIMER_PERIOD",
        0x7005: "6AXIS_MODE",
        0x7006: "6AXIS_SAMPLE_RATE",
        0x7007: "6AXIS_THRESHOLD",
        0x7008: "6AXIS_DATA",
        0x7009: "6AXIS_TIMESTAMP",
        0x7014: "6AXIS_REALTIME_NOTIFY",
        0x7012: "GYRO_RANGE",
        0x7013: "ACCEL_RANGE",
        0xF000: "GYRO_CALIBRATION_CTRL",
        0xF001: "GYRO_CALIBRATION",
        0x700A: "BATTERY_STATUS",
        0x700B: "LOW_POWER_STRATEGY",
        0x700C: "WORK_STATUS",
        0x9001: "OVERHEAT_PROTECTION",
        0x9002: "OVERHEAT_THRESHOLD",
        0x7015: "RGB_COLOR",
        0x701A: "BATTERY_RESET",
        0x0005: "PRODUCTION_TEST_MODE",
        0x0006: "BINDING_STATUS",
        0x8001: "RETRANSMIT_ACK",
        0x8002: "AUDIO_RETRANSMIT",
        0x8003: "6AXIS_RETRANSMIT",
    }

    def __init__(self):
        pass

    def build_frame(self, opcode, attr_type, attr_param=b"", seq_num=0):
        """构建项圈BLE帧（A10格式，PacketFlag固定0x00）

        Args:
            opcode: 操作码
            attr_type: 属性类型
            attr_param: 属性参数
            seq_num: 消息序号（2字节小端），默认0；确认帧应使用被确认包的SeqNum
        """
        if not isinstance(opcode, int) or opcode < 0 or opcode > 255:
            raise ValueError(f"非法操作码: {opcode}")
        if not isinstance(attr_type, int) or attr_type < 0 or attr_type > 0xFFFF:
            raise ValueError(f"非法属性类型: {attr_type}")
        if not isinstance(attr_param, bytes):
            raise TypeError("属性参数必须是字节")

        length = 2 + len(attr_param)  # Attr_type(2) + Attr_param(n)
        if length > 255:
            raise ValueError(f"帧长超限: {length}")

        frame = bytearray()
        frame.extend(self.FRAME_HEAD)          # [0-1] Head
        frame.append(0x00)                     # [2]   PacketFlag
        frame.extend(struct.pack("<H", seq_num))  # [3-4] SeqNum 小端
        frame.append(opcode)                   # [5]   Opcode
        frame.append(length)                   # [6]   Length
        frame.extend(struct.pack(">H", attr_type))  # [7-8] Attr_type 大端
        frame.extend(attr_param)               # [9+]  Attr_param
        return bytes(frame)

    def parse_frame(self, data):
        """解析项圈BLE帧（A10格式）"""
        if not isinstance(data, (bytes, bytearray)):
            logger.error("parse_frame 接收到非字节数据")
            return None

        if len(data) < self.MIN_FRAME_LENGTH:
            logger.debug(f"帧太短: {len(data)} 字节")
            return None

        if data[self.IDX_HEAD:self.IDX_HEAD + 2] != self.FRAME_HEAD:
            logger.error("无效的帧头")
            return None

        opcode = data[self.IDX_OPCODE]
        length = data[self.IDX_LENGTH]
        expected_frame_size = self.IDX_ATTR_TYPE + length

        if len(data) < expected_frame_size:
            logger.debug("帧不完整")
            return None

        # 解析 SeqNum（2字节小端序）
        seq_num = struct.unpack("<H", data[self.IDX_SEQ_NUM:self.IDX_SEQ_NUM + 2])[0]

        attr_type = struct.unpack(">H", data[self.IDX_ATTR_TYPE:self.IDX_ATTR_TYPE + 2])[0]
        attr_param = data[self.IDX_ATTR_PARAM:expected_frame_size]

        # 解析 PacketFlag（1字节）
        packet_flag = data[self.IDX_PACKET_FLAG]

        result = {
            "valid": True,
            "packet_flag": packet_flag,
            "is_retransmit": bool(packet_flag & 0x40),   # bit6: 0=新数据, 1=重传数据
            "is_last_packet": bool(packet_flag & 0x20),   # bit5: 0=持续数据, 1=最后一包
            "is_big_data": bool(packet_flag & 0x80),      # bit7: 0=普通数据, 1=大数据包需检测
            "packet_seq": packet_flag & 0x1F,             # bit4-0: 0-31包序号
            "seq_num": seq_num,
            "opcode": opcode,
            "opcode_name": self.OPCODE_NAMES.get(opcode, f"UNKNOWN(0x{opcode:02X})"),
            "attr_type": attr_type,
            "attr_type_name": self.ATTR_TYPE_NAMES.get(attr_type, f"UNKNOWN(0x{attr_type:04X})"),
            "attr_param": attr_param,
            "length": length,
            "frame_size": expected_frame_size,
        }
        logger.debug(f"解析完成: {result['opcode_name']} {result['attr_type_name']}")
        return result

    def find_frame_in_buffer(self, buffer):
        head_pos = buffer.find(self.FRAME_HEAD)

        if head_pos == -1:
            logger.debug("未找到帧头，保留缓冲区等待更多数据")
            return None, buffer

        if head_pos > 0:
            logger.warning(f"跳过了 {head_pos} 字节")
            buffer = buffer[head_pos:]

        if len(buffer) < self.MIN_FRAME_LENGTH:
            return None, buffer

        length = buffer[self.IDX_LENGTH]
        expected_frame_size = self.IDX_ATTR_TYPE + length

        if len(buffer) < expected_frame_size:
            logger.debug(f"帧不完整: 已有 {len(buffer)} 字节, 需要 {expected_frame_size} 字节")
            return None, buffer

        frame_data = buffer[:expected_frame_size]
        remaining_buffer = buffer[expected_frame_size:]
        logger.debug(f"找到完整帧: {expected_frame_size} 字节")
        return frame_data, remaining_buffer

    def parse_firmware_version(self, attr_param):
        try:
            version = attr_param.decode("utf-8", errors="replace").strip()
            version = version.strip("\x00\r\n ")
            return version if version else None
        except Exception as e:
            logger.error(f"解析固件版本失败: {e}")
            return None

    def parse_mac_address(self, attr_param):
        try:
            if len(attr_param) == 6:
                # 6字节二进制格式，直接转换为大写十六进制字符串（不加冒号）
                mac = "".join([f"{b:02X}" for b in attr_param])
                return mac
            elif len(attr_param) == 12:
                # 12字节ASCII格式，去掉可能的冒号
                mac_str = attr_param.decode("ascii").upper()
                if re.match(r"^[0-9A-F]{12}$", mac_str):
                    return mac_str
                # 如果包含冒号，去掉冒号
                mac_str = mac_str.replace(":", "").replace("-", "")
                return mac_str
            elif len(attr_param) == 17:
                # 17字节ASCII格式（带冒号），去掉冒号
                mac = attr_param.decode("ascii").upper()
                mac = mac.replace(":", "").replace("-", "")
                return mac
            else:
                logger.error(f"无效的MAC地址长度: {len(attr_param)}")
                return None
        except Exception as e:
            logger.error(f"解析MAC地址失败: {e}")
            return None

    def parse_battery_status(self, attr_param):
        """
        解析充电状态 (ATTR_BATTERY_STATUS = 0x700A)

        数据格式: 2字节
          byte0: 0=未充电, 1=充电中, 2=充满缺报
          byte1: 剩余电量 1-100%
        """
        try:
            if len(attr_param) != 2:
                logger.error(f"无效的电池状态长度: {len(attr_param)}, 期望2字节")
                return None
            status_map = {0: "未充电", 1: "充电中", 2: "充电过热保护"}
            code = attr_param[0]
            level = attr_param[1]
            if level < 0 or level > 100:
                logger.warning(f"电池电量超出范围: {level}%")
            return {
                "charging_code": code,
                "charging_text": status_map.get(code, f"未知({code})"),
                "battery_level": level,
            }
        except Exception as e:
            logger.error(f"解析电池状态失败: {e}")
            return None

    def parse_overheat_protection(self, attr_param):
        """
        解析过热保护状态 (ATTR_OVERHEAT_PROTECTION = 0x9001)

        数据格式: 3字节
          byte0: 保护状态
            0x00 = 未超温
            0x01 = 已超温
            0x02 = 分压电阻脱落，NTC无法工作
            0x0F = 未初始化
          byte1-2: 实时温度（2字节有符号大端，放大100倍，/100 = ℃）
        """
        try:
            if len(attr_param) != 3:
                logger.error(f"无效的过热保护数据长度: {len(attr_param)}, 期望3字节")
                return None
            status_code = attr_param[0]
            status_map = {
                0x00: "未超温",
                0x01: "已超温",
                0x02: "NTC故障",
                0x0F: "未初始化",
            }
            temperature = struct.unpack('>h', attr_param[1:3])[0] / 100.0
            return {
                "status_code": status_code,
                "status_text": status_map.get(status_code, f"未知(0x{status_code:02X})"),
                "temperature": temperature,
            }
        except Exception as e:
            logger.error(f"解析过热保护状态失败: {e}")
            return None

    def parse_overheat_threshold(self, attr_param):
        """
        解析充电过热温度上限 (ATTR_OVERHEAT_THRESHOLD = 0x9002)

        数据格式: 2字节有符号大端，放大100倍，/100 = ℃
        """
        try:
            if len(attr_param) != 2:
                logger.error(f"无效的温度阈值数据长度: {len(attr_param)}, 期望2字节")
                return None
            raw = struct.unpack('>h', attr_param)[0]
            return raw / 100.0
        except Exception as e:
            logger.error(f"解析温度阈值失败: {e}")
            return None

    def parse_charging_temperature(self, attr_param):
        """
        解析充电温度 (ATTR_CHARGING_TEMPERATURE = 0x9001)
        与 parse_overheat_protection 相同，返回温度值（℃）

        Returns:
            float: 温度值(℃)，或 None
        """
        result = self.parse_overheat_protection(attr_param)
        if result is not None:
            return result.get('temperature')
        return None

    def parse_retransmit_ack(self, attr_param):
        """
        解析数据重传应答 (ATTR_RETRANSMIT_ACK = 0x8001)

        数据格式: 2字节
          bit15-0: 包序号，0=不需要重传，1=需要重传
        """
        try:
            if len(attr_param) != 2:
                logger.error(f"无效的重传应答数据长度: {len(attr_param)}, 期望2字节")
                return None
            value = struct.unpack('<H', attr_param)[0]
            return {"need_retransmit": bool(value), "packet_seq": value}
        except Exception as e:
            logger.error(f"解析重传应答失败: {e}")
            return None

    def parse_audio_retransmit(self, attr_param):
        """
        解析音频数据包丢包通知 (ATTR_AUDIO_RETRANSMIT = 0x8002)

        数据格式: 1字节
          0 = 无丢包
          1 = 需要从头重新开始
        """
        try:
            if len(attr_param) != 1:
                logger.error(f"无效的音频丢包通知长度: {len(attr_param)}, 期望1字节")
                return None
            return {"need_restart": bool(attr_param[0])}
        except Exception as e:
            logger.error(f"解析音频丢包通知失败: {e}")
            return None

    def parse_6axis_retransmit(self, attr_param):
        """
        解析姿态数据包丢包通知 (ATTR_6AXIS_RETRANSMIT = 0x8003)

        数据格式: 1字节
          0 = 无丢包
          1 = 需要从头重新开始
        """
        try:
            if len(attr_param) != 1:
                logger.error(f"无效的姿态丢包通知长度: {len(attr_param)}, 期望1字节")
                return None
            return {"need_restart": bool(attr_param[0])}
        except Exception as e:
            logger.error(f"解析姿态丢包通知失败: {e}")
            return None

    def parse_gyro_range(self, attr_param):
        try:
            if len(attr_param) != 1:
                logger.error("无效的陀螺仪量程长度")
                return None

            range_code = attr_param[0]
            range_map = {0: 16, 1: 32, 2: 64, 3: 128, 4: 256, 5: 512, 6: 1024, 7: 2048}

            if range_code not in range_map:
                logger.error(f"无效的陀螺仪量程代码: {range_code}")
                return None

            return {"range_code": range_code, "range_dps": range_map[range_code]}
        except Exception as e:
            logger.error(f"解析陀螺仪量程失败: {e}")
            return None

    def parse_accel_range(self, attr_param):
        try:
            if len(attr_param) != 1:
                logger.error("无效的加速度计量程长度")
                return None

            range_code = attr_param[0]
            range_map = {0: 2, 1: 4, 2: 8, 3: 16}

            if range_code not in range_map:
                logger.error(f"无效的加速度计量程代码: {range_code}")
                return None

            return {"range_code": range_code, "range_g": range_map[range_code]}
        except Exception as e:
            logger.error(f"解析加速度计量程失败: {e}")
            return None

    def parse_gyro_calibration_data(self, attr_param):
        """
        解析角偏校准值 (ATTR_GYRO_CALIBRATION = 0xF001)

        数据格式: 12字节（6个16位有符号整数，大端序）
          byte0-1  = acc_x
          byte2-3  = acc_y
          byte4-5  = acc_z
          byte6-7  = gyro_x
          byte8-9  = gyro_y
          byte10-11= gyro_z
        """
        try:
            if len(attr_param) != 12:
                logger.error(f"无效的陀螺仪校准数据长度: {len(attr_param)}, 期望12字节")
                return None

            acc_x  = struct.unpack('>h', attr_param[0:2])[0]
            acc_y  = struct.unpack('>h', attr_param[2:4])[0]
            acc_z  = struct.unpack('>h', attr_param[4:6])[0]
            gyro_x = struct.unpack('>h', attr_param[6:8])[0]
            gyro_y = struct.unpack('>h', attr_param[8:10])[0]
            gyro_z = struct.unpack('>h', attr_param[10:12])[0]

            result = {
                'acc_x': acc_x, 'acc_y': acc_y, 'acc_z': acc_z,
                'gyro_x': gyro_x, 'gyro_y': gyro_y, 'gyro_z': gyro_z,
            }
            logger.debug(f"陀螺仪校准数据: {result}")
            return result
        except Exception as e:
            logger.error(f"解析陀螺仪校准数据失败: {e}")
            return None

    def build_mac_address_param(self, mac_str):
        try:
            mac_str = mac_str.replace(":", "").replace("-", "").upper()
            if len(mac_str) != 12:
                raise ValueError(f"无效的MAC地址长度")
            mac_bytes = bytes.fromhex(mac_str)
            return mac_bytes
        except Exception as e:
            logger.error(f"构建MAC地址参数失败: {e}")
            return None

    def build_rgb_param(self, red, green, blue):
        if not (0 <= red <= 255 and 0 <= green <= 255 and 0 <= blue <= 255):
            raise ValueError(f"RGB值必须在0-255之间")
        return bytes([red, green, blue])

    def format_frame_hex(self, frame):
        return " ".join([f"{b:02X}" for b in frame])



class StationProtocolHandler:
    """基站串口协议处理（A5）

    帧格式（小端）：
      [5A A5] [CRC 1B] [SeqNum 2B LE] [Opcode 1B] [Length 2B LE] [Attr_type 2B LE] [Attr_param nB]

    CRC 计算范围：SeqNum(2B) + Attr_type(2B) + Attr_param(nB)
    CRC 算法：先对数据长度做异或，再逐字节异或

    通信参数：波特率921600，数据位8，偶校验，停止位1
    """

    FRAME_HEAD = bytes([0x5A, 0xA5])

    # 基站串口帧字段索引
    IDX_HEAD      = 0   # 2字节
    IDX_CRC       = 2   # 1字节
    IDX_SEQ_NUM   = 3   # 2字节 LE
    IDX_OPCODE    = 5   # 1字节
    IDX_LENGTH    = 6   # 2字节 LE（Attr_type + Attr_param 的总长度）
    IDX_ATTR_TYPE = 8   # 2字节 LE
    IDX_ATTR_PARAM = 10  # n字节

    MIN_FRAME_LENGTH = 10  # Head(2)+CRC(1)+SeqNum(2)+Opcode(1)+Length(2)+Attr_type(2)

    # 操作码（与项圈A10相同语义，但方向是 PC↔基站）
    OPCODE_GET      = 0x00  # PC→基站：查询，基站需回复 STS
    OPCODE_SET      = 0x01  # PC→基站：设置，基站需回复 STS
    OPCODE_SET_NACK = 0x02  # PC→基站：设置，基站不回复
    OPCODE_STS      = 0x03  # 基站→PC：回复 GET/SET
    OPCODE_IND_NACK = 0x04  # 基站→PC：主动上报，PC不回复
    OPCODE_IND      = 0x05  # 基站→PC：主动上报，PC需回复 IND_RSP
    OPCODE_IND_RSP  = 0x06  # PC→基站：回复 IND

    OPCODE_NAMES = {
        0x00: "GET",
        0x01: "SET",
        0x02: "SET_NACK",
        0x03: "STS",
        0x04: "IND_NACK",
        0x05: "IND",
        0x06: "IND_RSP",
    }

    # 基站属性码
    # 通用
    ATTR_FIRMWARE_VERSION = 0x0001  # 固件版本（字符串，GET）
    ATTR_MAC_ADDRESS      = 0x0002  # 基站MAC（6字节，GET）
    ATTR_SYNC_TIME        = 0x0003  # 同步时间（8字节UTC，GET/SET）
    ATTR_FACTORY_RESET    = 0x0004  # 恢复出厂（1字节，SET/SET_NACK）
    ATTR_REBOOT           = 0x0005  # 重启（1字节，SET/SET_NACK）
    # 项圈管理
    ATTR_COLLAR_SCAN_EN   = 0x1001  # 项圈扫描使能（1字节，GET/SET/SET_NACK）
    ATTR_COLLAR_FOUND     = 0x1002  # 扫描到项圈上报（6+12+1字节，IND_NACK）
    ATTR_COLLAR_ADD_DEL   = 0x1003  # 添加/删除项圈（6+1+1字节，SET/SET_NACK）
    ATTR_COLLAR_LIST      = 0x1004  # 项圈列表（1+n*19字节，GET/IND）
    ATTR_COLLAR_CONN_STS      = 0x1005  # 项圈连接状态（6+1+1字节，GET/IND）
    ATTR_COLLAR_CONN_INTERVAL = 0x1006  # 项圈连接状态上报间隔（2字节LE，单位s，SET/SET_NACK）
    ATTR_CONN_STS_CTRL        = 0x1006  # 连接状态上报控制（与COLLAR_CONN_INTERVAL同属性码）
    # 透传
    ATTR_PASSTHROUGH      = 0x2000  # 项圈连接透传（6+n字节，SET_NACK/IND）
    # BLE OTA
    ATTR_BLE_OTA_MODE     = 0x3001  # 进入BLE OTA模式（1字节，SET/SET_NACK）

    ATTR_TYPE_NAMES = {
        0x0001: "FIRMWARE_VERSION",
        0x0002: "MAC_ADDRESS",
        0x0003: "SYNC_TIME",
        0x0004: "FACTORY_RESET",
        0x0005: "REBOOT",
        0x1001: "COLLAR_SCAN_EN",
        0x1002: "COLLAR_FOUND",
        0x1003: "COLLAR_ADD_DEL",
        0x1004: "COLLAR_LIST",
        0x1005: "COLLAR_CONN_STS",
        0x1006: "CONN_STS_CTRL",
        0x2000: "PASSTHROUGH",
        0x3001: "BLE_OTA_MODE",
    }

    def __init__(self):
        pass

    @staticmethod
    def _calc_crc(data: bytes) -> int:
        """CRC8计算：覆盖从 SeqNum 到帧末尾的全部字节（SeqNum+Opcode+Length+Attr_type+Attr_param）
        先对数据总长度（低字节^高字节）做异或，再逐字节异或
        """
        length = len(data)
        crc = ((length >> 0) & 0xFF) ^ ((length >> 8) & 0xFF)
        for b in data:
            crc ^= b
        return crc & 0xFF

    def build_frame(self, opcode, attr_type, attr_param=b"", seq_num=None) -> bytes:
        """构建基站串口帧

        Args:
            opcode: 操作码
            attr_type: 属性类型
            attr_param: 属性参数
            seq_num: 消息序号（int），如果为None则默认0x0000

        实测字节序：Length 和 Attr_type 均为大端（BE），Attr_param 内容为小端（LE）。
        CRC 覆盖从 SeqNum 到帧尾全部字节。
        """
        if not isinstance(attr_param, bytes):
            raise TypeError("属性参数必须是字节")

        if seq_num is not None:
            seq_num_bytes = struct.pack(">H", seq_num)
        else:
            seq_num_bytes = b'\x00\x00'
        opcode_byte = bytes([opcode])
        length = 2 + len(attr_param)           # Attr_type(2) + Attr_param(n)
        length_bytes = struct.pack(">H", length)    # 大端
        attr_type_bytes = struct.pack(">H", attr_type)  # 大端

        # CRC 覆盖：SeqNum + Opcode + Length + Attr_type + Attr_param
        crc_data = seq_num_bytes + opcode_byte + length_bytes + attr_type_bytes + attr_param
        crc = self._calc_crc(crc_data)

        frame = bytearray()
        frame.extend(self.FRAME_HEAD)           # [0-1] Head
        frame.append(crc)                       # [2]   CRC
        frame.extend(seq_num_bytes)             # [3-4] SeqNum
        frame.append(opcode)                    # [5]   Opcode
        frame.extend(length_bytes)              # [6-7] Length BE
        frame.extend(attr_type_bytes)           # [8-9] Attr_type BE
        frame.extend(attr_param)                # [10+] Attr_param
        return bytes(frame)

    def build_passthrough_frame(self, collar_mac_hex: str, inner_ble_frame: bytes, station_seq_num=None) -> bytes:
        """构建透传帧，将项圈BLE帧包装后通过基站串口发出

        Args:
            collar_mac_hex: 项圈MAC字符串（如 "A87116107D2E"），
                            传入 "FFFFFFFFFFFF" 广播给所有已连接项圈
            inner_ble_frame: 由 BLEProtocolHandler.build_frame() 构建的项圈BLE帧
            station_seq_num: 基站帧SeqNum（int），如果为None则默认0x0000

        Returns:
            bytes: 可直接写入串口的基站透传帧
        """
        mac_str = collar_mac_hex.replace(":", "").replace("-", "").upper()
        if len(mac_str) != 12:
            raise ValueError(f"无效的MAC地址: {collar_mac_hex}")
        mac_bytes = bytes.fromhex(mac_str)
        attr_param = mac_bytes + inner_ble_frame
        return self.build_frame(self.OPCODE_SET, self.ATTR_PASSTHROUGH, attr_param, seq_num=station_seq_num)

    def parse_frame(self, data) -> dict:
        """解析基站串口帧，验证CRC"""
        if not isinstance(data, (bytes, bytearray)):
            logger.error("parse_frame 接收到非字节数据")
            return None

        if len(data) < self.MIN_FRAME_LENGTH:
            logger.debug(f"帧太短: {len(data)} 字节")
            return None

        if data[self.IDX_HEAD:self.IDX_HEAD + 2] != self.FRAME_HEAD:
            logger.error("无效的帧头")
            return None

        crc_recv = data[self.IDX_CRC]
        opcode = data[self.IDX_OPCODE]
        length = struct.unpack(">H", data[self.IDX_LENGTH:self.IDX_LENGTH + 2])[0]  # 大端
        expected_frame_size = self.IDX_ATTR_TYPE + length

        if len(data) < expected_frame_size:
            logger.debug(f"帧不完整: 已有 {len(data)} 字节, 需要 {expected_frame_size} 字节")
            return None

        attr_type_bytes = data[self.IDX_ATTR_TYPE:self.IDX_ATTR_TYPE + 2]
        attr_param = data[self.IDX_ATTR_PARAM:expected_frame_size]

        # CRC 覆盖从 SeqNum 到帧尾全部字节（使用原始帧字节，不区分字段字节序）
        crc_calc = self._calc_crc(bytes(data[self.IDX_SEQ_NUM:expected_frame_size]))
        if crc_recv != crc_calc:
            logger.warning(f"CRC校验失败: 收到 0x{crc_recv:02X}, 计算 0x{crc_calc:02X}")

        attr_type = struct.unpack(">H", attr_type_bytes)[0]  # 大端

        # 提取基站帧SeqNum（2字节，位于 IDX_SEQ_NUM 处）
        station_seq_num = struct.unpack(">H", data[self.IDX_SEQ_NUM:self.IDX_SEQ_NUM + 2])[0]

        return {
            "valid": True,
            "crc_ok": (crc_recv == crc_calc),
            "station_seq_num": station_seq_num,
            "opcode": opcode,
            "opcode_name": self.OPCODE_NAMES.get(opcode, f"UNKNOWN(0x{opcode:02X})"),
            "attr_type": attr_type,
            "attr_type_name": self.ATTR_TYPE_NAMES.get(attr_type, f"UNKNOWN(0x{attr_type:04X})"),
            "attr_param": bytes(attr_param),
            "length": length,
            "frame_size": expected_frame_size,
        }

    # 基站帧最大合理长度（实际帧最大几百字节，1024足够宽裕）
    MAX_FRAME_SIZE = 1024

    def find_frame_in_buffer(self, buffer: bytes):
        """在串口接收缓冲区中提取一个完整的基站帧

        Returns:
            (frame_data, remaining_buffer)，未找到完整帧时 frame_data=None
        """
        while True:  # 循环查找，跳过 Length 异常的帧头
            head_pos = buffer.find(self.FRAME_HEAD)
            if head_pos == -1:
                return None, buffer
            if head_pos > 0:
                logger.warning(f"基站帧：跳过了 {head_pos} 字节")
                buffer = buffer[head_pos:]
            if len(buffer) < self.MIN_FRAME_LENGTH:
                return None, buffer

            length = struct.unpack(">H", buffer[self.IDX_LENGTH:self.IDX_LENGTH + 2])[0]  # 大端
            expected_frame_size = self.IDX_ATTR_TYPE + length

            # Length 异常校验：防止巨大 Length 值导致缓冲区永远无法消费
            if expected_frame_size > self.MAX_FRAME_SIZE:
                logger.warning(
                    f"基站帧 Length 异常: Length=0x{length:04X}({length}), "
                    f"expected_size={expected_frame_size}, 跳过当前帧头继续搜索"
                )
                buffer = buffer[2:]  # 跳过当前 5A A5，搜索下一个帧头
                continue

            if len(buffer) < expected_frame_size:
                return None, buffer

            return bytes(buffer[:expected_frame_size]), buffer[expected_frame_size:]

    def extract_passthrough_payload(self, station_frame: dict):
        """从已解析的基站帧中提取透传内容（仅 Attr_type=0x2000 时有效）

        Returns:
            (collar_mac_hex, inner_ble_bytes) 或 None
        """
        if station_frame is None or station_frame.get("attr_type") != self.ATTR_PASSTHROUGH:
            return None
        param = station_frame["attr_param"]
        if len(param) < 6:
            logger.error(f"透传帧 Attr_param 太短: {len(param)} 字节")
            return None
        mac_hex = "".join(f"{b:02X}" for b in param[:6])
        inner = param[6:]
        return mac_hex, inner

    def parse_collar_found(self, attr_param: bytes) -> dict:
        """解析扫描到项圈上报 (ATTR_COLLAR_FOUND = 0x1002)

        数据格式: 6+12+1 = 19字节
          byte0-5:  项圈MAC（6字节）
          byte6-17: 项圈SN（12字节ASCII）
          byte18:   RSSI（有符号，dBm）
        """
        try:
            if len(attr_param) < 19:
                logger.error(f"COLLAR_FOUND 数据太短: {len(attr_param)}")
                return None
            mac = "".join(f"{b:02X}" for b in attr_param[0:6])
            sn = attr_param[6:18].decode("ascii", errors="replace").strip("\x00")
            rssi = struct.unpack("b", bytes([attr_param[18]]))[0]
            return {"mac": mac, "sn": sn, "rssi": rssi}
        except Exception as e:
            logger.error(f"解析 COLLAR_FOUND 失败: {e}")
            return None

    def parse_collar_conn_status(self, attr_param: bytes) -> dict:
        """解析项圈连接状态 (ATTR_COLLAR_CONN_STS = 0x1005)

        数据格式: 6+1+1 = 8字节
          byte0-5: 项圈MAC
          byte6:   连接状态（0=未连接，1=已连接）
          byte7:   RSSI（有符号，-127~128 dBm）
        """
        try:
            if len(attr_param) < 8:
                logger.error(f"COLLAR_CONN_STS 数据太短: {len(attr_param)}")
                return None
            mac = "".join(f"{b:02X}" for b in attr_param[0:6])
            connected = (attr_param[6] == 1)
            rssi = struct.unpack("b", bytes([attr_param[7]]))[0]
            return {"mac": mac, "connected": connected, "rssi": rssi}
        except Exception as e:
            logger.error(f"解析 COLLAR_CONN_STS 失败: {e}")
            return None

    def parse_collar_conn_interval(self, attr_param: bytes) -> int:
        """解析项圈连接状态上报间隔 (ATTR_COLLAR_CONN_INTERVAL = 0x1006)

        数据格式: 2字节小端无符号整数，单位 s
        """
        try:
            if len(attr_param) < 2:
                logger.error(f"COLLAR_CONN_INTERVAL 数据太短: {len(attr_param)}")
                return None
            interval_s = struct.unpack("<H", attr_param[0:2])[0]
            return interval_s
        except Exception as e:
            logger.error(f"解析 COLLAR_CONN_INTERVAL 失败: {e}")
            return None

    def build_collar_conn_interval_param(self, interval_s: int) -> bytes:
        """构建项圈连接状态上报间隔参数（2字节小端）

        Args:
            interval_s: 上报间隔，单位 s，范围 0-65535
        """
        if not (0 <= interval_s <= 65535):
            raise ValueError(f"间隔超出范围: {interval_s}")
        return struct.pack("<H", interval_s)

    def format_hex(self, data: bytes) -> str:
        return " ".join(f"{b:02X}" for b in data)
