from PyQt5.QtCore import QObject, pyqtSignal, QTimer, QThread, Qt
from PyQt5.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton, QHBoxLayout
from PyQt5.QtGui import QFont
import time
import sys
import threading
import requests
import json
import math
import os
import shutil
import csv
import pyloudnorm as pyln
import soundfile as sf
from pathlib import Path
# 已不再使用 mes_manager 和 tokens_manager，改用 Server 直接调用

from serial_comm import SerialCommunicator
from config_manager import config_manager
from log_manager import log_manager
from logger_config import setup_logger

# 创建模块日志记录器
logger = setup_logger(__name__)


def _get_app_dir():
    """获取应用程序所在目录（兼容PyInstaller打包和开发环境）"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    else:
        return Path(__file__).parent

# BLU2电流测量设备（可选依赖）
try:
    from blu2_api import BLUHandler
    BLU_AVAILABLE = True
except ImportError:
    BLU_AVAILABLE = False

class RGBConfirmDialog(QDialog):
    """RGB灯确认对话框（超时自动判定为异常）"""

    def __init__(self, timeout_seconds, parent=None, prompt_text=None):
        super().__init__(parent)
        self.timeout_seconds = timeout_seconds
        self.user_result = False  # False=异常, True=正常
        self.prompt_text = prompt_text or "请断开充电，随后观察设备上的RGB灯"

        self.init_ui()
        self.init_timer()

    def init_ui(self):
        """初始化界面"""
        self.setWindowTitle("RGB灯测试确认")
        self.setModal(True)
        self.setFixedSize(400, 180)

        layout = QVBoxLayout()

        # 提示文本
        title_label = QLabel(self.prompt_text)
        title_label.setAlignment(Qt.AlignCenter)
        title_font = QFont()
        title_font.setPointSize(14)
        title_font.setBold(True)
        title_label.setFont(title_font)
        layout.addWidget(title_label)

        layout.addSpacing(10)

        # 询问文本
        question_label = QLabel(f"RGB灯是否正常显示？（超时时间: {self.timeout_seconds}秒）")
        question_label.setAlignment(Qt.AlignCenter)
        question_font = QFont()
        question_font.setPointSize(12)
        question_label.setFont(question_font)
        layout.addWidget(question_label)

        layout.addSpacing(20)

        # 按钮
        button_layout = QHBoxLayout()

        self.btn_normal = QPushButton("正常")
        self.btn_normal.setFixedSize(120, 45)
        self.btn_normal.clicked.connect(self.on_normal_clicked)

        self.btn_abnormal = QPushButton("异常")
        self.btn_abnormal.setFixedSize(120, 45)
        self.btn_abnormal.clicked.connect(self.on_abnormal_clicked)

        # 按钮初始禁用，等待检测到断开充电后启用
        self.btn_normal.setEnabled(False)
        self.btn_abnormal.setEnabled(False)
        self._apply_button_styles()

        button_layout.addStretch()
        button_layout.addWidget(self.btn_normal)
        button_layout.addSpacing(20)
        button_layout.addWidget(self.btn_abnormal)
        button_layout.addStretch()

        layout.addLayout(button_layout)
        layout.addSpacing(10)

        self.setLayout(layout)

    def init_timer(self):
        """初始化超时定时器"""
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.on_timeout)
        self.timer.setSingleShot(True)  # 单次触发
        self.timer.start(self.timeout_seconds * 1000)  # 转换为毫秒

    def on_timeout(self):
        """超时处理：自动判定为异常"""
        self.user_result = False
        self.reject()  # 关闭对话框

    def on_normal_clicked(self):
        """点击"正常"按钮"""
        self.timer.stop()
        self.user_result = True
        self.accept()

    def on_abnormal_clicked(self):
        """点击"异常"按钮"""
        self.timer.stop()
        self.user_result = False
        self.reject()

    def _apply_button_styles(self):
        """根据按钮启用/禁用状态应用对应样式"""
        if self.btn_normal.isEnabled():
            self.btn_normal.setStyleSheet("""
                QPushButton {
                    background-color: #4CAF50;
                    color: white;
                    font-size: 16px;
                    font-weight: bold;
                    border-radius: 5px;
                }
                QPushButton:hover {
                    background-color: #45a049;
                }
            """)
            self.btn_abnormal.setStyleSheet("""
                QPushButton {
                    background-color: #F44336;
                    color: white;
                    font-size: 16px;
                    font-weight: bold;
                    border-radius: 5px;
                }
                QPushButton:hover {
                    background-color: #da190b;
                }
            """)
        else:
            disabled_style = """
                QPushButton {
                    background-color: #BDBDBD;
                    color: #757575;
                    font-size: 16px;
                    font-weight: bold;
                    border-radius: 5px;
                }
            """
            self.btn_normal.setStyleSheet(disabled_style)
            self.btn_abnormal.setStyleSheet(disabled_style)

    def enable_buttons(self):
        """检测到断开充电后启用按钮"""
        self.btn_normal.setEnabled(True)
        self.btn_abnormal.setEnabled(True)
        self._apply_button_styles()

    def get_result(self):
        """获取用户选择结果"""
        return self.user_result


class SelfCheckLogic(QObject):
    """自检业务逻辑类"""

    # 连接状态信号
    connection_changed = pyqtSignal(bool)
    log_message = pyqtSignal(str)
    progress_changed = pyqtSignal(int)

    # 检测结果信号
    mac_checked = pyqtSignal(str, bool)
    firmware_checked = pyqtSignal(str, bool)
    gyro_checked = pyqtSignal(dict, bool)
    mic_checked = pyqtSignal(str, bool)
    current_checked = pyqtSignal(dict, bool)
    rgb_checked = pyqtSignal(dict, bool)
    temperature_checked = pyqtSignal(float, bool)      # (温度值, 是否通过)
    battery_checked = pyqtSignal(int, bool)             # (电量%, 是否通过)
    rssi_checked = pyqtSignal(int, bool)                # (RSSI值, 是否通过)

    # 服务器验证信号
    mac_server_verified = pyqtSignal(bool, str)

    # 总体测试结果信号 (PASS/FAIL, 是否通过)
    overall_test_completed = pyqtSignal(str, bool)

    # 保存完整测试日志信号 (日志内容, 文件路径, 测试结果)
    save_complete_log = pyqtSignal(str, str, str)

    #串口丢失信号
    connection_lost_critical = pyqtSignal(str)

    # RGB确认对话框信号 (超时时间, 提示文本)
    request_rgb_confirmation = pyqtSignal(int, str)

    # RGB充电断开信号（通知controller启用弹框按钮）
    rgb_charge_disconnected = pyqtSignal()

    # 工作电流提示弹窗信号（场景C：仅工作电流，不开RGB）
    request_work_current_prompt = pyqtSignal()   # 请求显示工作电流提示弹窗
    work_current_prompt_closed = pyqtSignal()    # 请求关闭工作电流提示弹窗

    # MIC测试断开充电提示弹窗信号（RGB和工作电流都未启用时）
    request_mic_charger_prompt = pyqtSignal()    # 请求显示MIC测试断开充电提示弹窗

    # 电量归零断开充电提示弹窗信号（仅电量归零启用、RGB未启用时）
    request_battery_reset_prompt = pyqtSignal()  # 请求显示电量归零断开充电提示弹窗
    battery_reset_prompt_closed = pyqtSignal()   # 请求关闭电量归零断开充电提示弹窗

    # 低电量提示弹窗信号（电量低于阈值但获取成功，不影响总体判定，仅提示用户充电）
    request_battery_low_prompt = pyqtSignal(int)  # 参数为电量百分比

    def __init__(self, server=None):
        super().__init__()
        self.serial_comm = SerialCommunicator()
        self.setup_serial_connections()
        self.server = server  # Server实例（MES系统）

        # 检测状态
        self.checking = False
        self.check_thread = None
        self.collar_mac = None  # 串口上报的项圈MAC（如 "317D101671A8"）

        # 当前测试结果和测试计数
        self.current_test_results = {}
        self.current_test_count = 0

        # 测试时间记录
        self.test_start_time = None
        self.test_times = {}  # 存储每个测试项的耗时
        self.detailed_times = {}  # 存储详细的时间分解

        # MES上传保护锁 - 防止F12中断时导致乱码
        self.mes_uploading = False
        self.mes_upload_lock = threading.Lock()

        # RGB确认对话框相关
        self.rgb_confirmation_result = False  # RGB确认结果
        self.rgb_confirmation_event = threading.Event()  # 用于线程同步的Event
        self.rgb_dialog_ready = threading.Event()  # 用于等待对话框准备就绪

        # BLU2电流测量设备
        self.blu_handler = None

        # 服务器配置已移除，现在使用 HK MES 系统
        # self.server_config = {
        #     'url': config_manager.get_database_url(),
        #     'timeout': 10,
        #     'headers': {'Content-Type': 'application/json'}
        # }

        # 检测项目列表 - 动态根据配置生成
        self.check_items = []
        self._update_check_items()

    def _update_check_items(self):
        """根据配置更新检测项目列表（按产测方案文档顺序）"""
        verify_config = config_manager.get_test_item_verify_config()

        # 按产测方案文档顺序构建检测项列表
        check_items = []
        if verify_config.get('bind', False):           check_items.append(("绑定", self._check_bind_internal))                # 获取MAC后第一个操作
        if verify_config.get('battery_reset', False) and not verify_config.get('rgb', False):
            check_items.append(("电量归零", self._check_battery_reset_internal))    # 仅RGB未开启时独立执行；RGB开启时合并到RGB流程中
        if verify_config.get('fw_version', False):     check_items.append(("固件版本", self._check_firmware_internal))           # 版本校验前置，避免后续测试因固件异常误报
        if verify_config.get('gyro', False):           check_items.append(("陀螺仪校准", self._check_gyro_internal))
        if verify_config.get('charge_current', False): check_items.append(("充电电流", self._check_charge_current_internal))   # 占位
        if verify_config.get('temperature', False):    check_items.append(("温度", self._check_temperature_internal))
        if verify_config.get('rgb', False):            check_items.append(("RGB灯", self._check_rgb_internal))
        if verify_config.get('work_current', False):   check_items.append(("工作电流", self._check_work_current_internal))
        if verify_config.get('voice', False):          check_items.append(("MIC测试", self._check_mic_internal))               # 占位
        if verify_config.get('audio_loudness', False): check_items.append(("音频响度", self._check_audio_loudness_internal))   # 占位
        if verify_config.get('rssi', False):            check_items.append(("RSSI测试", self._check_rssi_internal))
        if verify_config.get('battery_level', False):  check_items.append(("电量测试", self._check_battery_level_internal))
        if verify_config.get('unbind', False):          check_items.append(("解绑", self._check_unbind_internal))
        if verify_config.get('mac_address', False):    check_items.append(("MAC录入", self._check_mac_internal))

        self.check_items = check_items

        enabled_items = [name for name, func in check_items]
        log_manager.write_run_log(f"已启用的测试项目: {', '.join(enabled_items)}", 'INFO')
    def setup_serial_connections(self):
        """设置串口连接信号"""
        self.serial_comm.connection_lost.connect(self.on_connection_lost)

    def connect_serial(self, port, baudrate):
        """连接串口"""
        success = self.serial_comm.connect(port, baudrate)
        if success:
            message = f"串口连接成功: {port}@{baudrate}"
            self.log_message.emit(message)
            log_manager.write_run_log(message, 'INFO')
            self.connection_changed.emit(True)
        else:
            message = f"串口连接失败: {port}@{baudrate}"
            self.log_message.emit(message)
            log_manager.write_run_log(message, 'ERROR')
            self.connection_changed.emit(False)
        return success

    def disconnect_serial(self):
        """断开串口"""
        self.serial_comm.disconnect()
        message = "串口已断开"
        self.log_message.emit(message)
        log_manager.write_run_log(message, 'INFO')
        self.connection_changed.emit(False)

    def is_connected(self):
        """检查连接状态"""
        return self.serial_comm.is_connected_status()

    def check_device_connectivity(self):
        """快速检查设备连通性"""
        if not self.is_connected():
            return False
        if not self.collar_mac:
            self.log_message.emit("基站与项圈未连接，尚未收到项圈MAC！")
            return False
        return True

        #self.log_message.emit("正在测试设备连通性...")
        # device_online = self.serial_comm.test_device_connectivity()
        #
        # if device_online:
        #     self.log_message.emit("设备连通性正常")
        # else:
        #     self.log_message.emit("设备连通性测试失败，设备未响应指令")
        #
        # return device_online

    def on_connection_lost(self):
        """连接丢失处理"""
        error_message = "串口连接已断开，无法继续工作！"
        self.log_message.emit("串口连接丢失")
        log_manager.write_run_log("串口连接丢失，程序即将退出", 'CRITICAL')
        self.connection_changed.emit(False)
        if self.checking:
            self.stop_check()

        self.connection_lost_critical.emit(error_message)

    def start_all_check(self):
        """开始全部自检"""
        if not self.is_connected():
            self.log_message.emit("串口未连接，无法开始检测")
            return

        if self.checking:
            self.log_message.emit("检测正在进行中")
            return

        self.checking = True
        self.progress_changed.emit(0)

        # 更新检测项目列表（防止配置文件被修改）
        self._update_check_items()

        # 在新线程中执行检测
        self.check_thread = threading.Thread(target=self._run_all_checks)
        self.check_thread.daemon = True
        self.check_thread.start()

    def stop_check(self):
        """停止检测"""
        self.checking = False
        # 强制停止音频采集（如果正在进行）
        try:
            if self.serial_comm:
                self.serial_comm._send_audio_stop_command()
        except Exception:
            pass
        self.log_message.emit("检测已停止")
        self.progress_changed.emit(0)

    def _run_all_checks(self):
        """执行所有检测项目"""
        # 重置测试结果和计数
        self.current_test_results = {
            'battery_level': 0,
            'battery_charging': 0,
            'battery_level_success': False,
            'battery_reset_success': False,
            'battery_low_warning': False,   # 低电量警告（不参与FAIL判定，仅弹窗提示）
            'battery_query_failed': False,  # 电量获取失败标记（获取失败时仍影响总体判定）
            'rssi_value': -127,
            'rssi_connected': False,
            'rssi_success': False,
            'charge_current_success': False,  # 默认不通过，未测试=不合格
            'work_current_success': False,    # 默认不通过，未测试=不合格
            'audio_loudness_success': False,  # 默认不通过，未测试=不合格
            'mic_success': False,             # 默认不通过，未测试=不合格
            'unbind_success': False,          # 默认不通过，未测试=不合格
            'bind_success': False,            # 默认不通过，未测试=不合格
            'mac_insert_success': False,      # MAC写入数据库结果，默认失败
        }
        self.current_test_count = 0

        # 记录测试开始时间
        self.test_start_time = time.time()
        self.test_times = {}
        self.detailed_times = {}
        # 记录指令响应开始时间
        self.at_command_start_time = time.time()

        # 启动串口监听
        self.serial_comm.start_listening()

        try:
            self._run_all_checks_inner()
        finally:
            # 无论 _run_all_checks_inner 如何退出（正常完成或提前return），
            # 只要测试仍在进行中，都必须生成测试总结和发出总体结果信号
            if self.checking:
                self.log_message.emit("=" * 62)
                try:
                    self._finalize_test_results()
                    log_manager.write_run_log("全部检测完成", 'INFO')
                except Exception as e:
                    # 即使 _finalize_test_results 崩溃，也必须发出总体结果信号
                    # 否则UI会卡住不动
                    log_manager.write_run_log(f"_finalize_test_results异常: {str(e)}", 'ERROR')
                    self.log_message.emit(f"测试结果处理异常: {str(e)}")
                    self.overall_test_completed.emit("FAIL", False)
                finally:
                    self.checking = False
            # BLU2收尾处理
            if self.blu_handler:
                try:
                    if config_manager.is_pcba():
                        # PCBA模式：恢复5V输出，保持设备活跃（下一个模块继续使用）
                        self.blu_handler.set_voltage(5000)
                        log_manager.write_run_log("BLU2恢复5V输出，等待下一模块", 'INFO')
                    else:
                        # 成品模式：关闭并释放
                        self.blu_handler.turn_off_power()
                        self.blu_handler = None
                except:
                    pass
            # 恢复连接状态上报，确保下一轮测试能检测到新项圈
            try:
                self.serial_comm.start_connection_report()
            except Exception:
                pass
            # 停止串口监听
            self.serial_comm.stop_listening()

    def _run_all_checks_inner(self):
        """执行所有检测项目的内部实现"""
        message = f"开始产测 - 批次: {config_manager.get_batch_name()}"
        #self.log_message.emit(message)
        log_manager.write_run_log(message, 'INFO')

        # 获取设备响应超时时间
        timeout_seconds = config_manager.get_device_response_timeout()
        #self.log_message.emit(f"正在等待设备响应进入产测模式成功指令，超时时间: {timeout_seconds} 秒...")
        log_manager.write_run_log(f"正在等待获取项圈设备MAC地址，超时时间: {timeout_seconds}秒", 'INFO')

        # 确保连接状态上报已开启，以便检测新项圈
        # （上一轮测试可能因异常在RSSI测试前结束，导致上报仍处于关闭状态）
        self.serial_comm.start_connection_report()

        # 通过串口等待基站上报项圈配对连接帧（0x1005 或 0x2000），作为设备在线判断
        start_time = time.time()
        device_online = False

        collar_mac = self.serial_comm.wait_for_collar_connection(
            timeout=timeout_seconds,
            stop_check=lambda: self.checking,
        )

        if not self.checking:
            return

        if collar_mac:
            device_online = True
            at_response_time = round(time.time() - self.at_command_start_time, 2)
            self.test_times["指令响应"] = at_response_time
            # 串口收到项圈配对MAC（小端字节序，无需翻转）
            self.collar_mac = collar_mac
            # 同步MAC到serial_comm，使后续透传指令使用实际MAC而非广播地址
            self.serial_comm.collar_mac = collar_mac
            display_mac = "".join(f"{b:02X}" for b in reversed(bytes.fromhex(collar_mac)))
            log_manager.write_run_log(
                f"串口收到项圈配对MAC（小端）：{self.collar_mac}，显示MAC（大端）：{display_mac}", 'INFO'
            )

        if not device_online:
            product_fail_message_style = f'<span style="color: red; font-size: 14pt; font-weight: bold;">基站与项圈配对失败，请检查基站与项圈的触点是否连接成功！</span>'
            self.log_message.emit(product_fail_message_style)
            self.checking = False
            self.overall_test_completed.emit("FAIL", False)
            return
        self.log_message.emit("=" * 62)
        self.log_message.emit("开始正式检测...")

        # 连接后初始化：回复时间同步 + 停止连接状态上报
        self.log_message.emit("0. 获取项圈MAC地址")
        init_success = self.serial_comm.handle_post_connection_init(timeout=5)
        mac_prefix_pass = True  # MAC前缀校验结果
        if init_success:
            if self.collar_mac:
                display_mac = "".join(f"{b:02X}" for b in reversed(bytes.fromhex(self.collar_mac)))
            else:
                display_mac = "N/A"
            self.log_message.emit(f"    Receive MAC: {display_mac}")

            # MAC前缀校验（获取到MAC后立即校验）
            target_mac_prefix_config = config_manager.get_mac_fix()
            if target_mac_prefix_config:
                mac_without_separator = display_mac.replace(":", "").replace("-", "").upper()
                actual_prefix = mac_without_separator[:6]
                target_prefixes = target_mac_prefix_config.split()
                normalized_target_prefixes = [
                    prefix.replace(":", "").replace("-", "").upper()[:6]
                    for prefix in target_prefixes
                ]
                if actual_prefix in normalized_target_prefixes:
                    self.log_message.emit(f"    Verify Info: MAC前缀校验通过 ({actual_prefix})")
                else:
                    mac_prefix_pass = False
                    self.log_message.emit(f"    Verify Info: MAC前缀校验失败 (当前:{actual_prefix}, 目标:{', '.join(normalized_target_prefixes)})")
            else:
                self.log_message.emit(f"    Verify Info: MAC前缀校验跳过（未配置目标前缀）")

            # MAC地址查重（仅在前缀校验通过、启用了MAC地址验证且非返工模式时执行，合并到第0项输出）
            mac_duplicate_pass = True
            # 无论查重结果如何，只要获取到MAC地址就先保存
            self.current_test_results['mac'] = display_mac
            if mac_prefix_pass and not config_manager.is_rework():
                verify_config = config_manager.get_test_item_verify_config()
                if verify_config.get('mac_address', False):
                    try:
                        mac_available = self._check_mac_duplicate_early(display_mac)
                        if not mac_available:
                            mac_duplicate_pass = False
                            self.log_message.emit(f"    Verify Info: MAC地址查重已存在 ({display_mac})")
                        else:
                            self.log_message.emit(f"    Verify Info: MAC地址查重通过 ({display_mac})")
                            self.current_test_results['mac_server_verified'] = True
                    except Exception as e:
                        mac_duplicate_pass = False
                        self.log_message.emit(f"    Verify Info: MAC地址查重异常: {str(e)}")

            # 记录获取项圈MAC耗时（从test_start_time到现在）
            time.sleep(1.5)
            init_elapsed = round(time.time() - self.test_start_time, 2)
            self.test_times["获取项圈MAC"] = init_elapsed
            self.log_message.emit(f"    Test Time: {init_elapsed}秒")
            if mac_prefix_pass and mac_duplicate_pass:
                self.log_message.emit("Test Result: PASS")
            else:
                self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")
        else:
            self.log_message.emit(f"    Receive MAC: {self.collar_mac}")

            # 初始化失败时只要有MAC就先保存（供CSV记录）
            if display_mac:
                self.current_test_results['mac'] = display_mac

            # MAC前缀校验（即使init失败也要检查，以便显示具体失败原因）
            target_mac_prefix_config = config_manager.get_mac_fix()
            if target_mac_prefix_config and self.collar_mac:
                mac_without_separator = self.collar_mac.replace(":", "").replace("-", "").upper()
                actual_prefix = mac_without_separator[:6]
                target_prefixes = target_mac_prefix_config.split()
                normalized_target_prefixes = [
                    prefix.replace(":", "").replace("-", "").upper()[:6]
                    for prefix in target_prefixes
                ]
                if actual_prefix in normalized_target_prefixes:
                    self.log_message.emit(f"    Verify Info: MAC前缀校验通过 ({actual_prefix})")
                else:
                    mac_prefix_pass = False
                    self.log_message.emit(f"    Verify Info: MAC前缀校验失败 (当前:{actual_prefix}, 目标:{', '.join(normalized_target_prefixes)})")
            else:
                self.log_message.emit(f"    Verify Info: 连接初始化失败，无法完成MAC前缀校验")

            # 记录获取项圈MAC耗时（从test_start_time到现在）

            init_elapsed = round(time.time() - self.test_start_time, 2)
            self.test_times["获取项圈MAC"] = init_elapsed
            self.log_message.emit(f"    Test Time: {init_elapsed}秒")
            self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")

        # 如果MAC前缀校验或MAC查重失败，直接中断后续测试
        if not mac_prefix_pass or not mac_duplicate_pass:
            init_success = False
            self.current_test_results['init_success'] = False
            self.current_test_results['mac_prefix_pass'] = mac_prefix_pass  # 保存前缀校验的实际结果
            return
        self.current_test_results['mac_prefix_pass'] = True
        self.current_test_results['init_success'] = init_success

        # 确保所有模式下 MAC 地址都写入 current_test_results（供 CSV 记录）
        # 返工模式跳过了查重分支，需要在此处兜底写入
        if not self.current_test_results.get('mac') and display_mac:
            self.current_test_results['mac'] = display_mac

        # MAC地址验证未启用时，补写 mac 供 CSV 记录和本地查重使用
        verify_config = config_manager.get_test_item_verify_config()
        if not verify_config.get('mac_address', False):
            self.current_test_results['mac_server_verified'] = True
            if self.collar_mac:
                display_mac = "".join(f"{b:02X}" for b in reversed(bytes.fromhex(self.collar_mac)))
                self.current_test_results['mac'] = display_mac

        # 统一检查collar_mac是否已获取
        if not self.collar_mac:
            self.log_message.emit("错误：项圈MAC地址未获取，无法继续测试")
            return

        # 如果任一电流测试已启用且BLU未初始化，初始化BLU设备
        verify_config = config_manager.get_test_item_verify_config()
        if verify_config.get('charge_current', False) or verify_config.get('work_current', False):
            if not self.blu_handler:
                self._init_blu_device()

        total_items = len(self.check_items)

        # 测试开始前清空串口缓冲区和响应队列，排除MAC检测期间积累的旧帧干扰
        time.sleep(0.1)  # 短暂等待后台线程完成当前帧读取
        if self.serial_comm and self.serial_comm.serial_port and self.serial_comm.serial_port.is_open:
            self.serial_comm.serial_port.reset_input_buffer()
        self.serial_comm._clear_response_queue()

        for i, (name, check_func) in enumerate(self.check_items):
            if not self.checking:
                break

            # 更新测试序号
            self.current_test_count = i + 1
            self.log_message.emit("=" * 62)
            self.log_message.emit(f"{self.current_test_count}. {name}检测")
            log_manager.write_run_log(f"{self.current_test_count}. {name}检测", 'INFO')

            try:
                check_func()
            except Exception as e:
                error_message = f"   {name}检测异常: {str(e)}"
                self.log_message.emit(error_message)
                log_manager.write_run_log(error_message, 'ERROR')

            # 更新进度
            progress = int((i + 1) * 100 / total_items)
            self.progress_changed.emit(progress)

            # 快速失败：任何测试项FAIL后立即停止后续测试
            passed, _ = self._get_test_item_result(name)
            if not passed:
                # 电量低不触发快速失败（低电量只需提示充电，不影响后续测试）
                # 仅当电量获取失败（硬件问题）时才触发快速失败
                if (name == "电量测试"
                        and self.current_test_results.get('battery_low_warning', False)
                        and not self.current_test_results.get('battery_query_failed', False)):
                    continue  # 低电量，跳过快速失败，继续后续测试
                fail_msg = f"   【快速失败】{name}检测未通过，停止后续测试"
                self.log_message.emit(fail_msg)
                log_manager.write_run_log(fail_msg, 'WARNING')
                break

        # 注意：测试总结和结果信号发送已移至 _run_all_checks() 的 finally 块中
        # 确保无论 _run_all_checks_inner 如何退出都能执行

    def _finalize_test_results(self):
        """完成测试并写入日志"""
        # 记录数据处理开始时间
        data_processing_start_time = time.time()

        # 计算总测试时间（壁钟时间，从点击开始测试到测试结束的完整耗时）
        total_test_time = round(time.time() - self.test_start_time, 2)

        # 将总测试时间添加到测试结果中（用于CSV记录）
        self.current_test_results['test_duration'] = total_test_time

        # 判断检测项是否通过
        detection_passed = self._evaluate_test_results_silent()

        # 生成完整的测试日志内容（只包含测试项信息）
        test_items_result_type = 'PASS' if detection_passed else 'FAIL'
        complete_log_content = self._generate_complete_test_log(test_items_result_type, total_test_time)

        # 生成LOG文件路径信息（用于传给controller保存）
        mac_address = self.current_test_results.get('mac', '')

        # 上传测试结果到MES系统（使用完整日志内容）
        upload_mes_result = self._upload_test_result_to_mes(test_items_result_type, complete_log_content)

        # 正常生产模式下，总体结果需要考虑MES上传状态
        if config_manager.is_rework():
            # 返工模式：只看检测结果
            final_result = detection_passed
            result_type = 'PASS' if detection_passed else 'FAIL'
        else:
            # 正常生产模式：检测结果 AND MES上传都要成功
            final_result = detection_passed and upload_mes_result
            result_type = 'PASS' if final_result else 'FAIL'

            # 如果检测通过但上传失败，需要特殊提示
            if detection_passed and not upload_mes_result:
                self.log_message.emit("注意：检测项目全部通过，但MES上传失败")
                log_manager.write_run_log("检测通过但MES上传失败，总体结果FAIL", 'WARNING')

        # 生成LOG文件路径（使用最终的result_type）
        log_file_path = self._generate_log_file_path(mac_address, result_type)

        # 发送保存完整日志的信号给controller
        self.save_complete_log.emit(complete_log_content, log_file_path, result_type)

        # 写入CSV日志
        csv_save_success = False
        try:
            log_manager.write_test_result_csv(self.current_test_results, result_type)
            message = f"测试结果已保存到CSV: {result_type}"
            #self.log_message.emit(message)
            log_manager.write_run_log(message, 'INFO')
            csv_save_success = True
        except Exception as e:
            error_message = f"保存CSV日志失败: {str(e)}"
            self.log_message.emit(error_message)
            log_manager.write_run_log(error_message, 'ERROR')
            csv_save_success = False

        self.current_test_results['csv_save_success'] = csv_save_success

        # 保存音频采集文件到 VOICE_LOG
        try:
            from pathlib import Path
            from datetime import datetime
            verify_config = config_manager.get_test_item_verify_config()
            voice_enabled = verify_config.get('voice', False)
            audio_loudness_enabled = verify_config.get('audio_loudness', False)
            if voice_enabled or audio_loudness_enabled:
                caiji_wav = _get_app_dir() / 'voice' / 'caiji.wav'
                if caiji_wav.exists():
                    mic_ok = self.current_test_results.get('mic_success', False)
                    loudness_ok = self.current_test_results.get('audio_loudness_success', False)
                    # 只要启用了响度检测，两项都要 PASS 才算 PASS；只启用了MIC则只看MIC
                    if audio_loudness_enabled:
                        audio_pass = mic_ok and loudness_ok
                    else:
                        audio_pass = mic_ok
                    audio_result_folder = 'PASS' if audio_pass else 'FAIL'
                    batch_name = config_manager.get_batch_name()
                    mode_folder = '返工' if config_manager.is_rework() else '正常生产'
                    voice_log_dir = _get_app_dir() / 'LOG' / 'VOICE_LOG' / mode_folder / batch_name / audio_result_folder
                    os.makedirs(voice_log_dir, exist_ok=True)
                    mac_raw = self.current_test_results.get('mac', '')
                    mac_part = mac_raw.replace(':', '').replace('-', '') if mac_raw else 'NO_MAC'
                    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
                    wav_filename = f'{mac_part}_{timestamp}.wav'
                    dest_path = voice_log_dir / wav_filename
                    shutil.copy2(str(caiji_wav), str(dest_path))
                    log_manager.write_run_log(f'音频文件已保存: {dest_path}', 'INFO')
        except Exception as e:
            log_manager.write_run_log(f'保存音频文件失败: {str(e)}', 'ERROR')

        #如果CSV保存失败，修改最终结果为Fail
        if not csv_save_success:
            log_manager.write_run_log("CSV日志保存失败，总体结果改为FAIL", 'ERROR')
            final_result = False
            result_type = 'FAIL'
        # 记录数据处理和日志保存时间
        data_processing_time = round(time.time() - data_processing_start_time, 2)
        self.test_times["数据处理和日志保存"] = data_processing_time


        # 生成格式化的测试结果总结（包含MES上传状态）- 显示到右侧
        self._generate_test_summary(total_test_time, upload_mes_result, final_result)

        # 发送总体测试结果信号
        self.overall_test_completed.emit(result_type, final_result)

        # 低电量弹窗提示（不影响总体判定，仅提示用户充电）
        if self.current_test_results.get('battery_low_warning', False):
            battery_level = self.current_test_results.get('battery_level', 0)
            self.request_battery_low_prompt.emit(battery_level)

    def _upload_test_result_to_mes(self, result_type, complete_log_content):
        """上传测试结果到MES系统（使用完整日志内容）"""
        try:
            # 如果是返工模式，跳过MES上传
            if config_manager.is_rework():
                #self.log_message.emit("返工模式，跳过MES结果上传")
                return True

            # 本地数据库模式（110.2）或CSV查重模式（DEFAULT），跳过MES上传
            database_url = config_manager.get_database_url()
            if '110.2' in database_url:
                return True
            if database_url.strip().upper() in ('DEFAULT', 'LOCAL') or database_url.strip() == '':
                return True

            # 正常生产模式，上传到MES系统
            if self.server is None:
                self.log_message.emit("MES系统不可用，无法上传测试结果")
                log_manager.write_run_log("MES系统不可用，上传失败", 'ERROR')
                return False

            # 获取设备MAC地址
            device_mac = self.current_test_results.get('mac', '')
            if not device_mac:
                self.log_message.emit("无设备MAC地址，无法上传测试结果")
                log_manager.write_run_log("无设备MAC地址，上传失败", 'ERROR')
                return False

            # ===== 关键修复：使用锁保护上传过程，防止F12中断 =====
            with self.mes_upload_lock:
                self.mes_uploading = True  # 标记正在上传
                log_manager.write_run_log("开始MES上传，已锁定（防止F12中断）", 'INFO')

                try:
                    # 制作日志内容的副本，避免被外部修改
                    log_content_copy = str(complete_log_content)
                    device_mac_copy = str(device_mac)
                    result_type_copy = str(result_type)

                    # 上传测试结果
                    try:
                        if result_type_copy == "PASS":
                            self.server.upload_mac_log(device_mac_copy, log_content_copy)
                        else:
                            self.server.upload_mac_wrong_log(log_content_copy)
                        success = True
                        message = "上传成功"
                    except Exception as e:
                        success = False
                        message = str(e)

                    if success:
                        self.log_message.emit(f"测试结果上传MES成功: {message}")
                        log_manager.write_run_log(f"设备 {device_mac} 测试结果上传MES成功", 'INFO')
                        return True
                    else:
                        self.log_message.emit(f"测试结果上传MES失败: {message}")
                        log_manager.write_run_log(f"设备 {device_mac} 测试结果上传MES失败: {message}", 'ERROR')
                        return False

                finally:
                    self.mes_uploading = False  # 解除上传标记
                    log_manager.write_run_log("MES上传完成，已解锁", 'INFO')

        except Exception as e:
            self.mes_uploading = False  # 确保异常时也解锁
            error_msg = f"上传测试结果到MES异常: {str(e)}"
            self.log_message.emit(error_msg)
            log_manager.write_run_log(error_msg, 'ERROR')
            return False


    def _generate_test_log_for_mes(self, result_type, total_test_time):
        """生成用于MES上传的测试日志"""
        try:
            log_lines = []

            # 基本信息
            log_lines.append(f"测试时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
            log_lines.append(f"批次号: {config_manager.get_batch_name()}")
            log_lines.append(f"产品型号: {config_manager.get_product_name()}")
            log_lines.append(f"设备MAC: {self.current_test_results.get('mac', 'N/A')}")
            log_lines.append(f"测试结果: {result_type}")
            log_lines.append(f"测试总时间: {total_test_time}秒")
            log_lines.append("")

            # 各项测试结果
            verify_config = config_manager.get_test_item_verify_config()

            if verify_config['mac_address']:
                mac_success = self.current_test_results.get('mac_success', False)
                mac_verified = self.current_test_results.get('mac_server_verified', False)
                mac_overall = mac_success and mac_verified
                log_lines.append(f"MAC地址校验: {'PASS' if mac_overall else 'FAIL'}")

            if verify_config['fw_version']:
                fw_success = self.current_test_results.get('firmware_success', False)
                fw_matched = self.current_test_results.get('firmware_version_matched', False)
                fw_overall = fw_success and fw_matched
                expected_version = config_manager.get_expected_firmware_version()
                actual_version = self.current_test_results.get('firmware_version', 'N/A')
                log_lines.append(f"固件版本检测: {'PASS' if fw_overall else 'FAIL'}")
                log_lines.append(f"  期望版本: {expected_version}")
                log_lines.append(f"  实际版本: {actual_version}")

            if verify_config['gyro']:
                gyro_success = self.current_test_results.get('gyro_success', False)
                log_lines.append(f"陀螺仪校准: {'PASS' if gyro_success else 'FAIL'}")

            if verify_config['voice']:
                mic_success = self.current_test_results.get('mic_success', False)
                log_lines.append(f"麦克风检测: {'PASS' if mic_success else 'FAIL'}")

            if verify_config.get('charge_current', False):
                charge_current_success = self.current_test_results.get('charge_current_success', False)
                log_lines.append(f"充电电流: {'PASS' if charge_current_success else 'FAIL'}")

            if verify_config.get('work_current', False):
                work_current_success = self.current_test_results.get('work_current_success', False)
                log_lines.append(f"工作电流: {'PASS' if work_current_success else 'FAIL'}")

            if verify_config['rgb']:
                rgb_success = self.current_test_results.get('rgb_success', False)
                log_lines.append(f"RGB灯检测: {'PASS' if rgb_success else 'FAIL'}")

            if verify_config.get('bind', False):
                bind_success = self.current_test_results.get('bind_success', False)
                log_lines.append(f"绑定: {'PASS' if bind_success else 'FAIL'}")

            if verify_config.get('unbind', False):
                unbind_success = self.current_test_results.get('unbind_success', False)
                log_lines.append(f"解绑: {'PASS' if unbind_success else 'FAIL'}")

            return '\n'.join(log_lines)

        except Exception as e:
            return f"生成测试日志失败: {str(e)}"

    def _generate_complete_test_log(self, result_type, total_test_time):
        """生成完整的测试日志内容（用于本地保存和MES上传）"""
        try:
            import datetime
            log_lines = []

            # 报告头部
            log_lines.append("=" * 62)
            log_lines.append("ECK-0WAA-CN项圈PCBA&成品测试软件测试报告")
            log_lines.append("=" * 62)
            log_lines.append(f"测试时间: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self.test_start_time))}")
            log_lines.append(f"产品型号: {config_manager.get_product_name()}")
            log_lines.append(f"批次号: {config_manager.get_batch_name()}")
            log_lines.append(f"工作模式: {'返工' if config_manager.is_rework() else '正常生产'}")
            log_lines.append(f"MAC地址: {self.current_test_results.get('mac', '未获取')}")
            log_lines.append(f"测试结果: {result_type}")
            log_lines.append("=" * 62)
            log_lines.append("")

            # 获取详细测试日志（从UI层收集的日志）
            log_lines.append("测试详细日志:")
            # 这里需要获取controller中的测试日志，暂时先用生成的测试结果
            self._add_detailed_test_logs(log_lines)

            log_lines.append("")
            log_lines.append("=" * 62)
            log_lines.append(f"报告生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
            log_lines.append("=" * 62)

            return '\n'.join(log_lines)

        except Exception as e:
            return f"生成完整测试日志失败: {str(e)}"

    def _add_detailed_test_logs(self, log_lines):
        """添加详细测试日志内容（与UI显示保持一致，编号从0开始）"""
        try:
            # 添加测试开始时间
            if self.test_start_time:
                start_time_str = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self.test_start_time))
                log_lines.append(f"开始全部测试 - 批次: {config_manager.get_batch_name()} ({start_time_str})")

            # 添加启用的测试项目信息
            verify_config = config_manager.get_test_item_verify_config()
            enabled_items = []
            if verify_config['mac_address']: enabled_items.append('MAC地址')
            if verify_config['fw_version']: enabled_items.append('固件版本')
            if verify_config['gyro']: enabled_items.append('陀螺仪')
            if verify_config['voice']: enabled_items.append('麦克风')
            if verify_config.get('audio_loudness', False): enabled_items.append('音频响度')
            if verify_config.get('charge_current', False): enabled_items.append('充电电流')
            if verify_config.get('work_current', False):   enabled_items.append('工作电流')
            if verify_config['rgb']: enabled_items.append('RGB灯')
            if verify_config['temperature']: enabled_items.append('充电温度')
            if verify_config.get('battery_level', False): enabled_items.append('电量')
            if verify_config.get('rssi', False): enabled_items.append('RSSI')
            if verify_config.get('battery_reset', False): enabled_items.append('电量归零')
            if verify_config.get('bind', False): enabled_items.append('绑定')
            if verify_config.get('unbind', False): enabled_items.append('解绑')

            current_time_str = time.strftime('%Y-%m-%d %H:%M:%S')
            log_lines.append(f"已启用的测试项目: {', '.join(enabled_items)}")

            # 添加指令响应时间
            at_time = self.test_times.get("指令响应", 0)
            if at_time > 0:
                log_lines.append(f"设备在{at_time}秒后响应成功！")
                log_lines.append(f"开始正式检测...")

            # ---- 第0项：获取项圈MAC地址（固定存在）----
            self._add_mac_test_log(log_lines, current_time_str)

            # ---- 按 check_items 顺序生成各测试项详细日志 ----
            # check_items 顺序：电量归零→陀螺仪校准→固件版本→充电电流→温度→RGB灯→工作电流→MIC测试→音频响度→RSSI测试→电量测试→解绑→MAC录入
            item_index = 1  # 从1开始（0是获取MAC）
            for display_name, _func in self.check_items:
                if display_name == "陀螺仪校准":
                    self._add_gyro_test_log(log_lines, item_index, current_time_str)
                elif display_name == "固件版本":
                    self._add_firmware_test_log(log_lines, item_index, current_time_str)
                elif display_name == "充电电流":
                    self._add_charge_current_test_log(log_lines, item_index, current_time_str)
                elif display_name == "温度":
                    self._add_temperature_test_log(log_lines, item_index, current_time_str)
                elif display_name == "RGB灯":
                    extra = self._add_rgb_test_log(log_lines, item_index, current_time_str)
                    item_index += extra  # 电量归零合并时额外占用了一个序号
                elif display_name == "工作电流":
                    self._add_work_current_test_log(log_lines, item_index, current_time_str)
                elif display_name == "MIC测试":
                    self._add_mic_test_log(log_lines, item_index, current_time_str)
                elif display_name == "音频响度":
                    self._add_audio_loudness_test_log(log_lines, item_index, current_time_str)
                elif display_name == "电量测试":
                    self._add_battery_test_log(log_lines, item_index, current_time_str)
                elif display_name == "RSSI测试":
                    self._add_rssi_test_log(log_lines, item_index, current_time_str)
                elif display_name == "电量归零":
                    self._add_battery_reset_test_log(log_lines, item_index, current_time_str)
                elif display_name == "解绑":
                    self._add_unbind_test_log(log_lines, item_index, current_time_str)
                elif display_name == "绑定":
                    self._add_bind_test_log(log_lines, item_index, current_time_str)
                elif display_name == "MAC录入":
                    self._add_mac_check_test_log(log_lines, item_index, current_time_str)
                item_index += 1

            # 添加测试结果总结
            log_lines.append("")
            log_lines.append(f"测试结果总结：")

            # 重新生成测试结果总结内容
            self._add_test_summary_to_log(log_lines, current_time_str)

        except Exception as e:
            log_lines.append(f"生成详细测试日志失败: {str(e)}")



    def _add_mac_test_log(self, log_lines, current_time):
        """添加第0项：获取项圈MAC地址日志（与UI保持一致）"""
        mac = self.current_test_results.get('mac', '')
        init_success = self.current_test_results.get('init_success', True)
        mac_prefix_pass = self.current_test_results.get('mac_prefix_pass', True)
        mac_server_verified = self.current_test_results.get('mac_server_verified', False)
        test_time = self.test_times.get("获取项圈MAC", "N/A")

        log_lines.append(f"0. 获取项圈MAC地址")
        if mac:
            log_lines.append(f"    Receive MAC: {mac}")
            # 前缀校验信息
            target_prefixes = config_manager.get_mac_fix()
            if target_prefixes:
                actual_prefix = mac[:6] if mac else ''
                if mac_prefix_pass:
                    log_lines.append(f"    Verify Info: MAC前缀校验通过 ({actual_prefix})")
                else:
                    normalized_targets = [p.replace(":", "").replace("-", "").upper()[:6] for p in target_prefixes.split()]
                    log_lines.append(f"    Verify Info: MAC前缀校验失败 (当前:{actual_prefix}, 目标:{', '.join(normalized_targets)})")
            else:
                log_lines.append(f"    Verify Info: MAC前缀校验跳过（未配置目标前缀）")

            # 查重信息（正常生产模式）
            if not config_manager.is_rework():
                if mac_server_verified:
                    log_lines.append(f"    Verify Info: MAC地址查重通过 ({mac})")
                else:
                    log_lines.append(f"    Verify Info: MAC地址查重已存在 ({mac})")
        else:
            log_lines.append(f"    Receive MAC: 未获取")
            log_lines.append(f"    Verify Info: 无法获取MAC地址")

        log_lines.append(f"    Test Time: {test_time}秒")
        result = "PASS" if init_success else "FAIL"
        log_lines.append(f"Test Result: {result}")
        log_lines.append("")

    def _add_firmware_test_log(self, log_lines, test_count, current_time):
        """添加固件版本测试日志"""
        firmware = self.current_test_results.get('firmware', '')
        fw_success = self.current_test_results.get('firmware_success', False)
        fw_matched = self.current_test_results.get('firmware_version_matched', False)
        test_time = self.test_times.get("固件版本检测", "N/A")
        expected_version = config_manager.get_expected_firmware_version()

        log_lines.append(f"{test_count}. 固件版本检测")
        log_lines.append(f"   发送固件版本查询指令...")
        if firmware:
            log_lines.append(f"   Read FW_version: {firmware}")
            if fw_matched:
                log_lines.append(f"   Verify Info: 固件版本一致 (标定版本: {expected_version})")
            else:
                log_lines.append(f"   Verify Info: 固件版本不一致(标定版本: {expected_version})")
        else:
            log_lines.append(f"   Read FW_version: 无响应")
            log_lines.append(f"   Verify Info: 无法获取固件版本")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if fw_success and fw_matched else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_gyro_test_log(self, log_lines, test_count, current_time):
        """添加陀螺仪测试日志 (新版本 - 显示6个参数)"""
        # 获取新格式的数据
        x_accel = self.current_test_results.get('gyro_x_accel', 'N/A')
        x_gyro = self.current_test_results.get('gyro_x_gyro', 'N/A')
        y_accel = self.current_test_results.get('gyro_y_accel', 'N/A')
        y_gyro = self.current_test_results.get('gyro_y_gyro', 'N/A')
        z_accel = self.current_test_results.get('gyro_z_accel', 'N/A')
        z_gyro = self.current_test_results.get('gyro_z_gyro', 'N/A')
        gyro_success = self.current_test_results.get('gyro_success', False)
        test_time = self.test_times.get("陀螺仪校准", "N/A")

        log_lines.append(f"{test_count}. 陀螺仪校准检测")
        log_lines.append(f"   发送陀螺仪校准启动指令...")

        if x_accel != 'N/A' and y_accel != 'N/A' and z_accel != 'N/A':
            log_lines.append(f"   Read Gyro_value:")
            log_lines.append(f"      X轴: acc_x={x_accel} m/s², gyro_x={x_gyro} rad/s")
            log_lines.append(f"      Y轴: acc_y={y_accel} m/s², gyro_y={y_gyro} rad/s")
            log_lines.append(f"      Z轴: acc_z={z_accel} m/s², gyro_z={z_gyro} rad/s")

            if gyro_success:
                log_lines.append(f"   Verify Info: 陀螺仪校准值全部在正常范围内")
            else:
                log_lines.append(f"   Verify Info: 部分陀螺仪校准值超出正常范围")
        else:
            log_lines.append(f"   Read Gyro_value: 无响应或数据不完整")
            log_lines.append(f"   Verify: 无法获取完整的陀螺仪数据")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if gyro_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_mic_test_log(self, log_lines, test_count, current_time):
        """添加MIC测试检测日志（与UI保持一致）"""
        mic_success = self.current_test_results.get('mic_success', False)
        mic_score = self.current_test_results.get('mic_score', 0.0)
        mic_snr = self.current_test_results.get('mic_snr', None)
        test_time = self.test_times.get("MIC测试", "N/A")
        threshold = config_manager.get_mic_threshold()

        log_lines.append(f"{test_count}. MIC测试检测")
        if isinstance(mic_score, (int, float)):
            log_lines.append(f"   Read MIC_similarity: {mic_score:.2f}分")
            result_str = "PASS" if mic_success else "FAIL"
            if mic_success and mic_snr is not None:
                log_lines.append(f"   Verify Info: 音频相似度{mic_score:.2f}, 阈值>={threshold}, SNR: {mic_snr:.2f} dB, {result_str}")
            else:
                log_lines.append(f"   Verify Info: 音频相似度{mic_score:.2f}, 阈值>={threshold}, {result_str}")
        else:
            log_lines.append(f"   Read MIC_similarity: {mic_score}分")
            result_str = "PASS" if mic_success else "FAIL"
            log_lines.append(f"   Verify Info: 音频相似度{mic_score}, 阈值>={threshold}, {result_str}")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if mic_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_charge_current_test_log(self, log_lines, test_count, current_time):
        """添加充电电流检测日志（独立项，与UI一致）"""
        charge_current = self.current_test_results.get('charge_current', 'N/A')
        charge_voltage = self.current_test_results.get('charge_voltage', 'N/A')
        charge_success = self.current_test_results.get('charge_current_success', False)
        test_time = self.test_times.get("充电电流", "N/A")
        thresholds = config_manager.get_current_thresholds()

        log_lines.append(f"{test_count}. 充电电流检测")
        if charge_current != 'N/A':
            log_lines.append(f"   Read Charge_voltage: {charge_voltage}mV")
            log_lines.append(f"   Read Charge_current: {charge_current}mA")
            charge_result = "PASS" if charge_success else "FAIL"
            log_lines.append(f"   Verify Info: 充电电流{charge_current}mA, 范围[{thresholds['charge']['min']}-{thresholds['charge']['max']}], {charge_result}")
        else:
            log_lines.append(f"   Read Charge_current: N/A")
            log_lines.append(f"   Verify Info: 无法获取充电电流数据")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if charge_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_work_current_test_log(self, log_lines, test_count, current_time):
        """添加工作电流检测日志（独立项，与UI一致）"""
        work_current = self.current_test_results.get('work_current', 'N/A')
        work_voltage = self.current_test_results.get('work_voltage', 'N/A')
        work_success = self.current_test_results.get('work_current_success', False)
        test_time = self.test_times.get("工作电流", "N/A")
        thresholds = config_manager.get_current_thresholds()

        log_lines.append(f"{test_count}. 工作电流检测")
        log_lines.append(f"   Waiting for charger disconnect...")
        if work_current != 'N/A':
            log_lines.append(f"   Charger disconnected, starting work current measurement...")
            log_lines.append(f"   Read Work_actual_voltage: {work_voltage}mV")
            log_lines.append(f"   Read Work_current: {work_current}mA")
            work_result = "PASS" if work_success else "FAIL"
            log_lines.append(f"   Verify Info: 工作电流{work_current}mA, 范围[{thresholds['work']['min']}-{thresholds['work']['max']}], {work_result}")
        else:
            log_lines.append(f"   Read Work_current: N/A")
            log_lines.append(f"   Verify Info: 无法获取工作电流数据")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if work_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_rgb_test_log(self, log_lines, test_count, current_time):
        """添加RGB灯测试日志（与UI一致，含充电断开等待过程）
        返回: 额外占用的序号数（当前始终返回0，电量归零内嵌在RGB章节内）
        """
        red_led = self.current_test_results.get('red_led', False)
        green_led = self.current_test_results.get('green_led', False)
        blue_led = self.current_test_results.get('blue_led', False)
        rgb_success = self.current_test_results.get('rgb_success', False)
        test_time = self.test_times.get("RGB灯检测", "N/A")

        log_lines.append(f"{test_count}. RGB灯检测")
        log_lines.append(f"   Waiting for charger disconnect...")
        log_lines.append(f"   Charger disconnected, enabling RGB test...")

        # 如果电量归零合并在RGB中执行，在章节内打印归零结果
        verify_config = config_manager.get_test_item_verify_config()
        battery_reset_enabled = verify_config.get('battery_reset', False)
        if battery_reset_enabled:
            reset_success = self.current_test_results.get('battery_reset_success', False)
            reset_time = self.test_times.get("电量归零", "N/A")
            log_lines.append(f"   发送电量归零指令...")
            log_lines.append(f"   电量归零: {'设置成功' if reset_success else '设置失败'} ({reset_time}秒)")

        log_lines.append(f"   Testing the RGB light...")

        red_status = "正常" if red_led else "异常"
        green_status = "正常" if green_led else "异常"
        blue_status = "正常" if blue_led else "异常"
        log_lines.append(f"   收到RGB状态: 红灯={red_status}, 绿灯={green_status}, 蓝灯={blue_status}")

        verification_msg = f"Verify Info: 红灯{'通过' if red_led else '失败'}, "
        verification_msg += f"绿灯{'通过' if green_led else '失败'}, "
        verification_msg += f"蓝灯{'通过' if blue_led else '失败'}"
        log_lines.append(f"   {verification_msg}")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if rgb_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

        return 0

    def _add_temperature_test_log(self, log_lines, test_count, current_time):
        """添加充电温度测试日志"""
        temperature = self.current_test_results.get('temperature_value', None)
        temperature_success = self.current_test_results.get('temperature_success', False)
        test_time = self.test_times.get("充电温度检测", "N/A")
        thresholds = config_manager.get_temperature_thresholds()

        log_lines.append(f"{test_count}. 温度检测")
        log_lines.append(f"   发送充电温度查询指令...")

        if temperature is not None:
            log_lines.append(f"   Read Temperature: {temperature:.2f}℃")
            if temperature_success:
                log_lines.append(f"   Verify Info: 温度正常 ({thresholds['min']}~{thresholds['max']}℃)")
            else:
                log_lines.append(f"   Verify Info: 温度超出范围 ({thresholds['min']}~{thresholds['max']}℃)")
        else:
            log_lines.append(f"   Read Temperature: 无响应")
            log_lines.append(f"   Verify Info: 无法获取充电温度或者当前电池满电请更换非满电的电池")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if temperature_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_unbind_test_log(self, log_lines, test_count, current_time):
        """添加解绑测试日志"""
        unbind_success = self.current_test_results.get('unbind_success', False)
        test_time = self.test_times.get("解绑", "N/A")

        log_lines.append(f"{test_count}. 解绑测试")
        log_lines.append(f"   发送解绑指令...")
        if unbind_success:
            log_lines.append(f"   Verify Info: 解绑成功")
        else:
            log_lines.append(f"   Verify Info: 解绑失败")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if unbind_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_audio_loudness_test_log(self, log_lines, test_count, current_time):
        """添加音频响度检测日志（独立项，与UI一致）"""
        audio_loudness_ref = self.current_test_results.get('audio_loudness_ref', '')
        audio_loudness_test = self.current_test_results.get('audio_loudness_test', '')
        audio_loudness_diff = self.current_test_results.get('audio_loudness_value', '')
        audio_loudness_success = self.current_test_results.get('audio_loudness_success', False)
        test_time = self.test_times.get("音频响度", "N/A")

        log_lines.append(f"{test_count}. 音频响度检测")
        if audio_loudness_ref != '' and audio_loudness_test != '':
            thresholds = config_manager.get_audio_loudness_thresholds()
            threshold = thresholds.get('threshold', 2.0)
            loudness_result = "PASS" if audio_loudness_success else "FAIL"
            log_lines.append(f"   Read Reference_Loudness: {audio_loudness_ref} LUFS")
            log_lines.append(f"   Read Captured_Loudness: {audio_loudness_test} LUFS")
            log_lines.append(f"   Read Loudness_Diff: {audio_loudness_diff} LUFS")
            log_lines.append(f"   Verify Info: 响度差异 {audio_loudness_diff} LUFS, 阈值 ≤{threshold} LUFS, {loudness_result}")
        else:
            log_lines.append(f"   Read Captured_Loudness: N/A")
            log_lines.append(f"   Verify Info: 音频响度数据不可用")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if audio_loudness_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_bind_test_log(self, log_lines, test_count, current_time):
        """添加绑定测试日志"""
        success = self.current_test_results.get('bind_success', False)
        test_time = self.test_times.get("绑定", "N/A")
        result = "PASS" if success else "FAIL"

        log_lines.append(f"{test_count}. 绑定测试")
        log_lines.append(f"   发送绑定指令...")
        log_lines.append(f"   Bind Result: {'SUCCESS' if success else 'FAILED'}")
        if not success:
            log_lines.append(f"   Verify Info: 绑定失败，未收到设备确认响应")
        log_lines.append(f"   Test Time: {test_time}秒")
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_battery_reset_test_log(self, log_lines, test_count, current_time):
        """添加电量归零测试日志"""
        success = self.current_test_results.get('battery_reset_success', False)
        test_time = self.test_times.get("电量归零", "N/A")
        result = "PASS" if success else "FAIL"

        log_lines.append(f"{test_count}. 电量归零检测")
        log_lines.append(f"   发送电量归零指令...")
        log_lines.append(f"   Verify Info: 电量归零{'设置成功' if success else '设置失败'}")
        log_lines.append(f"   Test Time: {test_time}秒")
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_battery_test_log(self, log_lines, test_count, current_time):
        """添加电量测试检测日志（与UI一致）"""
        battery_level = self.current_test_results.get('battery_level', None)
        battery_charging = self.current_test_results.get('battery_charging', 0)
        battery_success = self.current_test_results.get('battery_level_success', False)
        battery_low_warning = self.current_test_results.get('battery_low_warning', False)
        test_time = self.test_times.get("电量测试", "N/A")
        thresholds = config_manager.get_battery_level_thresholds()
        min_val = thresholds.get('min', 0)
        max_val = thresholds.get('max', 100)

        log_lines.append(f"{test_count}. 电量测试检测")
        if battery_level is not None:
            status = "充电中" if battery_charging == 1 else "未充电"
            # 三态显示：PASS / 低电量 / FAIL
            if battery_success:
                result_str = "PASS"
            elif battery_low_warning:
                result_str = "低电量"
            else:
                result_str = "FAIL"
            log_lines.append(f"   Read Battery_level: {battery_level}% ({status})")
            log_lines.append(f"   Verify Info: 电量{battery_level}%, 范围[{min_val}-{max_val}], {result_str}")
        else:
            log_lines.append(f"   Read Battery_level: 无响应")
            log_lines.append(f"   Verify Info: 无法获取电量数据")
            result_str = "FAIL"

        log_lines.append(f"   Test Time: {test_time}秒")
        log_lines.append(f"   Test Result: {result_str}")
        log_lines.append("")

    def _add_rssi_test_log(self, log_lines, test_count, current_time):
        """添加RSSI测试检测日志（与UI一致）"""
        rssi_value = self.current_test_results.get('rssi_value', None)
        rssi_connected = self.current_test_results.get('rssi_connected', False)
        rssi_success = self.current_test_results.get('rssi_success', False)
        test_time = self.test_times.get("RSSI测试", "N/A")
        threshold = config_manager.get_rssi_threshold()

        log_lines.append(f"{test_count}. RSSI测试检测")
        if rssi_value is not None and rssi_value != -127:
            conn_str = "已连接" if rssi_connected else "未连接"
            result_str = "PASS" if rssi_success else "FAIL"
            log_lines.append(f"   Read RSSI_value: {rssi_value}dBm ({conn_str})")
            log_lines.append(f"   Verify Info: RSSI={rssi_value}dBm, 阈值>={threshold}, {result_str}")
        else:
            log_lines.append(f"   Read RSSI_value: 无响应")
            log_lines.append(f"   Verify Info: 无法获取RSSI数据")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if rssi_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_mac_check_test_log(self, log_lines, test_count, current_time):
        """添加MAC录入检测日志（与UI一致）"""
        mac = self.current_test_results.get('mac', '')
        mac_success = self.current_test_results.get('mac_success', False)
        mac_server_verified = self.current_test_results.get('mac_server_verified', False)
        mac_insert_success = self.current_test_results.get('mac_insert_success', False)
        test_time = self.test_times.get("MAC录入", "N/A")
        display_mac = mac if mac else self.collar_mac or ''

        log_lines.append(f"{test_count}. MAC录入检测")
        if config_manager.is_rework():
            log_lines.append(f"   Read MAC_Verify: 返工模式，跳过查重验证")
            log_lines.append(f"   Verify Info: MAC地址 {display_mac} 已录入数据")
        elif not mac_server_verified:
            log_lines.append(f"   Read MAC_Verify: 重复")
            log_lines.append(f"   Verify Info: MAC地址 {display_mac} 已存在于数据库")
        elif mac_insert_success:
            log_lines.append(f"   Read MAC_Verify: 通过 ({display_mac})")
            log_lines.append(f"   Verify Info: MAC地址 {display_mac} 验证通过，已录入")
        else:
            log_lines.append(f"   Read MAC_Verify: {display_mac}")
            log_lines.append(f"   Verify Info: MAC录入失败")

        log_lines.append(f"   Test Time: {test_time}秒")
        result = "PASS" if mac_success else "FAIL"
        log_lines.append(f"   Test Result: {result}")
        log_lines.append("")

    def _add_test_summary_to_log(self, log_lines, current_time):
        """添加测试结果总结到日志"""
        # 先输出获取项圈MAC项
        init_time = self.test_times.get("获取项圈MAC", "N/A")
        init_success = self.current_test_results.get('init_success', True)
        init_result_text = "PASS" if init_success else "FAIL"
        log_lines.append(f"0. 获取项圈MAC  {init_result_text}  测试用时: {init_time}秒")

        # 动态遍历实际执行的测试项（按执行顺序）
        for idx, (display_name, _func) in enumerate(self.check_items, 1):
            success, test_time = self._get_test_item_result(display_name)
            # 电量测试三态显示
            if display_name == "电量测试":
                battery_low_warning = self.current_test_results.get('battery_low_warning', False)
                if success:
                    result_text = "PASS"
                elif battery_low_warning:
                    result_text = "低电量"
                else:
                    result_text = "FAIL"
            else:
                result_text = "PASS" if success else "FAIL"
            # 如果是RGB灯且电量归零合并在其中，先输出电量归零行
            if display_name == "RGB灯":
                verify_config = config_manager.get_test_item_verify_config()
                if verify_config.get('battery_reset', False):
                    reset_success = self.current_test_results.get('battery_reset_success', False)
                    reset_time = self.test_times.get("电量归零", "N/A")
                    reset_result = "PASS" if reset_success else "FAIL"
                    log_lines.append(f"   电量归零  {reset_result}  测试用时: {reset_time}秒")
            log_lines.append(f"{idx}. {display_name}  {result_text}  测试用时: {test_time}秒")

        # 计算总测试时间（壁钟时间，从点击开始测试到测试结束的完整耗时）
        total_test_time = round(time.time() - self.test_start_time, 2)
        log_lines.append(f"测试总时间: {total_test_time}秒")

        # 判断总体结果
        all_checks = []
        for display_name, _func in self.check_items:
            success, _ = self._get_test_item_result(display_name)
            all_checks.append(success)

        overall_result = "PASS" if all(all_checks) and all_checks else "FAIL"
        log_lines.append(f"Test Result：{overall_result}")

    def _generate_log_file_path(self, mac_address, result_type):
        """生成LOG文件路径（与controller中的路径生成逻辑一致）"""
        try:
            import datetime
            from pathlib import Path

            # 获取配置信息
            batch_name = config_manager.get_batch_name()
            is_rework = config_manager.is_rework()
            mode_folder = "返工" if is_rework else "正常生产"

            # 生成文件名
            if mac_address:
                # 使用MAC地址命名
                mac_part = mac_address.replace(":", "").replace("-", "")
                filename_prefix = mac_part
            else:
                # MAC地址为空，使用时间命名
                filename_prefix = "NO_MAC"

            # 时间格式：YYYYMMDD_HHMMSS
            if self.test_start_time:
                test_time = datetime.datetime.fromtimestamp(self.test_start_time)
                time_part = test_time.strftime("%Y%m%d_%H%M%S")
            else:
                time_part = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

            filename = f"{filename_prefix}_{time_part}_{result_type}.txt"

            # 构建完整路径
            log_base_dir = _get_app_dir() / "LOG" / "MODULE_LOG"
            result_dir = log_base_dir / mode_folder / batch_name / result_type
            file_path = result_dir / filename

            return str(file_path)

        except Exception as e:
            # 如果生成失败，返回一个默认路径
            return f"LOG/MODULE_LOG/测试日志_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"

    def _add_time_analysis_summary(self, total_test_time):
        """添加时间分析汇总"""
        #self.log_message.emit("")
        self.log_message.emit(f"测试总时间统计：{total_test_time}秒")

        # 显示指令响应时间
        # at_time = self.test_times.get("  指令响应", 0)
        # self.log_message.emit(f"指令响应: {at_time}秒")
        #
        # # 显示各个测试项的时间
        # verify_config = config_manager.get_test_item_verify_config()
        # if verify_config['mac_address']:
        #     mac_time = self.test_times.get("MAC地址校验", 0)
        #     self.log_message.emit(f"  MAC地址校验: {mac_time}秒")
        # if verify_config['fw_version']:
        #     fw_time = self.test_times.get("固件版本检测", 0)
        #     self.log_message.emit(f"  固件版本检测: {fw_time}秒")
        # if verify_config['gyro']:
        #     gyro_time = self.test_times.get("陀螺仪校准", 0)
        #     self.log_message.emit(f"  陀螺仪校准: {gyro_time}秒")
        # if verify_config['voice']:
        #     mic_time = self.test_times.get("麦克风检测", 0)
        #     self.log_message.emit(f"  麦克风检测: {mic_time}秒")
        # if verify_config['current']:
        #     current_time = self.test_times.get("电流检测", 0)
        #     self.log_message.emit(f"  电流检测: {current_time}秒")
        # if verify_config['rgb']:
        #     rgb_time = self.test_times.get("RGB灯检测", 0)
        #     self.log_message.emit(f"  RGB灯检测: {rgb_time}秒")
        #
        # # 显示数据处理时间
        # processing_time = self.test_times.get("数据处理和日志保存", 0)
        # self.log_message.emit(f"  数据处理和日志保存: {processing_time}秒")
        #
        # # 显示总时间
        # self.log_message.emit(f"  测试总时间: {total_test_time}秒")

    def _calculate_total_test_time_from_items(self):
        """从各测试项用时累加计算总测试时间（不包含获取项圈MAC等非测试环节）"""
        total = 0
        for display_name, _func in self.check_items:
            _, test_time = self._get_test_item_result(display_name)
            if isinstance(test_time, (int, float)):
                total += test_time
        return round(total, 2)

    def _get_test_item_result(self, display_name):
        """根据check_items中的显示名获取对应的测试结果(success)和test_times中的key"""
        # 映射：check_items显示名 -> (result_key in current_test_results, test_times_key, 特殊判定逻辑)
        mapping = {
            "陀螺仪校准": ("gyro_success", "陀螺仪校准"),
            "固件版本":   (None, "固件版本检测"),       # 特殊：需组合判定
            "充电电流":   ("charge_current_success", "充电电流"),
            "温度":    ("temperature_success", "充电温度检测"),
            "RGB灯":      ("rgb_success", "RGB灯检测"),
            "工作电流":   ("work_current_success", "工作电流"),
            "MIC测试":    ("mic_success", "MIC测试"),
            "音频响度":   ("audio_loudness_success", "音频响度"),
            "电量测试":   ("battery_level_success", "电量测试"),
            "RSSI测试":   ("rssi_success", "RSSI测试"),
            "电量归零":   ("battery_reset_success", "电量归零"),
            "MAC录入":    (None, "MAC录入"),              # 特殊：需组合判定
            "解绑":       ("unbind_success", "解绑"),
            "绑定":       ("bind_success", "绑定"),
        }

        info = mapping.get(display_name)
        if not info:
            return False, "N/A"

        result_key, time_key = info
        test_time = self.test_times.get(time_key, "N/A")

        # 特殊组合判定
        if display_name == "固件版本":
            fw_success = self.current_test_results.get('firmware_success', False)
            fw_matched = self.current_test_results.get('firmware_version_matched', False)
            success = fw_success and fw_matched
        elif display_name == "MAC录入":
            mac_success = self.current_test_results.get('mac_success', False)
            mac_verified = self.current_test_results.get('mac_server_verified', False)
            success = mac_success and mac_verified
        else:
            success = self.current_test_results.get(result_key, False)

        return success, test_time

    @staticmethod
    def _get_display_width(s):
        """计算字符串显示宽度（中文字符算2，其他算1）"""
        width = 0
        for ch in s:
            if '\u4e00' <= ch <= '\u9fff' or '\u3000' <= ch <= '\u303f' or '\uff00' <= ch <= '\uffef':
                width += 2
            else:
                width += 1
        return width

    def _pad_to_width(self, s, target_width):
        """将字符串用空格补齐到目标显示宽度"""
        current_width = self._get_display_width(s)
        return s + ' ' * max(0, target_width - current_width)

    def _format_summary_line(self, idx, item_name, result_text, time_str):
        """格式化测试总结的一行，使各列对齐"""
        name_col = self._pad_to_width(f"{idx}. {item_name}", 18)
        result_col = self._pad_to_width(result_text, 6)
        line_text = f"{name_col}{result_col}测试用时: {time_str}秒"
        if result_text == "FAIL":
            return f'<span style="color: red;">{line_text}</span>'
        if result_text == "低电量":
            return f'<span style="color: orange;">{line_text}</span>'
        return line_text

    def _generate_test_summary(self, total_test_time, upload_mes_result, final_result):
        """生成格式化的测试结果总结（包含MES上传状态）- 动态匹配实际执行的测试项"""
        self.log_message.emit("")
        self.log_message.emit("")
        # 加粗加大的标题
        title_with_style = '<span style="font-size: 13pt; font-weight: bold;">测试总结：</span>'
        self.log_message.emit(title_with_style)

        # 先输出获取项圈MAC项（非测试项，序号0）
        init_time = self.test_times.get("获取项圈MAC", "N/A")
        init_success = self.current_test_results.get('init_success', True)
        init_result_text = "PASS" if init_success else "FAIL"
        self.log_message.emit(self._format_summary_line(0, "获取项圈MAC", init_result_text, init_time))

        # 动态遍历实际执行的测试项（按执行顺序）
        for idx, (display_name, _func) in enumerate(self.check_items, 1):
            success, test_time = self._get_test_item_result(display_name)
            # 电量测试三态显示
            if display_name == "电量测试":
                battery_low_warning = self.current_test_results.get('battery_low_warning', False)
                if success:
                    result_text = "PASS"
                elif battery_low_warning:
                    result_text = "低电量"
                else:
                    result_text = "FAIL"
            else:
                result_text = "PASS" if success else "FAIL"
            # 如果是RGB灯且电量归零合并在其中，先输出电量归零行
            if display_name == "RGB灯":
                verify_config = config_manager.get_test_item_verify_config()
                if verify_config.get('battery_reset', False):
                    reset_success = self.current_test_results.get('battery_reset_success', False)
                    reset_time = self.test_times.get("电量归零", "N/A")
                    reset_result = "PASS" if reset_success else "FAIL"
                    self.log_message.emit(f"   电量归零  {reset_result}  测试用时: {reset_time}秒")
            self.log_message.emit(self._format_summary_line(idx, display_name, result_text, test_time))

        self.log_message.emit("")

        # 在正常生产模式下，显示MES数据上传状态
        if not config_manager.is_rework():
            mes_result_text = "PASS" if upload_mes_result else "FAIL"
            if mes_result_text == "FAIL":
                line = f'<span style="color: red;">MES数据上传         {mes_result_text}</span>'
            else:
                line = f'MES数据上传         {mes_result_text}'
            self.log_message.emit(line)
            self.log_message.emit("")

        # 添加时间分析汇总
        self._add_time_analysis_summary(total_test_time)

        self.log_message.emit("")

        # 使用传入的final_result参数来确定最终测试结果
        overall_result = "PASS" if final_result else "FAIL"
        # 输出大一点的测试结果，带颜色
        if overall_result == "PASS":
            result_with_style = f'<span style="color: green; font-size: 14pt; font-weight: bold;">Test Result：{overall_result}</span>'
        else:
            result_with_style = f'<span style="color: red; font-size: 14pt; font-weight: bold;">Test Result：{overall_result}</span>'

        self.log_message.emit(result_with_style)

    def _evaluate_test_results_silent(self):
        """静默评估测试结果是否全部通过（不输出日志）"""
        # 获取当前启用的测试项配置
        verify_config = config_manager.get_test_item_verify_config()

        checks = []

        # 只检查启用的测试项目
        if verify_config['mac_address']:
            # MAC地址检测需要同时满足：获取成功 AND 服务器验证通过
            mac_success = self.current_test_results.get('mac_success', False)
            mac_verified = self.current_test_results.get('mac_server_verified', False)
            mac_overall = mac_success and mac_verified
            checks.append(mac_overall)

        if verify_config['fw_version']:
            # 固件版本检测需要同时满足：获取成功 AND 版本匹配
            fw_success = self.current_test_results.get('firmware_success', False)
            fw_matched = self.current_test_results.get('firmware_version_matched', False)
            fw_overall = fw_success and fw_matched
            checks.append(fw_overall)

        if verify_config['gyro']:
            gyro_success = self.current_test_results.get('gyro_success', False)
            checks.append(gyro_success)

        if verify_config['rgb']:
            rgb_success = self.current_test_results.get('rgb_success', False)
            checks.append(rgb_success)

        if verify_config['temperature']:
            temperature_success = self.current_test_results.get('temperature_success', False)
            checks.append(temperature_success)

        # 电量：获取失败仍判FAIL；成功但低电量不影响总体（仅弹窗提示）
        if verify_config.get('battery_level', False):
            if self.current_test_results.get('battery_query_failed', False):
                checks.append(False)  # 获取失败 → 影响总体判定
            # 低电量（battery_low_warning=True）不加入checks → 不影响总体判定

        if verify_config.get('rssi', False):
            checks.append(self.current_test_results.get('rssi_success', False))

        if verify_config.get('battery_reset', False):
            checks.append(self.current_test_results.get('battery_reset_success', False))

        if verify_config.get('charge_current', False):
            checks.append(self.current_test_results.get('charge_current_success', False))

        if verify_config.get('voice', False):
            checks.append(self.current_test_results.get('mic_success', False))

        if verify_config.get('audio_loudness', False):
            checks.append(self.current_test_results.get('audio_loudness_success', False))

        if verify_config.get('work_current', False):
            checks.append(self.current_test_results.get('work_current_success', False))

        if verify_config.get('bind', False):
            checks.append(self.current_test_results.get('bind_success', False))

        if verify_config.get('unbind', False):
            checks.append(self.current_test_results.get('unbind_success', False))

        # MAC前缀校验：如果存在且失败，总体结果为FAIL
        mac_prefix_pass = self.current_test_results.get('mac_prefix_pass', True)
        if not mac_prefix_pass:
            checks.append(False)

        # 如果没有启用任何测试项，返回False
        if not checks:
            return False

        return all(checks)

    def _evaluate_test_results(self):
        """评估测试结果是否全部通过"""
        # 获取当前启用的测试项配置
        verify_config = config_manager.get_test_item_verify_config()

        checks = []
        check_details = []

        # 只检查启用的测试项目
        if verify_config['mac_address']:
            # MAC地址检测需要同时满足：获取成功 AND 服务器验证通过
            mac_success = self.current_test_results.get('mac_success', False)
            mac_verified = self.current_test_results.get('mac_server_verified', False)
            mac_overall = mac_success and mac_verified
            checks.append(mac_overall)
            check_details.append(f"MAC地址({'通过' if mac_overall else '失败'})")

        if verify_config['fw_version']:
            # 固件版本检测需要同时满足：获取成功 AND 版本匹配
            fw_success = self.current_test_results.get('firmware_success', False)
            fw_matched = self.current_test_results.get('firmware_version_matched', False)
            fw_overall = fw_success and fw_matched
            checks.append(fw_overall)
            check_details.append(f"固件版本({'通过' if fw_overall else '失败'})")

        if verify_config['gyro']:
            gyro_success = self.current_test_results.get('gyro_success', False)
            checks.append(gyro_success)
            check_details.append(f"陀螺仪({'通过' if gyro_success else '失败'})")

        if verify_config['rgb']:
            rgb_success = self.current_test_results.get('rgb_success', False)
            checks.append(rgb_success)
            check_details.append(f"RGB灯({'通过' if rgb_success else '失败'})")

        if verify_config['temperature']:
            temperature_success = self.current_test_results.get('temperature_success', False)
            checks.append(temperature_success)
            check_details.append(f"充电温度({'通过' if temperature_success else '失败'})")

        # 电量：获取失败仍判FAIL；成功但低电量不影响总体（仅弹窗提示）
        if verify_config.get('battery_level', False):
            if self.current_test_results.get('battery_query_failed', False):
                checks.append(False)
                check_details.append("电量测试(获取失败)")
            # 低电量（battery_low_warning=True）不加入checks → 不影响总体判定

        if verify_config.get('rssi', False):
            rssi_success = self.current_test_results.get('rssi_success', False)
            checks.append(rssi_success)
            check_details.append(f"RSSI测试({'通过' if rssi_success else '失败'})")

        if verify_config.get('battery_reset', False):
            battery_reset_success = self.current_test_results.get('battery_reset_success', False)
            checks.append(battery_reset_success)
            check_details.append(f"电量归零({'通过' if battery_reset_success else '失败'})")

        if verify_config.get('charge_current', False):
            charge_current_success = self.current_test_results.get('charge_current_success', False)
            checks.append(charge_current_success)
            check_details.append(f"充电电流({'通过' if charge_current_success else '失败'})")

        if verify_config.get('voice', False):
            mic_success = self.current_test_results.get('mic_success', False)
            checks.append(mic_success)
            check_details.append(f"MIC测试({'通过' if mic_success else '失败'})")

        if verify_config.get('audio_loudness', False):
            audio_success = self.current_test_results.get('audio_loudness_success', False)
            checks.append(audio_success)
            check_details.append(f"音频响度({'通过' if audio_success else '失败'})")

        if verify_config.get('work_current', False):
            work_current_success = self.current_test_results.get('work_current_success', False)
            checks.append(work_current_success)
            check_details.append(f"工作电流({'通过' if work_current_success else '失败'})")

        if verify_config.get('bind', False):
            bind_success = self.current_test_results.get('bind_success', False)
            checks.append(bind_success)
            check_details.append(f"绑定({'通过' if bind_success else '失败'})")

        if verify_config.get('unbind', False):
            unbind_success = self.current_test_results.get('unbind_success', False)
            checks.append(unbind_success)
            check_details.append(f"解绑({'通过' if unbind_success else '失败'})")

        # 如果没有启用任何测试项，返回False
        if not checks:
            self.log_message.emit("测试结果评估: 没有启用任何测试项目")
            return False

        result = all(checks)
        details_str = ", ".join(check_details)
        self.log_message.emit(f"测试结果评估: 启用{len(checks)}项测试 [{details_str}], 总体结果: {'PASS' if result else 'FAIL'}")
        return result

    def check_mac(self):
        """单独检测MAC地址"""
        if not self.is_connected():
            self.log_message.emit("串口未连接")
            return

        # 先进行设备连通性测试
        if not self.check_device_connectivity():
            return

        threading.Thread(target=self._check_mac_internal, daemon=True).start()

    def _check_bind_internal(self):
        """绑定项圈测试"""
        start_time = time.time()
        test_name = "绑定"

        try:
            self.log_message.emit("   发送绑定指令...")
            log_manager.write_run_log("[绑定] 发送绑定指令", 'INFO')

            bind_timeout = config_manager.get_bind_test_timeout()
            success = self.serial_comm.bind_collar(timeout=bind_timeout)

            if success:
                self.current_test_results['bind_success'] = True
                log_manager.write_run_log("[绑定] 绑定成功", 'INFO')
                self.log_message.emit("   Bind Result: SUCCESS")
                # 绑定成功后等待设备稳定，避免后续指令无响应
                time.sleep(1)
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: PASS")
            else:
                self.current_test_results['bind_success'] = False
                log_manager.write_run_log("[绑定] 绑定失败", 'ERROR')
                self.log_message.emit("   Bind Result: FAILED")
                self.log_message.emit("   Verify Info: 绑定失败，未收到设备确认响应")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")

            self.log_message.emit("")

        except Exception as e:
            elapsed = round(time.time() - start_time, 2)
            self.test_times[test_name] = elapsed
            self.log_message.emit(f"   Bind Result: 异常")
            self.log_message.emit(f"   Verify Info: 绑定异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {elapsed}秒")
            self.log_message.emit("Test Result: FAIL")
            self.current_test_results['bind_success'] = False
            self.log_message.emit("")

    def _check_unbind_internal(self):
        """解绑测试（完整流程：解绑项圈 + 基站重置）"""
        start_time = time.time()
        test_name = "解绑"

        try:
            # 步骤1: 发送解绑指令到项圈
            self.log_message.emit("   发送解绑指令...")
            success = self.serial_comm.unbind_collar(timeout=config_manager.get_unbind_test_timeout())

            if not success:
                elapsed = round(time.time() - start_time, 2)
                self.test_times[test_name] = elapsed
                self.log_message.emit(f"   Read Unbind: 失败")
                self.log_message.emit(f"   Verify Info: 项圈解绑失败，未收到确认响应")
                self.log_message.emit(f"   Test Time: {elapsed}秒")
                self.log_message.emit("Test Result: FAIL")
                self.current_test_results['unbind_success'] = False
                self.log_message.emit("")
                return

            # 步骤2: 项圈解绑成功，发送基站重置
            self.log_message.emit("   项圈解绑成功，执行基站重置...")
            station_reset_ok = self.serial_comm.station_factory_reset(timeout=3)

            elapsed = round(time.time() - start_time, 2)
            self.test_times[test_name] = elapsed

            if station_reset_ok:
                self.log_message.emit(f"   Read Unbind: 成功")
                self.log_message.emit(f"   Verify Info: 解绑成功（项圈解绑+基站重置）")
                self.log_message.emit(f"   Test Time: {elapsed}秒")
                self.log_message.emit("Test Result: PASS")
                self.current_test_results['unbind_success'] = True
            else:
                self.log_message.emit(f"   Read Unbind: 失败")
                self.log_message.emit(f"   Verify Info: 基站重置失败")
                self.log_message.emit(f"   Test Time: {elapsed}秒")
                self.log_message.emit("Test Result: FAIL")
                self.current_test_results['unbind_success'] = False

            # 添加空行分隔
            self.log_message.emit("")

        except Exception as e:
            elapsed = round(time.time() - start_time, 2)
            self.test_times[test_name] = elapsed
            self.log_message.emit(f"   Read Unbind: 异常")
            self.log_message.emit(f"   Verify Info: 解绑异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {elapsed}秒")
            self.log_message.emit("Test Result: FAIL")
            self.current_test_results['unbind_success'] = False

            # 添加空行分隔
            self.log_message.emit("")

    def _check_mac_internal(self):
        """MAC录入测试项 - 显示第一阶段查重结果并执行第二阶段录入"""
        start_time = time.time()
        test_name = "MAC录入"
    
        try:
            # collar_mac 空値保护
            if not self.collar_mac:
                self.log_message.emit("   Read MAC_Verify: collar_mac未初始化")
                self.log_message.emit("   Verify Info: 无法获取MAC地址")
                self.log_message.emit("Test Result: FAIL")
                self.current_test_results['mac_success'] = False
                self.log_message.emit("")
                return
    
            # 大端格式 MAC（用于显示/MES）
            mac = self.current_test_results.get('mac', '')
            if not mac:
                mac = "".join(f"{b:02X}" for b in reversed(bytes.fromhex(self.collar_mac)))
    
            # 返工模式
            if config_manager.is_rework():
                display_mac = mac if mac else self.collar_mac
                self.log_message.emit(f"   Read MAC_Verify: 返工模式，跳过查重验证")
                self.log_message.emit(f"   Verify Info: MAC地址 {display_mac} 已录入数据")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: PASS")
                self.current_test_results['mac_success'] = True
                self.current_test_results['mac_server_verified'] = True
                self.current_test_results['mac_insert_success'] = True
                self.log_message.emit("")
                return
    
            # 读取第一阶段查重结果（已在前缀校验后执行）
            mac_verified = self.current_test_results.get('mac_server_verified', False)
    
            if not mac_verified:
                # 查重失败（第一阶段已判定）
                self.log_message.emit(f"   Read MAC_Verify: 重复")
                self.log_message.emit(f"   Verify Info: MAC地址 {mac} 已存在于数据库")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.current_test_results['mac_success'] = False
                self.log_message.emit("")
                return
    
            # 查重通过，执行第二阶段录入
            self.log_message.emit(f"   Read MAC_Verify: 通过 ({mac})")
            try:
                self._insert_mac_to_database(mac)
                self.log_message.emit(f"   Verify Info: MAC地址 {mac} 验证通过，已录入")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: PASS")
                self.current_test_results['mac_success'] = True
                self.current_test_results['mac_insert_success'] = True
            except Exception as e:
                self.log_message.emit(f"   Verify Info: MAC录入异常: {str(e)}")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.current_test_results['mac_success'] = False
                self.current_test_results['mac_insert_success'] = False
                self.current_test_results['mac_server_verified'] = False
    
            self.log_message.emit("")
    
        except Exception as e:
            test_time = round(time.time() - start_time, 3)
            self.test_times[test_name] = test_time
            self.log_message.emit(f"   检测异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            self.current_test_results['mac_success'] = False
            self.log_message.emit("")

    def _check_mac_in_csv(self, mac):
        """在本批次CSV日志中查重MAC地址，返回True表示MAC可用（不存在），False表示已重复"""
        try:
            existing_macs = set()
            # 只读取PASS.csv：FAIL的MAC不入库，无需查重
            csv_path = log_manager.get_csv_file_path('PASS')
            if os.path.exists(csv_path):
                # 尝试UTF-8-sig，失败则GBK
                for enc in ('utf-8-sig', 'gbk'):
                    try:
                        with open(csv_path, 'r', encoding=enc, newline='') as f:
                            reader = csv.reader(f)
                            for row_idx, row in enumerate(reader):
                                if row_idx < 3:  # 前3行是表头
                                    continue
                                if len(row) >= 2 and row[1].strip():
                                    existing_macs.add(row[1].strip().upper())
                        break  # 读取成功，跳出编码尝试
                    except UnicodeDecodeError:
                        continue
                    except Exception as e:
                        log_manager.write_run_log(f"CSV查重读取PASS文件失败: {e}", 'ERROR')
                        break
            if mac.upper() in existing_macs:
                return False  # MAC已重复
            return True  # MAC可用
        except Exception as e:
            log_manager.write_run_log(f"CSV查重异常: {e}", 'ERROR')
            return True  # 异常时视为通过，不阻断测试

    def _check_mac_duplicate_early(self, mac):
        """
        第一阶段：MAC 查重（仅查询，不录入）
        在获取 MAC 后立即执行，重复则返回 False
        :param mac: 大端格式的MAC地址字符串
        :return: True=MAC可用，False=MAC已重复
        """
        # 返工模式跳过查重
        if config_manager.is_rework():
            return True

        database_url = config_manager.get_database_url()

        try:
            if '110.2' in database_url:
                # 本地数据库：仅查询，不录入
                from sql import MySqlOper
                db = MySqlOper()
                try:
                    return not db.check_mac_in_db(mac)  # True=可用，False=重复
                finally:
                    db.close()
            elif database_url.strip().upper() in ('DEFAULT', 'LOCAL') or database_url.strip() == '':
                # CSV 查重
                return self._check_mac_in_csv(mac)
            else:
                # 远程 API：纯查重
                return self.server.check_mac_in_self_check(mac)
        except Exception as e:
            log_manager.write_run_log(f"第一阶段MAC查重异常: {str(e)}", 'ERROR')
            return False  # 查重异常时返回失败，防止重复录入

    def _insert_mac_to_database(self, mac):
        """
        第二阶段：所有测试 PASS 后录入 MAC
        :param mac: 大端格式的MAC地址字符串
        """
        # 返工模式不录入
        if config_manager.is_rework():
            log_manager.write_run_log(f"返工模式，跳过MAC录入", 'INFO')
            return

        # 查重未通过或未执行，不录入
        if not self.current_test_results.get('mac_server_verified', False):
            log_manager.write_run_log(f"MAC查重未通过，跳过录入", 'WARNING')
            return

        database_url = config_manager.get_database_url()

        try:
            if '110.2' in database_url:
                # 本地数据库：录入MAC
                from sql import MySqlOper
                db = MySqlOper()
                try:
                    db.insert_mac_to_db(mac)
                    log_manager.write_run_log(f"第二阶段：MAC录入成功 ({mac})", 'INFO')
                finally:
                    db.close()
            elif database_url.strip().upper() in ('DEFAULT', 'LOCAL') or database_url.strip() == '':
                # CSV 模式：MAC 随 CSV 写入自动录入，无需额外操作
                log_manager.write_run_log(f"CSV模式：MAC随CSV自动录入", 'INFO')
                pass
            else:
                # 远程 API 模式：upload_mac_log 在 _upload_test_result_to_mes 中已处理
                log_manager.write_run_log(f"远程API模式：MAC通过MES上传录入", 'INFO')
                pass
        except Exception as e:
            log_manager.write_run_log(f"第二阶段MAC录入异常: {str(e)}", 'ERROR')

    def _verify_mac_on_server(self, mac):
        """在服务器上验证MAC地址（使用HK MES系统）"""
        try:
            # 如果是返工模式，跳过MES验证
            if config_manager.is_rework():
                self.log_message.emit("返工模式，跳过MES验证")
                self.mac_server_verified.emit(True, "返工模式跳过验证")
                self.current_test_results['mac_server_verified'] = True
                return

            # MAC三模式查重：根据服务器地址判断走本地DB、CSV还是远程API
            database_url = config_manager.get_database_url()
            if '110.2' in database_url:
                # 本地数据库查重模式（110.2服务器）
                self.log_message.emit(f"   使用本地数据库查重模式")
                from sql import MySqlOper
                db = MySqlOper()
                try:
                    mac_exists = db.check_mac_in_db(mac)
                    if mac_exists:
                        error_msg = f"MAC地址已经重复: {mac}"
                        self.log_message.emit(f"   本地DB验证失败: {error_msg}")
                        self.mac_server_verified.emit(False, error_msg)
                        self.current_test_results['mac_server_verified'] = False
                    else:
                        # 第一阶段只查重不录入，录入在第二阶段（所有测试PASS后）执行
                        self.log_message.emit(f"   本地DB验证成功: MAC地址{mac}可以使用")
                        self.mac_server_verified.emit(True, f"MAC地址验证通过: {mac}")
                        self.current_test_results['mac_server_verified'] = True
                finally:
                    db.close()
            elif database_url.strip().upper() in ('DEFAULT', 'LOCAL') or database_url.strip() == '':
                # CSV本地查重模式（DEFAULT/LOCAL模式）
                self.log_message.emit(f"   使用CSV本地查重模式")
                is_available = self._check_mac_in_csv(mac)
                if is_available:
                    self.log_message.emit(f"   CSV查重通过: MAC地址{mac}可以使用")
                    self.mac_server_verified.emit(True, f"MAC地址验证通过: {mac}")
                    self.current_test_results['mac_server_verified'] = True
                else:
                    error_msg = f"MAC地址已经重复: {mac}"
                    self.log_message.emit(f"   CSV查重失败: {error_msg}")
                    self.mac_server_verified.emit(False, error_msg)
                    self.current_test_results['mac_server_verified'] = False
            else:
                # 远程API查重模式（30服务器等）
                self.log_message.emit(f"   使用远程API查重模式")
                self.log_message.emit(f"   正在MES服务器验证MAC地址: {mac}")

                is_valid = self.server.check_mac_in_self_check(mac)

                if is_valid:
                    self.log_message.emit(f"   MES验证成功: MAC地址{mac}可以使用")
                    self.mac_server_verified.emit(True, f"MAC地址验证通过: {mac}")
                    self.current_test_results['mac_server_verified'] = True
                else:
                    error_msg = f"MAC地址已经重复: {mac}"
                    self.log_message.emit(f"   MES验证失败: {error_msg}")
                    self.mac_server_verified.emit(False, error_msg)
                    self.current_test_results['mac_server_verified'] = False

        except Exception as e:
            error_msg = f"MAC验证异常: {str(e)}"
            self.log_message.emit(f"   {error_msg}")
            # 记录详细的异常信息到日志
            import traceback
            detailed_error = traceback.format_exc()
            log_manager.write_run_log(f"MAC验证详细异常:\n{detailed_error}", 'ERROR')
            self.mac_server_verified.emit(False, error_msg)
            self.current_test_results['mac_server_verified'] = False

    def _verify_mac_on_server_sync(self, mac):
        """同步方式在服务器上验证MAC地址"""
        try:
            # 如果是返工模式，跳过MES验证
            if config_manager.is_rework():
                self.log_message.emit("   返工模式，跳过MES验证")
                return True

            # MAC三模式查重：根据服务器地址判断走本地DB、CSV还是远程API
            database_url = config_manager.get_database_url()
            if '110.2' in database_url:
                # 本地数据库查重模式（110.2服务器）
                self.log_message.emit(f"   使用本地数据库查重模式")
                from sql import MySqlOper
                db = MySqlOper()
                try:
                    mac_exists = db.check_mac_in_db(mac)
                    if mac_exists:
                        self.log_message.emit(f"   MAC验证失败: {mac} 已经重复")
                        return False
                    else:
                        # 第一阶段只查重不录入，录入在第二阶段（所有测试PASS后）执行
                        self.log_message.emit(f"    MAC验证通过: {mac}")
                        return True
                finally:
                    db.close()
            elif database_url.strip().upper() in ('DEFAULT', 'LOCAL') or database_url.strip() == '':
                # CSV本地查重模式（DEFAULT/LOCAL模式）
                self.log_message.emit(f"   使用CSV本地查重模式")
                is_available = self._check_mac_in_csv(mac)
                if is_available:
                    self.log_message.emit(f"    MAC验证通过: {mac}")
                    return True
                else:
                    self.log_message.emit(f"   MAC验证失败: {mac} 已经重复")
                    return False
            else:
                # 远程API查重模式（30服务器等）
                self.log_message.emit(f"   MES验证MAC: {mac}")
                is_valid = self.server.check_mac_in_self_check(mac)
                if is_valid:
                    self.log_message.emit(f"    MAC验证通过: {mac}")
                    return True
                else:
                    self.log_message.emit(f"   MAC验证失败: {mac} 已经重复")
                    return False

        except Exception as e:
            error_msg = f"MAC验证异常: {str(e)}"
            self.log_message.emit(f"   {error_msg}")
            log_manager.write_run_log(error_msg, 'ERROR')
            return False

    def check_firmware(self):
        """单独检测固件版本"""
        if not self.is_connected():
            self.log_message.emit("串口未连接")
            return

        # 先进行设备连通性测试
        if not self.check_device_connectivity():
            return

        threading.Thread(target=self._check_firmware_internal, daemon=True).start()

    def _check_firmware_internal(self):
        """内部固件版本检测"""
        start_time = time.time()
        test_name = "固件版本检测"

        # 初始化详细时间记录
        time_details = {
            'device_response': 0, # 设备响应时间
            'data_process': 0,    # 数据处理时间
            'version_check': 0    # 版本校验时间
        }

        try:
            # 记录指令发送开始时间
            cmd_start = time.time()

            #self.log_message.emit("   发送固件版本查询指令...")

            # 获取固件版本（包含串口通信时间）
            version = self.serial_comm.get_firmware_version(timeout=config_manager.get_firmware_test_timeout())
            response_time = time.time()
            time_details['device_response'] = round(response_time - cmd_start, 4)

            if version:
                # 数据处理阶段开始
                process_start = time.time()
                self.log_message.emit(f"   Read FW_version: {version}")

                # 获取期望的固件版本
                expected_version = config_manager.get_expected_firmware_version()
                check_start = time.time()
                version_matched = (version == expected_version) if expected_version else True
                check_end = time.time()

                time_details['data_process'] = round(check_start - process_start, 4)
                time_details['version_check'] = round(check_end - check_start, 4)

                if version_matched:
                    self.log_message.emit(f"   Verify Info: 固件版本一致 (标定版本: {expected_version})")
                    result = "PASS"
                else:
                    self.log_message.emit(f"   Verify Info: 固件版本不一致(标定版本: {expected_version})")
                    result = "FAIL"

                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time

                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit(f"   Test Result: {result}")

                self.firmware_checked.emit(version, version_matched)
                self.current_test_results['firmware'] = version
                self.current_test_results['firmware_success'] = True
                self.current_test_results['firmware_version_matched'] = version_matched

                # 添加空行分隔
                self.log_message.emit("")
            else:
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time

                self.log_message.emit("   Read FW_version: 无响应")
                self.log_message.emit("   Verify Info: 无法获取固件版本")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("   Test Result: FAIL")

                self.firmware_checked.emit("", False)
                self.current_test_results['firmware'] = ""
                self.current_test_results['firmware_success'] = False
                self.current_test_results['firmware_version_matched'] = False

                # 添加空行分隔
                self.log_message.emit("")

        except Exception as e:
            test_time = round(time.time() - start_time, 3)
            self.test_times[test_name] = test_time
            self.log_message.emit(f"   检测异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("   Test Result: FAIL")

            self.firmware_checked.emit("", False)
            self.current_test_results['firmware'] = ""
            self.current_test_results['firmware_success'] = False
            self.current_test_results['firmware_version_matched'] = False

            # 添加空行分隔
            self.log_message.emit("")

    def check_gyro(self):
        """单独检测陀螺仪"""
        if not self.is_connected():
            self.log_message.emit("串口未连接")
            return

        # 先进行设备连通性测试
        if not self.check_device_connectivity():
            return

        threading.Thread(target=self._check_gyro_internal, daemon=True).start()

    def _check_gyro_internal(self):
        """内部陀螺仪检测 (新版本 - 支持6个参数校准)"""
        start_time = time.time()
        test_name = "陀螺仪校准"
        try:
            self.log_message.emit("   发送陀螺仪校准启动指令...")

            # 调用新的校准方法
            gyro_data = self.serial_comm.get_gyro_calibration(
                timeout=config_manager.get_gyro_test_timeout()
            )

            if gyro_data and len(gyro_data) == 6:
                # 提取6个原始值 (key与parse_gyro_calibration_data返回的一致)
                raw_acc_x = gyro_data.get('acc_x', 'N/A')
                raw_gyro_x = gyro_data.get('gyro_x', 'N/A')
                raw_acc_y = gyro_data.get('acc_y', 'N/A')
                raw_gyro_y = gyro_data.get('gyro_y', 'N/A')
                raw_acc_z = gyro_data.get('acc_z', 'N/A')
                raw_gyro_z = gyro_data.get('gyro_z', 'N/A')

                # 物理量换算
                # 加速度: raw * 9.807 / 4096 (m/s²)
                x_accel = round(raw_acc_x * 9.807 / 4096, 6) if isinstance(raw_acc_x, (int, float)) else 'N/A'
                y_accel = round(raw_acc_y * 9.807 / 4096, 6) if isinstance(raw_acc_y, (int, float)) else 'N/A'
                z_accel = round(raw_acc_z * 9.807 / 4096, 6) if isinstance(raw_acc_z, (int, float)) else 'N/A'
                # 角速度: raw * π / (2048 * 180) (rad/s)
                x_gyro = round(raw_gyro_x * 3.14159265358979323846 / (32 * 180), 6) if isinstance(raw_gyro_x, (int, float)) else 'N/A'
                y_gyro = round(raw_gyro_y * 3.14159265358979323846 / (32 * 180), 6) if isinstance(raw_gyro_y, (int, float)) else 'N/A'
                z_gyro = round(raw_gyro_z * 3.14159265358979323846 / (32 * 180), 6) if isinstance(raw_gyro_z, (int, float)) else 'N/A'
                log_manager.write_run_log(f"陀螺仪校准解析后数据:acc_x:{x_accel}, acc_y:{y_accel} ,acc_z: {z_accel} ,gyro_x: {x_gyro} ,gyro_y: {y_gyro} , gyro_z: {z_gyro}", 'DEBUG')
                self.log_message.emit(f"   Read Gyro_value:")
                self.log_message.emit(f"      X轴: 加速度={x_accel} m/s², 角速度={x_gyro} rad/s")
                self.log_message.emit(f"      Y轴: 加速度={y_accel} m/s², 角速度={y_gyro} rad/s")
                self.log_message.emit(f"      Z轴: 加速度={z_accel} m/s², 角速度={z_gyro} rad/s")

                # 获取陀螺仪范围配置
                ranges = config_manager.get_gyro_ranges()

                # 验证每个值是否在范围内 (使用换算后的值比较)
                x_accel_valid = ranges['x_accel']['min'] <= x_accel <= ranges['x_accel']['max'] if isinstance(x_accel, (int, float)) else False
                x_gyro_valid = ranges['x_gyro']['min'] <= x_gyro <= ranges['x_gyro']['max'] if isinstance(x_gyro, (int, float)) else False
                y_accel_valid = ranges['y_accel']['min'] <= y_accel <= ranges['y_accel']['max'] if isinstance(y_accel, (int, float)) else False
                y_gyro_valid = ranges['y_gyro']['min'] <= y_gyro <= ranges['y_gyro']['max'] if isinstance(y_gyro, (int, float)) else False
                z_accel_valid = ranges['z_accel']['min'] <= z_accel <= ranges['z_accel']['max'] if isinstance(z_accel, (int, float)) else False
                z_gyro_valid = ranges['z_gyro']['min'] <= z_gyro <= ranges['z_gyro']['max'] if isinstance(z_gyro, (int, float)) else False

                all_valid = (x_accel_valid and x_gyro_valid and
                            y_accel_valid and y_gyro_valid and
                            z_accel_valid and z_gyro_valid)

                # 生成分析信息
                if all_valid:
                    gyro_analysis = "所有参数正常"
                    self.log_message.emit(f"   Verify Info: 陀螺仪校准值全部在正常范围内")
                    result = "PASS"
                else:
                    # 详细说明哪些值超出范围
                    failed_items = []
                    if not x_accel_valid: failed_items.append(f"X轴加速度({x_accel})")
                    if not x_gyro_valid: failed_items.append(f"X轴角速度({x_gyro})")
                    if not y_accel_valid: failed_items.append(f"Y轴加速度({y_accel})")
                    if not y_gyro_valid: failed_items.append(f"Y轴角速度({y_gyro})")
                    if not z_accel_valid: failed_items.append(f"Z轴加速度({z_accel})")
                    if not z_gyro_valid: failed_items.append(f"Z轴角速度({z_gyro})")

                    gyro_analysis = f"超限: {', '.join(failed_items)}"
                    self.log_message.emit(f"   Verify Info: 以下校准值超出正常范围: {', '.join(failed_items)}")
                    result = "FAIL"

                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit(f"   Test Result: {result}")

                # 发射信号 (传递6个参数)
                self.gyro_checked.emit(gyro_data, all_valid)

                # 保存测试结果 (新格式 - 保存全部6个值)
                self.current_test_results['gyro_x_accel'] = x_accel
                self.current_test_results['gyro_x_gyro'] = x_gyro
                self.current_test_results['gyro_y_accel'] = y_accel
                self.current_test_results['gyro_y_gyro'] = y_gyro
                self.current_test_results['gyro_z_accel'] = z_accel
                self.current_test_results['gyro_z_gyro'] = z_gyro
                self.current_test_results['gyro_success'] = all_valid
                self.current_test_results['gyro_analysis'] = gyro_analysis  # 保存分析信息

                # 添加空行分隔
                self.log_message.emit("")
            else:
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time

                self.log_message.emit("   Read Gyro_value: 无响应或数据不完整")
                self.log_message.emit("   Verify Info: 无法获取完整的陀螺仪校准数据")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("   Test Result: FAIL")

                self.gyro_checked.emit({}, False)
                self.current_test_results['gyro_x_accel'] = ""
                self.current_test_results['gyro_x_gyro'] = ""
                self.current_test_results['gyro_y_accel'] = ""
                self.current_test_results['gyro_y_gyro'] = ""
                self.current_test_results['gyro_z_accel'] = ""
                self.current_test_results['gyro_z_gyro'] = ""
                self.current_test_results['gyro_success'] = False
                self.current_test_results['gyro_analysis'] = "无响应或数据不完整"  # 失败原因

                # 添加空行分隔
                self.log_message.emit("")

        except Exception as e:
            test_time = round(time.time() - start_time, 3)
            self.test_times[test_name] = test_time
            self.log_message.emit(f"   检测异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("   Test Result: FAIL")

            self.gyro_checked.emit({}, False)
            self.current_test_results['gyro_x_accel'] = ""
            self.current_test_results['gyro_x_gyro'] = ""
            self.current_test_results['gyro_y_accel'] = ""
            self.current_test_results['gyro_y_gyro'] = ""
            self.current_test_results['gyro_z_accel'] = ""
            self.current_test_results['gyro_z_gyro'] = ""
            self.current_test_results['gyro_success'] = False
            self.current_test_results['gyro_analysis'] = f"检测异常: {str(e)}"  # 异常信息

            # 添加空行分隔
            self.log_message.emit("")

    def check_mic(self):
        """单独检测麦克风"""
        if not self.is_connected():
            self.log_message.emit("串口未连接")
            return

        # 先进行设备连通性测试
        if not self.check_device_connectivity():
            return

        threading.Thread(target=self._check_mic_internal, daemon=True).start()

    def _check_mic_internal(self):
        """MIC功能测试 - 音频采集并与参考音频比对"""
        start_time = time.time()
        try:
            # MIC测试需要在非充电状态下进行
            # 如果RGB和工作电流都未启用，前面没有切3.8V的环节，需要在这里处理
            verify_config = config_manager.get_test_item_verify_config()
            rgb_enabled = verify_config.get('rgb', False)
            work_current_enabled = verify_config.get('work_current', False)

            if not rgb_enabled and not work_current_enabled:
                # PCBA模式：切换BLU2输出为3.8V（成品模式没有BLU2电流仪，跳过）
                if config_manager.is_pcba() and self.blu_handler:
                    self.blu_handler.set_voltage(3800)
                    log_manager.write_run_log("[MIC测试] PCBA模式：BLU2切换为3.8V输出，等待稳定", 'INFO')
                    time.sleep(1)
                # 弹窗提示操作员断开充电（使用MIC专用信号）
                self.request_mic_charger_prompt.emit()
                self.log_message.emit("   Waiting for charger disconnect...")
                log_manager.write_run_log("[MIC测试] Waiting for charger disconnect...")

                # 轮询等待充电断开
                charge_timeout = config_manager.get_rgb_test_timeout()  # 复用RGB超时配置
                charge_start = time.time()
                charge_disconnected = False

                while time.time() - charge_start < charge_timeout:
                    if not self.checking:  # F12中断检查
                        self.work_current_prompt_closed.emit()  # 复用关闭信号（共用dialog变量）
                        self.log_message.emit("")
                        return

                    try:
                        battery_info = self.serial_comm.get_battery_level(timeout=2)
                        if battery_info is None:
                            log_manager.write_run_log("[MIC测试] get_battery_level返回None，继续轮询")
                            time.sleep(0.2)
                            continue
                        if battery_info.get('charging_code') == 0:
                            charge_disconnected = True
                            self.log_message.emit("   Charger disconnected, starting MIC test...")
                            log_manager.write_run_log("[MIC测试] Charger disconnected.")
                            self.work_current_prompt_closed.emit()  # 关闭弹窗（复用关闭信号）
                            time.sleep(0.1)  # 给主线程处理关闭信号的时间
                            time.sleep(0.5)  # 避开插拔毛刺
                            break
                        else:
                            charging_code = battery_info.get('charging_code', 'N/A')
                            log_manager.write_run_log(
                                f"[MIC测试]充电检查: charging_code={charging_code}, "
                                f"已等待{time.time()-charge_start:.1f}秒"
                            )
                    except Exception as e:
                        log_manager.write_run_log(f"[MIC测试]充电检查异常: {str(e)}", 'ERROR')
                    time.sleep(0.2)

                if not charge_disconnected:
                    # 超时仍未断开充电
                    log_manager.write_run_log(f"[MIC测试] 超时未检测到充电断开", 'WARNING')
                    self.work_current_prompt_closed.emit()  # 确保弹窗关闭
                    time.sleep(0.1)
                    test_time = round(time.time() - start_time, 2)
                    self.test_times["MIC测试"] = test_time
                    self.current_test_results['mic_success'] = False
                    self.log_message.emit("   Read MIC_similarity: N/A")
                    self.log_message.emit("   Verify Info: 超时未检测到断开充电")
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit("Test Result: FAIL")
                    self.log_message.emit("")
                    self.mic_checked.emit("0", False)
                    return

            # 获取超时配置
            timeout = config_manager.get_mic_test_timeout()

            # 调用底层麦克风测试（采集+解码+比对）
            result = self.serial_comm.test_microphone(timeout=timeout)

            snr_fail_msg = None
            snr_value = None
            if isinstance(result, tuple):
                if len(result) == 3:
                    status, score, extra = result
                    if status == 'PASS':
                        # PASS时第三个元素为snr_value（float）
                        snr_value = extra
                    else:
                        # FAIL时第三个元素为snr_fail_msg（str）
                        snr_fail_msg = extra
                else:
                    status, score = result
            else:
                status = result
                score = 0.0

            passed = (status == 'PASS')
            threshold = config_manager.get_mic_threshold()

            self.current_test_results['mic_success'] = passed
            self.current_test_results['mic_score'] = round(score, 2)
            self.current_test_results['mic_snr'] = round(snr_value, 2) if snr_value is not None else None

            test_time = round(time.time() - start_time, 2)
            self.test_times["MIC测试"] = test_time

            self.log_message.emit(f"   Read MIC_similarity: {score:.2f}分")
            if passed and snr_value is not None:
                verify_info_line = f"   Verify Info: 音频相似度{score:.2f}, 阈值>={threshold}, SNR: {snr_value:.2f} dB, PASS"
            else:
                verify_info_line = f"   Verify Info: 音频相似度{score:.2f}, 阈值>={threshold}, {'PASS' if passed else 'FAIL'}"
            self.log_message.emit(verify_info_line)
            if snr_fail_msg:
                self.log_message.emit(f"   Verify Info: {snr_fail_msg}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit(f"Test Result: {'PASS' if passed else 'FAIL'}")
            self.log_message.emit("")

            self.mic_checked.emit(f"{score:.2f}", passed)

        except Exception as e:
            self.current_test_results['mic_success'] = False
            test_time = round(time.time() - start_time, 2)
            self.test_times["MIC测试"] = test_time
            self.log_message.emit(f"   Read MIC_similarity: ERROR")
            self.log_message.emit(f"   Verify Info: MIC测试异常: {e}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")
            self.mic_checked.emit("0", False)

    def check_current(self):
        """单独检测电流"""
        if not self.is_connected():
            self.log_message.emit("串口未连接")
            return

        # 先进行设备连通性测试
        if not self.check_device_connectivity():
            return

        threading.Thread(target=self._check_current_internal, daemon=True).start()

    def _check_current_internal(self):
        """内部电流检测 - 占位，后续实现"""
        self.log_message.emit("[电流检测] 测试项占位，跳过")
        self.current_test_results['current_success'] = True

    def init_blu_on_startup(self):
        """软件启动时初始化BLU设备（PCBA模式必须初始化，因为PCBA依赖电流仪5V供电）"""
        if not config_manager.is_pcba():
            return True
        result = self._init_blu_device()
        if not result:
            self.log_message.emit('<span style="color: #CC8800; font-weight: bold;">警告：BLU2电流测量设备初始化失败，请检查设备连接！PCBA无法供电！</span>')
        return result

    def _init_blu_device(self):
        """初始化BLU2电流测量设备"""
        if not BLU_AVAILABLE:
            log_manager.write_run_log("BLU2模块未安装，电流测试将不可用", 'WARNING')
            return False
        try:
            self.blu_handler = BLUHandler(target_voltage=5000)
            if self.blu_handler.is_initialized:
                log_manager.write_run_log("BLU2电流测量设备初始化成功", 'INFO')
                return True
            else:
                log_manager.write_run_log("BLU2电流测量设备初始化失败", 'ERROR')
                self.blu_handler = None
                return False
        except Exception as e:
            log_manager.write_run_log(f"BLU2初始化异常: {e}", 'ERROR')
            self.blu_handler = None
            return False

    def _check_charge_current_internal(self):
        """充电电流测试"""
        start_time = time.time()
        test_name = "充电电流"

        # 检查BLU设备
        if not self.blu_handler:
            self.log_message.emit("   Read Charge_current: N/A")
            self.log_message.emit("   Verify Info: BLU2设备未初始化，跳过")
            self.log_message.emit("   Test Time: 0秒")
            self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")
            self.current_test_results['charge_current_success'] = False
            return

        try:
            # 检查电池是否满电（满电时无法充电，测试数据不准确）
            battery_info = self.serial_comm.get_battery_level(timeout=3)
            if battery_info:
                battery_level = battery_info.get('battery_level', 0)
                log_manager.write_run_log(f"[充电电流] 当前电量: {battery_level}%", 'INFO')
                if battery_level == 255:
                    # 0xFF表示设备正在计算电量（可能受电量归零影响），跳过满电检查，继续充电测试
                    log_manager.write_run_log("[充电电流] 电量返回0xFF(设备正在计算)，跳过满电检查，继续充电测试", 'INFO')
                    self.log_message.emit("   Read Battery: [充电电流] 电量返回0xFF(设备正在计算)，跳过满电检查，继续充电测试")
                elif battery_level > 94:
                    self.current_test_results['charge_current_success'] = False
                    test_time = round(time.time() - start_time, 2)
                    self.test_times[test_name] = test_time
                    log_manager.write_run_log(f"[充电电流] 电池接近满电({battery_level}%)，无法测试充电电流", 'WARNING')
                    fail_msg = '<span style="color: red; font-weight: bold;">当前接入电池接近满电，请更换非满电电池</span>'
                    self.log_message.emit(f"   Read Battery: {battery_level}%")
                    self.log_message.emit("   Verify Info: 当前接入电池接近满电，请更换非满电电池")
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit("Test Result: FAIL")
                    self.log_message.emit("")
                    return
            else:
                # 获取电量失败时，记录警告但继续测试（不阻塞）
                log_manager.write_run_log("[充电电流] 获取电量失败，继续进行充电测试", 'WARNING')

            thresholds = config_manager.get_current_thresholds()
            charge_min = thresholds['charge']['min']
            charge_max = thresholds['charge']['max']
            log_manager.write_run_log(f"[充电电流] 阈值范围: [{charge_min}-{charge_max}]mA", 'INFO')

            # 打开供电
            target_voltage = self.blu_handler.target_voltage
            self.blu_handler.turn_on_power(timeout=3)
            log_manager.write_run_log(f"[充电电流] BLU2打开供电（目标电压{target_voltage}mV）", 'DEBUG')
            #time.sleep(1)  # 等待充电电路稳定（1秒）

            # 测量充电电流
            currents, powers = self.blu_handler.measure_power(duration=3)

            if currents and len(currents) > 0:
                # µA转mA，取平均值
                avg_current_mA = round(sum(currents) / len(currents) / 1000, 2)

                # 判定
                passed = charge_min <= avg_current_mA <= charge_max
                self.current_test_results['charge_current'] = avg_current_mA
                self.current_test_results['charge_current_success'] = passed

                # PCBA模式保持供电（后续测试仍需BLU2供电），成品模式关闭供电
                if not config_manager.is_pcba():
                    self.blu_handler.turn_off_power()
                    log_manager.write_run_log(f"BLU2供电已关闭，等待充电电路释放...", 'INFO')
                    log_manager.write_run_log(f"[充电电流] BLU2供电已关闭", 'DEBUG')
                    time.sleep(1)  # 等待项圈充电检测电路释放（1秒）

                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                result_str = 'PASS' if passed else 'FAIL'
                charge_voltage = self.blu_handler.target_voltage
                self.current_test_results['charge_voltage'] = charge_voltage
                log_manager.write_run_log(f"[充电电流] 测量完成: {len(currents)}个数据点, 平均电流={avg_current_mA}mA, 电压={charge_voltage}mV", 'INFO')
                log_manager.write_run_log(f"[充电电流] 判定: {avg_current_mA}mA, 范围[{charge_min}-{charge_max}]mA, 结果: {'PASS' if passed else 'FAIL'}", 'INFO')
                self.log_message.emit(f"   Read Charge_voltage: {charge_voltage}mV")
                self.log_message.emit(f"   Read Charge_current: {avg_current_mA}mA")
                if result_str == 'PASS':
                    self.log_message.emit(f"   Verify Info: 充电电流{avg_current_mA}mA, 范围[{charge_min}-{charge_max}], {result_str}")
                else:
                    self.log_message.emit(f"   Verify Info: 充电电流{avg_current_mA}mA, 范围[{charge_min}-{charge_max}],可能电池满电,请更换电池重试! {result_str}")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit(f"Test Result: {result_str}")
            else:
                self.current_test_results['charge_current_success'] = False
                # PCBA模式保持供电，成品模式关闭供电
                if not config_manager.is_pcba():
                    self.blu_handler.turn_off_power()
                    log_manager.write_run_log(f"[充电电流] BLU2供电已关闭（无数据）", 'DEBUG')
                    time.sleep(1)
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit("   Read Charge_current: N/A")
                self.log_message.emit("   Verify Info: 无法获取充电电流数据")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")

            self.log_message.emit("")

        except Exception as e:
            self.current_test_results['charge_current_success'] = False
            if not config_manager.is_pcba():
                try:
                    self.blu_handler.turn_off_power()
                    time.sleep(1)  # 等待项圈充电检测电路释放（1秒）
                except:
                    pass
            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time
            log_manager.write_run_log(f"[充电电流] 测试异常: {e}", 'ERROR')
            self.log_message.emit(f"   Read Charge_current: ERROR")
            self.log_message.emit(f"   Verify Info: 充电电流测试异常: {e}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")


    def _check_work_current_internal(self):
        """工作电流测试"""
        start_time = time.time()
        test_name = "工作电流"

        # 检查BLU设备
        if not self.blu_handler:
            self.log_message.emit("   Read Work_current: N/A")
            self.log_message.emit("   Verify Info: BLU2设备未初始化，跳过")
            self.log_message.emit("   Test Time: 0秒")
            self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")
            self.current_test_results['work_current_success'] = False
            return

        try:
            thresholds = config_manager.get_current_thresholds()
            work_min = thresholds['work']['min']
            work_max = thresholds['work']['max']
            log_manager.write_run_log(f"[工作电流] 阈值范围: [{work_min}-{work_max}]mA", 'INFO')

            # ===== 场景C：仅工作电流（RGB未启用）时，需要自己提示断开充电 =====
            verify_config = config_manager.get_test_item_verify_config()
            rgb_enabled = verify_config.get('rgb', False)

            if not rgb_enabled:
                # PCBA模式：切换BLU2输出为3.8V（停止充电状态），然后等待稳定
                if config_manager.is_pcba() and self.blu_handler:
                    self.blu_handler.set_voltage(3800)
                    log_manager.write_run_log("[工作电流] PCBA模式：BLU2切换为3.8V输出，等待稳定", 'INFO')
                    time.sleep(1)
                # 仅工作电流模式：RGB弹窗未出现过，需要自己提示操作员操作治具开关
                self.request_work_current_prompt.emit()
                self.log_message.emit("   Waiting for charger disconnect...")
                log_manager.write_run_log("WorkCurrent: Waiting for charger disconnect...")

                charge_timeout = config_manager.get_rgb_test_timeout()  # 复用RGB超时配置
                charge_start = time.time()
                charge_disconnected = False

                while time.time() - charge_start < charge_timeout:
                    if not self.checking:  # F12中断检查
                        self.work_current_prompt_closed.emit()
                        self.log_message.emit("")
                        return

                    try:
                        battery_info = self.serial_comm.get_battery_level(timeout=2)
                        if battery_info is None:
                            log_manager.write_run_log("WorkCurrent: get_battery_level返回None，继续轮询")
                            time.sleep(0.2)
                            continue
                        if battery_info.get('charging_code') == 0:
                            charge_disconnected = True
                            self.log_message.emit("   Charger disconnected, starting work current measurement...")
                            log_manager.write_run_log("WorkCurrent: Charger disconnected.")
                            log_manager.write_run_log(f"[工作电流] 充电断开确认", 'INFO')
                            self.work_current_prompt_closed.emit()  # 关闭弹窗
                            time.sleep(0.1)  # 给主线程处理关闭信号的时间
                            time.sleep(0.5)  # 避开插拔毛刺
                            break
                        else:
                            charging_code = battery_info.get('charging_code', 'N/A')
                            log_manager.write_run_log(
                                f"WorkCurrent充电检查: charging_code={charging_code}, "
                                f"已等待{time.time()-charge_start:.1f}秒"
                            )
                    except Exception as e:
                        log_manager.write_run_log(f"WorkCurrent充电检查异常: {str(e)}", 'ERROR')
                    time.sleep(0.2)

                if not charge_disconnected:
                    # 超时仍未断开充电
                    log_manager.write_run_log(f"[工作电流] 超时未检测到充电断开", 'WARNING')
                    self.work_current_prompt_closed.emit()  # 确保弹窗关闭
                    time.sleep(0.1)  # 给主线程处理关闭信号的时间
                    test_time = round(time.time() - start_time, 2)
                    self.test_times[test_name] = test_time
                    self.log_message.emit("   Read Work_current: N/A")
                    self.log_message.emit("   Verify Info: 超时未检测到断开充电")
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit("Test Result: FAIL")
                    self.log_message.emit("")
                    self.current_test_results['work_current_success'] = False
                    return

            # ===== 正式测量工作电流 =====
            # 工作电流测试不需要BLU2供电，项圈通过内置电池工作，
            # BLU2串联在电池回路中直接测量电流即可
            log_manager.write_run_log(f"[工作电流] 开始BLU2测量", 'DEBUG')
            currents, powers = self.blu_handler.measure_power(duration=3)

            if currents and len(currents) > 0:
                # µA转mA，取平均值
                avg_current_mA = round(sum(currents) / len(currents) / 1000, 2)
                # 电压：µV转mV，取平均值
                avg_voltage_mV = round(sum(powers) / len(powers) / 1000, 2) if powers and len(powers) > 0 else 0

                # 判定
                passed = work_min <= avg_current_mA <= work_max
                self.current_test_results['work_current'] = avg_current_mA
                self.current_test_results['work_current_success'] = passed
                self.current_test_results['work_voltage'] = avg_voltage_mV

                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                result_str = 'PASS' if passed else 'FAIL'
                log_manager.write_run_log(f"[工作电流] 测量完成: 平均电流={avg_current_mA}mA, 平均电压={avg_voltage_mV}mV", 'INFO')
                log_manager.write_run_log(f"[工作电流] 判定: {avg_current_mA}mA, 范围[{work_min}-{work_max}]mA, 结果: {'PASS' if passed else 'FAIL'}", 'INFO')
                self.log_message.emit(f"   Read Work_actual_voltage: {avg_voltage_mV}mV")
                self.log_message.emit(f"   Read Work_current: {avg_current_mA}mA")
                self.log_message.emit(f"   Verify Info: 工作电流{avg_current_mA}mA, 范围[{work_min}-{work_max}], {result_str}")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit(f"Test Result: {result_str}")
            else:
                self.current_test_results['work_current_success'] = False
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit("   Read Work_current: N/A")
                self.log_message.emit("   Verify Info: 无法获取工作电流数据")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")

            self.log_message.emit("")

        except Exception as e:
            # 关闭工作电流弹窗
            self.work_current_prompt_closed.emit()

            self.current_test_results['work_current_success'] = False
            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time
            log_manager.write_run_log(f"[工作电流] 测试异常: {e}", 'ERROR')
            self.log_message.emit(f"   Read Work_current: ERROR")
            self.log_message.emit(f"   Verify Info: 工作电流测试异常: {e}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")

    def _check_audio_loudness_internal(self):
        """音频响度测试 - 使用 pyloudnorm (ITU-R BS.1770) 测量 LUFS"""
        start_time = time.time()
        test_name = "音频响度"
        audio_loudness_timeout = config_manager.get_audio_loudness_timeout()
        try:
            # 延迟导入依赖库
            try:
                pass
            except ImportError:
                self.log_message.emit("   [音频响度] 缺少依赖库 pyloudnorm/soundfile，请安装")
                self.current_test_results['audio_loudness_success'] = False
                return

            # self.log_message.emit(f"[音频响度] ========== 开始音频响度测试 ==========")
            log_manager.write_run_log(f"[音频响度] ========== 开始音频响度测试 ==========", 'INFO')

            # 音频文件路径
            from pathlib import Path
            voice_dir = _get_app_dir() / "voice"
            caiji_path = voice_dir / "caiji.wav"
            yuanshi_path = voice_dir / "金机.wav"

            # 检查采集音频是否存在
            if not caiji_path.exists():
                log_manager.write_run_log(f"[音频响度] 文件不存在: {caiji_path}", 'WARNING')
                self.log_message.emit("   Read Captured_Loudness: N/A")
                self.log_message.emit("   Verify Info: MIC测试未执行或音频文件不存在")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.log_message.emit("")
                self.current_test_results['audio_loudness_success'] = False
                return

            # 检查参考音频是否存在
            if not yuanshi_path.exists():
                log_manager.write_run_log(f"[音频响度] 文件不存在: {yuanshi_path}", 'WARNING')
                self.log_message.emit("   Read Reference_Loudness: N/A")
                self.log_message.emit("   Verify Info: 参考音频文件 金机.wav 不存在")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.log_message.emit("")
                self.current_test_results['audio_loudness_success'] = False
                return

            # 超时检查（读取音频文件前）
            if time.time() - start_time > audio_loudness_timeout:
                self.log_message.emit("   Verify Info: 音频响度测试超时")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.log_message.emit("")
                self.current_test_results['audio_loudness_success'] = False
                return

            # 读取参考音频并测量响度
            yuanshi_data, yuanshi_rate = sf.read(str(yuanshi_path))
            meter_ref = pyln.Meter(yuanshi_rate)
            yuanshi_lufs = meter_ref.integrated_loudness(yuanshi_data)
            log_manager.write_run_log(f"[音频响度] 参考音频: {yuanshi_path} | 响度: {round(yuanshi_lufs, 2)} LUFS | 采样率: {yuanshi_rate}Hz", 'DEBUG')

            # 超时检查（读取采集音频前）
            if time.time() - start_time > audio_loudness_timeout:
                self.log_message.emit("   Verify Info: 音频响度测试超时")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.log_message.emit("")
                self.current_test_results['audio_loudness_success'] = False
                return

            # 读取采集音频并测量响度
            caiji_data, caiji_rate = sf.read(str(caiji_path))
            meter_cap = pyln.Meter(caiji_rate)
            caiji_lufs = meter_cap.integrated_loudness(caiji_data)
            log_manager.write_run_log(f"[音频响度] 采集音频: {caiji_path} | 响度: {round(caiji_lufs, 2)} LUFS | 采样率: {caiji_rate}Hz", 'DEBUG')

            # 检查静音情况 (-inf)
            import math
            if math.isinf(yuanshi_lufs) or math.isinf(caiji_lufs):
                log_manager.write_run_log(f"[音频响度] 检测到静音: 参考={yuanshi_lufs} LUFS, 采集={caiji_lufs} LUFS", 'WARNING')
                self.log_message.emit(f"   Read Reference_Loudness: {yuanshi_lufs} LUFS")
                self.log_message.emit(f"   Read Captured_Loudness: {caiji_lufs} LUFS")
                self.log_message.emit("   Verify Info: 检测到静音音频（响度为 -inf），FAIL")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.log_message.emit("")
                self.current_test_results['audio_loudness_success'] = False
                self.current_test_results['audio_loudness_value'] = 0
                self.current_test_results['audio_loudness_ref'] = ''
                self.current_test_results['audio_loudness_test'] = ''
                return

            # 计算响度差异
            loudness_diff = round(abs(caiji_lufs - yuanshi_lufs), 2)

            # 从配置读取阈值
            thresholds = config_manager.get_audio_loudness_thresholds()
            value = thresholds.get('value', 6.0)
            threshold = thresholds.get('threshold', 2.0)

            # 判定: 响度差异 <= threshold 则 PASS
            passed = loudness_diff <= threshold
            result_str = 'PASS' if passed else 'FAIL'

            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time

            # 日志输出
            self.log_message.emit(f"   Read Reference_Loudness: {round(yuanshi_lufs, 2)} LUFS")
            self.log_message.emit(f"   Read Captured_Loudness: {round(caiji_lufs, 2)} LUFS")
            self.log_message.emit(f"   Read Loudness_Diff: {loudness_diff} LUFS")
            self.log_message.emit(f"   Verify Info: 响度差异 {loudness_diff} LUFS, 阈值 ≤{threshold} LUFS, {result_str}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit(f"Test Result: {result_str}")
            self.log_message.emit("")
            log_manager.write_run_log(f"[音频响度] 响度差异: {loudness_diff} LUFS | 阈值: ≤{threshold} LUFS | 结果: {result_str}", 'INFO')

            # 写入结果
            self.current_test_results['audio_loudness_success'] = passed
            self.current_test_results['audio_loudness_value'] = loudness_diff
            self.current_test_results['audio_loudness_ref'] = round(yuanshi_lufs, 2)
            self.current_test_results['audio_loudness_test'] = round(caiji_lufs, 2)

        except Exception as e:
            self.current_test_results['audio_loudness_success'] = False
            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time
            log_manager.write_run_log(f"[音频响度] 测试异常: {e}", 'ERROR')
            self.log_message.emit(f"   Verify Info: 音频响度测试异常: {e}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            self.log_message.emit("")

    def _check_battery_level_internal(self):
        """电量测试"""
        start_time = time.time()
        test_name = "电量测试"
        try:
            timeout = config_manager.get_battery_test_timeout()

            # 如果启用了电量归零测试，读到电量=0时需要循环等待设备恢复真实值
            # 电量归零后设备需要约25秒才能恢复真实电量，期间读取值为0
            verify_config = config_manager.get_test_item_verify_config()
            battery_reset_enabled = verify_config.get('battery_reset', False)

            result = self.serial_comm.get_battery_level(timeout=timeout)

            # 若启用了电量归零且读到255(0xFF,设备正在计算)，循环重试直到超时或读到有效值
            if battery_reset_enabled and result and result.get('battery_level', 0) == 255:
                log_manager.write_run_log("[电量测试] 电量返回0xFF（设备正在计算，受电量归零影响），等待设备恢复真实电量...", 'INFO')
                self.log_message.emit("   Waiting for battery level recovery (0xFF)...")
                while time.time() - start_time < timeout:
                    if not self.checking:
                        break
                    time.sleep(1)
                    result = self.serial_comm.get_battery_level(timeout=timeout)
                    if result and result.get('battery_level', 0) != 255:
                        log_manager.write_run_log(f"[电量测试] 电量恢复: {result.get('battery_level')}%, 已等待{time.time()-start_time:.1f}秒", 'INFO')
                        break
                    else:
                        log_manager.write_run_log(f"[电量测试] 电量仍为0xFF(正在计算)，已等待{time.time()-start_time:.1f}秒，继续等待...", 'DEBUG')

            if result:
                level = result.get('battery_level', 0)
                charging = result.get('charging_code', 0)
                thresholds = config_manager.get_battery_level_thresholds()
                min_val = thresholds.get('min', 0)
                max_val = thresholds.get('max', 100)
                success = min_val <= level <= max_val
                # 三态判定：
                #   成功且在阈值内 → success=True, low_warning=False, query_failed=False
                #   成功但低于阈值 → success=False, low_warning=True,  query_failed=False（不影响总体）
                #   获取失败       → success=False, low_warning=False, query_failed=True（影响总体）
                battery_low_warning = (not success) and (level < min_val)
                self.current_test_results['battery_low_warning'] = battery_low_warning
                self.current_test_results['battery_query_failed'] = False

                self.current_test_results['battery_level'] = level
                self.current_test_results['battery_charging'] = charging
                self.current_test_results['battery_level_success'] = success

                status = "充电中" if charging == 1 else "未充电"
                # 三态显示：PASS / 低电量 / FAIL
                if success:
                    result_str = "PASS"
                elif battery_low_warning:
                    result_str = "低电量"
                else:
                    result_str = "FAIL"
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time

                self.log_message.emit(f"   Read Battery_level: {level}% ({status})")
                self.log_message.emit(f"   Verify Info: 电量{level}%, 范围[{min_val}-{max_val}], {result_str}")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                # UI 带颜色输出
                if success:
                    self.log_message.emit("Test Result: PASS")
                elif battery_low_warning:
                    self.log_message.emit("Test Result: <font color='orange'>低电量</font>")
                else:
                    self.log_message.emit("Test Result: FAIL")
                self.battery_checked.emit(level, success)
            else:
                self.current_test_results['battery_level_success'] = False
                self.current_test_results['battery_query_failed'] = True   # 获取失败，影响总体判定
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time

                self.log_message.emit("   Read Battery_level: 无响应")
                self.log_message.emit("   Verify Info: 无法获取电量数据")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.battery_checked.emit(0, False)
            # 添加空行分隔
            self.log_message.emit("")
        except Exception as e:
            self.current_test_results['battery_level_success'] = False
            self.current_test_results['battery_query_failed'] = True   # 异常视为获取失败，影响总体判定
            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time

            self.log_message.emit(f"   Read Battery_level: 异常")
            self.log_message.emit(f"   Verify Info: 电量测试异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            self.battery_checked.emit(0, False)
            # 添加空行分隔
            self.log_message.emit("")

    def _check_rssi_internal(self):
        """RSSI测试"""
        start_time = time.time()
        test_name = "RSSI测试"
        try:
            result = self.serial_comm.get_rssi(timeout=config_manager.get_rssi_test_timeout())
            if result:
                rssi = result.get('rssi', -127)
                connected = result.get('connected', False)
                threshold = config_manager.get_rssi_threshold()
                success = rssi >= threshold  # RSSI越大信号越好

                self.current_test_results['rssi_value'] = rssi
                self.current_test_results['rssi_connected'] = connected
                self.current_test_results['rssi_success'] = success

                conn_str = "已连接" if connected else "未连接"
                result_str = "PASS" if success else "FAIL"
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time

                self.log_message.emit(f"   Read RSSI_value: {rssi}dBm ({conn_str})")
                self.log_message.emit(f"   Verify Info: RSSI={rssi}dBm, 阈值>={threshold}, {result_str}")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit(f"Test Result: {result_str}")
                self.rssi_checked.emit(rssi, success)
            else:
                self.current_test_results['rssi_success'] = False
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time

                self.log_message.emit("   Read RSSI_value: 无响应")
                self.log_message.emit("   Verify Info: 无法获取RSSI数据")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("Test Result: FAIL")
                self.rssi_checked.emit(-127, False)
            # 添加空行分隔
            self.log_message.emit("")
        except Exception as e:
            self.current_test_results['rssi_success'] = False
            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time

            self.log_message.emit(f"   Read RSSI_value: 异常")
            self.log_message.emit(f"   Verify Info: RSSI测试异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            self.rssi_checked.emit(-127, False)
            # 添加空行分隔
            self.log_message.emit("")

    def _check_battery_reset_internal(self):
        """电量读值归零测试（独立执行时需先等待断开充电）"""
        start_time = time.time()
        test_name = "电量归零"
        try:
            # ===== 阶段1：等待断开充电 =====
            # 发出弹窗信号请求用户断开充电
            self.request_battery_reset_prompt.emit()
            self.log_message.emit("   Waiting for charger disconnect...")
            log_manager.write_run_log("[电量归零] Waiting for charger disconnect...", 'INFO')

            charge_timeout = config_manager.get_rgb_test_timeout()  # 复用RGB超时配置
            charge_start = time.time()
            charge_disconnected = False

            while time.time() - charge_start < charge_timeout:
                if not self.checking:  # F12中断检查
                    self.battery_reset_prompt_closed.emit()
                    self.log_message.emit("")
                    return

                try:
                    battery_info = self.serial_comm.get_battery_level(timeout=2)
                    if battery_info is None:
                        log_manager.write_run_log("[电量归零] get_battery_level返回None，继续轮询")
                        time.sleep(0.2)
                        continue
                    if battery_info.get('charging_code') == 0:
                        charge_disconnected = True
                        self.log_message.emit("   Charger disconnected, executing battery reset...")
                        log_manager.write_run_log("[电量归零] Charger disconnected.", 'INFO')
                        self.battery_reset_prompt_closed.emit()  # 关闭弹窗
                        time.sleep(0.1)  # 给主线程处理关闭信号的时间
                        time.sleep(0.5)  # 避开插拔毛刺
                        break
                    else:
                        charging_code = battery_info.get('charging_code', 'N/A')
                        log_manager.write_run_log(
                            f"[电量归零]充电检查: charging_code={charging_code}, "
                            f"已等待{time.time()-charge_start:.1f}秒"
                        )
                except Exception as e:
                    log_manager.write_run_log(f"[电量归零]充电检查异常: {str(e)}", 'ERROR')
                time.sleep(0.2)

            if not charge_disconnected:
                # 超时仍未断开充电
                log_manager.write_run_log("[电量归零] 超时未检测到充电断开", 'WARNING')
                self.battery_reset_prompt_closed.emit()  # 确保弹窗关闭
                time.sleep(0.1)
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.current_test_results['battery_reset_success'] = False
                self.log_message.emit("   Verify Info: 超时未检测到断开充电")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("   Test Result: FAIL")
                self.log_message.emit("")
                return

            # ===== 阶段2：执行电量归零 =====
            self.log_message.emit("   发送电量归零指令...")
            log_manager.write_run_log("电量归零测试: 发送SET指令到ATTR_BATTERY_RESET(0x701A)", 'INFO')

            timeout = config_manager.get_battery_to_zero_timeout()
            result = self.serial_comm.battery_reset_to_zero(timeout=timeout)

            self.current_test_results['battery_reset_success'] = result
            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time

            if result:
                self.log_message.emit("   Verify Info: 电量归零设置成功")
                log_manager.write_run_log("电量归零测试: 收到STS回复，设置成功", 'INFO')
            else:
                self.log_message.emit("   Verify Info: 电量归零设置失败（超时或错误回复）")
                log_manager.write_run_log("电量归零测试: 未收到正确STS回复，设置失败", 'ERROR')

            self.log_message.emit(f"   Test Time: {test_time}秒")
            result_str = "PASS" if result else "FAIL"
            self.log_message.emit(f"Test Result: {result_str}")
            # 添加空行分隔
            self.log_message.emit("")
        except Exception as e:
            self.current_test_results['battery_reset_success'] = False
            test_time = round(time.time() - start_time, 2)
            self.test_times[test_name] = test_time

            log_manager.write_run_log(f"电量归零测试异常: {str(e)}", 'ERROR')
            self.log_message.emit(f"   Verify Info: 电量归零测试异常 - {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("Test Result: FAIL")
            # 确保弹窗关闭
            try:
                self.battery_reset_prompt_closed.emit()
            except Exception:
                pass
            # 添加空行分隔
            self.log_message.emit("")

    def _check_temperature_internal(self):
        """内部充电温度检测"""
        start_time = time.time()
        test_name = "充电温度检测"

        try:
            self.log_message.emit("   发送充电温度查询指令...")

            # 调用serial_comm获取温度（现在返回字典包含status_code和temperature）
            temp_result = self.serial_comm.get_charging_temperature(
                timeout=config_manager.get_current_test_timeout()
            )

            if temp_result is not None:
                status_code = temp_result.get('status_code', 0xFF)
                status_text = temp_result.get('status_text', '未知')
                temperature = temp_result.get('temperature', 0.0)

                # 根据状态码判定
                if status_code == 0x02:
                    # 分压电阻脱落，NTC无法工作 → 直接FAIL
                    self.log_message.emit(f"   Read Temperature: NTC故障（分压电阻脱落）")
                    self.log_message.emit(f"   Verify Info: 分压电阻脱落，NTC无法正常工作")

                    test_time = round(time.time() - start_time, 2)
                    self.test_times[test_name] = test_time
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit(f"   Test Result: FAIL")

                    self.current_test_results['temperature_value'] = None
                    self.current_test_results['temperature_success'] = False
                    self.current_test_results['temperature_status'] = 'ntc_fault'
                    self.temperature_checked.emit(0.0, False)
                    self.log_message.emit("")
                    return False

                elif status_code == 0x0F:
                    # 未开始检测 → 直接FAIL
                    self.log_message.emit(f"   Read Temperature: 未开始检测")
                    self.log_message.emit(f"   Verify Info: 未正确充电，温度检测未启动")

                    test_time = round(time.time() - start_time, 2)
                    self.test_times[test_name] = test_time
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit(f"   Test Result: FAIL")

                    self.current_test_results['temperature_value'] = None
                    self.current_test_results['temperature_success'] = False
                    self.current_test_results['temperature_status'] = 'not_charging'
                    self.temperature_checked.emit(0.0, False)
                    self.log_message.emit("")
                    return False

                elif status_code == 0x01:
                    # 超过上限温度 → 直接FAIL
                    self.log_message.emit(f"   Read Temperature: {temperature:.2f}℃")
                    self.log_message.emit(f"   Verify Info: 超过上限温度")

                    test_time = round(time.time() - start_time, 2)
                    self.test_times[test_name] = test_time
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit(f"   Test Result: FAIL")

                    self.current_test_results['temperature_value'] = temperature
                    self.current_test_results['temperature_success'] = False
                    self.current_test_results['temperature_status'] = 'overheat'
                    self.temperature_checked.emit(temperature, False)
                    self.log_message.emit("")
                    return False

                else:
                    # 0x00(正常) → 正常做范围校验
                    thresholds = config_manager.get_temperature_thresholds()
                    temp_ok = thresholds['min'] <= temperature <= thresholds['max']

                    self.log_message.emit(f"   Read Temperature: {temperature:.2f}℃")
                    if temp_ok:
                        self.log_message.emit(f"   Verify Info: 温度正常 ({thresholds['min']}~{thresholds['max']}℃)")
                    else:
                        self.log_message.emit(f"   Verify Info: 温度超出范围 ({thresholds['min']}~{thresholds['max']}℃)")

                    result = "PASS" if temp_ok else "FAIL"
                    test_time = round(time.time() - start_time, 2)
                    self.test_times[test_name] = test_time
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit(f"   Test Result: {result}")

                    self.current_test_results['temperature_value'] = temperature
                    self.current_test_results['temperature_success'] = temp_ok
                    self.current_test_results['temperature_status'] = 'normal' if status_code == 0x00 else 'overheat'
                    self.temperature_checked.emit(temperature, temp_ok)
                    self.log_message.emit("")
                    return temp_ok
            else:
                # 无响应处理（通信失败）
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit("   Read Temperature: 无响应")
                self.log_message.emit("   Verify Info: 无法获取充电温度")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("   Test Result: FAIL")

                self.current_test_results['temperature_value'] = None
                self.current_test_results['temperature_success'] = False
                self.current_test_results['temperature_status'] = 'no_response'
                self.temperature_checked.emit(0.0, False)
                self.log_message.emit("")
                return False

        except Exception as e:
            test_time = round(time.time() - start_time, 3)
            self.test_times[test_name] = test_time
            self.log_message.emit(f"   检测异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("   Test Result: FAIL")

            self.current_test_results['temperature_value'] = None
            self.current_test_results['temperature_success'] = False
            self.current_test_results['temperature_status'] = 'exception'
            self.temperature_checked.emit(0.0, False)
            self.log_message.emit("")
            return False

    def check_rgb(self):
        """单独检测RGB灯"""
        try:
            if not self.is_connected():
                self.log_message.emit("串口未连接")
                return

            # 先进行设备连通性测试
            if not self.check_device_connectivity():
                return

            threading.Thread(target=self._check_rgb_internal, daemon=True).start()
        except Exception as e:
            logger.error(f"check_rgb异常: {e}")
            self.log_message.emit(f"RGB检测启动异常: {str(e)}")

    def set_rgb_confirmation_result(self, result):
        """设置RGB确认结果（由controller在主线程中调用）"""
        self.rgb_confirmation_result = result
        self.rgb_confirmation_event.set()  # 通知等待的线程

    def _check_rgb_internal(self):
        """内部RGB灯检测 - 先等待断开充电，再循环点亮红绿蓝"""
        start_time = time.time()
        test_name = "RGB灯检测"

        try:
            # 获取电量归零配置
            verify_config = config_manager.get_test_item_verify_config()
            battery_reset_enabled = verify_config.get('battery_reset', False)

            # 获取RGB超时时间（从配置文件）
            rgb_timeout = config_manager.get_rgb_test_timeout()

            # 根据是否同时开启电量归零，确定弹窗提示文字
            if battery_reset_enabled:
                prompt_text = "请断开充电，将进行电量校准和RGB灯测试"
            else:
                prompt_text = "请断开充电，随后观察设备上的RGB灯"

            # 重置Event和结果
            self.rgb_confirmation_event.clear()
            self.rgb_confirmation_result = False

            # 立即发射信号，请求controller在主线程中显示对话框（按钮初始禁用）
            self.rgb_dialog_ready.clear()
            self.request_rgb_confirmation.emit(rgb_timeout, prompt_text)

            # 等待对话框准备就绪（由controller在创建dialog后set）
            self.rgb_dialog_ready.wait(timeout=5)

            # PCBA模式：切换BLU2输出为3.8V（停止充电状态），然后等待稳定
            if config_manager.is_pcba() and self.blu_handler:
                self.blu_handler.set_voltage(3800)
                log_manager.write_run_log("[RGB] PCBA模式：BLU2切换为3.8V输出，等待稳定", 'INFO')
                time.sleep(1)

            # ===== 阶段1：等待断开充电（此阶段不发RGB指令，避免串口冲突） =====
            self.log_message.emit("   Waiting for charger disconnect...")
            log_manager.write_run_log("Waiting for charger disconnect...")
            charge_disconnected = False

            while time.time() - start_time < rgb_timeout:
                if not self.checking:
                    self.log_message.emit("   RGB测试被中断")
                    break

                # 检查用户是否已经在弹框上操作（异常按钮在禁用期间不可点击，但超时会触发）
                if self.rgb_confirmation_event.is_set():
                    break

                try:
                    battery_info = self.serial_comm.get_battery_level(timeout=2)
                    if battery_info is None:
                        logger.warning("get_battery_level返回None，继续轮询")
                        time.sleep(0.2)
                        continue
                    if battery_info.get('charging_code') == 0:
                        charge_disconnected = True
                        self.log_message.emit("   Charger disconnected, enabling RGB test...")
                        log_manager.write_run_log("Charger disconnected, enabling RGB test...")
                        # 通知controller启用弹框按钮
                        self.rgb_charge_disconnected.emit()
                        break
                    else:
                        charging_code = battery_info.get('charging_code', 'N/A') if battery_info else 'N/A'
                        log_manager.write_run_log(f"RGB充电检查: charging_code={charging_code}, 已等待{time.time()-start_time:.1f}秒")
                except Exception as e:
                    log_manager.write_run_log(f"{str(e)}", 'ERROR')
                time.sleep(0.2)

            # 如果超时仍未断开充电 → FAIL
            if not charge_disconnected and not self.rgb_confirmation_event.is_set() and self.checking:
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit("   Verify Info: 超时未断开充电")
                self.log_message.emit(f"   Test Time: {test_time}秒")
                self.log_message.emit("   Test Result: FAIL")
                self.rgb_checked.emit({'red': False, 'green': False, 'blue': False}, False)
                self.current_test_results['red_led'] = False
                self.current_test_results['green_led'] = False
                self.current_test_results['blue_led'] = False
                self.current_test_results['rgb_success'] = False
                self.log_message.emit("")
                return

            # 如果已被中断或用户已操作弹框（超时关闭），跳过RGB循环
            if not self.checking or self.rgb_confirmation_event.is_set():
                if not self.checking:
                    # 被F12中断
                    self.log_message.emit("")
                    return
                # 用户已通过弹框超时关闭等方式确认，直接进入结果处理
            else:
                # ===== 电量归零（充电已断开，RGB点灯前执行） =====
                if battery_reset_enabled:
                    self.log_message.emit("   充电已断开，执行电量归零...")
                    log_manager.write_run_log("充电已断开，执行电量归零", 'INFO')
                    timeout = config_manager.get_battery_to_zero_timeout()
                    reset_result = self.serial_comm.battery_reset_to_zero(timeout=timeout)
                    if not reset_result:
                        # 归零失败
                        self.log_message.emit("   电量归零失败")
                        log_manager.write_run_log("电量归零失败", 'ERROR')
                        elapsed = time.time() - start_time
                        self.current_test_results['battery_reset_success'] = False
                        self.test_times["电量归零"] = round(elapsed, 2)
                        self.log_message.emit(f"   Test Time: {round(elapsed, 2)}秒")
                        self.log_message.emit("   Test Result: FAIL")
                        self.log_message.emit("")
                        return
                    else:
                        self.log_message.emit("   电量归零成功")
                        log_manager.write_run_log("电量归零成功", 'INFO')
                        elapsed_reset = time.time() - start_time
                        self.current_test_results['battery_reset_success'] = True
                        self.test_times["电量归零"] = round(elapsed_reset, 2)

                # 重置计时起点，确保RGB点灯+用户确认有完整的超时窗口
                start_time = time.time()

                # ===== 阶段2：RGB循环点亮（充电已断开，串口无冲突） =====
                self.log_message.emit("   Testing the RGB light...")
                log_manager.write_run_log("Testing the RGB light...")
                rgb_colors = [
                    (255, 0, 0, "红灯"),    # 红色
                    (0, 255, 0, "绿灯"),    # 绿色
                    (0, 0, 255, "蓝灯"),    # 蓝色
                ]
                color_hold_time = 0.5   # 期望的总周期时间（发送+显示），秒
                min_display_time = 0.05  # 最小显示时间，确保颜色至少可见
                rgb_loop_failed = False

                while time.time() - start_time < rgb_timeout:
                    if not self.checking:
                        self.log_message.emit("   RGB测试被中断")
                        break

                    if self.rgb_confirmation_event.is_set():
                        break

                    for r, g, b, name in rgb_colors:
                        if not self.checking or time.time() - start_time >= rgb_timeout:
                            break
                        if self.rgb_confirmation_event.is_set():
                            break

                        send_start = time.time()

                        if not self.serial_comm.set_rgb_color(r, g, b, timeout=3):
                            self.log_message.emit(f"   {name}设置失败")
                            rgb_loop_failed = True
                            break

                        # 分离发送与显示时长：用总周期时间减去实际发送耗时，得到剩余显示时间
                        # 避免因发送响应延迟不一致导致颜色切换速度忽快忽慢
                        elapsed = time.time() - send_start
                        remaining_display = max(color_hold_time - elapsed, min_display_time)

                        if self.rgb_confirmation_event.wait(timeout=remaining_display):
                            break

                    if rgb_loop_failed or self.rgb_confirmation_event.is_set():
                        break

                if rgb_loop_failed:
                    test_time = round(time.time() - start_time, 2)
                    self.test_times[test_name] = test_time
                    self.log_message.emit(f"   Test Time: {test_time}秒")
                    self.log_message.emit("   Test Result: FAIL")
                    self.rgb_checked.emit({'red': False, 'green': False, 'blue': False}, False)
                    self.current_test_results['red_led'] = False
                    self.current_test_results['green_led'] = False
                    self.current_test_results['blue_led'] = False
                    self.current_test_results['rgb_success'] = False
                    self.serial_comm.set_rgb_color(0, 0, 0, timeout=3)
                    self.log_message.emit("")
                    return

            # 如果用户还没确认，再等一小段时间
            if not self.rgb_confirmation_event.is_set():
                remaining = max(rgb_timeout - (time.time() - start_time) + 2, 1)
                self.rgb_confirmation_event.wait(timeout=remaining)

            event_triggered = self.rgb_confirmation_event.is_set()

            if not event_triggered:
                self.log_message.emit("   等待用户确认超时")
                user_confirmed_normal = False
            else:
                user_confirmed_normal = self.rgb_confirmation_result

            # 关闭RGB灯
            self.serial_comm.set_rgb_color(0, 0, 0, timeout=3)

            # 根据用户确认结果发出信号
            if user_confirmed_normal:
                self.log_message.emit("   Verify Info: 红灯通过, 绿灯通过, 蓝灯通过")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")

                self.log_message.emit("   Test Result: PASS")
                rgb_data = {'red': True, 'green': True, 'blue': True}
                self.rgb_checked.emit(rgb_data, True)
                self.current_test_results['red_led'] = True
                self.current_test_results['green_led'] = True
                self.current_test_results['blue_led'] = True
                self.current_test_results['rgb_success'] = True
            else:
                self.log_message.emit("   Verify Info: RGB灯显示异常")
                test_time = round(time.time() - start_time, 2)
                self.test_times[test_name] = test_time
                self.log_message.emit(f"   Test Time: {test_time}秒")

                self.log_message.emit("   Test Result: FAIL")
                rgb_data = {'red': False, 'green': False, 'blue': False}
                self.rgb_checked.emit(rgb_data, False)
                self.current_test_results['red_led'] = False
                self.current_test_results['green_led'] = False
                self.current_test_results['blue_led'] = False
                self.current_test_results['rgb_success'] = False

            self.log_message.emit("")

        except Exception as e:
            error_msg = f"RGB检测异常: {str(e)}"
            test_time = round(time.time() - start_time, 3)
            self.test_times[test_name] = test_time
            self.log_message.emit(f"   检测异常: {str(e)}")
            self.log_message.emit(f"   Test Time: {test_time}秒")
            self.log_message.emit("   Test Result: FAIL")
            log_manager.write_run_log(error_msg, 'ERROR')
            self.rgb_checked.emit({'red': False, 'green': False, 'blue': False}, False)
            self.current_test_results['red_led'] = False
            self.current_test_results['green_led'] = False
            self.current_test_results['blue_led'] = False
            self.current_test_results['rgb_success'] = False
            self.log_message.emit("")