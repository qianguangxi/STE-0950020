import serial
import time
import threading
import queue
from PyQt5.QtCore import QObject, pyqtSignal
import re


class SerialCommunicator(QObject):
    """串口通信类"""

    # 定义信号
    connection_lost = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.serial_port = None
        self.is_connected = False
        self.read_thread = None
        self.stop_reading = False

        # 响应数据队列 - 用于线程间通信
        self.response_queue = queue.Queue()

        # AT指令配置
        self.commands = {
            'test': 'AT?',  # 基本连通性测试
            'mac': 'AT+MAC?',
            'firmware': 'AT+VER?',
            'gyro_x': 'AT+GYRO_X?',
            'gyro_y': 'AT+GYRO_Y?',
            'gyro_z': 'AT+GYRO_Z?',
            'mic_test': 'AT+MIC_TEST',
            'current_charge': 'AT+CURRENT_CHARGE?',
            'current_sleep': 'AT+CURRENT_SLEEP?',
            'current_work': 'AT+CURRENT_WORK?',
            'rgb_red_on': 'AT+RGB_RED=1',
            'rgb_red_off': 'AT+RGB_RED=0',
            'rgb_green_on': 'AT+RGB_GREEN=1',
            'rgb_green_off': 'AT+RGB_GREEN=0',
            'rgb_blue_on': 'AT+RGB_BLUE=1',
            'rgb_blue_off': 'AT+RGB_BLUE=0',
            'rgb_status': 'AT+RGB_STATUS?',
            'rgb_test': 'AT+RGB_TEST'  # RGB自测试指令
        }

        # 响应超时时间（秒）
        self.timeout = 5  # 从5秒减少到2秒

    def connect(self, port, baudrate=115200, timeout=1):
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

            # 启动读取线程
            self.read_thread = threading.Thread(target=self._read_thread)
            self.read_thread.daemon = True
            self.read_thread.start()

            return True

        except Exception as e:
            print(f"串口连接失败: {e}")
            return False

    def disconnect(self):
        """断开串口连接"""
        self.is_connected = False
        self.stop_reading = True

        if self.read_thread and self.read_thread.is_alive():
            self.read_thread.join(timeout=2)

        if self.serial_port and self.serial_port.is_open:
            self.serial_port.close()

        self.serial_port = None

    def _read_thread(self):
        """统一的后台读取线程 - 改进版，使用队列避免数据竞争"""
        buffer = ""  # 数据缓冲区，用于处理不完整的行

        while not self.stop_reading and self.is_connected:
            try:
                if self.serial_port and self.serial_port.in_waiting:
                    # 一次性读取所有可用数据，避免数据截断
                    chunk = self.serial_port.read(self.serial_port.in_waiting)
                    # 解码并添加到缓冲区
                    buffer += chunk.decode('utf-8', errors='replace')

                    # 按行分割数据
                    while '\n' in buffer:
                        line, buffer = buffer.split('\n', 1)
                        # 清理行尾的回车、换行和空格
                        line = line.strip('\r\n\x00 ')
                        if line:
                            # 将数据行放入队列供 _wait_for_response 使用
                            self.response_queue.put(line)
                            print(f"[DEBUG] 后台线程接收数据行: {line}")

                # 短暂休眠，避免CPU占用过高
                time.sleep(0.01)

            except Exception as e:
                print(f"读取数据错误: {e}")
                # 发出连接丢失信号
                self.connection_lost.emit()
                break

    def send_command(self, command, wait_response=True):
        """发送AT指令"""
        if not self.is_connected or not self.serial_port:
            print(f"[DEBUG] 串口未连接，无法发送指令: {command}")
            return None

        try:
            # 发送指令
            cmd_with_ending = command + '\r\n'
            print(f"[DEBUG] 发送指令: {command}")
            self.serial_port.write(cmd_with_ending.encode('utf-8'))
            # self.serial_port.flush()

            if not wait_response:
                return True

            # 等待响应
            response = self._wait_for_response()
            print(f"[DEBUG] 收到响应: {response}")
            return response

        except Exception as e:
            print(f"发送指令失败: {e}")
            return None

    def _wait_for_response(self):
        """从队列等待响应 - 改进版，避免数据竞争和截断"""
        start_time = time.time()
        response_lines = []

        # 清空队列中的旧数据（发送新命令前的残留数据）
        while not self.response_queue.empty():
            try:
                old_data = self.response_queue.get_nowait()
                print(f"[DEBUG] 清空旧数据: {old_data}")
            except queue.Empty:
                break

        print(f"[DEBUG] 开始等待响应，超时时间: {self.timeout}秒")

        while time.time() - start_time < self.timeout:
            try:
                # 从队列读取数据，设置100ms超时避免长时间阻塞
                line = self.response_queue.get(timeout=0.1)
                print(f"[DEBUG] 从队列获取数据行: {line}")
                response_lines.append(line)

                # 检查是否收到完整响应（包含OK或ERROR）
                if 'OK' in line or 'ERROR' in line:
                    print(f"[DEBUG] 检测到响应结束标志: {line}")

                    # 等待50ms，确保设备没有后续数据
                    time.sleep(0.05)

                    # 读取队列中剩余的数据（如果有的话）
                    extra_lines_count = 0
                    while not self.response_queue.empty():
                        try:
                            extra_line = self.response_queue.get_nowait()
                            print(f"[DEBUG] 获取额外数据行: {extra_line}")
                            response_lines.append(extra_line)
                            extra_lines_count += 1
                        except queue.Empty:
                            break

                    # 返回完整响应
                    final_response = '\n'.join(response_lines)
                    print(f"[DEBUG] 完整响应 (共{len(response_lines)}行, 含{extra_lines_count}行额外): {final_response}")
                    return final_response

            except queue.Empty:
                # 队列暂时为空，继续等待
                continue

        # 超时处理
        if response_lines:
            final_response = '\n'.join(response_lines)
            print(f"[DEBUG] 超时，但收到部分响应: {final_response}")
            return final_response
        else:
            print(f"[DEBUG] 超时且无响应")
            return None

    def get_mac_address(self):
        """获取MAC地址"""
        response = self.send_command(self.commands['mac'])
        if response:
            # 解析MAC地址，支持两种格式："+MAC:XX:XX:XX:XX:XX:XX" 或 "+MAC:XXXXXXXXXXXX"
            match = re.search(r'\+MAC:([A-Fa-f0-9:]{17}|[A-Fa-f0-9]{12})', response)
            if match:
                return match.group(1)
        return None

    def get_firmware_version(self):
        """获取固件版本"""
        response = self.send_command(self.commands['firmware'])
        print(f"[DEBUG] 固件版本查询响应: {response}")  # 调试信息

        if response:
            # 解析固件版本，支持多种格式
            # 格式1: "+VER:V1.0.0" (带V前缀)
            # 格式2: "+VER:1025896" (纯数字)
            # 格式3: "+VER:012230" (数字，可能带前导0)
            match = re.search(r'\+VER:(.+)', response)
            if match:
                version = match.group(1).strip()
                # 移除可能的V前缀
                if version.startswith('V') or version.startswith('v'):
                    version = version[1:]
                print(f"[DEBUG] 解析到的版本号: {version}")  # 调试信息
                return version

            # 如果没有找到+VER:格式，尝试查找其他可能的响应格式
            # 有些设备可能直接返回版本号
            lines = response.split('\n')
            for line in lines:
                line = line.strip()
                if line and 'OK' not in line and 'ERROR' not in line:
                    # 检查是否是版本号格式（数字、点号、字母的组合）
                    if re.match(r'^[Vv]?[\d\.]+[\w]*$', line):
                        version = line
                        if version.startswith('V') or version.startswith('v'):
                            version = version[1:]
                        print(f"[DEBUG] 从响应行解析到版本号: {version}")  # 调试信息
                        return version

        print(f"[DEBUG] 无法解析固件版本，原始响应: {response}")  # 调试信息
        return None

    def get_gyro_calibration(self):
        """获取陀螺仪校准值"""
        gyro_data = {}

        # 获取X轴
        response = self.send_command(self.commands['gyro_x'])
        if response:
            match = re.search(r'\+GYRO_X:(-?\d+\.?\d*)', response)
            if match:
                gyro_data['x'] = float(match.group(1))

        # 获取Y轴
        response = self.send_command(self.commands['gyro_y'])
        if response:
            match = re.search(r'\+GYRO_Y:(-?\d+\.?\d*)', response)
            if match:
                gyro_data['y'] = float(match.group(1))

        # 获取Z轴
        response = self.send_command(self.commands['gyro_z'])
        if response:
            match = re.search(r'\+GYRO_Z:(-?\d+\.?\d*)', response)
            if match:
                gyro_data['z'] = float(match.group(1))

        return gyro_data if gyro_data else None

    def test_microphone(self):
        """测试麦克风"""
        response = self.send_command(self.commands['mic_test'])
        if response:
            # 解析麦克风测试结果，假设响应格式为 "+MIC_TEST:PASS" 或 "+MIC_TEST:FAIL"
            if '+MIC_TEST:PASS' in response:
                return 'PASS'
            elif '+MIC_TEST:FAIL' in response:
                return 'FAIL'
        return None

    def get_current_values(self):
        """获取电流值"""
        current_data = {}

        # 获取充电电流
        response = self.send_command(self.commands['current_charge'])
        if response:
            match = re.search(r'\+CURRENT_CHARGE:(\d+\.?\d*)', response)
            if match:
                current_data['charge'] = float(match.group(1))

        # 获取低功耗电流
        response = self.send_command(self.commands['current_sleep'])
        if response:
            match = re.search(r'\+CURRENT_SLEEP:(\d+\.?\d*)', response)
            if match:
                current_data['sleep'] = float(match.group(1))

        # 获取工作电流
        response = self.send_command(self.commands['current_work'])
        if response:
            match = re.search(r'\+CURRENT_WORK:(\d+\.?\d*)', response)
            if match:
                current_data['work'] = float(match.group(1))

        return current_data if current_data else None

    def test_rgb_led(self):
        """测试RGB LED - 支持多种测试方式"""
        print(f"[DEBUG] 开始RGB LED测试")

        # 优先尝试简单的自测试方式
        rgb_results = self._test_rgb_simple()
        if rgb_results:
            print(f"[DEBUG] RGB简单测试成功")
            return rgb_results

        # 如果简单测试失败，尝试复杂的逐个控制测试
        print(f"[DEBUG] RGB简单测试失败，尝试复杂测试")
        return self._test_rgb_complex()

    def _test_rgb_simple(self):
        """简单RGB测试 - 只查询状态或使用自测试指令"""
        rgb_results = {}

        # 方案1: 尝试RGB自测试指令
        print(f"[DEBUG] 尝试RGB自测试指令: AT+RGB_TEST")
        response = self.send_command(self.commands['rgb_test'])
        if response:
            print(f"[DEBUG] RGB自测试响应: {response}")
            if '+RGB_TEST:PASS' in response or 'RGB_TEST:OK' in response:
                return {'red': True, 'green': True, 'blue': True}
            elif '+RGB_TEST:FAIL' in response:
                return {'red': False, 'green': False, 'blue': False}

        # 方案2: 尝试直接查询RGB状态
        print(f"[DEBUG] 尝试RGB状态查询: AT+RGB_STATUS?")
        response = self.send_command(self.commands['rgb_status'])
        if response:
            print(f"[DEBUG] RGB状态响应: {response}")

            # 解析不同可能的响应格式
            if 'RED=1' in response or 'RED_OK' in response:
                rgb_results['red'] = True
            elif 'RED=0' in response or 'RED_FAIL' in response:
                rgb_results['red'] = False

            if 'GREEN=1' in response or 'GREEN_OK' in response:
                rgb_results['green'] = True
            elif 'GREEN=0' in response or 'GREEN_FAIL' in response:
                rgb_results['green'] = False

            if 'BLUE=1' in response or 'BLUE_OK' in response:
                rgb_results['blue'] = True
            elif 'BLUE=0' in response or 'BLUE_FAIL' in response:
                rgb_results['blue'] = False

            # 如果解析出了有效结果，返回
            if len(rgb_results) == 3:
                return rgb_results

            # 如果响应包含ALL_OK等总体状态
            if 'ALL_OK' in response or 'RGB_OK' in response:
                return {'red': True, 'green': True, 'blue': True}
            elif 'ALL_FAIL' in response or 'RGB_FAIL' in response:
                return {'red': False, 'green': False, 'blue': False}

        # 简单测试都失败了，返回None让复杂测试接管
        return None

    def _test_rgb_complex(self):
        """复杂RGB测试 - 逐个控制红绿蓝灯"""
        print(f"[DEBUG] 开始复杂RGB测试")
        rgb_results = {}

        # 测试红灯
        print(f"[DEBUG] 测试红灯")
        self.send_command(self.commands['rgb_red_on'], wait_response=False)
        time.sleep(0.2)

        response = self.send_command(self.commands['rgb_status'])
        if response and '+RGB_STATUS:RED=1' in response:
            rgb_results['red'] = True
        else:
            rgb_results['red'] = False

        self.send_command(self.commands['rgb_red_off'], wait_response=False)
        time.sleep(0.1)

        # 测试绿灯
        print(f"[DEBUG] 测试绿灯")
        self.send_command(self.commands['rgb_green_on'], wait_response=False)
        time.sleep(0.2)

        response = self.send_command(self.commands['rgb_status'])
        if response and '+RGB_STATUS:GREEN=1' in response:
            rgb_results['green'] = True
        else:
            rgb_results['green'] = False

        self.send_command(self.commands['rgb_green_off'], wait_response=False)
        time.sleep(0.1)

        # 测试蓝灯
        print(f"[DEBUG] 测试蓝灯")
        self.send_command(self.commands['rgb_blue_on'], wait_response=False)
        time.sleep(0.2)

        response = self.send_command(self.commands['rgb_status'])
        if response and '+RGB_STATUS:BLUE=1' in response:
            rgb_results['blue'] = True
        else:
            rgb_results['blue'] = False

        self.send_command(self.commands['rgb_blue_off'], wait_response=False)

        return rgb_results

    def send_custom_command(self, command):
        """发送自定义AT指令"""
        return self.send_command(command)

    def test_device_connectivity(self):
        """测试设备连通性 - 发送基本AT指令确认设备响应"""
        print(f"[DEBUG] 开始设备连通性测试...")
        response = self.send_command(self.commands['test'])

        if response:
            # 检查是否收到OK响应
            if 'OK' in response:
                print(f"[DEBUG] 设备连通性测试通过，收到OK响应")
                return True
            else:
                print(f"[DEBUG] 设备连通性测试异常，响应内容: {response}")
                return False
        else:
            print(f"[DEBUG] 设备连通性测试失败，无响应")
            return False

    def is_connected_status(self):
        """检查连接状态"""
        return self.is_connected and self.serial_port and self.serial_port.is_open