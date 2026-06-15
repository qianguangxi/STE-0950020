"""
串口通信模块 - BLE协议版本
负责串口通信和BLE协议帧的收发
使用 handle_protocol.py 处理协议层的数据
"""
import os
import serial
import sys
import struct
import time
import threading
import queue
import subprocess
from pathlib import Path
from PyQt5.QtCore import QObject, pyqtSignal
from logger_config import setup_logger
from log_manager import log_manager

# 导入协议处理器
from handle_protocol import BLEProtocolHandler, StationProtocolHandler

# 创建模块日志记录器
logger = setup_logger(__name__)


def _get_app_dir():
    """获取应用程序所在目录（兼容PyInstaller打包和开发环境）"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    else:
        return Path(__file__).parent


class SerialCommunicator(QObject):
    """串口通信类 - 适配BLE协议"""

    # 定义信号
    connection_lost = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.serial_port = None
        self.is_connected = False
        self.read_thread = None
        self.stop_reading = False

        # 响应数据队列 - 用于线程间通信（存储原始字节数据）
        self.response_queue = queue.Queue()

        # BLE协议处理器（用于构建发往项圈的A10内层帧）
        self.protocol = BLEProtocolHandler()
        # 基站串口协议处理器（用于解析/构建串口A5帧）
        self.station_protocol = StationProtocolHandler()

        # 项圈MAC地址（连接后设置，用于透传帧包装）
        self.collar_mac = None

        # 串口写入锁（保护读取线程自动回复与业务线程写入的并发安全）
        self._serial_write_lock = threading.Lock()

        # 响应超时时间（秒）- BLE协议不需要等待"OK"，可以缩短
        self.timeout = 2  # 2秒超时

        # 音频播放子进程句柄（subprocess方式播放，进程隔离避免串口冲突）
        self._audio_process = None

    def _write_serial(self, data):
        """统一串口写入入口，记录发送的原始十六进制数据到日志"""
        hex_str = ' '.join(f'{b:02X}' for b in data)
        logger.debug(f"[串口发送] {hex_str}")
        log_manager.write_run_log(f"[串口发送] {hex_str}", 'DEBUG')
        self.serial_port.write(data)

    def connect(self, port, baudrate=921600, timeout=1):
        """连接串口"""
        try:
            self.serial_port = serial.Serial(
                port=port,
                baudrate=baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=timeout
            )

            # 清空缓冲区
            self.serial_port.flushInput()
            self.serial_port.flushOutput()

            self.is_connected = True
            self.stop_reading = False

            return True

        except Exception as e:
            logger.error(f"串口连接失败: {e}")
            return False

    def _send_audio_stop_command(self):
        """无条件发送停止音频采集指令，确保项圈停止采集，并等待确认与回复IND_RSP"""
        try:
            if not self.is_connected or not self.serial_port or not self.serial_port.is_open:
                return
            stop_ble_frame = self.protocol.build_frame(
                self.protocol.OPCODE_SET,
                self.protocol.ATTR_AUDIO_MODE,
                bytes([0x00])
            )
            stop_passthrough_frame = self._build_passthrough_frame(stop_ble_frame)
            if stop_passthrough_frame:
                self._write_serial(stop_passthrough_frame)
                self.serial_port.flush()
                logger.info("已发送音频采集停止指令（安全清理）")

                # 等待项圈停止确认（最多3秒），收到STS后继续
                stop_wait_start = time.time()
                stop_wait_timeout = 3  # 秒
                sts_received = False

                while time.time() - stop_wait_start < stop_wait_timeout:
                    try:
                        response = self.response_queue.get(timeout=0.5)
                        if response:
                            parsed = self._parse_response_frame(response)
                            if parsed:
                                # 收到 STS AUDIO_MODE=0x00 (确认停止)
                                if (parsed.get('opcode') == self.protocol.OPCODE_STS and
                                    parsed.get('attr_type') == self.protocol.ATTR_AUDIO_MODE):
                                    logger.debug("[MIC测试] 收到音频停止确认 STS AUDIO_MODE=0x00")
                                    log_manager.write_run_log("[MIC测试] 收到音频停止确认 STS AUDIO_MODE=0x00", 'DEBUG')
                                    sts_received = True
                                    break
                    except queue.Empty:
                        continue

                if not sts_received:
                    logger.debug("[MIC测试] 未收到音频停止STS确认（3秒超时）")

        except Exception as e:
            logger.warning(f"发送音频停止指令失败（安全清理）: {e}")

    def disconnect(self):
        """断开串口连接"""
        self.stop_listening()
        self.is_connected = False

        if self.serial_port and self.serial_port.is_open:
            self._send_audio_stop_command()
            self.serial_port.close()

        self.serial_port = None

    def start_listening(self):
        """启动串口读取线程监听（在启动测试时调用）"""
        if not self.is_connected:
            logger.warning("串口未连接，无法启动监听")
            return False

        # 如果读取线程已经在运行，无需重复启动
        if self.read_thread and self.read_thread.is_alive():
            logger.debug("读取线程已在运行，无需重复启动")
            return True

        self.stop_reading = False
        # 清空之前可能残留的队列数据
        self._clear_response_queue()

        self.read_thread = threading.Thread(target=self._read_thread)
        self.read_thread.daemon = True
        self.read_thread.start()
        logger.info("串口读取线程已启动")
        return True

    def stop_listening(self):
        """停止串口读取线程但保持连接"""
        self.stop_reading = True
        if self.read_thread and self.read_thread.is_alive():
            self.read_thread.join(timeout=2)
        self.read_thread = None
        # 清空队列中的残留数据
        self._clear_response_queue()
        logger.info("串口读取线程已停止")

    def _read_thread(self):
        """
        统一的后台读取线程 - BLE协议版本
        读取原始字节数据，放入队列供解析
        """
        buffer = bytearray()  # 字节缓冲区，用于处理不完整的帧
        exception_count = 0  # 连续异常计数器
        MAX_CONTINUOUS_EXCEPTIONS = 10  # 连续异常阈值

        while not self.stop_reading and self.is_connected:
            try:
                if self.serial_port and self.serial_port.in_waiting:
                    # 一次性读取所有可用数据
                    chunk = self.serial_port.read(self.serial_port.in_waiting)
                    buffer.extend(chunk)

                    logger.debug(f"读取 {len(chunk)} 字节, 缓冲区共 {len(buffer)} 字节")
                    log_manager.write_run_log(f"读取 {len(chunk)} 字节, 缓冲区共 {len(buffer)} 字节", 'DEBUG')
                    logger.debug(f"缓冲区内容: {self.station_protocol.format_hex(buffer)}")
                    log_manager.write_run_log(f"缓冲区内容: {self.station_protocol.format_hex(buffer)}", 'DEBUG')

                    # 尝试从缓冲区中提取完整的基站串口帧（A5协议，2字节Length）
                    while True:
                        frame_data, remaining_buffer = self.station_protocol.find_frame_in_buffer(bytes(buffer))

                        if frame_data is None:
                            # 没有找到完整帧，等待更多数据
                            buffer = bytearray(remaining_buffer)
                            break

                        # 找到完整帧，自动检测并回复时间同步请求（在入队前处理）
                        self._auto_check_and_reply_time_sync(frame_data)

                        # 放入队列供业务层消费
                        self.response_queue.put(frame_data)
                        logger.debug(f"提取完整帧: {self.station_protocol.format_hex(frame_data)}")
                        log_manager.write_run_log(f"提取完整帧: {self.station_protocol.format_hex(frame_data)}", 'DEBUG')

                        # 更新缓冲区
                        buffer = bytearray(remaining_buffer)

                # 短暂休眠，避免CPU占用过高
                time.sleep(0.01)

                # 成功读取后重置连续异常计数器
                exception_count = 0

            except serial.SerialException as e:
                # 严重串口错误，必须退出线程
                logger.error(f"严重串口错误，读取线程退出: {e}")
                self.connection_lost.emit()
                break

            except Exception as e:
                # 非串口异常，记录警告并尝试继续
                exception_count += 1
                logger.warning(f"读取线程非严重异常（连续第{exception_count}次）: {e}")
                if exception_count >= MAX_CONTINUOUS_EXCEPTIONS:
                    logger.error(f"读取线程连续异常达到{MAX_CONTINUOUS_EXCEPTIONS}次，退出线程")
                    self.connection_lost.emit()
                    break
                buffer.clear()
                continue

    def send_frame(self, frame_bytes, wait_response=True, timeout=None, expected_attr_type=None):
        """
        发送BLE协议帧

        Args:
            frame_bytes: 完整的BLE协议帧 (bytes)
            wait_response: 是否等待响应，默认True
            timeout: 超时时间（秒），如果为None则使用默认值
            expected_attr_type: 期望响应的属性类型（int）。若指定，当收到的响应属性类型不匹配时
                                 丢弃该帧并继续在超时内等待，用于过滤缓冲区中残留的旧响应帧。

        Returns:
            dict: 解析后的响应帧字典，或 None（无响应/超时）
        """
        if not self.is_connected or not self.serial_port:
            logger.error("串口未连接，无法发送帧")
            return None

        try:
            # 打印发送的帧（调试用）
            logger.debug(f"发送帧: {self.protocol.format_frame_hex(frame_bytes)}")
            log_manager.write_run_log(f"发送帧: {self.protocol.format_frame_hex(frame_bytes)}", 'DEBUG')

            # 在发送前清空队列中的旧数据，避免残留帧干扰本次响应
            self._clear_response_queue()

            # 发送帧
            self._write_serial(frame_bytes)
            self.serial_port.flush()

            if not wait_response:
                return True

            # 等待响应，自动跳过主动上报的通知帧
            actual_timeout = timeout if timeout is not None else self.timeout
            start_time = time.time()

            response_frame = self._wait_for_response_no_clear(timeout=actual_timeout)

            while response_frame:
                # 解析响应帧（A5协议）
                parsed = self.station_protocol.parse_frame(response_frame)
                if parsed and parsed.get('valid'):
                    # 检查是否为透传帧中的主动上报通知
                    if parsed['attr_type'] == self.station_protocol.ATTR_PASSTHROUGH:
                        inner_parsed = self._parse_response_frame(response_frame)
                        if inner_parsed and self._is_unsolicited_notification(inner_parsed):
                            remaining = actual_timeout - (time.time() - start_time)
                            logger.debug(
                                f"[send_frame] 跳过主动上报通知: {inner_parsed.get('opcode_name')} "
                                f"{inner_parsed.get('attr_type_name')}，继续等待（剩余 {remaining:.1f}s）"
                            )
                            if remaining <= 0:
                                break
                            response_frame = self._wait_for_response_no_clear(timeout=remaining)
                            continue
                        # 若调用方指定了期望属性类型，过滤属性不匹配的残留帧
                        if (inner_parsed and expected_attr_type is not None and
                                inner_parsed.get('attr_type') != expected_attr_type):
                            remaining = actual_timeout - (time.time() - start_time)
                            logger.warning(
                                f"[send_frame] 响应属性类型不匹配（期望 0x{expected_attr_type:04X}，"
                                f"收到 {inner_parsed.get('attr_type_name')}），丢弃并继续等待（剩余 {remaining:.1f}s）"
                            )
                            log_manager.write_run_log(
                                f"[send_frame] 丢弃属性不匹配帧: {inner_parsed.get('attr_type_name')}，继续等待", 'DEBUG'
                            )
                            if remaining <= 0:
                                break
                            response_frame = self._wait_for_response_no_clear(timeout=remaining)
                            continue
                    return parsed

                # 无效帧，继续等待
                remaining = actual_timeout - (time.time() - start_time)
                if remaining <= 0:
                    break
                response_frame = self._wait_for_response_no_clear(timeout=remaining)

            logger.warning("未收到响应")
            return None

        except Exception as e:
            logger.error(f"发送帧失败: {e}")
            return None

    def _wait_for_response(self, timeout=None):
        """
        等待响应帧 - BLE协议版本

        BLE协议特点:
        - 不需要等待"OK"标志
        - 通过帧头和Length字段判断完整性
        - 收到一个完整帧即可返回

        Args:
            timeout: 超时时间（秒），如果为None则使用self.timeout

        Returns:
            bytes: 完整的响应帧，或 None（超时）
        """
        # 使用传入的timeout，如果没有则使用默认值
        actual_timeout = timeout if timeout is not None else self.timeout

        start_time = time.time()

        # 清空队列中的旧数据（发送新命令前的残留数据）
        cleared_count = 0
        while not self.response_queue.empty():
            try:
                old_data = self.response_queue.get_nowait()
                logger.debug(f"清空旧帧: {self.protocol.format_frame_hex(old_data)}")
                cleared_count += 1
            except queue.Empty:
                break

        if cleared_count > 0:
            logger.debug(f"已清空 {cleared_count} 个旧帧")

        logger.debug(f"开始等待响应，超时时间: {actual_timeout}秒")

        # 等待响应帧
        while time.time() - start_time < actual_timeout:
            try:
                # 从队列读取完整的帧数据，设置100ms超时
                frame_data = self.response_queue.get(timeout=0.1)

                logger.debug(f"收到响应帧: {self.protocol.format_frame_hex(frame_data)}")
                log_manager.write_run_log(f"收到响应帧: {self.protocol.format_frame_hex(frame_data)}", 'DEBUG')

                # 验证帧的有效性（使用A5协议解析器）
                parsed = self.station_protocol.parse_frame(frame_data)

                if parsed and parsed['valid']:
                    # 收到有效帧，立即返回
                    return frame_data
                else:
                    # 无效帧，继续等待
                    logger.warning("收到无效帧，继续等待")
                    continue

            except queue.Empty:
                # 队列暂时为空，继续等待
                continue

        # 超时
        logger.warning(f"等待响应超时 ({actual_timeout}秒)")
        return None

    def _clear_response_queue(self):
        """清空响应队列中的所有旧数据
        
        注意：不清空串口物理缓冲区，因为后台接收线程持续读取串口数据，
        清空物理缓冲区会导致接收线程解析器状态错乱（帧被截断）。
        仅清空已解析入队的旧帧即可保证发送新指令后收到的是新响应。
        """
        cleared = 0
        while not self.response_queue.empty():
            try:
                old = self.response_queue.get_nowait()
                logger.debug(f"清空旧帧: {self.protocol.format_frame_hex(old) if hasattr(self.protocol, 'format_frame_hex') else old.hex()}")
                cleared += 1
            except queue.Empty:
                break
        if cleared > 0:
            logger.debug(f"已清空 {cleared} 个旧帧")
        return cleared

    def _wait_for_response_no_clear(self, timeout=None):
        """等待响应帧（不清空队列），用于跳过通知帧后继续等待下一帧

        与 _wait_for_response 相同，但不清空队列中已有的数据。

        Args:
            timeout: 超时时间（秒），如果为None则使用self.timeout

        Returns:
            bytes: 完整的响应帧，或 None（超时）
        """
        actual_timeout = timeout if timeout is not None else self.timeout
        start_time = time.time()

        while time.time() - start_time < actual_timeout:
            try:
                frame_data = self.response_queue.get(timeout=0.1)

                logger.debug(f"收到响应帧: {self.protocol.format_frame_hex(frame_data)}")
                log_manager.write_run_log(f"收到响应帧: {self.protocol.format_frame_hex(frame_data)}", 'DEBUG')

                parsed = self.station_protocol.parse_frame(frame_data)
                if parsed and parsed['valid']:
                    return frame_data
                else:
                    logger.warning("收到无效帧，继续等待")
                    continue

            except queue.Empty:
                continue

        logger.warning(f"等待响应超时 ({actual_timeout}秒)")
        return None

    # ==================== 透传帧辅助方法 ====================

    def _build_passthrough_frame(self, ble_frame, station_seq_num=None):
        """将BLE帧包装为基站透传帧

        Args:
            ble_frame: 由 BLEProtocolHandler.build_frame() 构建的BLE内帧
            station_seq_num: 基站帧SeqNum（int），如果为None则默认0x0000

        Returns:
            bytes: 可直接写入串口的基站透传帧
        """
        mac = self.collar_mac or "FFFFFFFFFFFF"
        return self.station_protocol.build_passthrough_frame(mac, ble_frame, station_seq_num=station_seq_num)

    def _parse_response_frame(self, frame_data):
        """解析响应帧，自动处理透传帧内层BLE帧提取

        如果响应是透传帧（attr_type=0x2000），则提取内层BLE帧并解析；
        否则直接返回站级解析结果。

        Args:
            frame_data: 从队列中获取的原始帧字节

        Returns:
            dict: 解析后的帧字典（透传帧返回内层BLE帧），或 None
        """
        station_parsed = self.station_protocol.parse_frame(frame_data)
        if not station_parsed or not station_parsed.get('valid'):
            return None

        # 如果是透传帧，提取内层BLE帧
        if station_parsed['attr_type'] == self.station_protocol.ATTR_PASSTHROUGH:
            payload = self.station_protocol.extract_passthrough_payload(station_parsed)
            if payload:
                _, inner_bytes = payload
                inner_parsed = self.protocol.parse_frame(inner_bytes)
                if inner_parsed:
                    # 将基站帧的SeqNum传递到内层解析结果中
                    inner_parsed['station_seq_num'] = station_parsed.get('station_seq_num', 0)
                    logger.debug(f"透传帧内层: {inner_parsed['opcode_name']} {inner_parsed['attr_type_name']} (基站SeqNum=0x{inner_parsed['station_seq_num']:04X})")
                return inner_parsed
            logger.warning("透传帧payload提取失败")
            return None

        # 非透传帧，直接返回站级解析结果
        return station_parsed

    def _is_unsolicited_notification(self, parsed):
        """判断解析后的帧是否为设备主动上报的通知帧（非命令响应）

        主动上报通知帧的特征:
        - opcode 为 IND_NACK (0x04): 设备主动上报，无需回复
        - opcode 为 IND (0x05): 设备主动上报，需要回复（如时间同步已在读取线程自动处理）

        已知的主动上报类型包括:
        - IND_NACK BATTERY_STATUS（电池状态）
        - IND_NACK OVERHEAT_PROTECTION（过热保护）
        - IND_NACK AUDIO_DATA / AUDIO_TIMESTAMP / AUDIO_REALTIME_NOTIFY（音频相关）
        - IND_NACK 6AXIS_DATA / 6AXIS_TIMESTAMP / 6AXIS_REALTIME_NOTIFY（传感器相关）
        - IND_NACK GYRO_CALIBRATION（陀螺仪校准结果）
        - IND TIME_SYNC（时间同步请求，已在读取线程自动回复）

        Args:
            parsed: _parse_response_frame 返回的解析字典

        Returns:
            bool: True 表示是主动上报通知帧，应跳过
        """
        if not parsed:
            return False

        opcode = parsed.get('opcode')

        # IND_NACK (0x04): 设备主动上报，不需要回复
        if opcode == self.protocol.OPCODE_IND_NACK:
            return True

        # IND (0x05): 设备主动上报，需要回复（时间同步等已在读取线程处理）
        if opcode == self.protocol.OPCODE_IND:
            return True

        return False

    def send_ble_command(self, opcode, attr_type, attr_param=b"", wait_response=True, timeout=None,
                         expected_attr_type=None):
        """发送BLE指令到项圈（自动包装透传帧）

        完整链路: BLE帧构建 → 透传帧包装 → 串口发送 → 响应透传帧解析 → 返回内层BLE结果

        Args:
            opcode: BLE操作码（如 OPCODE_GET, OPCODE_SET）
            attr_type: BLE属性类型（如 ATTR_RGB_COLOR）
            attr_param: BLE属性参数
            wait_response: 是否等待响应
            timeout: 超时时间（秒）
            expected_attr_type: 期望响应的属性类型（int）。若指定，当收到的响应属性类型不匹配时
                                 丢弃该帧并继续在超时内等待，用于过滤缓冲区中残留的旧响应帧。

        Returns:
            dict: 解析后的BLE内层响应帧字典，或 None/True
        """
        # 1. 构建BLE内帧
        ble_frame = self.protocol.build_frame(opcode, attr_type, attr_param)

        # 2. 用基站透传帧包装
        passthrough_frame = self._build_passthrough_frame(ble_frame)

        # 3. 发送
        if not self.is_connected or not self.serial_port:
            logger.error("串口未连接，无法发送帧")
            return None

        # 在发送前清空队列中的旧数据，避免残留帧干扰本次响应
        self._clear_response_queue()

        try:
            logger.debug(f"发送透传帧: {self.station_protocol.format_hex(passthrough_frame)}")
            log_manager.write_run_log(f"发送透传帧: {self.station_protocol.format_hex(passthrough_frame)}", 'DEBUG')
            self._write_serial(passthrough_frame)
            self.serial_port.flush()
        except Exception as e:
            logger.error(f"发送透传帧失败: {e}")
            return None

        if not wait_response:
            return True

        # 4. 等待响应，自动跳过主动上报的通知帧
        actual_timeout = timeout if timeout is not None else self.timeout
        start_time = time.time()
        # 跳过非目标帧后立即重试标记，避免每次 queue.get 等待 50ms 累积消耗超时预算
        immediate_retry = False

        while time.time() - start_time < actual_timeout:
            try:
                # 刚跳过非目标帧时使用 timeout=0 立即拉取下一帧，队列空了再恢复 50ms 等待
                get_timeout = 0 if immediate_retry else 0.05
                frame_data = self.response_queue.get(timeout=get_timeout)
                immediate_retry = False  # 成功取到帧，重置标记

                logger.debug(f"收到响应帧: {self.protocol.format_frame_hex(frame_data)}")
                log_manager.write_run_log(f"收到响应帧: {self.protocol.format_frame_hex(frame_data)}", 'DEBUG')

                # 验证帧的有效性（站级协议）
                station_parsed = self.station_protocol.parse_frame(frame_data)
                if not station_parsed or not station_parsed.get('valid'):
                    logger.warning("收到无效帧，继续等待")
                    immediate_retry = True
                    continue

                # 解析响应（自动处理透传帧，提取内层BLE帧）
                parsed = self._parse_response_frame(frame_data)
                if not parsed:
                    immediate_retry = True
                    continue

                # 跳过主动上报的通知帧（如 IND_NACK BATTERY_STATUS、OVERHEAT_PROTECTION 等）
                # 记录日志后立即 continue，不做额外处理，避免消耗目标响应等待时间
                if self._is_unsolicited_notification(parsed):
                    # 对 IND AUDIO_REALTIME_NOTIFY 自动回复 IND_RSP，防止项圈重传干扰后续通信
                    if (parsed.get('opcode') == self.protocol.OPCODE_IND and
                            parsed.get('attr_type') == self.protocol.ATTR_AUDIO_REALTIME_NOTIFY):
                        if len(parsed.get('attr_param', b'')) >= 1:
                            notify_value = parsed['attr_param'][0]
                            ind_rsp_ble_frame = self.protocol.build_frame(
                                self.protocol.OPCODE_IND_RSP,
                                self.protocol.ATTR_AUDIO_REALTIME_NOTIFY,
                                bytes([notify_value])
                            )
                            ind_rsp_passthrough = self._build_passthrough_frame(ind_rsp_ble_frame)
                            try:
                                self._write_serial(ind_rsp_passthrough)
                                self.serial_port.flush()
                                logger.debug(
                                    f"[自动回复] AUDIO_REALTIME_NOTIFY IND_RSP (0x{notify_value:02X}), "
                                    f"帧: {' '.join(f'{b:02X}' for b in ind_rsp_passthrough)}"
                                )
                            except Exception as e:
                                logger.warning(f"[自动回复] IND_RSP发送失败: {e}")

                    logger.debug(
                        f"跳过主动上报通知: {parsed.get('opcode_name')} {parsed.get('attr_type_name')}，"
                        f"继续等待目标响应"
                    )
                    log_manager.write_run_log(
                        f"跳过主动上报通知: {parsed.get('opcode_name')} {parsed.get('attr_type_name')}", 'DEBUG'
                    )
                    immediate_retry = True  # 立即继续拉取，不等待 50ms
                    continue

                # 若调用方指定了期望属性类型，则过滤属性不匹配的残留帧（如延迟到达的 STS AUDIO_MODE 等）
                if expected_attr_type is not None and parsed.get('attr_type') != expected_attr_type:
                    remaining = actual_timeout - (time.time() - start_time)
                    logger.warning(
                        f"响应属性类型不匹配（期望 0x{expected_attr_type:04X}，"
                        f"收到 {parsed.get('attr_type_name')}），丢弃并继续等待（剩余 {remaining:.1f}s）"
                    )
                    log_manager.write_run_log(
                        f"丢弃属性不匹配帧: {parsed.get('attr_type_name')}，继续等待", 'DEBUG'
                    )
                    immediate_retry = True  # 立即继续拉取，不等待 50ms
                    continue

                # 收到目标响应帧（STS 命令响应），返回给业务层处理
                return parsed

            except queue.Empty:
                immediate_retry = False  # 队列已空，恢复正常等待
                continue

        logger.warning(f"等待BLE命令响应超时 ({actual_timeout}秒)")
        return None

    # ==================== 业务接口层 ====================
    # 提供与原来相同的业务接口，保证向上兼容

    def bind_collar(self, timeout=None):
        """
        绑定项圈 - 发送 SET 指令将绑定状态设为已绑定(0x01)

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值5秒

        Returns:
            bool: True（绑定成功）或 False（绑定失败）
        """
        logger.debug("========== 绑定项圈 ==========")
        log_manager.write_run_log("========== 绑定项圈 ==========", 'DEBUG')

        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_BINDING_STATUS,
            bytes([0x01]),  # 0x01 = 绑定
            wait_response=True,
            timeout=timeout or 5,
            expected_attr_type=self.protocol.ATTR_BINDING_STATUS
        )

        if response and response.get('valid'):
            if response.get('opcode') == self.protocol.OPCODE_STS:
                logger.debug("绑定项圈成功")
                log_manager.write_run_log("绑定项圈成功", 'DEBUG')
                logger.debug("=====================================")
                log_manager.write_run_log("=====================================", 'DEBUG')
                return True
            else:
                logger.warning(f"绑定响应的操作码不是STS: {response.get('opcode_name')}")
        else:
            logger.warning("绑定项圈无响应或响应无效")

        logger.error("绑定项圈失败")
        log_manager.write_run_log("绑定项圈失败", 'ERROR')
        logger.error("=====================================")
        log_manager.write_run_log("=====================================", 'ERROR')
        return False

    def unbind_collar(self, timeout=None):
        """
        解绑项圈 - 发送 SET 指令将绑定状态设为未绑定(0x00)

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            bool: True（解绑成功）或 False（解绑失败）
        """
        logger.debug("========== 解绑项圈 ==========")
        log_manager.write_run_log("========== 解绑项圈 ==========", 'DEBUG')

        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_BINDING_STATUS,
            bytes([0x00]),  # 0x00 = 解绑
            wait_response=True,
            timeout=timeout or 5,
            expected_attr_type=self.protocol.ATTR_BINDING_STATUS
        )

        if response and response.get('valid'):
            if response.get('opcode') == self.protocol.OPCODE_STS:
                logger.debug("解绑项圈成功")
                log_manager.write_run_log("解绑项圈成功", 'DEBUG')
                logger.debug("=====================================")
                log_manager.write_run_log("=====================================", 'DEBUG')
                return True
            else:
                logger.warning(f"响应的操作码不是STS: {response.get('opcode_name')}")
        else:
            logger.warning("解绑项圈无响应或响应无效")

        logger.error("解绑项圈失败")
        log_manager.write_run_log("解绑项圈失败", 'ERROR')
        logger.error("=====================================")
        log_manager.write_run_log("=====================================", 'ERROR')
        return False

    def station_factory_reset(self, timeout=3):
        """
        基站工厂重置（解绑完成后执行，清理基站侧绑定信息）

        发送 SET 指令到基站 ATTR_FACTORY_RESET(0x0004)，无额外参数。
        等待基站回复 STS + ATTR_FACTORY_RESET。

        Args:
            timeout: 超时时间（秒），默认3秒

        Returns:
            bool: True（重置成功）或 False（失败/超时）
        """
        logger.debug("========== 基站工厂重置 ==========")
        log_manager.write_run_log("========== 基站工厂重置 ==========", 'DEBUG')

        # 构建基站级 SET 帧（直接发给基站，非透传帧）
        reset_frame = self.station_protocol.build_frame(
            self.station_protocol.OPCODE_SET,
            self.station_protocol.ATTR_FACTORY_RESET,
            b''  # 无额外参数
        )
        logger.debug(f"发送基站重置帧: {self.station_protocol.format_hex(reset_frame)}")
        log_manager.write_run_log(f"发送基站重置帧: {self.station_protocol.format_hex(reset_frame)}", 'DEBUG')

        if not self.is_connected or not self.serial_port:
            logger.error("串口未连接，无法发送基站重置帧")
            return False

        try:
            # 清空队列残留数据
            self._clear_response_queue()

            # 发送帧
            self._write_serial(reset_frame)
            self.serial_port.flush()

            # 等待基站 STS 响应
            start_time = time.time()
            while time.time() - start_time < timeout:
                try:
                    frame_data = self.response_queue.get(timeout=0.1)
                except queue.Empty:
                    continue

                logger.debug(f"收到基站响应帧: {self.station_protocol.format_hex(frame_data)}")
                log_manager.write_run_log(
                    f"收到基站响应帧: {self.station_protocol.format_hex(frame_data)}", 'DEBUG'
                )

                parsed = self.station_protocol.parse_frame(frame_data)
                if not (parsed and parsed.get('valid')):
                    logger.warning("收到无效基站帧，继续等待")
                    continue

                # 验证：opcode == STS 且 attr_type == ATTR_FACTORY_RESET
                if (parsed.get('opcode') == self.station_protocol.OPCODE_STS and
                        parsed.get('attr_type') == self.station_protocol.ATTR_FACTORY_RESET):
                    logger.debug("基站工厂重置成功")
                    log_manager.write_run_log("基站工厂重置成功", 'DEBUG')
                    logger.debug("=====================================")
                    log_manager.write_run_log("=====================================", 'DEBUG')
                    return True
                else:
                    logger.warning(
                        f"收到非目标响应: opcode={parsed.get('opcode_name')}, "
                        f"attr_type={parsed.get('attr_type_name')}，继续等待"
                    )

            logger.error(f"基站工厂重置超时（{timeout}秒）")
            log_manager.write_run_log(f"基站工厂重置超时（{timeout}秒）", 'ERROR')
            logger.error("=====================================")
            log_manager.write_run_log("=====================================", 'ERROR')
            return False

        except Exception as e:
            logger.error(f"基站工厂重置异常: {e}")
            log_manager.write_run_log(f"基站工厂重置异常: {e}", 'ERROR')
            return False

    def enter_production_test_mode(self, timeout=None):
        """
        进入产测模式（所有测试前必须先执行）

        发送: 5A A5 00 01 02 00 05
        接收: 5A A5 00 03 03 00 05 00

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            bool: True（进入成功）或 False（进入失败）
        """
        logger.debug("========== 进入产测模式 ==========")
        log_manager.write_run_log("========== 进入产测模式 ==========", 'DEBUG')

        # 通过透传帧发送SET请求到项圈，指定期望属性类型以过滤残留旧响应帧
        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_PRODUCTION_TEST_MODE,
            b'',  # 无参数
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_PRODUCTION_TEST_MODE
        )

        if response and response['valid']:
            # 检查操作码是否为STS（状态响应）
            if response['opcode'] == self.protocol.OPCODE_STS:
                # 检查属性类型是否匹配
                if response['attr_type'] == self.protocol.ATTR_PRODUCTION_TEST_MODE:
                    # 检查参数是否为 0x00（成功标志）
                    if len(response['attr_param']) >= 1 and response['attr_param'][0] == 0x00:
                        logger.debug(f"进入产测模式成功")
                        log_manager.write_run_log("进入产测模式成功", 'DEBUG')
                        logger.debug(f"=====================================")
                        log_manager.write_run_log("=====================================", 'DEBUG')
                        return True
                    else:
                        logger.warning(f"响应参数不是0x00: {response['attr_param'].hex()}")
            else:
                logger.warning(f"响应的操作码不是STS: {response['opcode_name']}")

        logger.error(f"进入产测模式失败")
        log_manager.write_run_log("进入产测模式失败", 'ERROR')
        logger.error(f"=====================================")
        log_manager.write_run_log("=====================================", 'ERROR')
        return False

    def battery_reset_to_zero(self, timeout=None):
        """
        电量读值归零测试

        发送 SET 命令到 ATTR_BATTERY_RESET(0x701A)，无参数
        收到 STS 回复即为成功

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值5秒

        Returns:
            bool: True=归零成功, False=失败
        """
        if timeout is None:
            timeout = 5

        logger.debug("========== 电量读值归零 ==========")
        log_manager.write_run_log("========== 电量读值归零 ==========", 'DEBUG')

        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_BATTERY_RESET,
            b'',  # 无参数
            wait_response=True,
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_BATTERY_RESET
        )

        if response and response.get('valid'):
            if response.get('opcode') == self.protocol.OPCODE_STS:
                logger.debug("电量读值归零成功")
                log_manager.write_run_log("电量读值归零成功", 'DEBUG')
                logger.debug("=====================================")
                log_manager.write_run_log("=====================================", 'DEBUG')
                return True
            else:
                logger.warning(f"响应的操作码不是STS: {response.get('opcode_name')}")

        logger.warning("电量读值归零失败（超时或错误回复）")
        log_manager.write_run_log("电量读值归零失败", 'ERROR')
        logger.debug("=====================================")
        log_manager.write_run_log("=====================================", 'DEBUG')
        return False

    def get_mac_address(self, timeout=None):
        """
        获取MAC地址（自定义扩展）

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            str: MAC地址字符串，如 "A8:71:16:C0:07:E0"，或 None
        """
        logger.debug(f"查询MAC地址...")
        log_manager.write_run_log("查询MAC地址...", 'DEBUG')

        # 通过透传帧发送GET请求到项圈，指定期望属性类型以过滤残留旧响应帧
        response = self.send_ble_command(
            self.protocol.OPCODE_GET,
            self.protocol.ATTR_MAC_ADDRESS,
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_MAC_ADDRESS
        )

        if response and response['valid']:
            # 检查操作码是否为STS（状态响应）
            if response['opcode'] == self.protocol.OPCODE_STS:
                # 检查属性类型是否匹配
                if response['attr_type'] == self.protocol.ATTR_MAC_ADDRESS:
                    # 解析MAC地址
                    mac = self.protocol.parse_mac_address(response['attr_param'])
                    logger.debug(f"MAC地址: {mac}")
                    log_manager.write_run_log(f"MAC地址: {mac}", 'DEBUG')
                    return mac
            else:
                logger.warning(f"响应的操作码不是STS: {response['opcode_name']}")

        logger.warning(f"获取MAC地址失败")
        return None

    def get_firmware_version(self, timeout=None):
        """
        获取固件版本

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            str: 固件版本字符串，如 "SFW-1007500_V0.0.0.1b1"，或 None
        """
        logger.debug(f"查询固件版本...")
        log_manager.write_run_log("查询固件版本...", 'DEBUG')

        # 通过透传帧发送GET请求到项圈，指定期望属性类型以过滤残留旧响应帧
        response = self.send_ble_command(
            self.protocol.OPCODE_GET,
            self.protocol.ATTR_FIRMWARE_VERSION,
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_FIRMWARE_VERSION
        )

        if response and response['valid']:
            if response['opcode'] == self.protocol.OPCODE_STS:
                if response['attr_type'] == self.protocol.ATTR_FIRMWARE_VERSION:
                    # 解析固件版本
                    version = self.protocol.parse_firmware_version(response['attr_param'])
                    logger.debug(f"固件版本: {version}")
                    log_manager.write_run_log(f"固件版本: {version}", 'DEBUG')
                    return version
            else:
                logger.warning(f"响应的操作码不是STS: {response['opcode_name']}")

        logger.warning(f"获取固件版本失败")
        return None

    def get_gyro_calibration(self, timeout=None):
        """
        启动陀螺仪校准流程

        流程:
        1. 发送校准启动指令: SET ATTR_GYRO_CALIBRATION_CTRL(0xF000) param=0x01
           BLE内帧: 5A A5 00 00 00 01 03 F0 00 01
        2. 等待设备主动上报校准结果: IND_NACK ATTR_GYRO_CALIBRATION(0xF001)
           BLE内帧: 5A A5 00 00 0B 04 0E F0 01 [12字节校准数据]

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值30秒

        Returns:
            dict: 校准数据字典，包含6个值，或 None (失败)
        """
        # 使用较长的默认超时时间,因为设备需要时间进行校准
        if timeout is None:
            timeout = 30  # 默认30秒

        logger.debug("========== 启动陀螺仪校准 ==========")
        log_manager.write_run_log("启动陀螺仪校准", 'DEBUG')

        # ===== 步骤1: 构建BLE帧并通过透传帧发送校准启动指令 =====
        ble_frame = self.protocol.build_frame(
            self.protocol.OPCODE_SET,                # 操作码: SET (0x01)
            self.protocol.ATTR_GYRO_CALIBRATION_CTRL, # 属性类型: 0xF000（校准控制）
            b'\x01'                                   # 参数: 0x01 = 开始校准
        )
        passthrough_frame = self._build_passthrough_frame(ble_frame)

        logger.debug(f"发送陀螺仪校准启动指令...")
        log_manager.write_run_log("发送陀螺仪校准启动指令", 'DEBUG')

        # 发送透传帧
        if not self.is_connected or not self.serial_port:
            logger.error("串口未连接，无法发送帧")
            return None

        try:
            self._clear_response_queue()
            self._write_serial(passthrough_frame)
            self.serial_port.flush()
            logger.debug(f"发送透传帧: {self.station_protocol.format_hex(passthrough_frame)}")
            log_manager.write_run_log(f"发送透传帧: {self.station_protocol.format_hex(passthrough_frame)}", 'DEBUG')
        except Exception as e:
            logger.error(f"发送帧失败: {e}")
            return None

        # ===== 步骤2: 等待设备确认响应 (STS) =====
        logger.debug("等待设备确认响应 (STS)...")
        log_manager.write_run_log("等待设备确认响应 (STS)", 'DEBUG')

        start_time = time.time()
        confirmation_timeout = max(min(timeout * 0.3, 5), 3)  # 总超时的30%和5秒取较小值，至少3秒

        while time.time() - start_time < confirmation_timeout:
            try:
                # 从队列读取帧
                frame_data = self.response_queue.get(timeout=0.1)
                parsed = self._parse_response_frame(frame_data)

                if parsed and parsed.get('valid'):
                    # 检查是否为STS响应
                    if (parsed['opcode'] == self.protocol.OPCODE_STS and
                        parsed['attr_type'] == self.protocol.ATTR_GYRO_CALIBRATION_CTRL):

                        # STS确认设备已接收校准指令
                        # param=0x01: 设备首次校准确认; param=0x00: 设备已校准过的确认
                        # 两种情况都继续等待步骤3的校准结果数据
                        param_val = parsed['attr_param'][0] if len(parsed['attr_param']) >= 1 else -1
                        logger.debug(f"设备已确认接收校准指令 (param=0x{param_val:02X})")
                        log_manager.write_run_log(f"设备已确认接收校准指令 (param=0x{param_val:02X})", 'DEBUG')
                        break
                    else:
                        # 不是目标响应,继续等待
                        logger.debug(f"收到非目标响应: {parsed['opcode_name']}/{parsed['attr_type_name']}")

            except queue.Empty:
                # 队列为空,继续等待
                continue
        else:
            # 超时未收到确认响应
            logger.error(f"等待设备确认响应超时 ({confirmation_timeout}秒)")
            log_manager.write_run_log(f"等待设备确认响应超时 ({confirmation_timeout}秒)", 'ERROR')
            return None

        # ===== 步骤3: 等待设备主动上报校准结果 (IND_NACK) =====
        logger.debug("等待设备主动上报校准结果 (IND_NACK)...")
        log_manager.write_run_log("等待设备主动上报校准结果", 'DEBUG')

        remaining_time = timeout - (time.time() - start_time)
        if remaining_time <= 0:
            logger.error("总超时时间已用尽")
            return None

        # 步骤3独立计时，使用剩余超时时间，确保至少有足够时间等待校准结果
        step3_start = time.time()
        step3_timeout = max(remaining_time, 10)  # 确保至少10秒
        logger.debug(f"校准结果等待超时: {step3_timeout:.1f}秒")

        while time.time() - step3_start < step3_timeout:
            try:
                # 从队列读取帧
                frame_data = self.response_queue.get(timeout=0.1)
                parsed = self._parse_response_frame(frame_data)

                if parsed and parsed.get('valid'):
                    # 检查是否为IND_NACK主动上报，使用GYRO_CALIBRATION (0xF001)
                    if (parsed['opcode'] == self.protocol.OPCODE_IND_NACK and
                        parsed['attr_type'] == self.protocol.ATTR_GYRO_CALIBRATION):

                        logger.debug("收到陀螺仪校准结果主动上报 (GYRO_CALIBRATION)")
                        log_manager.write_run_log("收到陀螺仪校准结果 (GYRO_CALIBRATION)", 'DEBUG')

                        # 解析校准数据
                        calibration_data = self.protocol.parse_gyro_calibration_data(parsed['attr_param'])

                        if calibration_data:
                            logger.debug(f"陀螺仪校准数据: {calibration_data}")
                            log_manager.write_run_log(f"陀螺仪校准原始数据: {calibration_data}", 'DEBUG')
                            logger.debug("=====================================")
                            return calibration_data
                        else:
                            logger.error("解析陀螺仪校准数据失败")
                            return None
                    else:
                        # 不是目标响应,继续等待
                        logger.debug(f"收到非目标响应: {parsed['opcode_name']}/{parsed['attr_type_name']}")

            except queue.Empty:
                # 队列为空,继续等待
                continue

        # 超时未收到校准结果
        elapsed = time.time() - start_time
        logger.error(f"等待陀螺仪校准结果超时 (已耗时{elapsed:.1f}秒, 步骤3超时{step3_timeout:.1f}秒)")
        log_manager.write_run_log(f"等待陀螺仪校准结果超时", 'ERROR')
        logger.error("=====================================")
        return None

    def _play_audio_in_thread(self, wav_path, timeout=5):
        """在独立进程中播放音频，完全隔离避免串口冲突

        通过 subprocess 调用 PowerShell，使用 P/Invoke 直接调用 winmm.dll 的 PlaySound 函数。
        这与 Python winsound.PlaySound 是完全相同的系统调用，确保：
        - 音频输出走 Windows 默认设备路由（内置喇叭/USB音箱/蓝牙音箱均支持）
        - 同步播放（SND_FILENAME），无异步/Dispatcher 问题，100%可靠出声
        - 进程隔离，不会与主进程串口产生资源冲突
        """
        try:
            abs_path = os.path.abspath(wav_path)
            # 转义单引号（PowerShell 单引号字符串中通过双写单引号转义）
            escaped_path = abs_path.replace("'", "''")
            # P/Invoke 调用 winmm.dll PlaySound
            # 0x00020000 = SND_FILENAME（从文件播放，同步模式）
            ps_script = (
                "Add-Type '"
                "using System; "
                "using System.Runtime.InteropServices; "
                "public class WinMM { "
                "[DllImport(\"winmm.dll\", CharSet=CharSet.Auto)] "
                "public static extern bool PlaySound(string pszSound, IntPtr hmod, uint fdwSound); "
                "}'; "
                f"[WinMM]::PlaySound('{escaped_path}', [IntPtr]::Zero, 0x00020000)"
            )
            self._audio_process = subprocess.Popen(
                ['powershell', '-WindowStyle', 'Hidden', '-Command', ps_script],
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            logger.info(f"[MIC测试] 已启动独立进程播放参考音频(winmm.dll PlaySound): {abs_path}")
        except Exception as e:
            logger.warning(f"[MIC测试] 播放参考音频失败: {e}")
            self._audio_process = None

    def _stop_audio_in_thread(self, timeout=3):
        """停止音频播放（终止播放进程）"""
        try:
            if hasattr(self, '_audio_process') and self._audio_process is not None:
                self._audio_process.terminate()
                try:
                    self._audio_process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self._audio_process.kill()
                logger.info("[MIC测试] 停止播放参考音频")
            self._audio_process = None
        except Exception as e:
            logger.warning(f"[MIC测试] 停止播放异常: {e}")
            self._audio_process = None

    def test_microphone(self, timeout=None):
        """
        测试麦克风 - 采集音频数据并保存到文件

        完整流程:
        1. 发送音频采集启动指令: SET AUDIO_MODE 0x01 (实时采集上报)
        2. 等待设备确认响应: STS AUDIO_MODE
        3. 持续接收音频数据: 在 MIC_VOICE_COLLECT 配置的时间内接收 INDICA AUDIO_DATA
        4. 发送停止采集指令: SET AUDIO_MODE 0x00 (停止采集)
        5. 等待设备停止确认: STS AUDIO_MODE
        6. 接收剩余数据: 直到收到 INDICA AUDIO_REALTIME_NOTIFY 0x00 (传输结束标志)
        7. 保存音频数据: 将所有接收到的数据保存到 ./voice/caiji.opus

        Args:
            timeout: 总超时时间（秒），如果为None则使用默认值

        Returns:
            str: 'PASS' 或 'FAIL'
        """
        from config_manager import config_manager

        # 获取音频采集持续时间
        collect_duration = config_manager.get_mic_voice_collect_time()

        # 使用较长的默认超时时间
        if timeout is None:
            timeout = collect_duration + 1  # 总超时 = 采集时间 + 1秒缓冲

        logger.debug("========== 开始麦克风测试（音频采集） ==========")
        log_manager.write_run_log("开始麦克风测试（音频采集）", 'DEBUG')
        logger.debug(f"音频采集持续时间: {collect_duration}秒")
        log_manager.write_run_log(f"音频采集持续时间: {collect_duration}秒", 'DEBUG')

        # 音频数据缓冲区
        audio_data_buffer = bytearray()
        raw_frames_buffer = []       # 存储每帧原始attr_param（含8字节时间戳），传输结束后统一提取载荷
        audio_frames_received = 0
        audio_started = False  # 跟踪是否已成功发送启动指令

        try:
            # ===== 步骤0: 先启动参考音频播放（subprocess非阻塞，与采集并行） =====
            # 原因：subprocess + PowerShell + MediaPlayer 从启动到真正出声需要 1~2 秒，
            # 发采集指令到项圈真正开始采集也有 ~0.5s 延迟（STS确认），
            # 两者并行启动可以让延迟互相重叠，使音频开始播放和项圈开始采集的时间点更接近。
            ref_wav = str(_get_app_dir() / "voice" / "yuanshi.wav")
            self._play_audio_in_thread(ref_wav)
            logger.info(f"[MIC测试] 启动参考音频播放（与采集并行）: {ref_wav}")

            # ===== 步骤1: 构建BLE帧并通过透传帧发送音频采集启动指令 =====
            ble_frame = self.protocol.build_frame(
                self.protocol.OPCODE_SET,
                self.protocol.ATTR_AUDIO_MODE,
                bytes([0x01])  # 1 = 实时采集上报
            )
            passthrough_frame = self._build_passthrough_frame(ble_frame)

            logger.debug("发送音频采集启动指令 (AUDIO_MODE = 0x01)...")
            log_manager.write_run_log("发送音频采集启动指令", 'DEBUG')

            if not self.is_connected or not self.serial_port:
                logger.error("串口未连接，无法发送帧")
                return 'FAIL'

            try:
                self._clear_response_queue()
                self._write_serial(passthrough_frame)
                self.serial_port.flush()
                audio_started = True  # 已成功发送启动指令
                logger.debug(f"发送透传帧: {self.station_protocol.format_hex(passthrough_frame)}")
                log_manager.write_run_log(f"发送透传帧: {self.station_protocol.format_hex(passthrough_frame)}", 'DEBUG')
            except Exception as e:
                logger.error(f"发送帧失败: {e}")
                return 'FAIL'

            # ===== 步骤2: 等待设备确认响应 (STS) =====
            logger.debug("等待设备确认响应 (STS AUDIO_MODE)...")
            log_manager.write_run_log("等待设备确认响应", 'DEBUG')

            start_time = time.time()
            confirmation_timeout = 3  # 确认响应超时3秒

            confirmed = False
            while time.time() - start_time < confirmation_timeout:
                try:
                    frame_data = self.response_queue.get(timeout=0.1)
                    parsed = self._parse_response_frame(frame_data)

                    if parsed and parsed.get('valid'):
                        if (parsed['opcode'] == self.protocol.OPCODE_STS and
                            parsed['attr_type'] == self.protocol.ATTR_AUDIO_MODE):
                            logger.debug("设备已确认接收音频采集指令")
                            log_manager.write_run_log("设备已确认接收音频采集指令", 'DEBUG')
                            confirmed = True
                            break
                        elif (parsed['opcode'] == self.protocol.OPCODE_IND and
                              parsed['attr_type'] == self.protocol.ATTR_AUDIO_REALTIME_NOTIFY):
                            # 收到实时音频上报通知，需回复 IND_RSP
                            if len(parsed['attr_param']) >= 1:
                                notify_value = parsed['attr_param'][0]
                                logger.debug(f"[步骤2] 收到实时音频上报通知 (0x{notify_value:02X})")
                                ind_rsp_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_IND_RSP,
                                    self.protocol.ATTR_AUDIO_REALTIME_NOTIFY,
                                    bytes([notify_value])
                                )
                                ind_rsp_passthrough = self._build_passthrough_frame(ind_rsp_ble_frame)
                                try:
                                    self._write_serial(ind_rsp_passthrough)
                                    self.serial_port.flush()
                                    logger.debug(f"[步骤2] 发送 AUDIO_REALTIME_NOTIFY IND_RSP 确认 (0x{notify_value:02X})")
                                    logger.debug(f"发送 AUDIO_REALTIME_NOTIFY IND_RSP 确认帧: {' '.join(f'{b:02x}' for b in ind_rsp_passthrough)}")
                                except Exception as e:
                                    logger.error(f"[步骤2] 发送 IND_RSP 失败: {e}")
                        else:
                            logger.debug(f"收到非目标响应: {parsed['opcode_name']}/{parsed['attr_type_name']}")

                except queue.Empty:
                    continue

            if not confirmed:
                logger.error(f"等待设备确认响应超时 ({confirmation_timeout}秒)")
                log_manager.write_run_log(f"等待设备确认响应超时", 'ERROR')
                return 'FAIL'

            # ===== 步骤3: 持续接收音频数据 =====
            logger.debug(f"开始接收音频数据，持续时间: {collect_duration}秒...")
            log_manager.write_run_log(f"开始接收音频数据，持续 {collect_duration} 秒", 'DEBUG')

            collect_start_time = time.time()
            collect_end_time = collect_start_time + collect_duration

            while time.time() < collect_end_time:
                try:
                    frame_data = self.response_queue.get(timeout=0.1)
                    parsed = self._parse_response_frame(frame_data)

                    if parsed and parsed.get('valid'):
                        if (parsed['opcode'] == self.protocol.OPCODE_IND_NACK and
                            parsed['attr_type'] == self.protocol.ATTR_AUDIO_DATA):

                            is_retransmit = parsed.get('is_retransmit', False)
                            last_seq_num = parsed.get('seq_num', 0)
                            last_station_seq_num = parsed.get('station_seq_num', None)

                            if is_retransmit:
                                # 重传数据回复：SET_NACK (0x02) + RETRANSMIT_ACK (0x8001)，2字节全0=无需重传
                                retransmit_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_SET_NACK,         # 0x02
                                    self.protocol.ATTR_RETRANSMIT_ACK,     # 0x8001
                                    struct.pack(">H", 0x0000),             # 2字节，全0=无需重传
                                    seq_num=last_seq_num
                                )
                                retransmit_passthrough = self._build_passthrough_frame(retransmit_ble_frame, station_seq_num=last_station_seq_num)
                                try:
                                    with self._serial_write_lock:
                                        self._write_serial(retransmit_passthrough)
                                        self.serial_port.flush()
                                except Exception as e:
                                    logger.error(f"[步骤3] 发送重传数据回复失败: {e}")
                                else:
                                    logger.info(f"[步骤3][ACK] 已发送重传确认帧（SET_NACK+RETRANSMIT_ACK, 无需重传, BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}）")
                                    logger.info(f"[步骤3][ACK-诊断] 重传确认帧内容: {' '.join(f'{b:02X}' for b in retransmit_passthrough)}")
                                    log_manager.write_run_log(f"[ACK-诊断] 重传确认帧内容: {' '.join(f'{b:02X}' for b in retransmit_passthrough)}", 'DEBUG')
                                    logger.debug(f"发送重传数据回复帧: {' '.join(f'{b:02x}' for b in retransmit_passthrough)}")
                                    log_manager.write_run_log(f"重传数据回复: BLE_SeqNum=0x{last_seq_num:04X} 基站SeqNum=0x{last_station_seq_num or 0:04X}", 'DEBUG')
                                logger.debug("收到重传数据帧，已跳过组装")
                                continue  # 不组装进opus文件，不计入有效帧数

                            # 正常数据：存储原始attr_param（含8字节时间戳），延后处理
                            raw_attr_param = bytes(parsed['attr_param'])
                            raw_frames_buffer.append(raw_attr_param)
                            audio_frames_received += 1
                            if audio_frames_received == 1:
                                timestamp_bytes = raw_attr_param[:8]
                                logger.debug(f"音频数据格式: 时间戳={' '.join(f'{b:02x}' for b in timestamp_bytes)}, 音频载荷={len(raw_attr_param)-8}字节")
                            logger.debug(f"收到音频数据帧 #{audio_frames_received}, 原始长度: {len(raw_attr_param)} 字节, 已缓存帧数: {len(raw_frames_buffer)}")

                            # 每10个包立即回复一次常规确认：SET_NACK (0x02) + RETRANSMIT_ACK (0x8001) + 0x0000
                            # ACK优先于一切后续处理，确保在3秒超时前发出
                            if audio_frames_received % 10 == 0:
                                # [ACK诊断] 发送前：打印当前计数及SeqNum
                                logger.info(f"[步骤3][ACK-诊断] 准备发送常规确认: audio_frames_received={audio_frames_received}, "
                                            f"BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}")
                                log_manager.write_run_log(f"[ACK-诊断] 准备发送常规确认: audio_frames_received={audio_frames_received}, BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}", 'DEBUG')
                                ack_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_SET_NACK,           # 0x02
                                    self.protocol.ATTR_RETRANSMIT_ACK,       # 0x8001
                                    bytes([0x00, 0x00]),                     # attr_param: 0x0000
                                    seq_num=last_seq_num
                                )
                                ack_passthrough = self._build_passthrough_frame(ack_ble_frame, station_seq_num=last_station_seq_num)
                                # [ACK诊断] 帧内容：打印完整hex便于对照协议
                                logger.info(f"[步骤3][ACK-诊断] ACK帧内容: {' '.join(f'{b:02X}' for b in ack_passthrough)}")
                                log_manager.write_run_log(f"[ACK-诊断] ACK帧内容: {' '.join(f'{b:02X}' for b in ack_passthrough)}", 'DEBUG')
                                try:
                                    with self._serial_write_lock:
                                        self._write_serial(ack_passthrough)
                                        self.serial_port.flush()
                                except Exception as e:
                                    logger.error(f"[步骤3] 发送常规10包确认失败: {e}")
                                else:
                                    logger.info(f"[步骤3][ACK] 已发送第 {audio_frames_received // 10} 次常规确认（SET_NACK+RETRANSMIT_ACK, 第 {audio_frames_received} 帧, BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}）")
                                    # [ACK诊断] 发送后：确认已写入串口并flush完成
                                    logger.info(f"[步骤3][ACK-诊断] ACK已写入串口并flush完成 (时间戳: {time.time():.3f})")
                                    log_manager.write_run_log(f"[ACK-诊断] ACK已写入串口并flush完成 (时间戳: {time.time():.3f})", 'DEBUG')
                                    logger.debug(f"发送常规10包确认帧: {' '.join(f'{b:02x}' for b in ack_passthrough)}")
                                    log_manager.write_run_log(f"常规10包确认: 第{audio_frames_received}帧 BLE_SeqNum=0x{last_seq_num:04X} 基站SeqNum=0x{last_station_seq_num or 0:04X}", 'DEBUG')

                        elif (parsed.get('attr_type') == self.protocol.ATTR_AUDIO_RETRANSMIT):
                            # 收到音频重传通知(0x8002)，回复 SET_NACK (0x02) + AUDIO_RETRANSMIT (0x8002)
                            logger.debug("[步骤3] 收到音频重传通知(0x8002)，回复无需重置")
                            no_retransmit_frame = self.protocol.build_frame(
                                self.protocol.OPCODE_SET_NACK,           # 0x02
                                self.protocol.ATTR_AUDIO_RETRANSMIT,     # 0x8002
                                bytes([0x00])  # 0=无需重置
                            )
                            no_retransmit_passthrough = self._build_passthrough_frame(no_retransmit_frame)
                            try:
                                with self._serial_write_lock:
                                    self._write_serial(no_retransmit_passthrough)
                                    self.serial_port.flush()
                            except Exception as e:
                                logger.error(f"[步骤3] 发送重传通知回复失败: {e}")
                            else:
                                logger.debug("[步骤3] 已回复 SET_NACK+AUDIO_RETRANSMIT（无需重置）")
                                logger.debug(f"发送重传通知回复帧: {' '.join(f'{b:02x}' for b in no_retransmit_passthrough)}")
                                log_manager.write_run_log("回复重传通知: 无需重置", 'DEBUG')

                        elif (parsed['opcode'] == self.protocol.OPCODE_IND and
                              parsed['attr_type'] == self.protocol.ATTR_AUDIO_REALTIME_NOTIFY):
                            # 收到实时音频上报通知，需回复 IND_RSP
                            if len(parsed['attr_param']) >= 1:
                                notify_value = parsed['attr_param'][0]
                                logger.debug(f"[步骤3] 收到实时音频上报通知 (0x{notify_value:02X})")
                                ind_rsp_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_IND_RSP,
                                    self.protocol.ATTR_AUDIO_REALTIME_NOTIFY,
                                    bytes([notify_value])
                                )
                                ind_rsp_passthrough = self._build_passthrough_frame(ind_rsp_ble_frame)
                                try:
                                    self._write_serial(ind_rsp_passthrough)
                                    self.serial_port.flush()
                                    logger.debug(f"[步骤3] 发送 AUDIO_REALTIME_NOTIFY IND_RSP 确认 (0x{notify_value:02X})")
                                    logger.debug(f"发送 AUDIO_REALTIME_NOTIFY IND_RSP 确认帧: {' '.join(f'{b:02x}' for b in ind_rsp_passthrough)}")
                                except Exception as e:
                                    logger.error(f"[步骤3] 发送 IND_RSP 失败: {e}")
                        else:
                            logger.debug(f"收到非音频数据响应: {parsed['opcode_name']}/{parsed['attr_type_name']}")

                except queue.Empty:
                    continue

            logger.debug(f"音频采集时间结束，共接收 {audio_frames_received} 帧，累计 {len(audio_data_buffer)} 字节")
            log_manager.write_run_log(f"音频采集完成: {audio_frames_received} 帧, {len(audio_data_buffer)} 字节", 'DEBUG')

            # 停止播放参考音频
            self._stop_audio_in_thread()
            logger.info("[MIC测试] 停止播放参考音频")

            # ===== 步骤4: 通过透传帧发送停止采集指令 =====
            logger.debug("发送停止音频采集指令 (AUDIO_MODE = 0x00)...")
            log_manager.write_run_log("发送停止音频采集指令", 'DEBUG')

            stop_ble_frame = self.protocol.build_frame(
                self.protocol.OPCODE_SET,
                self.protocol.ATTR_AUDIO_MODE,
                bytes([0x00])  # 0 = 停止采集
            )
            stop_passthrough_frame = self._build_passthrough_frame(stop_ble_frame)

            try:
                self._write_serial(stop_passthrough_frame)
                self.serial_port.flush()
                logger.debug(f"发送透传帧: {self.station_protocol.format_hex(stop_passthrough_frame)}")
                log_manager.write_run_log(f"发送透传帧: {self.station_protocol.format_hex(stop_passthrough_frame)}", 'DEBUG')
            except Exception as e:
                logger.error(f"发送停止指令失败: {e}")

            # ===== 步骤5: 等待设备停止确认 (STS) =====
            logger.debug("等待设备停止确认响应 (STS AUDIO_MODE)...")
            log_manager.write_run_log("等待设备停止确认响应", 'DEBUG')

            stop_confirm_timeout = 3
            stop_start_time = time.time()
            stop_confirmed = False

            while time.time() - stop_start_time < stop_confirm_timeout:
                try:
                    frame_data = self.response_queue.get(timeout=0.1)
                    parsed = self._parse_response_frame(frame_data)

                    if parsed and parsed.get('valid'):
                        if (parsed['opcode'] == self.protocol.OPCODE_STS and
                            parsed['attr_type'] == self.protocol.ATTR_AUDIO_MODE):
                            logger.debug("设备已确认停止音频采集")
                            log_manager.write_run_log("设备已确认停止音频采集", 'DEBUG')
                            stop_confirmed = True
                            break
                        elif (parsed['opcode'] == self.protocol.OPCODE_IND_NACK and
                              parsed['attr_type'] == self.protocol.ATTR_AUDIO_DATA):
                            # 继续接收剩余的音频数据
                            is_retransmit = parsed.get('is_retransmit', False)
                            last_seq_num = parsed.get('seq_num', 0)
                            last_station_seq_num = parsed.get('station_seq_num', None)

                            if is_retransmit:
                                # 重传数据回复：SET_NACK (0x02) + RETRANSMIT_ACK (0x8001)
                                retransmit_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_SET_NACK,         # 0x02
                                    self.protocol.ATTR_RETRANSMIT_ACK,     # 0x8001
                                    struct.pack(">H", 0x0000),             # 2字节，全0=无需重传
                                    seq_num=last_seq_num
                                )
                                retransmit_passthrough = self._build_passthrough_frame(retransmit_ble_frame, station_seq_num=last_station_seq_num)
                                try:
                                    with self._serial_write_lock:
                                        self._write_serial(retransmit_passthrough)
                                        self.serial_port.flush()
                                except Exception as e:
                                    logger.error(f"[步骤5] 发送重传数据回复失败: {e}")
                                else:
                                    logger.debug(f"[步骤5] 收到重传数据，已回复 SET_NACK+RETRANSMIT_ACK（无需重传, BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}）")
                                    logger.debug(f"发送重传数据回复帧: {' '.join(f'{b:02x}' for b in retransmit_passthrough)}")
                                    log_manager.write_run_log(f"重传数据回复: BLE_SeqNum=0x{last_seq_num:04X} 基站SeqNum=0x{last_station_seq_num or 0:04X}", 'DEBUG')
                                logger.debug("收到重传数据帧，已跳过组装")
                                continue  # 不组装进opus文件，不计入有效帧数

                            # 正常数据：存储原始attr_param（含8字节时间戳），延后处理
                            raw_attr_param = bytes(parsed['attr_param'])
                            raw_frames_buffer.append(raw_attr_param)
                            audio_frames_received += 1
                            logger.debug(f"收到剩余音频数据帧 #{audio_frames_received}, 已缓存帧数: {len(raw_frames_buffer)}")

                            # 每10个包立即回复一次常规确认：IND_RSP (0x06) + AUDIO_DATA (0x7003)
                            # ACK优先于一切后续处理，确保在3秒超时前发出
                            if audio_frames_received % 10 == 0:
                                ack_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_IND_RSP,        # 0x06
                                    self.protocol.ATTR_AUDIO_DATA,       # 0x7003
                                    bytes([]),                            # 空参数
                                    seq_num=last_seq_num
                                )
                                ack_passthrough = self._build_passthrough_frame(ack_ble_frame, station_seq_num=last_station_seq_num)
                                try:
                                    with self._serial_write_lock:
                                        self._write_serial(ack_passthrough)
                                        self.serial_port.flush()
                                except Exception as e:
                                    logger.error(f"[步骤5] 发送常规10包确认失败: {e}")
                                else:
                                    logger.info(f"[步骤5][ACK] 已发送第 {audio_frames_received // 10} 次常规确认（IND_RSP+AUDIO_DATA, 第 {audio_frames_received} 帧, BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}）")
                                    logger.debug(f"发送常规10包确认帧: {' '.join(f'{b:02x}' for b in ack_passthrough)}")
                                    log_manager.write_run_log(f"常规10包确认: 第{audio_frames_received}帧 BLE_SeqNum=0x{last_seq_num:04X} 基站SeqNum=0x{last_station_seq_num or 0:04X}", 'DEBUG')

                        elif (parsed.get('attr_type') == self.protocol.ATTR_AUDIO_RETRANSMIT):
                            # 收到音频重传通知(0x8002)，回复 SET_NACK (0x02) + AUDIO_RETRANSMIT (0x8002)
                            logger.debug("[步骤5] 收到音频重传通知(0x8002)，回复无需重置")
                            no_retransmit_frame = self.protocol.build_frame(
                                self.protocol.OPCODE_SET_NACK,           # 0x02
                                self.protocol.ATTR_AUDIO_RETRANSMIT,     # 0x8002
                                bytes([0x00])  # 0=无需重置
                            )
                            no_retransmit_passthrough = self._build_passthrough_frame(no_retransmit_frame)
                            try:
                                with self._serial_write_lock:
                                    self._write_serial(no_retransmit_passthrough)
                                    self.serial_port.flush()
                            except Exception as e:
                                logger.error(f"[步骤5] 发送重传通知回复失败: {e}")
                            else:
                                logger.debug("[步骤5] 已回复 SET_NACK+AUDIO_RETRANSMIT（无需重置）")
                                logger.debug(f"发送重传通知回复帧: {' '.join(f'{b:02x}' for b in no_retransmit_passthrough)}")

                except queue.Empty:
                    continue

            if not stop_confirmed:
                logger.warning(f"等待停止确认超时，继续处理")

            # ===== 步骤6: 接收剩余数据，直到收到传输结束标志 =====
            logger.debug("等待传输结束标志 (AUDIO_REALTIME_NOTIFY 0x00)...")
            log_manager.write_run_log("等待传输结束标志", 'DEBUG')

            remaining_timeout = 1  # 最多再等1秒
            remaining_start_time = time.time()
            transfer_ended = False

            while time.time() - remaining_start_time < remaining_timeout:
                try:
                    frame_data = self.response_queue.get(timeout=0.1)
                    parsed = self._parse_response_frame(frame_data)

                    if parsed and parsed.get('valid'):
                        if (parsed['opcode'] == self.protocol.OPCODE_IND and
                            parsed['attr_type'] == self.protocol.ATTR_AUDIO_REALTIME_NOTIFY):

                            # 检查参数值
                            if len(parsed['attr_param']) >= 1:
                                notify_value = parsed['attr_param'][0]
                                logger.debug(f"收到实时音频上报通知 (0x{notify_value:02X})")

                                # 回复 IND_RSP (0x06) 确认帧，设备未收到确认则音频采集无法启动
                                ind_rsp_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_IND_RSP,  # 0x06
                                    self.protocol.ATTR_AUDIO_REALTIME_NOTIFY,  # 0x7011
                                    bytes([notify_value])  # 参数保持一致
                                )
                                ind_rsp_passthrough = self._build_passthrough_frame(ind_rsp_ble_frame)

                                try:
                                    self._write_serial(ind_rsp_passthrough)
                                    self.serial_port.flush()
                                    logger.debug("发送 AUDIO_REALTIME_NOTIFY IND_RSP 确认")
                                    logger.debug(f"发送 AUDIO_REALTIME_NOTIFY IND_RSP 确认帧: {' '.join(f'{b:02x}' for b in ind_rsp_passthrough)}")
                                    log_manager.write_run_log("发送音频上报通知IND_RSP确认", 'DEBUG')
                                except Exception as e:
                                    logger.error(f"发送 IND_RSP 失败: {e}")

                                if notify_value == 0x00:
                                    logger.debug("收到传输结束标志 (AUDIO_REALTIME_NOTIFY = 0x00)")
                                    log_manager.write_run_log("收到传输结束标志", 'DEBUG')
                                    transfer_ended = True
                                    break
                                elif notify_value == 0x01:
                                    logger.debug("收到传输开始标志 (AUDIO_REALTIME_NOTIFY = 0x01)")

                        elif (parsed['opcode'] == self.protocol.OPCODE_IND_NACK and
                              parsed['attr_type'] == self.protocol.ATTR_AUDIO_DATA):
                            # 继续接收剩余的音频数据
                            is_retransmit = parsed.get('is_retransmit', False)
                            last_seq_num = parsed.get('seq_num', 0)
                            last_station_seq_num = parsed.get('station_seq_num', None)

                            if is_retransmit:
                                # 重传数据回复：SET_NACK (0x02) + RETRANSMIT_ACK (0x8001)
                                retransmit_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_SET_NACK,         # 0x02
                                    self.protocol.ATTR_RETRANSMIT_ACK,     # 0x8001
                                    struct.pack(">H", 0x0000),             # 2字节，全0=无需重传
                                    seq_num=last_seq_num
                                )
                                retransmit_passthrough = self._build_passthrough_frame(retransmit_ble_frame, station_seq_num=last_station_seq_num)
                                try:
                                    with self._serial_write_lock:
                                        self._write_serial(retransmit_passthrough)
                                        self.serial_port.flush()
                                except Exception as e:
                                    logger.error(f"[步骤6] 发送重传数据回复失败: {e}")
                                else:
                                    logger.debug(f"[步骤6] 收到重传数据，已回复 SET_NACK+RETRANSMIT_ACK（无需重传, BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}）")
                                    logger.debug(f"发送重传数据回复帧: {' '.join(f'{b:02x}' for b in retransmit_passthrough)}")
                                    log_manager.write_run_log(f"重传数据回复: BLE_SeqNum=0x{last_seq_num:04X} 基站SeqNum=0x{last_station_seq_num or 0:04X}", 'DEBUG')
                                logger.debug("收到重传数据帧，已跳过组装")
                                continue  # 不组装进opus文件，不计入有效帧数

                            # 正常数据：存储原始attr_param（含8字节时间戳），延后处理
                            raw_attr_param = bytes(parsed['attr_param'])
                            raw_frames_buffer.append(raw_attr_param)
                            audio_frames_received += 1
                            logger.debug(f"收到剩余音频数据帧 #{audio_frames_received}, 已缓存帧数: {len(raw_frames_buffer)}")

                            # 每10个包立即回复一次常规确认：IND_RSP (0x06) + AUDIO_DATA (0x7003)
                            # ACK优先于一切后续处理，确保在3秒超时前发出
                            if audio_frames_received % 10 == 0:
                                ack_ble_frame = self.protocol.build_frame(
                                    self.protocol.OPCODE_IND_RSP,        # 0x06
                                    self.protocol.ATTR_AUDIO_DATA,       # 0x7003
                                    bytes([]),                            # 空参数
                                    seq_num=last_seq_num
                                )
                                ack_passthrough = self._build_passthrough_frame(ack_ble_frame, station_seq_num=last_station_seq_num)
                                try:
                                    with self._serial_write_lock:
                                        self._write_serial(ack_passthrough)
                                        self.serial_port.flush()
                                except Exception as e:
                                    logger.error(f"[步骤6] 发送常规10包确认失败: {e}")
                                else:
                                    logger.info(f"[步骤6][ACK] 已发送第 {audio_frames_received // 10} 次常规确认（IND_RSP+AUDIO_DATA, 第 {audio_frames_received} 帧, BLE_SeqNum=0x{last_seq_num:04X}, 基站SeqNum=0x{last_station_seq_num or 0:04X}）")
                                    logger.debug(f"发送常规10包确认帧: {' '.join(f'{b:02x}' for b in ack_passthrough)}")
                                    log_manager.write_run_log(f"常规10包确认: 第{audio_frames_received}帧 BLE_SeqNum=0x{last_seq_num:04X} 基站SeqNum=0x{last_station_seq_num or 0:04X}", 'DEBUG')

                        elif (parsed.get('attr_type') == self.protocol.ATTR_AUDIO_RETRANSMIT):
                            # 收到音频重传通知(0x8002)，回复 SET_NACK (0x02) + AUDIO_RETRANSMIT (0x8002)
                            logger.debug("[步骤6] 收到音频重传通知(0x8002)，回复无需重置")
                            no_retransmit_frame = self.protocol.build_frame(
                                self.protocol.OPCODE_SET_NACK,           # 0x02
                                self.protocol.ATTR_AUDIO_RETRANSMIT,     # 0x8002
                                bytes([0x00])  # 0=无需重置
                            )
                            no_retransmit_passthrough = self._build_passthrough_frame(no_retransmit_frame)
                            try:
                                with self._serial_write_lock:
                                    self._write_serial(no_retransmit_passthrough)
                                    self.serial_port.flush()
                            except Exception as e:
                                logger.error(f"[步骤6] 发送重传通知回复失败: {e}")
                            else:
                                logger.debug("[步骤6] 已回复 SET_NACK+AUDIO_RETRANSMIT（无需重置）")
                                logger.debug(f"发送重传通知回复帧: {' '.join(f'{b:02x}' for b in no_retransmit_passthrough)}")

                except queue.Empty:
                    continue

            if not transfer_ended:
                logger.warning(f"未收到传输结束标志，但继续处理已接收数据")

            logger.debug(f"最终接收到 {audio_frames_received} 帧音频数据，总计缓存 {len(raw_frames_buffer)} 帧")
            log_manager.write_run_log(f"最终接收: {audio_frames_received} 帧（缓存{len(raw_frames_buffer)}帧）", 'INFO')

            # ===== 传输结束后统一提取Opus载荷 =====
            # 所有ACK均已在接收阶段发出，此处只做数据处理，不涉及时序
            logger.debug("开始从缓存帧中提取Opus载荷（跳过前8字节时间戳）...")
            for i, raw_frame in enumerate(raw_frames_buffer):
                if len(raw_frame) > 8:
                    audio_data_buffer.extend(raw_frame[8:])
                else:
                    logger.warning(f"第{i+1}帧数据过短({len(raw_frame)}字节)，跳过")
            logger.debug(f"Opus载荷提取完成，共 {len(audio_data_buffer)} 字节")

            # ===== 步骤7: 保存音频数据并进行相似度对比 =====
            if len(audio_data_buffer) > 0:
                try:
                    import os
                    from pathlib import Path
                    from opus_decoder import OpusDecoder, pcm_to_wav
                    from audio_similarity import compare_audio_files

                    # 确保voice目录存在
                    voice_dir = _get_app_dir() / "voice"
                    voice_dir.mkdir(exist_ok=True)

                    # 保存Opus原始数据（备份）
                    opus_file = voice_dir / "caiji.opus"
                    with open(opus_file, 'wb') as f:
                        f.write(audio_data_buffer)
                    logger.debug(f"Opus数据已保存: {opus_file}, 大小: {len(audio_data_buffer)} 字节")

                    # 解码Opus为PCM并保存为WAV
                    logger.debug("开始解码采集的音频...")
                    log_manager.write_run_log("开始解码采集的音频", 'DEBUG')

                    decoder = OpusDecoder(sample_rate=16000, channels=1)
                    # 使用自动检测模式：数据带2字节大端长度前缀，不应使用fixed_frame_size
                    pcm_data = decoder.decode_file(str(opus_file))

                    if not pcm_data or len(pcm_data) == 0:
                        logger.error("解码采集音频失败")
                        log_manager.write_run_log("解码采集音频失败", 'ERROR')
                        return 'FAIL'

                    # 保存为WAV文件
                    wav_file = voice_dir / "caiji.wav"
                    pcm_to_wav(pcm_data, 16000, 1, str(wav_file))
                    logger.debug(f"WAV文件已保存: {wav_file}")
                    log_manager.write_run_log(f"采集音频已解码为WAV: {wav_file}", 'INFO')

                    # 对比音频相似度
                    logger.debug("开始音频相似度对比...")
                    log_manager.write_run_log("开始音频相似度对比", 'INFO')

                    ref_wav = voice_dir / "金机.wav"
                    if not ref_wav.exists():
                        logger.error(f"参考音频不存在: {ref_wav}")
                        log_manager.write_run_log(f"参考音频不存在: {ref_wav}", 'ERROR')
                        return 'FAIL'

                    # 从配置中获取相似度阈值
                    similarity_threshold = config_manager.get_mic_threshold()
                    snr_noise_percentile = config_manager.get_snr_noise_percentile()
                    snr_signal_percentile = config_manager.get_snr_signal_percentile()
                    snr_trim_start = config_manager.get_snr_trim_duration()
                    logger.debug(f"使用配置的相似度阈值: {similarity_threshold}, "
                                 f"SNR底噪帧比例: {snr_noise_percentile}, "
                                 f"SNR信号帧比例: {snr_signal_percentile}, "
                                 f"SNR开头丢弃: {snr_trim_start}秒")
                    log_manager.write_run_log(f"相似度阈值: {similarity_threshold}", 'DEBUG')

                    # 构造SNR调试信息（如果开启调试模式）
                    debug_info = None
                    if config_manager.get_snr_debug_mode():
                        mac = self.collar_mac or self.get_mac_address() or "UNKNOWN"
                        batch_name = config_manager.get_batch_name()
                        image_dir = _get_app_dir() / "IMAGE" / batch_name
                        debug_info = {
                            'output_dir': str(image_dir),
                            'mac_address': mac,
                            'snr_threshold': config_manager.get_mic_snr_threshold(),
                        }
                        logger.debug(f"SNR调试模式已开启，调试图将保存至: {image_dir}")
                        log_manager.write_run_log(f"SNR调试模式已开启，输出目录: {image_dir}", 'DEBUG')

                    is_similar, score, details = compare_audio_files(
                        str(ref_wav),
                        str(wav_file),
                        threshold=similarity_threshold,
                        max_shift=16000,  # 允许1秒偏移
                        noise_percentile=snr_noise_percentile,
                        signal_percentile=snr_signal_percentile,
                        trim_start=snr_trim_start,
                        debug_info=debug_info
                    )

                    similarity_score = score

                    logger.debug(f"音频相似度评分: {score:.2f}")
                    log_manager.write_run_log(f"音频相似度评分: {score:.2f}", 'INFO')

                    if not is_similar:
                        logger.warning(f"麦克风测试失败：音频相似度不足 ({score:.2f} < {similarity_threshold})")
                        log_manager.write_run_log(f"麦克风测试失败：音频相似度 {score:.2f}", 'ERROR')
                        logger.error("=====================================")
                        return 'FAIL', score

                    # 频谱相似度通过，继续进行SNR检测
                    snr_value = details.get('snr', 0.0)
                    snr_threshold = config_manager.get_mic_snr_threshold()
                    logger.debug(f"SNR信噪比: {snr_value:.2f} dB，阈值: {snr_threshold} dB")
                    log_manager.write_run_log(f"SNR信噪比: {snr_value:.2f} dB，阈值: {snr_threshold} dB", 'INFO')

                    if snr_value < snr_threshold:
                        snr_fail_msg = f"SNR过低: {snr_value:.2f} dB < 阈值 {snr_threshold} dB，可能存在电气噪声"
                        logger.warning(f"[FAIL] {snr_fail_msg}")
                        log_manager.write_run_log(
                            f"[FAIL] {snr_fail_msg}", 'ERROR'
                        )
                        logger.error("=====================================")
                        return 'FAIL', score, snr_fail_msg

                    # 频谱相似度 + SNR 均通过
                    logger.debug(f"麦克风测试通过：音频相似度达标，SNR={snr_value:.2f} dB >= {snr_threshold} dB")
                    log_manager.write_run_log(
                        f"麦克风测试通过：相似度={score:.2f}，SNR={snr_value:.2f} dB", 'INFO'
                    )
                    logger.debug("=====================================")
                    return 'PASS', score, snr_value

                except Exception as e:
                    logger.error(f"音频处理失败: {e}")
                    log_manager.write_run_log(f"音频处理失败: {e}", 'ERROR')
                    logger.error("=====================================")
                    return 'FAIL', 0.0
            else:
                logger.error(f"未接收到任何音频数据")
                log_manager.write_run_log(f"未接收到任何音频数据", 'ERROR')
                logger.error("=====================================")
                return 'FAIL', 0.0
        finally:
            if audio_started:
                self._send_audio_stop_command()

    def get_current_values(self, timeout=None):
        """
        获取电流值

        注意: BLE协议中没有直接的电流查询，这里使用电池状态查询作为替代

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            dict: 电流数据字典（模拟），或 None
        """
        logger.debug(f"查询电池状态...")

        # 通过透传帧发送GET请求到项圈，指定期望属性类型以过滤残留旧响应帧
        response = self.send_ble_command(
            self.protocol.OPCODE_GET,
            self.protocol.ATTR_BATTERY_STATUS,
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_BATTERY_STATUS
        )

        if response and response['valid']:
            if response['opcode'] == self.protocol.OPCODE_STS:
                if response['attr_type'] == self.protocol.ATTR_BATTERY_STATUS:
                    # 解析电池状态
                    battery_status = self.protocol.parse_battery_status(response['attr_param'])
                    logger.debug(f"电池状态: {battery_status}")

                    # 将电池状态转换为电流数据格式（向下兼容）
                    if battery_status:
                        current_data = {
                            'charge': 100.0 if battery_status['charging_code'] else 0.0,  # 模拟充电电流
                            'sleep': 5.0,  # 模拟睡眠电流
                            'work': 50.0  # 模拟工作电流
                        }
                        return current_data
            else:
                logger.warning(f"响应的操作码不是STS: {response['opcode_name']}")

        logger.warning(f"获取电池状态失败")
        return None

    def get_charging_temperature(self, timeout=None):
        """
        获取充电温度 (ATTR_CHARGING_TEMPERATURE = 0x9001)

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            dict: {'status_code': int, 'status_text': str, 'temperature': float} 或 None（通信失败）
        """
        logger.debug("查询充电温度...")
        log_manager.write_run_log("查询充电温度", 'DEBUG')

        # 通过透传帧发送GET请求到项圈，指定期望属性类型以过滤残留旧响应帧
        response = self.send_ble_command(
            self.protocol.OPCODE_GET,
            self.protocol.ATTR_CHARGING_TEMPERATURE,
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_CHARGING_TEMPERATURE
        )

        if response and response['valid']:
            if (response['opcode'] == self.protocol.OPCODE_STS and
                    response['attr_type'] == self.protocol.ATTR_CHARGING_TEMPERATURE):
                result = self.protocol.parse_overheat_protection(response['attr_param'])
                if result is not None:
                    logger.debug(f"充电温度: {result['temperature']}℃, 状态: {result['status_text']}")
                    log_manager.write_run_log(f"充电温度: {result['temperature']}℃, 状态: {result['status_text']}", 'DEBUG')
                    return result
            else:
                logger.warning(f"响应操作码或属性类型不匹配: {response.get('opcode_name')} {response.get('attr_type_name', '未知')}")

        logger.warning("获取充电温度失败")
        return None

    def test_rgb_led(self, timeout=None):
        """
        测试RGB LED

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            dict: {'red': bool, 'green': bool, 'blue': bool}，或 None
        """
        logger.debug(f"开始RGB LED测试")

        rgb_results = {}

        # 测试红灯
        logger.debug(f"测试红灯...")
        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_RGB_COLOR,
            self.protocol.build_rgb_param(255, 0, 0),  # 红色
            timeout=2,
            expected_attr_type=self.protocol.ATTR_RGB_COLOR
        )
        rgb_results['red'] = bool(response and response.get('valid') and response.get('opcode') == self.protocol.OPCODE_STS)
        time.sleep(0.3)  # color_hold_time

        # 测试绿灯
        logger.debug(f"测试绿灯...")
        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_RGB_COLOR,
            self.protocol.build_rgb_param(0, 255, 0),  # 绿色
            timeout=2,
            expected_attr_type=self.protocol.ATTR_RGB_COLOR
        )
        rgb_results['green'] = bool(response and response.get('valid') and response.get('opcode') == self.protocol.OPCODE_STS)
        time.sleep(0.3)  # color_hold_time

        # 测试蓝灯
        logger.debug(f"测试蓝灯...")
        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_RGB_COLOR,
            self.protocol.build_rgb_param(0, 0, 255),  # 蓝色
            timeout=2,
            expected_attr_type=self.protocol.ATTR_RGB_COLOR
        )
        rgb_results['blue'] = bool(response and response.get('valid') and response.get('opcode') == self.protocol.OPCODE_STS)
        time.sleep(0.3)  # color_hold_time

        # 常亮红绿蓝灯
        logger.debug(f"常亮彩灯...")
        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_RGB_COLOR,
            self.protocol.build_rgb_param(255, 255, 255),
            timeout=2,
            expected_attr_type=self.protocol.ATTR_RGB_COLOR
        )

        # 关闭RGB灯
        logger.debug(f"关闭RGB灯...")
        self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_RGB_COLOR,
            self.protocol.build_rgb_param(0, 0, 0),  # 关闭
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_RGB_COLOR
        )

        logger.debug(f"RGB测试结果: {rgb_results}")
        return rgb_results

    def set_rgb_color(self, red, green, blue, timeout=None):
        """
        设置RGB灯颜色

        Args:
            red: 红色值 (0-255)
            green: 绿色值 (0-255)
            blue: 蓝色值 (0-255)
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            bool: True（设置成功）或 False（设置失败）
        """
        logger.debug(f"设置RGB颜色: R={red}, G={green}, B={blue}")

        # 通过透传帧发送SET请求到项圈
        response = self.send_ble_command(
            self.protocol.OPCODE_SET,
            self.protocol.ATTR_RGB_COLOR,
            self.protocol.build_rgb_param(red, green, blue),
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_RGB_COLOR
        )

        if response and response['valid'] and response['opcode'] == self.protocol.OPCODE_STS:
            logger.debug(f"设置RGB颜色成功")
            return True
        else:
            logger.warning(f"设置RGB颜色失败")
            return False

    def test_device_connectivity(self, timeout=None):
        """
        测试设备连通性
        只检查是否能成功进入产测模式

        注意：MAC验证、固件版本验证等是独立的测试步骤，由配置文件控制

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            bool: True（连接成功）或 False（连接失败）
        """
        logger.debug(f"开始设备连通性测试...")

        # 设备连通性 = 能否成功进入产测模式
        return self.enter_production_test_mode(timeout=timeout)

    def send_custom_command(self, command):
        """
        发送自定义命令（向下兼容接口）

        注意: 这是为了兼容旧代码而保留的接口
        在BLE协议中，建议直接使用 send_frame() 方法

        Args:
            command: 命令字符串（会被忽略）

        Returns:
            None
        """
        logger.warning(f"send_custom_command 在BLE协议中不支持，请使用 send_frame()")
        return None

    def _send_stop_conn_interval(self):
        """发送关闭项圈连接状态上报间隔指令（interval=0，SET_NACK 无需回复）

        固定帧：5A A5 19 00 00 02 00 04 10 06 00 00
        """
        try:
            param = self.station_protocol.build_collar_conn_interval_param(0)
            frame = self.station_protocol.build_frame(
                self.station_protocol.OPCODE_SET_NACK,
                self.station_protocol.ATTR_COLLAR_CONN_INTERVAL,
                param,
            )
            self._write_serial(frame)
            self.serial_port.flush()
            logger.debug(f"已发送关闭连接状态上报间隔: {self.station_protocol.format_hex(frame)}")
            log_manager.write_run_log("已发送关闭连接状态上报间隔（interval=0）", 'INFO')
        except Exception as e:
            logger.error(f"发送关闭连接状态上报间隔失败: {e}")

    def _auto_check_and_reply_time_sync(self, frame_data):
        """在读取线程中自动检测并回复时间同步请求

        每次从串口提取到完整帧后调用此方法。如果帧是透传帧且内层为
        GET SYNC_TIME (opcode=0x00, attr_type=0x0003)，则自动构建回复并发送。

        Args:
            frame_data: 完整的基站协议帧（bytes）
        """
        try:
            parsed = self.station_protocol.parse_frame(frame_data)
            if not parsed or not parsed.get('valid'):
                return

            # 只处理透传帧 (attr_type=0x2000)
            if parsed['attr_type'] != self.station_protocol.ATTR_PASSTHROUGH:
                return

            attr_param = parsed['attr_param']
            # attr_param[0:6] = 项圈MAC（小端），attr_param[6:] = A10内层帧
            if len(attr_param) < 15:  # 6(MAC) + 9(A10最小帧) = 15
                return

            collar_mac_le = "".join(f"{b:02X}" for b in attr_param[0:6])
            inner_frame = attr_param[6:]

            # 检查A10内层帧: Head(5AA5) + PF + SeqNum(2B) + Opcode + Length + Attr_type(2B)
            if len(inner_frame) < 9:
                return
            if inner_frame[0:2] != b'\x5A\xA5':
                return

            opcode = inner_frame[5]
            attr_type_inner = (inner_frame[7] << 8) | inner_frame[8]  # 大端

            if opcode != 0x00 or attr_type_inner != 0x0003:  # 非 GET SYNC_TIME
                return

            # 是时间同步请求，自动回复
            logger.info(f"[自动回复] 检测到时间同步请求 (来自 {collar_mac_le})，自动回复当前时间")
            log_manager.write_run_log(f"[自动回复] 检测到时间同步请求 (来自 {collar_mac_le})", 'INFO')

            seq_num = inner_frame[3:5]
            now_ts_ms = int(time.time() * 1000)
            ts_bytes = struct.pack(">Q", now_ts_ms)  # 8字节大端

            # 构建 A10 STS 回复帧
            a10_reply = (
                b'\x5A\xA5'    # Head
                b'\x00'        # PacketFlag
                + seq_num      # SeqNum（与请求一致）
                + b'\x03'      # Opcode = STS
                + b'\x0A'      # Length = 10（Attr_type 2 + param 8）
                + b'\x00\x03'  # Attr_type = 0x0003 SYNC_TIME（大端）
                + ts_bytes     # 8字节 UTC 时间戳（毫秒）
            )

            # 套 A5 透传帧发送
            mac_bytes = bytes.fromhex(collar_mac_le)
            frame_reply = self.station_protocol.build_frame(
                self.station_protocol.OPCODE_SET_NACK,
                self.station_protocol.ATTR_PASSTHROUGH,
                mac_bytes + a10_reply,
            )

            with self._serial_write_lock:
                self._write_serial(frame_reply)
                self.serial_port.flush()

            logger.info(
                f"[自动回复] 已回复时间同步: ts_ms={now_ts_ms}, SeqNum={seq_num.hex().upper()}"
            )
            log_manager.write_run_log(f"[自动回复] 已回复时间同步 ts_ms={now_ts_ms}", 'INFO')
            log_manager.write_run_log(f"[自动回复] 回复帧: {self.station_protocol.format_hex(frame_reply)}", 'DEBUG')

        except Exception as e:
            logger.error(f"[自动回复] 时间同步自动回复异常: {e}")

    def _send_time_sync_reply(self, collar_mac_le: str, inner_frame: bytes):
        """解析 A10 内层帧，若是 GET SYNC_TIME 请求则透传回复当前 UTC 时间

        A10 时间同步回复帧格式（13字节）：
          5A A5 00 [SeqNum 2B] 03 06 00 03 [timestamp 4B BE]
          Head  PF  来自请求  STS Len SYNC_TIME  当前Unix时间戳（秒）

        再套 A5 透传（Attr_type=0x2000）发给基站转发给项圈。

        Args:
            collar_mac_le: 项圈MAC字符串（小端，如 "317D101671A8"）
            inner_frame:   透传帧 attr_param[6:] 中的 A10 内层字节
        """
        try:
            # A10帧最小长度：Head(2)+PF(1)+SeqNum(2)+Opcode(1)+Length(1)+Attr_type(2) = 9字节
            if len(inner_frame) < 9:
                return
            if inner_frame[0:2] != b'\x5A\xA5':
                return

            # A10帧字段：PacketFlag[2], SeqNum[3:5], Opcode[5], Length[6], Attr_type[7:9](大端)
            opcode = inner_frame[5]
            attr_type = (inner_frame[7] << 8) | inner_frame[8]  # 大端

            if opcode != 0x00 or attr_type != 0x0003:  # 非 GET SYNC_TIME，忽略
                return

            seq_num = inner_frame[3:5]           # 保留请求的 SeqNum
            now_ts_ms = int(time.time() * 1000)   # 当前 Unix 时间戳（毫秒）
            ts_bytes = struct.pack(">Q", now_ts_ms)  # 8字节大端

            # 构建 A10 STS 回复帧（17字节）
            a10_reply = (
                b'\x5A\xA5'   # Head
                b'\x00'       # PacketFlag
                + seq_num     # SeqNum（与请求一致）
                + b'\x03'     # Opcode = STS
                + b'\x0A'     # Length = 10（Attr_type 2 + param 8）
                + b'\x00\x03' # Attr_type = 0x0003 SYNC_TIME（大端）
                + ts_bytes    # 8字节 UTC 时间戳（毫秒）
            )

            # 套 A5 透传帧发送
            mac_bytes = bytes.fromhex(collar_mac_le)
            attr_param = mac_bytes + a10_reply
            frame = self.station_protocol.build_frame(
                self.station_protocol.OPCODE_SET_NACK,
                self.station_protocol.ATTR_PASSTHROUGH,
                attr_param,
            )
            self._write_serial(frame)
            self.serial_port.flush()
            logger.debug(
                f"已回复时间同步: ts_ms={now_ts_ms}, SeqNum={seq_num.hex().upper()}, "
                f"帧={self.station_protocol.format_hex(frame)}"
            )
            log_manager.write_run_log(f"已回复项圈时间同步，timestamp_ms={now_ts_ms}", 'INFO')
            log_manager.write_run_log(f"[自动回复] 回复帧: {self.station_protocol.format_hex(frame)}", 'DEBUG')
        except Exception as e:
            logger.error(f"发送时间同步回复失败: {e}")

    def wait_for_collar_connection(self, timeout=None, stop_check=None):
        """
        等待项圈配对连接，从串口上报帧中提取项圈 MAC。

        基站检测到项圈配对成功后会持续上报两种帧：
          1. 0x1005 (COLLAR_CONN_STS)：项圈连接状态，connected=1 时提取 MAC
          2. 0x2000 (PASSTHROUGH)：项圈透传数据（如时间同步请求），提取 MAC

        示例帧：
          5A A5 54 00 12 04 00 0A 10 05 31 7D 10 16 71 A8 01 C0  ← 0x1005
          5A A5 77 00 13 04 00 12 20 00 31 7D 10 16 71 A8 ...    ← 0x2000

        两种帧的 attr_param[0:6] 均为项圈 MAC（小端字节序，无需翻转）。

        Args:
            timeout:    等待超时时间（秒），None 使用默认60秒
            stop_check: 可选回调，返回 True 继续等待，返回 False 中止

        Returns:
            str: 项圈 MAC 字符串（如 "317D101671A8"），超时或中止返回 None
        """
        actual_timeout = timeout if timeout is not None else 60

        # === 双清空 + 排水等待：防止读取旧设备遗留在串口缓冲区中的帧 ===
        # 第一次清空：移除已在队列中的旧帧
        cleared = 0
        while not self.response_queue.empty():
            try:
                self.response_queue.get_nowait()
                cleared += 1
            except queue.Empty:
                break

        # 排水等待：给读取线程时间将串口物理缓冲区中的遗留数据解析入队
        time.sleep(0.3)

        # 第二次清空：移除排水期间读取线程解析入队的旧帧
        cleared2 = 0
        while not self.response_queue.empty():
            try:
                self.response_queue.get_nowait()
                cleared2 += 1
            except queue.Empty:
                break

        total_cleared = cleared + cleared2
        if total_cleared > 0:
            logger.debug(f"wait_for_collar_connection: 双清空共移除 {total_cleared} 个旧帧（首轮{cleared}+排水后{cleared2}）")
            log_manager.write_run_log(f"清空遗留帧: 共{total_cleared}个（首轮{cleared}+排水后{cleared2}）", 'DEBUG')

        start_time = time.time()
        logger.debug(f"开始等待项圈配对连接，超时 {actual_timeout}s ...")
        log_manager.write_run_log(f"开始等待项圈配对连接，超时 {actual_timeout}s", 'INFO')

        while time.time() - start_time < actual_timeout:
            # 检查是否被外部中止
            if stop_check is not None and not stop_check():
                logger.debug("wait_for_collar_connection: 被中止")
                return None

            try:
                frame_data = self.response_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            parsed = self.station_protocol.parse_frame(frame_data)
            if not parsed or not parsed.get('valid'):
                continue

            attr_type = parsed['attr_type']
            attr_param = parsed['attr_param']

            if attr_type == self.station_protocol.ATTR_COLLAR_CONN_STS:
                # 0x1005: byte0-5=MAC, byte6=connected(0/1), byte7=RSSI
                info = self.station_protocol.parse_collar_conn_status(attr_param)
                if info and info['connected']:
                    mac = info['mac']
                    logger.debug(f"收到项圈连接状态上报 MAC={mac} RSSI={info['rssi']}")
                    log_manager.write_run_log(f"项圈已配对连接，MAC={mac}", 'INFO')
                    self._send_stop_conn_interval()
                    return mac

            elif attr_type == self.station_protocol.ATTR_PASSTHROUGH:
                # 0x2000: byte0-5=项圈MAC, byte6+=透传内容（A10帧）
                if len(attr_param) >= 6:
                    mac = "".join(f"{b:02X}" for b in attr_param[0:6])
                    logger.debug(f"收到项圈透传上报 MAC={mac}")
                    log_manager.write_run_log(f"收到项圈透传数据，MAC={mac}", 'INFO')
                    self._send_time_sync_reply(mac, attr_param[6:])  # 回复时间同步（若内层是 GET SYNC_TIME）
                    self._send_stop_conn_interval()
                    return mac

        logger.warning(f"等待项圈配对连接超时 ({actual_timeout}s)")
        log_manager.write_run_log(f"等待项圈配对连接超时", 'WARNING')
        return None

    def reply_time_sync(self, timeout=None):
        """
        回复项圈的时间同步请求

        构建 BLE 帧: opcode=STS(0x03), attr_type=ATTR_SYNC_TIME(0x0003)
        param: 8字节时间戳（毫秒，大端），通过基站透传帧包装后发送
        不需要等待响应（这是一个回复帧）

        Args:
            timeout: 未使用，保留接口一致性

        Returns:
            bool: 发送是否成功
        """
        logger.debug("========== 回复时间同步请求 ==========")
        log_manager.write_run_log("回复时间同步请求", 'DEBUG')

        try:
            if not self.is_connected or not self.serial_port:
                logger.error("串口未连接，无法发送帧")
                return False

            # 构建8字节毫秒时间戳
            now_ts_ms = int(time.time() * 1000)
            ts_bytes = struct.pack(">Q", now_ts_ms)

            # 构建 BLE 帧: STS, ATTR_SYNC_TIME, 8字节时间戳
            ble_frame = self.protocol.build_frame(
                self.protocol.OPCODE_STS,      # 0x03
                self.protocol.ATTR_SYNC_TIME,  # 0x0003
                ts_bytes                        # 8字节毫秒时间戳
            )

            # 通过基站透传帧包装后发送
            mac = self.collar_mac or "FFFFFFFFFFFF"
            frame = self.station_protocol.build_passthrough_frame(mac, ble_frame)

            self._write_serial(frame)
            self.serial_port.flush()

            logger.debug(f"发送时间同步回复: {self.station_protocol.format_hex(frame)}")
            log_manager.write_run_log("已发送时间同步回复", 'INFO')
            return True

        except Exception as e:
            logger.error(f"回复时间同步失败: {e}")
            return False

    def stop_connection_report(self, timeout=None):
        """
        停止基站连接状态上报

        构建基站帧: opcode=SET_NACK(0x02), attr_type=ATTR_CONN_STS_CTRL(0x1006), param=0x0000
        直接发送，不需要等待响应

        Args:
            timeout: 未使用，保留接口一致性

        Returns:
            bool: 发送是否成功
        """
        logger.debug("========== 停止连接状态上报 ==========")
        log_manager.write_run_log("停止连接状态上报", 'DEBUG')

        try:
            if not self.is_connected or not self.serial_port:
                logger.error("串口未连接，无法发送帧")
                return False

            # 构建基站帧: SET_NACK, ATTR_CONN_STS_CTRL, param=0x0000
            frame = self.station_protocol.build_frame(
                self.station_protocol.OPCODE_SET_NACK,   # 0x02
                self.station_protocol.ATTR_CONN_STS_CTRL,  # 0x1006
                b'\x00\x00'
            )

            self._write_serial(frame)
            self.serial_port.flush()

            logger.debug(f"发送停止连接状态上报: {self.station_protocol.format_hex(frame)}")
            log_manager.write_run_log("已发送停止连接状态上报", 'INFO')
            return True

        except Exception as e:
            logger.error(f"停止连接状态上报失败: {e}")
            return False

    def start_connection_report(self, timeout=None):
        """
        开启基站连接状态上报（1秒间隔）

        构建基站帧: opcode=SET_NACK(0x02), attr_type=ATTR_CONN_STS_CTRL(0x1006), param=0x0100
        直接发送，不需要等待响应

        Args:
            timeout: 未使用，保留接口一致性

        Returns:
            bool: 发送是否成功
        """
        logger.debug("========== 开启连接状态上报 ==========")
        log_manager.write_run_log("开启连接状态上报", 'DEBUG')

        try:
            if not self.is_connected or not self.serial_port:
                logger.error("串口未连接，无法发送帧")
                return False

            # 构建基站帧: SET_NACK, ATTR_CONN_STS_CTRL, param=0x0100 (1秒间隔)
            frame = self.station_protocol.build_frame(
                self.station_protocol.OPCODE_SET_NACK,   # 0x02
                self.station_protocol.ATTR_CONN_STS_CTRL,  # 0x1006
                b'\x01\x00'
            )

            self._write_serial(frame)
            self.serial_port.flush()

            logger.debug(f"发送开启连接状态上报: {self.station_protocol.format_hex(frame)}")
            log_manager.write_run_log("已发送开启连接状态上报（1秒间隔）", 'INFO')
            return True

        except Exception as e:
            logger.error(f"开启连接状态上报失败: {e}")
            return False

    def handle_post_connection_init(self, timeout=None):
        """
        连接后初始化处理，在获取到MAC后、开始检测项之前调用

        步骤:
        1. 时间同步由全局自动回复机制(_auto_check_and_reply_time_sync)处理，此处仅清空队列
        2. 停止连接状态上报
        3. 清理队列中可能残留的电量上报帧

        Args:
            timeout: 整体超时时间（秒），默认5秒

        Returns:
            bool: 初始化是否成功
        """
        if timeout is None:
            timeout = 5

        logger.debug("========== 连接后初始化处理 ==========")
        log_manager.write_run_log("开始连接后初始化处理", 'DEBUG')

        try:
            # ===== 步骤1: 时间同步由全局自动回复机制处理 =====
            self._clear_response_queue()
            logger.info("时间同步由全局自动回复机制处理，跳过主动等待")

            # ===== 步骤2: 停止连接状态上报 =====
            logger.debug("步骤2: 停止连接状态上报...")
            self.stop_connection_report()

            # ===== 步骤3: 清理队列中可能残留的电量上报帧 =====
            logger.debug("步骤3: 清理残留的电量上报帧...")
            clean_count = 0
            clean_timeout = 0.5  # 短暂清理
            clean_start = time.time()

            while time.time() - clean_start < clean_timeout:
                try:
                    frame_data = self.response_queue.get(timeout=0.1)
                    parsed = self.station_protocol.parse_frame(frame_data)

                    if not parsed or not parsed.get('valid'):
                        continue

                    attr_type = parsed['attr_type']

                    # 检查透传帧内层是否为电量上报
                    if attr_type == self.station_protocol.ATTR_PASSTHROUGH:
                        payload = self.station_protocol.extract_passthrough_payload(parsed)
                        if payload:
                            _, inner_bytes = payload
                            inner_parsed = self.protocol.parse_frame(inner_bytes)
                            if inner_parsed and inner_parsed['attr_type'] == self.protocol.ATTR_BATTERY_STATUS:
                                clean_count += 1
                                logger.debug(f"丢弃电量上报帧 #{clean_count}")
                                continue

                    # 直接的电量上报帧（attr_type=0x700A）
                    if attr_type == 0x700A:
                        clean_count += 1
                        logger.debug(f"丢弃电量上报帧 #{clean_count}")
                        continue

                    # 丢弃重复的时间同步帧
                    if attr_type == 0x0003:
                        logger.debug("丢弃重复的时间同步帧")
                        continue

                except queue.Empty:
                    break

            if clean_count > 0:
                logger.debug(f"已清理 {clean_count} 个电量上报帧")
                log_manager.write_run_log(f"已清理 {clean_count} 个电量上报帧", 'DEBUG')

            logger.debug("连接后初始化处理完成")
            log_manager.write_run_log("连接后初始化处理完成", 'INFO')
            logger.debug("=====================================")
            return True

        except Exception as e:
            logger.error(f"连接后初始化处理失败: {e}")
            log_manager.write_run_log(f"连接后初始化处理失败: {e}", 'ERROR')
            return False

    def get_battery_level(self, timeout=None):
        """
        获取电池电量

        构建 BLE 帧: opcode=GET(0x00), attr_type=ATTR_BATTERY_STATUS(0x700A)
        通过基站透传发送并等待响应，解析电量百分比

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值

        Returns:
            dict: {'charging_code': int, 'battery_level': int} 或 None
        """
        logger.debug("========== 获取电池电量 ==========")
        log_manager.write_run_log("获取电池电量", 'DEBUG')

        # 通过透传帧发送GET请求到项圈，指定期望属性类型以过滤残留旧响应帧
        response = self.send_ble_command(
            self.protocol.OPCODE_GET,
            self.protocol.ATTR_BATTERY_STATUS,  # 0x700A
            timeout=timeout,
            expected_attr_type=self.protocol.ATTR_BATTERY_STATUS
        )

        if response and response['valid']:
            if response['opcode'] == self.protocol.OPCODE_STS:
                if response['attr_type'] == self.protocol.ATTR_BATTERY_STATUS:
                    # 解析电池状态
                    battery_info = self.protocol.parse_battery_status(response['attr_param'])
                    if battery_info:
                        result = {
                            'charging_code': battery_info['charging_code'],
                            'battery_level': battery_info['battery_level']
                        }
                        logger.debug(f"电池电量: {result}")
                        log_manager.write_run_log(f"电池电量: 充电状态={battery_info['charging_text']}, 电量={battery_info['battery_level']}%", 'DEBUG')
                        return result
            else:
                logger.warning(f"响应的操作码不是STS: {response['opcode_name']}")

        logger.warning("获取电池电量失败")
        log_manager.write_run_log("获取电池电量失败", 'WARNING')
        return None

    def get_rssi(self, timeout=None):
        """
        获取RSSI值

        步骤:
        1. 调用 start_connection_report() 设置1秒上报间隔
        2. 等待基站响应帧 ATTR_COLLAR_CONN_STS(0x1005)，最多等3秒
        3. 解析响应，使用 station_protocol.parse_collar_conn_status()
        4. 调用 stop_connection_report() 停止上报

        Args:
            timeout: 超时时间（秒），如果为None则使用默认值5秒

        Returns:
            dict: {'connected': bool, 'rssi': int} 或 None（RSSI为有符号整数，如-58）
        """
        if timeout is None:
            timeout = 5

        logger.debug("========== 获取RSSI ==========")
        log_manager.write_run_log("获取RSSI", 'DEBUG')

        try:
            # ===== 步骤1: 开启连接状态上报（1秒间隔）=====
            logger.debug("步骤1: 开启连接状态上报...")
            if not self.start_connection_report():
                logger.error("开启连接状态上报失败")
                return None

            # ===== 步骤2: 等待基站响应帧 ATTR_COLLAR_CONN_STS(0x1005) =====
            logger.debug("步骤2: 等待连接状态上报帧...")
            self._clear_response_queue()
            wait_timeout = 3  # 最多等3秒
            start_time = time.time()
            result = None

            while time.time() - start_time < wait_timeout:
                try:
                    frame_data = self.response_queue.get(timeout=0.1)
                    parsed = self.station_protocol.parse_frame(frame_data)

                    if parsed and parsed.get('valid'):
                        if parsed['attr_type'] == self.station_protocol.ATTR_COLLAR_CONN_STS:
                            # ===== 步骤3: 解析连接状态 =====
                            conn_info = self.station_protocol.parse_collar_conn_status(parsed['attr_param'])
                            if conn_info:
                                result = {
                                    'connected': conn_info['connected'],
                                    'rssi': conn_info['rssi']
                                }
                                logger.debug(f"RSSI数据: connected={result['connected']}, rssi={result['rssi']} dBm")
                                log_manager.write_run_log(f"RSSI: {result['rssi']} dBm, connected={result['connected']}", 'DEBUG')
                                break
                        else:
                            logger.debug(f"收到非目标响应: {parsed['attr_type_name']}")

                except queue.Empty:
                    continue

            if result is None:
                logger.warning(f"等待RSSI数据超时 ({wait_timeout}秒)")
                log_manager.write_run_log("获取RSSI超时", 'WARNING')

            # ===== 步骤4: 停止连接状态上报 =====
            logger.debug("步骤4: 停止连接状态上报...")
            self.stop_connection_report()

            logger.debug("=====================================")
            return result

        except Exception as e:
            logger.error(f"获取RSSI失败: {e}")
            log_manager.write_run_log(f"获取RSSI失败: {e}", 'ERROR')
            # 确保停止上报
            try:
                self.stop_connection_report()
            except Exception:
                pass
            return None

    def is_connected_status(self):
        """
        检查连接状态

        Returns:
            bool: True（已连接）或 False（未连接）
        """
        return self.is_connected and self.serial_port and self.serial_port.is_open
