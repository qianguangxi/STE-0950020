"""
This python API is written for use with the BLUEBIRD BLU2.
The BLU2 092 uses Serial communication.
"""
# -*- coding: utf-8 -*-
import sys
import time
import serial
import struct
import logging
import os
import queue
import threading
from typing import Tuple, List
from PyQt5.QtWidgets import QMessageBox, QApplication, QWidget
from datetime import datetime, timedelta
try:
    from Server.exceptions import RetryExceededError, CommunicationError, DutAckError
    from Server.log import logger
    from Server.signal_bus import signalBus
except ImportError:
    # BLU2 SDK Server模块未安装时的降级处理
    logger = logging.getLogger("blu2_api")
    logger.warning("BLU2 SDK Server模块未找到，使用降级模式")

    # 定义降级异常类
    class RetryExceededError(Exception):
        pass

    class CommunicationError(Exception):
        pass

    class DutAckError(Exception):
        pass

    # 简化的信号总线（仅提供空操作）
    class _SimpleSignal:
        def emit(self, *args, **kwargs):
            pass

    class _SimpleSignalBus:
        error_notif_Sig = _SimpleSignal()

    signalBus = _SimpleSignalBus()


class BLU2_Command():
    """Serial command opcodes"""
    NO_OP = 0x00
    TRIGGER_SET = 0x01
    AVG_NUM_SET = 0x02  # no-firmware
    TRIGGER_WINDOW_SET = 0x03
    TRIGGER_INTERVAL_SET = 0x04
    TRIGGER_SINGLE_SET = 0x05
    AVERAGE_START = 0x06
    AVERAGE_STOP = 0x07
    RANGE_SET = 0x08
    LCD_SET = 0x09
    TRIGGER_STOP = 0x0a
    DEVICE_RUNNING_SET = 0x0c
    REGULATOR_SET = 0x0d
    SWITCH_POINT_DOWN = 0x0e
    SWITCH_POINT_UP = 0x0f
    TRIGGER_EXT_TOGGLE = 0x11
    SET_POWER_MODE = 0x11
    RES_USER_SET = 0x12
    SPIKE_FILTERING_ON = 0x15
    SPIKE_FILTERING_OFF = 0x16
    GET_META_DATA = 0x19
    RESET = 0x20
    SET_USER_GAINS = 0x25


class BLU2_Modes():
    """BLU2 measurement modes"""
    AMPERE_MODE = "AMPERE_MODE"
    SOURCE_MODE = "SOURCE_MODE"


class BLU2_API():
    def __init__(self, port: str, **kwargs):
        '''
        port - port where BLU2 is connected
        **kwargs - keyword arguments to pass to the pySerial constructor
        '''

        self.ser = None
        self.ser = serial.Serial(port, **kwargs)
        self.ser.baudrate = 9600

        self.modifiers = {
            "Calibrated": None,
            "R": {"0": 1031.64, "1": 101.65, "2": 10.15, "3": 0.94, "4": 0.113, "5": 0.013},
            "GS": {"0": 1, "1": 1, "2": 1, "3": 1, "4": 1, "5": 1},
            "GI": {"0": 1, "1": 1, "2": 1, "3": 1, "4": 1, "5": 1},
            "O": {"0": 0, "1": 0, "2": 0, "3": 0, "4": 0, "5": 0},
            "S": {"0": 0, "1": 0, "2": 0, "3": 0, "4": 0, "5": 0},
            "I": {"0": 0, "1": 0, "2": 0, "3": 0, "4": 0, "5": 0},
            "UG": {"0": 1, "1": 1, "2": 1, "3": 1, "4": 1, "5": 1},
            "HW": None,
            "IA": None
        }

        self.vdd_low = 500
        self.vdd_high = 5000

        self.current_vdd = None

        self.adc_mult = 1.8 / 163840

        self.MEAS_ADC = self._generate_mask(14, 0)
        self.MEAS_RANGE = self._generate_mask(3, 14)
        self.MEAS_LOGIC = self._generate_mask(8, 24)

        self.mode = None

        self.rolling_avg = None
        self.rolling_avg4 = None
        self.prev_range = None
        self.consecutive_range_samples = 0

        self.spike_filter_alpha = 0.18
        self.spike_filter_alpha5 = 0.06
        self.spike_filter_samples = 3
        self.after_spike = 0

        # adc measurement buffer remainder and len of remainder
        self.remainder = {"sequence": b'', "len": 0}

    def __del__(self):
        """Destructor"""
        try:
            if self.ser:
                self.ser.close()
        except Exception as e:
            logging.error(f"An error occured while closing blu2_api: {e}")

    def _pack_struct(self, cmd_tuple):
        """Returns packed struct"""
        return struct.pack("B" * len(cmd_tuple), *cmd_tuple)

    def _write_serial(self, cmd_tuple):
        """Writes cmd bytes to serial"""
        try:
            cmd_packed = self._pack_struct(cmd_tuple)
            self.ser.write(cmd_packed)
        except Exception as e:
            logging.error(f"An error occured when writing to serial port: {e}")
            raise

    def _twos_comp(self, val):
        """Compute the 2's complement of int32 value"""
        if (val & (1 << (32 - 1))) != 0:
            val = val - (1 << 32)  # compute negative value
        return val

    def _convert_source_voltage(self, mV):
        """Convert input voltage to device command"""
        # minimal possible mV is 500
        if mV < self.vdd_low:
            mV = self.vdd_low

        # maximal possible mV is 5000
        if mV > self.vdd_high:
            mV = self.vdd_high

        offset = 500  # 32
        # get difference to baseline (the baseline is 800mV but the initial offset is 32)
        diff_to_baseline = mV - self.vdd_low + offset
        base_b_1 = 0  # 3
        base_b_2 = 0  # is actually 32 - compensated with above offset

        # get the number of times we have to increase the first byte of the command
        ratio = int(diff_to_baseline / 256)
        remainder = diff_to_baseline % 256  # get the remainder for byte 2

        set_b_1 = base_b_1 + ratio
        set_b_2 = base_b_2 + remainder

        return set_b_1, set_b_2

    def _read_metadata(self):
        """Read metadata"""
        # try to get metadata from device
        for _ in range(0, 6):
            # it appears the second reading is the metadata
            read = self.ser.read(self.ser.in_waiting)
            time.sleep(0.1)

            # TODO add a read_until serial read function with a timeout
            if read != b'' and "END" in read.decode("utf-8", errors='ignore'):
                return read.decode("utf-8", errors='ignore')

    def _parse_metadata(self, metadata):
        """Parse metadata and store it to modifiers"""
        # TODO handle more robustly
        try:
            data_split = [row.split(": ") for row in metadata.split("\n")]

            for key in self.modifiers.keys():
                for data_pair in data_split:
                    if key == data_pair[0]:
                        self.modifiers[key] = data_pair[1]
                    for ind in range(0, 6):
                        if key + str(ind) == data_pair[0]:
                            if "R" in data_pair[0]:
                                # problem on some BLU2s with wrong calibration values - this doesn't fix it
                                if float(data_pair[1]) != 0:
                                    self.modifiers[key][str(ind)] = float(
                                        data_pair[1])
                            else:
                                self.modifiers[key][str(ind)] = float(
                                    data_pair[1])
            return True
        except Exception as e:
            # if exception triggers serial port is probably not correct
            return None

    def _generate_mask(self, bits, pos):
        pos = pos
        mask = ((2 ** bits - 1) << pos)
        mask = self._twos_comp(mask)
        return {"mask": mask, "pos": pos}

    def _get_masked_value(self, value, meas, is_bits=False):
        masked_value = (value & meas["mask"]) >> meas["pos"]
        return masked_value

    def _handle_raw_data(self, adc_value):
        """Convert raw value to analog value"""
        try:
            current_measurement_range = min(self._get_masked_value(
                adc_value, self.MEAS_RANGE), 5)  # 6 is the number of parameters
            adc_result = self._get_masked_value(adc_value, self.MEAS_ADC) * 4
            bits = self._get_masked_value(adc_value, self.MEAS_LOGIC)
            analog_value = self.get_adc_result(
                current_measurement_range, adc_result) * 10 ** 6
            return analog_value, bits
        except Exception as e:
            print("Measurement outside of range!")
            return None, None

    @staticmethod
    def list_devices():
        import serial.tools.list_ports
        ports = serial.tools.list_ports.comports()
        # devices = [port.device for port in ports if port.product == 'BLU']
        devices = [port.device for port in ports if port.pid == 12298]
        return devices

    def get_data(self):
        """Return readings of one sampling period"""
        sampling_data = self.ser.read(self.ser.in_waiting)
        return sampling_data

    def get_modifiers(self):
        """Gets and sets modifiers from device memory"""
        self._write_serial((BLU2_Command.GET_META_DATA,))
        metadata = self._read_metadata()
        ret = self._parse_metadata(metadata)
        return ret

    def start_measuring(self):
        """Start continuous measurement"""
        if not self.current_vdd:
            if self.mode == BLU2_Modes.SOURCE_MODE:
                raise Exception("Output voltage not set!")
            if self.mode == BLU2_Modes.AMPERE_MODE:
                raise Exception("Input voltage not set!")

        self._write_serial((BLU2_Command.AVERAGE_START,))

    def stop_measuring(self):
        """Stop continuous measurement"""
        self._write_serial((BLU2_Command.AVERAGE_STOP,))

    def set_source_voltage(self, mV):
        """Inits device - based on observation only REGULATOR_SET is the command.
        The other two values correspond to the voltage level.

        500mV is the lowest setting - [3,32] - the values then increase linearly
        """
        b_1, b_2 = self._convert_source_voltage(mV)
        self._write_serial((BLU2_Command.REGULATOR_SET, b_1, b_2))
        self.current_vdd = mV

    def toggle_DUT_power(self, state):
        """Toggle DUT power based on parameter"""
        if state == "ON":
            self._write_serial(
                (BLU2_Command.DEVICE_RUNNING_SET, BLU2_Command.TRIGGER_SET))  # 12,1

        if state == "OFF":
            self._write_serial(
                (BLU2_Command.DEVICE_RUNNING_SET, BLU2_Command.NO_OP))  # 12,0

    def use_ampere_meter(self):
        """Configure device to use ampere meter"""
        self.mode = BLU2_Modes.AMPERE_MODE
        self._write_serial((BLU2_Command.SET_POWER_MODE,
                            BLU2_Command.TRIGGER_SET))  # 17,1

    def use_source_meter(self):
        """Configure device to use source meter"""
        self.mode = BLU2_Modes.SOURCE_MODE
        self._write_serial((BLU2_Command.SET_POWER_MODE,
                            BLU2_Command.AVG_NUM_SET))  # 17,2

    def get_adc_result(self, current_range, adc_value):
        """Get result of adc conversion"""
        current_range = str(current_range)
        result_without_gain = (adc_value - self.modifiers["O"][current_range]) * (
                self.adc_mult / self.modifiers["R"][current_range])
        adc = result_without_gain

        prev_rolling_avg = self.rolling_avg
        prev_rolling_avg4 = self.rolling_avg4

        # spike filtering / rolling average
        if self.rolling_avg is None:
            self.rolling_avg = adc
        else:
            self.rolling_avg = self.spike_filter_alpha * adc + (1 - self.spike_filter_alpha) * self.rolling_avg

        if self.rolling_avg4 is None:
            self.rolling_avg4 = adc
        else:
            self.rolling_avg4 = self.spike_filter_alpha5 * adc + (1 - self.spike_filter_alpha5) * self.rolling_avg4

        if self.prev_range is None:
            self.prev_range = current_range

        if self.prev_range != current_range or self.after_spike > 0:
            if self.prev_range != current_range:
                self.consecutive_range_samples = 0
                self.after_spike = self.spike_filter_samples
            else:
                self.consecutive_range_samples += 1

            if current_range == "5":
                if self.consecutive_range_samples < 2:
                    self.rolling_avg = prev_rolling_avg
                    self.rolling_avg4 = prev_rolling_avg4
                adc = self.rolling_avg4
            else:
                adc = self.rolling_avg

            self.after_spike -= 1

        self.prev_range = current_range
        return adc

    def _digital_to_analog(self, adc_value):
        """Convert discrete value to analog value"""
        return int.from_bytes(adc_value, byteorder="little", signed=False)  # convert reading to analog value

    def digital_channels(self, bits):
        """
        Convert raw digital data to digital channels.

        Returns a 2d matrix with 8 rows (one for each channel). Each row contains HIGH and LOW values for the selected channel.
        """

        # Prepare 2d matrix with 8 rows (one for each channel)
        digital_channels = [[], [], [], [], [], [], [], []]
        for sample in bits:
            digital_channels[0].append((sample & 1) >> 0)
            digital_channels[1].append((sample & 2) >> 1)
            digital_channels[2].append((sample & 4) >> 2)
            digital_channels[3].append((sample & 8) >> 3)
            digital_channels[4].append((sample & 16) >> 4)
            digital_channels[5].append((sample & 32) >> 5)
            digital_channels[6].append((sample & 64) >> 6)
            digital_channels[7].append((sample & 128) >> 7)
        return digital_channels

    def get_samples(self, buf):
        """
        Returns list of samples read in one sampling period.
        The number of sampled values depends on the delay between serial reads.
        Manipulation of samples is left to the user.
        See example for more info.
        """

        sample_size = 4  # one analog value is 4 bytes in size
        offset = self.remainder["len"]
        samples = []
        raw_digital_output = []

        first_reading = (
                                self.remainder["sequence"] + buf[0:sample_size - offset])[:4]
        adc_val = self._digital_to_analog(first_reading)
        measurement, bits = self._handle_raw_data(adc_val)
        if measurement is not None:
            samples.append(measurement)
        if bits is not None:
            raw_digital_output.append(bits)

        offset = sample_size - offset

        while offset <= len(buf) - sample_size:
            next_val = buf[offset:offset + sample_size]
            offset += sample_size
            adc_val = self._digital_to_analog(next_val)
            measurement, bits = self._handle_raw_data(adc_val)
            if measurement is not None:
                samples.append(measurement)
            if bits is not None:
                raw_digital_output.append(bits)

        self.remainder["sequence"] = buf[offset:len(buf)]
        self.remainder["len"] = len(buf) - offset

        # return list of samples and raw digital outputs
        # handle those lists in BLU2 API wrapper
        return samples, raw_digital_output


class BLU_Fetch(threading.Thread):
    '''
    Background process for polling the data in multi-threaded variant
    '''

    def __init__(self, blu2, quit_evt, buffer_len_s=10, buffer_chunk_s=0.5):
        super().__init__()
        self._blu2 = blu2
        self._quit = quit_evt

        self.print_stats = False
        self._stats = (None, None)
        self._last_timestamp = 0

        self._buffer_max_len = int(buffer_len_s * 100000 * 4)  # 100k 4-byte samples per second
        self._buffer_chunk = int(buffer_chunk_s * 100000 * 4)  # put in the queue in chunks of 0.5s

        # round buffers to a whole sample
        if self._buffer_max_len % 4 != 0:
            self._buffer_max_len = (self._buffer_max_len // 4) * 4
        if self._buffer_chunk % 4 != 0:
            self._buffer_chunk = (self._buffer_chunk // 4) * 4

        self._buffer_q = queue.Queue()

    def run(self):
        s = 0
        t = time.time()
        local_buffer = b''
        while not self._quit.is_set():
            d = BLU2_API.get_data(self._blu2)
            tm_now = time.time()
            local_buffer += d
            while len(local_buffer) >= self._buffer_chunk:
                # FIXME: check if lock might be needed when discarding old data
                self._buffer_q.put(local_buffer[:self._buffer_chunk])
                while self._buffer_q.qsize() > self._buffer_max_len / self._buffer_chunk:
                    self._buffer_q.get()
                local_buffer = local_buffer[self._buffer_chunk:]
                self._last_timestamp = tm_now

            # calculate stats
            s += len(d)
            dt = tm_now - t
            if dt >= 0.1:
                if self.print_stats:
                    print(f"Samples: {s}, delta time: {dt}")
                self._stats = (s, dt)
                s = 0
                t = tm_now

            time.sleep(0.0001)

        # process would hang on join() if there's data in the buffer after the measurement is done
        while True:
            try:
                self._buffer_q.get(block=False)
            except queue.Empty:
                break

    def get_data(self):
        ret = b''
        count = 0
        while True:
            try:
                ret += self._buffer_q.get(timeout=0.001)  # get_nowait sometimes skips a chunk for some reason
                count += 1
            except queue.Empty:
                break
        return ret


class BLU2_MP(BLU2_API):
    '''
    Multiprocessing variant of the object. The interface is the same as for the regular one except it spawns
    a background process on start_measuring()
    '''

    def __init__(self, port, buffer_max_size_seconds=10, buffer_chunk_seconds=0.1, **kwargs):
        '''
        port - port where BLU2 is connected
        buffer_max_size_seconds - how many seconds of data to keep in the buffer
        buffer_chunk_seconds - how many seconds of data to put in the queue at once
        **kwargs - keyword arguments to pass to the pySerial constructor
        '''
        super().__init__(port, **kwargs)

        self._fetcher = None
        self._quit_evt = threading.Event()
        self._buffer_max_size_seconds = buffer_max_size_seconds
        self._buffer_chunk_seconds = buffer_chunk_seconds

    def __del__(self):
        """Destructor"""
        BLU2_API.stop_measuring(self)
        self._quit_evt.clear()
        self._quit_evt = None
        del self._quit_evt
        if self._fetcher is not None:
            self._fetcher.join()
        self._fetcher = None
        del self._fetcher

    def start_measuring(self):
        # discard the data in the buffer
        self.stop_measuring()
        while self.get_data() != b'':
            pass

        BLU2_API.start_measuring(self)
        self._quit_evt.clear()
        if self._fetcher is not None:
            # fetcher already started
            return

        self._fetcher = BLU_Fetch(self, self._quit_evt, self._buffer_max_size_seconds, self._buffer_chunk_seconds)
        self._fetcher.start()

    def stop_measuring(self):
        BLU2_API.stop_measuring(self)
        self.get_data()  # flush the serial buffer (to prevent unicode error on next command)
        self._quit_evt.set()
        if self._fetcher is not None:
            self._fetcher.join()  # join() will block if the queue isn't empty
            self._fetcher = None

    def get_data(self):
        try:
            return self._fetcher.get_data()
        except (TypeError, AttributeError):
            return b''


def pop_error(error_msg):
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)  # 如果没有应用程序实例，创建一个新的

    main_window = app.activeWindow()
    if main_window is None:
        main_window = QWidget()  # 如果没有活动窗口，创建一个临时的QWidget

    # 使用QMessageBox.critical显示错误信息
    QMessageBox.critical(main_window, '发生异常', error_msg)
    logger.error(f"发生异常后退出：{error_msg}")
    app.quit()  # 退出


class BLUHandler:
    """BLU电流仪硬件处理类"""
    def __init__(self, target_voltage: int = 5000):
        self.target_voltage = target_voltage
        self._sp = None  # 串口对象
        self.is_initialized = False
        self._current_is_on = False

        try:
            blu2s_connected = BLU2_API.list_devices()
            if len(blu2s_connected) == 1:
                blu2_port = blu2s_connected[0]
                logger.info(f'[{self}] Found BLU2 at {blu2_port}')
            else:
                error_msg = f'[{self}] 测试仪器串口读取数据失败，请检查测试仪器串口连接！'
                logger.error(error_msg)
                signalBus.error_notif_Sig.emit(error_msg)
                raise DutAckError(error_msg)    # 设备响应异常

            self._sp = BLU2_API(blu2_port, timeout=1, write_timeout=1, exclusive=True)
            self._sp.get_modifiers()
            self._sp.set_source_voltage(self.target_voltage)
            self._sp.use_source_meter()  # set source meter mode
            self._sp.toggle_DUT_power("ON")  # enable DUT power
            self._sp.start_measuring()  # start measuring

            self.is_initialized = True
            self._current_is_on = True
            logger.info(f'[{self}] 初始化成功')
        except Exception as e:
            error_msg = f"[{self}] 初始化异常: {str(e)}"
            logger.error(error_msg)
            # 不弹出阻塞式弹窗，仅记录日志，让调用方通过 is_initialized 判断状态

    def __str__(self):
        return "BLU2电流仪"

    def turn_on_power(self, timeout=3):
        """打开DUT供电（带超时检测）"""
        if not self.is_initialized:
            logger.error(f"[{self}] 未初始化，无法打开供电")
            return False

        if self._current_is_on:
            return True

        start_time = datetime.now()
        try:
            self._sp.toggle_DUT_power("ON")
            self._sp.start_measuring()

            # 等待供电稳定（模拟设备响应）
            while (datetime.now() - start_time) < timedelta(seconds=timeout):
                if self._sp.get_data():  # 检测到数据即认为供电成功
                    logger.debug(f"[{self}] 供电成功，检测到有效数据")
                    self._current_is_on = True
                    return True
                time.sleep(0.1)

            raise DutAckError(f"{timeout}s内未检测到供电响应")

        except DutAckError as e:
            logger.error(f"[{self}] 打开供电失败: {e}")
            signalBus.error_notif_Sig.emit(f"{self}供电失败，请检查设备状态")
        except Exception as e:
            logger.error(f"[{self}] 打开供电失败: {e}")
            signalBus.error_notif_Sig.emit(f"{self}供电失败，请检查设备状态")
        return False

    def turn_off_power(self):
        """关闭DUT供电"""
        if not self._current_is_on:
            logger.debug(f"[{self}] 供电已关闭，无需操作")
            return True

        try:
            self._sp.stop_measuring()
            self._sp.toggle_DUT_power("OFF")
            self._current_is_on = False
            logger.info(f"[{self}] 供电已关闭")
            return True

        except Exception as e:
            logger.error(f"[{self}] 关闭供电失败: {e}")
            signalBus.error_notif_Sig.emit(f"{self}断电失败，请检查设备状态")
        return False

    def set_voltage(self, mV):
        """运行时修改输出电压（毫伏）

        Args:
            mV: 目标电压，单位毫伏（如 5000 = 5V，3800 = 3.8V）
        """
        if self._sp and self.is_initialized:
            self._sp.set_source_voltage(mV)
            self.target_voltage = mV

    def measure_power(self, duration=2) -> Tuple[List[float], List[float]]:
        """
        测量功耗
        :return: (平均电流列表μA, 平均功耗列表μW)
        """
        if not self.is_initialized:
            logger.error(f"[{self}] 未初始化，无法测量")
            return ([], [])

        try:
            avg_current = []
            aver_power = []
            ek = 0
            i_flag = 0
            sample_1 = 0.0
            current_min = 0.001
            current_max = 0.001

            self._sp.start_measuring()  # 启动测量
            time.sleep(0.5)  # 稳定时间
            start_time = time.time()

            logger.info(f"[{self}] 开始功耗测量，持续时间：{duration}s")
            while ek == 0:
                read_data = self._sp.get_data()
                if read_data != b'':
                    samples, raw_digital = self._sp.get_samples(read_data)
                    for i in range(0, 512):  # 1024
                        temp = round(samples[i], 3)
                        current_min = min(current_min, temp)
                        current_max = max(current_max, temp)
                    sample_avg = sum(samples) / len(samples)
                    if i_flag == 0:
                        sample_1 = sample_avg
                        i_flag = 1
                    else:
                        sample_1 = (sample_avg + sample_1) / 2  # 滑动平均
                    sample_B3 = round(sample_1, 3)
                    power_avg = (self.target_voltage / 1000) * sample_B3  # 使用类属性
                    power_avg_B5 = round(power_avg, 5)
                    avg_current.append(sample_B3)
                    aver_power.append(power_avg_B5)

                    # 打印与历史一致的调试信息（保留print，同时添加logger）
                    # print(f"avg current: {sample_B3}uA",
                    #       f"avg power: {power_avg_B5}uW",
                    #       f"min current: {current_min}uA",
                    #       f"max current: {current_max}uA")
                    # logger.debug(f"{print内容}")  # 保留原始打印逻辑

                time.sleep(0.001)  # 保持采样间隔

                if time.time() - start_time > duration:
                    # logger.info(f"[{self}] 功耗测量完成，采集{len(avg_current)}组数据")
                    return avg_current, aver_power
            # 防止死循环
            return avg_current, aver_power

        except Exception as e:
            logger.error(f"[{self}] 功耗测量异常: {str(e)}")
            signalBus.error_notif_Sig.emit(f"{self}功耗测量失败，请检查设备状态")
            return [], []

    def __del__(self):
        """析构函数（确保资源释放）"""
        self.turn_off_power()
        if self._sp:
            self._sp.ser.close()
            logger.debug(f"[{self}] 串口已关闭")


