import sys
import html as _html

from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot, QTimer, QThread, Qt
from PyQt5.QtWidgets import QMessageBox, QFileDialog, QInputDialog, QLineEdit
from PyQt5.QtSerialPort import QSerialPortInfo
from PyQt5.QtGui import QKeySequence, QTextCharFormat
import datetime
import json
import os
import re
from pathlib import Path

from config_manager import config_manager
from log_manager import log_manager
from logger_config import setup_logger
import datetime
import time
import threading

# 创建模块日志记录器
logger = setup_logger(__name__)


def _get_app_dir():
    """获取应用程序所在目录（兼容PyInstaller打包和开发环境）"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    else:
        return Path(__file__).parent


class SelfCheckController(QObject):
    # 定义信号
    log_signal = pyqtSignal(str)
    status_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int)

    # 检测结果信号
    mac_result_signal = pyqtSignal(str, bool)
    firmware_result_signal = pyqtSignal(str, bool)
    gyro_result_signal = pyqtSignal(dict, bool)
    mic_result_signal = pyqtSignal(str, bool)
    current_result_signal = pyqtSignal(dict, bool)
    rgb_result_signal = pyqtSignal(dict, bool)

    # 服务器验证信号
    mac_server_result_signal = pyqtSignal(bool, str)

    def __init__(self, ui, main_logic):
        super().__init__()
        self.ui = ui
        self.main_logic = main_logic

        # F12按键等待状态
        self.waiting_for_f12 = False

        # 连续测试模式状态
        self.continuous_test_mode = False

        # 串口设置锁定状态（默认锁定）
        self.serial_settings_locked = True

        # 测试日志记录相关
        self.current_test_logs = []  # 当前测试的日志记录
        self.current_test_mac = ""   # 当前测试的MAC地址
        self.current_test_start_time = None  # 当前测试开始时间
        self.current_test_result = ""  # 当前测试结果（PASS/FAIL）

        # 结果显示延迟计时器（可被F12中断）
        self.result_display_timer = None
        self.result_display_waiting = False

        self.setup_connections()
        self.setup_timers()
        self.init_serial_ports()
        self.setup_keyboard_monitoring()
        self.init_batch_info()
        self.update_lock_state()

        # 自动连接串口（从配置文件读取）
        self.auto_connect_serial()

        # PCBA模式：软件启动时初始化BLU设备（提供5V供电）
        if not self.main_logic.init_blu_on_startup():
            QMessageBox.warning(self.ui, "BLU2初始化失败",
                "BLU2电流测量设备初始化失败！\n\n"
                "请检查：\n"
                "1. 电流仪USB是否已连接\n"
                "2. 设备驱动是否正常\n"
                "3. 串口是否被其他程序占用\n\n"
                "电流测试功能将不可用。")

    def setup_connections(self):
        """设置信号槽连接"""
        # 串口控制
        self.ui.connect_btn.clicked.connect(self.connect_serial)
        self.ui.disconnect_btn.clicked.connect(self.disconnect_serial)
        self.ui.lock_unlock_btn.clicked.connect(self.toggle_serial_lock)

        # 自检控制
        self.ui.start_all_btn.clicked.connect(self.start_all_check)
        self.ui.stop_btn.clicked.connect(self.stop_check)

        # 日志控制
        # self.ui.clear_log_btn.clicked.connect(self.clear_log)
        # self.ui.save_log_btn.clicked.connect(self.save_log)

        # 连接主逻辑信号
        self.setup_main_logic_connections()

        # 连接内部信号到UI更新
        self.setup_ui_update_connections()

    def setup_main_logic_connections(self):
        """设置主逻辑信号连接"""
        # 连接状态信号
        self.main_logic.connection_changed.connect(self.on_connection_changed)
        self.main_logic.log_message.connect(self.add_log)
        self.main_logic.progress_changed.connect(self.update_progress)

        # 检测结果信号
        self.main_logic.mac_checked.connect(self.on_mac_result)
        self.main_logic.firmware_checked.connect(self.on_firmware_result)
        self.main_logic.gyro_checked.connect(self.on_gyro_result)
        self.main_logic.mic_checked.connect(self.on_mic_result)
        self.main_logic.current_checked.connect(self.on_current_result)
        self.main_logic.rgb_checked.connect(self.on_rgb_result)

        # 服务器验证结果
        self.main_logic.mac_server_verified.connect(self.on_mac_server_result)

        # 总体测试结果
        self.main_logic.overall_test_completed.connect(self.on_overall_test_completed)

        # 保存完整日志信号
        self.main_logic.save_complete_log.connect(self.on_save_complete_log)

        # RGB确认对话框信号
        self.main_logic.request_rgb_confirmation.connect(self.show_rgb_confirmation_dialog)

        # 工作电流提示弹窗信号（场景C：仅工作电流，不开RGB）
        self.main_logic.request_work_current_prompt.connect(self.show_work_current_prompt)
        self.main_logic.work_current_prompt_closed.connect(self.close_work_current_prompt)

        # MIC测试断开充电提示弹窗信号（RGB和工作电流都未启用时）
        self.main_logic.request_mic_charger_prompt.connect(self.show_mic_charger_prompt)

        # 电量归零断开充电提示弹窗信号（仅电量归零启用、RGB未启用时）
        self.main_logic.request_battery_reset_prompt.connect(self.show_battery_reset_prompt)
        self.main_logic.battery_reset_prompt_closed.connect(self.close_battery_reset_prompt)

        # 低电量提示弹窗信号
        self.main_logic.request_battery_low_prompt.connect(self.show_battery_low_prompt)

        #串口连接丢失信号
        self.main_logic.connection_lost_critical.connect(self.on_connection_lost_critical)

        # 新增检测结果信号
        self.main_logic.temperature_checked.connect(self.on_temperature_result)
        self.main_logic.battery_checked.connect(self.on_battery_result)
        self.main_logic.rssi_checked.connect(self.on_rssi_result)

    def setup_ui_update_connections(self):
        """设置UI更新信号连接"""
        self.log_signal.connect(self.ui.log_text.append)
        self.status_signal.connect(self.ui.status_label.setText)
        self.progress_signal.connect(self.ui.progress_bar.setValue)

        # 检测结果更新
        self.mac_result_signal.connect(self.update_mac_result)
        self.firmware_result_signal.connect(self.update_firmware_result)
        self.gyro_result_signal.connect(self.update_gyro_result)
        self.mic_result_signal.connect(self.update_mic_result)
        self.current_result_signal.connect(self.update_current_result)
        self.rgb_result_signal.connect(self.update_rgb_result)
        self.mac_server_result_signal.connect(self.update_mac_server_result)

    def on_connection_lost_critical(self, error_message):
        QMessageBox.critical(
            self.ui,
            "串口连接丢失",f"{error_message}."
        )
        sys.exit(1)

    def setup_timers(self):
        """设置定时器"""
        # 串口扫描定时器
        self.port_scan_timer = QTimer()
        self.port_scan_timer.timeout.connect(self.scan_serial_ports)
        self.port_scan_timer.start(3000)  # 每3秒扫描一次

        # 统计信息更新定时器
        self.statistics_timer = QTimer()
        self.statistics_timer.timeout.connect(self.update_statistics)
        self.statistics_timer.start(5000)  # 每5秒更新一次统计信息

        # 结果显示延迟计时器
        self.result_display_timer = QTimer()
        self.result_display_timer.timeout.connect(self._on_result_display_timeout)
        self.result_display_timer.setSingleShot(True)  # 单次触发

    def init_serial_ports(self):
        """初始化串口列表"""
        self.scan_serial_ports()
        # 初始化统计信息
        self.update_statistics()

    def init_batch_info(self):
        """初始化批次信息显示"""
        from config_manager import config_manager

        # 设置批次号
        batch_name = config_manager.get_batch_name()
        self.ui.batch_name_value.setText(batch_name)

        # 设置产品型号
        # 填充产品型号下拉框
        model_list = config_manager.get_model_list()
        combo = self.ui.product_name_value
        combo.blockSignals(True)
        combo.clear()
        for model_name, _ in model_list:
            combo.addItem(model_name)
        # 设置当前选中项
        current = config_manager.get_product_name()
        idx = combo.findText(current)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        combo.blockSignals(False)
        combo.currentTextChanged.connect(self.on_product_changed)

        # product_model = config_manager.get_product_model()
        # self.ui.product_model_value.setText(product_model)

        # 设置工作模式
        if config_manager.is_rework():
            mode_text = "返工模式"
            mode_color = "color: orange; font-weight: bold;"
        else:
            mode_text = "正常生产"
            mode_color = "color: green; font-weight: bold;"

        self.ui.work_mode_value.setText(mode_text)
        self.ui.work_mode_value.setStyleSheet(mode_color)

        # 设置产品类型
        if config_manager.is_pcba():
            type_text = "项圈PCBA"
            type_color = "color: blue; font-weight: bold;"
        else:
            type_text = "项圈成品"
            type_color = "color: green; font-weight: bold;"

        self.ui.product_type_value.setText(type_text)
        self.ui.product_type_value.setStyleSheet(type_color)

    def on_product_changed(self, product_name):
        """产品型号切换时验证密码"""
        password, ok = QInputDialog.getText(
            self.ui, "管理员", "请输入密码:", QLineEdit.Normal
        )
        if ok and password == "admin123":
            config_manager.set_current_product(product_name)
        else:
            if ok:  # 输入了但密码错误
                QMessageBox.warning(self.ui, "密码错误", "密码不正确，型号切换已取消！")
            # 还原到上一个选中项
            combo = self.ui.product_name_value
            combo.blockSignals(True)
            combo.setCurrentText(config_manager.get_product_name())
            combo.blockSignals(False)

    def update_lock_state(self):
        """更新串口锁定状态"""
        is_connected = self.main_logic.is_connected()

        if self.serial_settings_locked:
            # 锁定状态：禁用所有串口相关控件
            self.ui.port_combo.setEnabled(False)
            self.ui.baudrate_combo.setEnabled(False)
            self.ui.connect_btn.setEnabled(False)
            self.ui.disconnect_btn.setEnabled(False)
            self.ui.lock_unlock_btn.setText("解锁串口设置")
            self.ui.lock_unlock_btn.setStyleSheet("background-color:#3B82F6; color: white; font-weight: bold;")
        else:
            # 解锁状态：启用串口选择和连接/断开按钮，显示解锁图标
            # 但要检查是否已连接，如果已连接则仍然禁用相应按钮
            self.ui.port_combo.setEnabled(not is_connected)
            self.ui.baudrate_combo.setEnabled(not is_connected)
            self.ui.connect_btn.setEnabled(not is_connected)
            self.ui.disconnect_btn.setEnabled(is_connected)
            self.ui.lock_unlock_btn.setText("锁定串口设置")
            self.ui.lock_unlock_btn.setStyleSheet("background-color: #2B6296; color: white; font-weight: bold;")

        # 更新自检按钮状态：只有串口连接成功且已锁定时，才能开始自检
        can_start_test = is_connected and self.serial_settings_locked
        self.ui.start_all_btn.setEnabled(can_start_test)

        # 如果状态不满足开始自检的条件，同时禁用停止按钮
        if not can_start_test:
            self.ui.stop_btn.setEnabled(False)

    @pyqtSlot()
    def toggle_serial_lock(self):
        """切换串口锁定状态"""
        try:
            logger.debug(f"解锁按钮被点击，当前锁定状态: {self.serial_settings_locked}")

            if self.serial_settings_locked:
                # 当前是锁定状态，要解锁需要验证密码
                logger.debug("当前处于锁定状态，开始验证密码...")
                if self.verify_unlock_password():
                    self.serial_settings_locked = False
                    self.update_lock_state()
                    self.add_log("串口设置已解锁")
                    logger.debug("密码验证成功，已解锁")
                else:
                    # 密码错误，保持锁定状态
                    self.add_log("密码错误，串口设置保持锁定")
                    logger.debug("密码验证失败，保持锁定")
            else:
                # 当前是解锁状态，直接锁定
                logger.debug("当前处于解锁状态，直接锁定...")
                self.serial_settings_locked = True
                self.update_lock_state()
                self.add_log("串口设置已锁定")
                logger.debug("已锁定")

        except Exception as e:
            logger.debug(f"toggle_serial_lock 方法出现异常: {e}")
            QMessageBox.critical(self.ui, "错误", f"解锁操作失败: {str(e)}")
            import traceback
            traceback.print_exc()

    def verify_unlock_password(self):
        """验证解锁密码"""
        try:
            logger.debug("开始密码验证对话框...")
            password, ok = QInputDialog.getText(
                self.ui,
                "串口解锁验证",
                "请输入解锁密码:",
                QLineEdit.Normal  # 普通文本模式，显示输入的字符
            )

            if ok:
                # 设置默认密码
                correct_password = "admin123"
                if password == correct_password:
                    logger.debug("密码验证成功")
                    return True
                else:
                    logger.debug("密码验证失败")
                    QMessageBox.warning(
                        self.ui,
                        "密码错误",
                        "密码不正确，无法解锁串口设置！\n\n"
                    )
                    return False
            else:
                # 用户取消输入
                logger.debug("用户取消了密码输入")
                return False

        except Exception as e:
            logger.debug(f"verify_unlock_password 方法出现异常: {e}")
            QMessageBox.critical(self.ui, "错误", f"密码验证过程中出现错误: {str(e)}")
            import traceback
            traceback.print_exc()
            return False

    def setup_keyboard_monitoring(self):
        """设置键盘监听"""
        # 为主窗口安装事件过滤器以捕获键盘事件
        self.ui.installEventFilter(self)

    def eventFilter(self, obj, event):
        """事件过滤器，用于捕获F12按键"""
        if event.type() == event.KeyPress:
            if event.key() == Qt.Key_F12:
                if self.waiting_for_f12 or self.result_display_waiting:
                    self.on_f12_pressed()
                return True
        return super().eventFilter(obj, event)

    def on_f12_pressed(self):
        """处理F12按键按下事件"""
        # ===== 新增：检查是否正在上传MES，防止中断导致乱码 =====
        if hasattr(self.main_logic, 'mes_uploading') and self.main_logic.mes_uploading:
            self.add_log("警告：正在上传测试结果到MES，请稍等...")
            self.add_log("提示：上传完成后会自动进入等待状态，届时可按F12开始下次测试")
            log_manager.write_run_log("F12被按下但MES正在上传，已阻止中断", 'WARNING')
            return

        # 如果正在结果显示等待期间，中断计时器并立即开始下一次测试
        if self.result_display_waiting:
            self.result_display_timer.stop()
            self.result_display_waiting = False
            self.add_log("检测到F12按键，中断结果显示，立即开始下一次测试...")
            #self._set_waiting_for_next_test_and_clear_log()
            self._set_starting_for_next_test_and_clear_log()

            return

        if self.waiting_for_f12:
            self.waiting_for_f12 = False

            # 初始化测试记录
            self.current_test_logs = []
            self.current_test_mac = ""
            self.current_test_result = ""
            self.current_test_start_time = datetime.datetime.now()
            self.clear_log()
            self.add_log("Testing...")

            # 在连续测试模式下，按F12时清理之前的测试结果显示
            if self.continuous_test_mode:
                self.clear_test_results_display()

            # 更新状态显示
            self.status_signal.emit("状态: 测试进行中...")

            # 设置测试中的显示状态
            self.reset_overall_result_display()

            # 开始测试
            self.main_logic.start_all_check()

    @pyqtSlot(int, str)
    def show_rgb_confirmation_dialog(self, timeout_seconds, prompt_text):
        """显示RGB确认对话框（在主线程中）"""
        from main_logic import RGBConfirmDialog

        # 在主线程中创建并显示对话框
        dialog = RGBConfirmDialog(timeout_seconds, parent=self.ui, prompt_text=prompt_text)

        # 连接main_logic的充电断开信号到dialog的启用按钮方法
        # 充电检测由main_logic工作线程中的_check_rgb_internal负责
        self.main_logic.rgb_charge_disconnected.connect(dialog.enable_buttons)

        # 通知主逻辑线程对话框已准备好
        self.main_logic.rgb_dialog_ready.set()

        dialog.exec_()

        # 断开信号连接，防止dialog销毁后信号仍尝试调用
        self.main_logic.rgb_charge_disconnected.disconnect(dialog.enable_buttons)

        # 获取用户选择结果
        result = dialog.get_result()

        # 通知main_logic线程结果
        self.main_logic.set_rgb_confirmation_result(result)

    @pyqtSlot()
    def show_work_current_prompt(self):
        """显示工作电流提示框（纴提示，无按钮，充电断开后自动消失）"""
        # 如果已有弹窗，先关闭
        self.close_work_current_prompt()

        from PyQt5.QtWidgets import QMessageBox
        self.work_current_dialog = QMessageBox(self.ui)
        self.work_current_dialog.setWindowTitle("工作电流测试")
        self.work_current_dialog.setText("请在工装上将项圈断开充电！\n\n检测到断开充电后将自动开始测量...")
        self.work_current_dialog.setStandardButtons(QMessageBox.NoButton)  # 无按钮
        self.work_current_dialog.setModal(False)  # 非模态，不阻塞后台线程轮询
        self.work_current_dialog.show()
        # 强制处理事件队列，确保窗口确实显示
        from PyQt5.QtCore import QCoreApplication
        QCoreApplication.processEvents()

    @pyqtSlot()
    def close_work_current_prompt(self):
        """关闭工作电流提示框"""
        if hasattr(self, 'work_current_dialog') and self.work_current_dialog:
            try:
                self.work_current_dialog.close()
                self.work_current_dialog.deleteLater()
            except Exception:
                pass
            finally:
                self.work_current_dialog = None

    @pyqtSlot()
    def show_mic_charger_prompt(self):
        """显示MIC测试断开充电提示框（纯提示，无按钮，充电断开后自动消失）"""
        # 复用同一个dialog变量，先关闭旧的
        self.close_work_current_prompt()

        from PyQt5.QtWidgets import QMessageBox
        self.work_current_dialog = QMessageBox(self.ui)
        self.work_current_dialog.setWindowTitle("MIC测试准备")
        self.work_current_dialog.setText("请断开充电，MIC测试需要在非充电状态下进行")
        self.work_current_dialog.setStandardButtons(QMessageBox.NoButton)  # 无按钮
        self.work_current_dialog.setModal(False)  # 非模态，不阻塞后台线程轮询
        self.work_current_dialog.show()
        # 强制处理事件队列，确保窗口确实显示
        from PyQt5.QtCore import QCoreApplication
        QCoreApplication.processEvents()

    @pyqtSlot()
    def show_battery_reset_prompt(self):
        """显示电量归零断开充电提示框（纯提示，无按钮，充电断开后自动消失）"""
        # 先关闭已有的弹窗
        self.close_battery_reset_prompt()

        from PyQt5.QtWidgets import QMessageBox
        self.battery_reset_dialog = QMessageBox(self.ui)
        self.battery_reset_dialog.setWindowTitle("电量校准")
        self.battery_reset_dialog.setText("请断开充电进行电量校准")
        self.battery_reset_dialog.setStandardButtons(QMessageBox.NoButton)  # 无按钮
        self.battery_reset_dialog.setModal(False)  # 非模态，不阻塞后台线程轮询
        self.battery_reset_dialog.show()
        # 强制处理事件队列，确保窗口确实显示
        from PyQt5.QtCore import QCoreApplication
        QCoreApplication.processEvents()

    @pyqtSlot()
    def close_battery_reset_prompt(self):
        """关闭电量归零提示框"""
        if hasattr(self, 'battery_reset_dialog') and self.battery_reset_dialog:
            try:
                self.battery_reset_dialog.close()
                self.battery_reset_dialog.deleteLater()
            except Exception:
                pass
            finally:
                self.battery_reset_dialog = None

    @pyqtSlot(int)
    def show_battery_low_prompt(self, battery_level):
        """显示低电量提示弹窗（不影响总体判定，仅提示用户充电）"""
        from PyQt5.QtWidgets import QMessageBox
        msg = QMessageBox(self.ui)
        msg.setWindowTitle("低电量提示")
        msg.setText(f"项圈设备电量较低（{battery_level}%），请测试完成后将项圈设备拿去充电！")
        msg.setIcon(QMessageBox.Warning)
        msg.setStandardButtons(QMessageBox.Ok)
        msg.setStyleSheet("QLabel { font-size: 18px; } QPushButton { font-size: 16px; min-width: 80px; min-height: 30px; }")
        msg.exec_()

    @pyqtSlot()
    def scan_serial_ports(self):
        """扫描可用串口"""
        if not self.main_logic.is_connected():
            current_text = self.ui.port_combo.currentText()
            self.ui.port_combo.clear()

            ports = QSerialPortInfo.availablePorts()
            port_names = [port.portName() for port in ports]

            self.ui.port_combo.addItems(port_names)

            # 恢复之前选择的串口
            if current_text in port_names:
                self.ui.port_combo.setCurrentText(current_text)

            # 更新锁定状态（确保串口选择组件的启用状态正确）
            self.update_lock_state()

    @pyqtSlot()
    def connect_serial(self):
        """连接串口"""
        # 检查串口设置是否已锁定
        if self.serial_settings_locked:
            QMessageBox.warning(
                self.ui,
                "操作被锁定",
                "串口设置已锁定！\n请先点击解锁按钮并输入正确密码才能连接串口。"
            )
            return

        port = self.ui.port_combo.currentText()
        baudrate = int(self.ui.baudrate_combo.currentText())

        if not port:
            QMessageBox.warning(self.ui, "警告", "请选择串口")
            return

        success = self.main_logic.connect_serial(port, baudrate)
        if success:
            self.add_log("请点击'锁定串口设置'按钮后才能开始自检")
        else:
            QMessageBox.critical(self.ui, "错误", "串口连接失败")

    @pyqtSlot()
    def disconnect_serial(self):
        """断开串口"""
        self.main_logic.disconnect_serial()

    def auto_connect_serial(self):
        """自动连接串口（从配置文件读取端口和波特率）"""
        from config_manager import config_manager

        # 从配置文件获取串口和波特率
        port = config_manager.get_com_port()
        baudrate = config_manager.get_baudrate()

        logger.debug(f"[自动连接] 尝试连接串口: {port}, 波特率: {baudrate}")

        # 尝试连接
        success = self.main_logic.connect_serial(port, baudrate)

        if not success:
            # 连接失败，弹出提示并退出程序
            error_msg = (
                f"串口连接失败！\n\n"
                f"串口: {port}\n"
                f"波特率: {baudrate}\n\n"
                f"可能的原因：\n"
                f"• 串口不存在或已被占用\n"
                f"• 设备未上电或未正确连接\n"
                f"• 串口配置错误\n\n"
                f"请检查配置文件 CONFIG/config.ini 中的以下参数：\n"
                f"• communication_com = {port}\n"
                f"• communication_baudrate = {baudrate}\n\n"
                f"点击确定后程序将退出。"
            )

            QMessageBox.critical(self.ui, "串口连接失败", error_msg)
            logger.debug(f"[自动连接] 串口连接失败，程序退出")

            # 退出程序
            import sys
            sys.exit(1)
        else:
            logger.debug(f"[自动连接] 串口连接成功: {port}")
            self.add_log(f"串口自动连接成功: {port}")

            # 连接成功后自动锁定串口设置
            self.serial_settings_locked = True
            self.update_lock_state()
            self.add_log("串口设置已自动锁定，可以开始自检")

    @pyqtSlot()
    def start_all_check(self):
        """开始全部自检 - 进入连续测试模式"""
        # 进入连续测试模式
        self.continuous_test_mode = True

        # 禁用开始按钮，启用停止按钮
        self.ui.start_all_btn.setEnabled(False)
        self.ui.stop_btn.setEnabled(True)
        self.ui.product_name_value.setEnabled(False)

        # 设置等待F12状态
        self.waiting_for_f12 = True
        #self.add_log("请按F12键开始测试！")
        #self.add_log("测试完成后将自动等待下一次F12按键")

        # 更新状态显示为等待F12按键启动测试
        self.status_signal.emit("状态:F12按键启动测试")

        # 设置等待F12按键启动测试的显示状态
        style = """QLabel {
    background-color: #17A2B8;
    border: 2px solid #117A8B;
    border-radius: 8px;
    padding: 10px;
    font-size: 40px;
    font-weight: bold;
    color: white;
}"""
        self.ui.overall_result_label.setText("F12按键启动测试")
        self.ui.overall_result_label.setStyleSheet(style)
        self.ui.progress_bar.setValue(0)

    @pyqtSlot()
    def stop_check(self):
        """停止检测 - 退出连续测试模式"""
        # 退出连续测试模式
        self.continuous_test_mode = False

        # 重置F12等待状态
        self.waiting_for_f12 = False

        # 停止结果显示计时器
        if self.result_display_timer.isActive():
            self.result_display_timer.stop()
        self.result_display_waiting = False

        self.main_logic.stop_check()

        # 根据当前状态决定是否启用开始按钮：只有串口连接且已锁定时才启用
        is_connected = self.main_logic.is_connected()
        can_start_test = is_connected and self.serial_settings_locked
        self.ui.start_all_btn.setEnabled(can_start_test)
        self.ui.stop_btn.setEnabled(False)
        self.ui.product_name_value.setEnabled(True)

        # 重置测试结果显示
        self.reset_to_waiting_state()
        #self.add_log("======== 退出连续测试模式 ========")

    @pyqtSlot()
    def check_mac(self):
        """MAC地址检测"""
        self.main_logic.check_mac()
        self.add_log("开始MAC地址检测")

    @pyqtSlot()
    def check_firmware(self):
        """固件版本检测"""
        self.main_logic.check_firmware()
        self.add_log("开始固件版本检测")

    @pyqtSlot()
    def check_gyro(self):
        """陀螺仪检测"""
        self.main_logic.check_gyro()
        self.add_log("开始陀螺仪检测")

    @pyqtSlot()
    def check_mic(self):
        """麦克风检测"""
        self.main_logic.check_mic()
        self.add_log("开始麦克风检测")

    @pyqtSlot()
    def check_current(self):
        """电流检测"""
        self.main_logic.check_current()
        self.add_log("开始电流检测")

    @pyqtSlot()
    def check_rgb(self):
        """RGB灯检测"""
        self.main_logic.check_rgb()
        self.add_log("开始RGB灯检测")

    @pyqtSlot()
    def clear_log(self):
        """清除日志"""
        self.ui.log_text.clear()

    @pyqtSlot()
    def save_log(self):
        """保存日志"""
        filename, _ = QFileDialog.getSaveFileName(
            self.ui, "保存日志",
            f"selfcheck_log_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
            "Text files (*.txt);;All files (*.*)"
        )

        if filename:
            try:
                with open(filename, 'w', encoding='utf-8') as f:
                    f.write(self.ui.log_text.toPlainText())
                QMessageBox.information(self.ui, "成功", f"日志已保存到: {filename}")
            except Exception as e:
                QMessageBox.critical(self.ui, "错误", f"保存日志失败: {str(e)}")

    #装饰器槽函数，内部会进行优化，对于频繁刷新的界面来说，可以保证效率
    @pyqtSlot(bool)
    def on_connection_changed(self, connected):
        """串口连接状态改变"""
        # 连接/断开按钮和串口选择的启用状态要同时考虑连接状态和锁定状态
        if self.serial_settings_locked:
            # 如果锁定，禁用所有串口相关控件
            self.ui.connect_btn.setEnabled(False)
            self.ui.disconnect_btn.setEnabled(False)
            self.ui.port_combo.setEnabled(False)
            self.ui.baudrate_combo.setEnabled(False)
        else:
            # 如果解锁，则根据连接状态决定
            self.ui.connect_btn.setEnabled(not connected)
            self.ui.disconnect_btn.setEnabled(connected)
            self.ui.port_combo.setEnabled(not connected)
            self.ui.baudrate_combo.setEnabled(not connected)

        # 检测按钮状态：只有串口连接成功且已锁定时，才能开始自检
        # 停止按钮始终禁用，只有在开始自检时才启用
        can_start_test = connected and self.serial_settings_locked
        self.ui.start_all_btn.setEnabled(can_start_test)
        self.ui.stop_btn.setEnabled(False)  # 停止按钮默认禁用，开始自检时才启用

        status = "已连接" if connected else "未连接"
        self.status_signal.emit(f"状态: {status}")

    @pyqtSlot(str)
    def add_log(self, message):
        """添加日志"""
        #过滤掉不想要的日志信息
        filter_keywords = [
            "开始全部自检",
            "正在等待设备响应指令",
            "串口设置已自动锁定，可以开始自检",
            "串口连接成功",
            "串口自动连接成功",
            "开始正式检测",
            "发送",
            #"MAC前缀校验",
            #"当前MAC前缀",
            "HK MES验证MAC",
            "【快速失败】",
            "MES数据上传"


        ]

        for keyword in filter_keywords:
            if keyword in message:
                return

        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        # 如果正在测试中，记录日志到当前测试
        if self.current_test_start_time is not None:
            # 检查是否是测试相关的日志
            if self._is_test_related_log(message):
                plain_message = self._remove_html_tags(message)
                self.current_test_logs.append(f"[{timestamp}] {plain_message}")

        # 检测是否包含测试结果，并应用样式
        if "测试结果: PASS" in message:
            # PASS 标绿，字体略大
            styled_message = message.replace("测试结果: PASS",
                '<span style="color: green; font-size: 11pt; font-weight: bold;">测试结果: PASS</span>')
            log_message = f'<span style="color: black;">{styled_message}</span>'
        elif "Test Result: PASS" in message:
            # PASS 标绿，字体略大
            styled_message = message.replace("Test Result: PASS",
                '<span style="color: green; font-size: 11pt; font-weight: bold;">Test Result: PASS</span>')
            log_message = f'<span style="color: black;">{styled_message}</span>'
        elif "测试结果: FAIL" in message:
            # FAIL 标红，字体略大
            styled_message = message.replace("测试结果: FAIL",
                '<span style="color: red; font-size: 11pt; font-weight: bold;">测试结果: FAIL</span>')
            log_message = f'<span style="color: black;">{styled_message}</span>'
        elif "Test Result: FAIL" in message:
            # FAIL 标红，字体略大
            styled_message = message.replace("Test Result: FAIL",
                '<span style="color: red; font-size: 11pt; font-weight: bold;">Test Result: FAIL</span>')
            log_message = f'<span style="color: black;">{styled_message}</span>'
        elif any(tag in message for tag in ('<span', '<font', '<b>', '<i>', '<p')):
            # 消息本身已含 HTML 标签（如总结中的红色 FAIL 行），用黑色包裹以防止颜色泄漏
            log_message = f'<span style="color: black;">{message}</span>'
        else:
            # 普通纯文本消息，转义 HTML 特殊字符后包裹默认颜色，防止颜色从上一段泄漏
            escaped = _html.escape(message)
            # 将前导空格替换为 &nbsp; 以便在 HTML 渲染中保留缩进
            leading_spaces = len(message) - len(message.lstrip(' '))
            if leading_spaces > 0:
                escaped = '&nbsp;' * leading_spaces + escaped[leading_spaces:]
            log_message = f'<span style="color: black;">{escaped}</span>'

        self.log_signal.emit(log_message)

    @pyqtSlot(int)
    def update_progress(self, value):
        """更新进度"""
        self.progress_signal.emit(value)

    @pyqtSlot(str, bool)
    def on_mac_result(self, mac, success):
        """MAC检测结果"""
        # 记录MAC地址用于文件命名
        if mac and mac.strip():
            self.current_test_mac = mac.strip()
        self.mac_result_signal.emit(mac, success)

    @pyqtSlot(str, bool)
    def on_firmware_result(self, version, success):
        """固件版本检测结果"""
        self.firmware_result_signal.emit(version, success)

    @pyqtSlot(dict, bool)
    def on_gyro_result(self, data, success):
        """陀螺仪检测结果"""
        self.gyro_result_signal.emit(data, success)

    @pyqtSlot(str, bool)
    def on_mic_result(self, status, success):
        """麦克风检测结果"""
        self.mic_result_signal.emit(status, success)

    @pyqtSlot(dict, bool)
    def on_current_result(self, data, success):
        """电流检测结果"""
        self.current_result_signal.emit(data, success)

    @pyqtSlot(dict, bool)
    def on_rgb_result(self, data, success):
        """RGB检测结果"""
        self.rgb_result_signal.emit(data, success)

    @pyqtSlot(float, bool)
    def on_temperature_result(self, temperature, success):
        """温度检测结果处理"""
        status = "PASS" if success else "FAIL"
        #self.add_log(f"温度检测: {temperature}℃ - {status}")
        logger.info(f"温度检测: {temperature}℃ - {status}")

    @pyqtSlot(int, bool)
    def on_battery_result(self, level, success):
        """电量检测结果处理"""
        pass

    @pyqtSlot(int, bool)
    def on_rssi_result(self, rssi, success):
        """RSSI检测结果处理"""
        pass

    @pyqtSlot(bool, str)
    def on_mac_server_result(self, success, message):
        """MAC服务器验证结果"""
        self.mac_server_result_signal.emit(success, message)

    @pyqtSlot(str, bool)
    def update_mac_result(self, mac, success):
        """更新MAC检测结果"""
        self.ui.mac_value.setText(mac)
        status_text = "检测成功" if success else "检测失败"
        status_color = "green" if success else "red"
        self.ui.mac_status.setText(status_text)
        self.ui.mac_status.setStyleSheet(f"color: {status_color}; font-weight: bold;")

    @pyqtSlot(str, bool)
    def update_firmware_result(self, version, success):
        """更新固件版本检测结果"""
        self.ui.firmware_value.setText(version)
        status_text = "检测成功" if success else "检测失败"
        status_color = "green" if success else "red"
        self.ui.firmware_status.setText(status_text)
        self.ui.firmware_status.setStyleSheet(f"color: {status_color}; font-weight: bold;")

    @pyqtSlot(dict, bool)
    def update_gyro_result(self, data, success):
        """更新陀螺仪检测结果"""
        self.ui.gyro_x_value.setText(str(data.get('x', '')))
        self.ui.gyro_y_value.setText(str(data.get('y', '')))
        self.ui.gyro_z_value.setText(str(data.get('z', '')))

        status_text = "检测成功" if success else "检测失败"
        status_color = "green" if success else "red"
        self.ui.gyro_status.setText(status_text)
        self.ui.gyro_status.setStyleSheet(f"color: {status_color}; font-weight: bold;")

    @pyqtSlot(str, bool)
    def update_mic_result(self, status, success):
        """更新麦克风检测结果"""
        self.ui.mic_value.setText(status)
        status_text = "检测成功" if success else "检测失败"
        status_color = "green" if success else "red"
        self.ui.mic_status.setText(status_text)
        self.ui.mic_status.setStyleSheet(f"color: {status_color}; font-weight: bold;")

    @pyqtSlot(dict, bool)
    def update_current_result(self, data, success):
        """更新电流检测结果"""
        self.ui.charge_current.setText(str(data.get('charge', '')))
        self.ui.sleep_current.setText(str(data.get('sleep', '')))
        self.ui.work_current.setText(str(data.get('work', '')))

        status_text = "检测成功" if success else "检测失败"
        status_color = "green" if success else "red"
        self.ui.current_status.setText(status_text)
        self.ui.current_status.setStyleSheet(f"color: {status_color}; font-weight: bold;")

    @pyqtSlot(dict, bool)
    def update_rgb_result(self, data, success):
        """更新RGB检测结果"""
        red_status = "正常" if data.get('red', False) else "异常"
        green_status = "正常" if data.get('green', False) else "异常"
        blue_status = "正常" if data.get('blue', False) else "异常"

        self.ui.red_status.setText(red_status)
        self.ui.green_status.setText(green_status)
        self.ui.blue_status.setText(blue_status)

        # 设置颜色
        red_color = "green" if data.get('red', False) else "red"
        green_color = "green" if data.get('green', False) else "red"
        blue_color = "green" if data.get('blue', False) else "red"

        self.ui.red_status.setStyleSheet(f"color: {red_color}; font-weight: bold;")
        self.ui.green_status.setStyleSheet(f"color: {green_color}; font-weight: bold;")
        self.ui.blue_status.setStyleSheet(f"color: {blue_color}; font-weight: bold;")

        status_text = "检测成功" if success else "检测失败"
        status_color = "green" if success else "red"
        self.ui.rgb_status.setText(status_text)
        self.ui.rgb_status.setStyleSheet(f"color: {status_color}; font-weight: bold;")

    @pyqtSlot(bool, str)
    def update_mac_server_result(self, success, message):
        """更新MAC服务器验证结果"""
        status_text = "验证成功" if success else f"验证失败: {message}"
        status_color = "green" if success else "red"
        self.ui.mac_server_status.setText(status_text)
        self.ui.mac_server_status.setStyleSheet(f"color: {status_color}; font-weight: bold;")

    @pyqtSlot()
    def update_statistics(self):
        """更新统计信息显示"""
        try:
            stats = log_manager.get_today_statistics()

            self.ui.pass_count_value.setText(str(stats['pass_count']))
            self.ui.fail_count_value.setText(str(stats['fail_count']))
            self.ui.total_count_value.setText(str(stats['total_count']))
            self.ui.pass_rate_value.setText(f"{stats['pass_rate']}%")

        except Exception as e:
            logger.debug(f"更新统计信息失败: {e}")

    def _cleanup_current_test_data(self):
        """清理当前测试记录"""
        try:
            # 清理当前测试记录（从原 _save_test_log 方法中提取）
            self.current_test_logs = []
            self.current_test_mac = ""
            self.current_test_result = ""
            self.current_test_start_time = None
        except Exception as e:
            logger.debug(f"清理测试数据失败: {e}")

    @pyqtSlot(str, str, str)
    def on_save_complete_log(self, log_content, file_path, result_type):
        """保存完整的测试日志文件"""
        try:
            from pathlib import Path

            # 确保目录存在
            file_path_obj = Path(file_path)
            file_path_obj.parent.mkdir(parents=True, exist_ok=True)

            # 写入日志文件
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(log_content)

            logger.debug(f"完整测试日志已保存: {file_path}")
            log_manager.write_run_log(f"测试日志已保存: {file_path}", 'INFO')

        except Exception as e:
            error_msg = f"保存完整测试日志失败: {str(e)}"
            print(error_msg)
            log_manager.write_run_log(error_msg, 'ERROR')

    def on_overall_test_completed(self, result_type, all_passed):
        """处理总体测试结果完成"""
        # 记录测试结果
        self.current_test_result = "PASS" if all_passed else "FAIL"

        # 更新总体测试结果显示
        self.update_overall_result_display(result_type, all_passed)

        self.update_statistics()
        # 清理当前测试记录
        self._cleanup_current_test_data()

        if self.continuous_test_mode:
            # 连续测试模式：测试完成后自动回到F12等待状态
            self.waiting_for_f12 = True
            flag_equal = '='*50
            self.add_log(f"{flag_equal}")
            self.status_signal.emit("状态: 连续测试模式 - 等待F12按键启动")

            # 重要：测试完成后保持测试结果显示，不清理UI
            # 只有在下次按F12时才清理UI
            # 但是需要更新总体结果显示区域为"F12按键启动测试"状态
            # 让用户知道可以进行下一次测试了
            style = """QLabel {
    background-color: #17A2B8;
    border: 2px solid #117A8B;
    border-radius: 8px;
    padding: 10px;
    font-size: 30px;
    font-weight: bold;
    color: white;
}"""
            # 使用配置文件中的时间参数来控制结果显示时长
            # 让用户看到测试结果，然后再改为等待状态
            from PyQt5.QtCore import QTimer
            from config_manager import config_manager

            # 使用可中断的计时器替代QTimer.singleShot
            reset_show_time = config_manager.get_reset_show_time() * 1000  # 转换为毫秒
            self.result_display_waiting = True
            self.result_display_timer.start(reset_show_time)

            # 在日志中提示用户可以按F12跳过等待
            #self.add_log(f"结果显示中，{config_manager.get_reset_show_time()}秒后自动进入下一次测试（按F12可立即开始）")

            # 保持按钮状态：开始按钮禁用，停止按钮启用
        else:
            # 单次测试模式：根据当前状态决定是否启用开始按钮
            is_connected = self.main_logic.is_connected()
            can_start_test = is_connected and self.serial_settings_locked
            self.ui.start_all_btn.setEnabled(can_start_test)
            self.ui.stop_btn.setEnabled(False)

    def update_overall_result_display(self, result_type, all_passed):
        """更新总体测试结果显示"""
        if all_passed:
            # PASS - 绿底黑字
            style = """QLabel {
    background-color: #4CAF50;
    border: 2px solid #2E7D32;
    border-radius: 8px;
    padding: 10px;
    font-size: 70px;
    font-weight: bold;
    color: black;
}"""
        else:
            # FAIL - 红底黑字
            style = """QLabel {
    background-color: #F44336;
    border: 2px solid #C62828;
    border-radius: 8px;
    padding: 10px;
    font-size: 70px;
    font-weight: bold;
    color: black;
}"""

        self.ui.overall_result_label.setText(result_type)
        self.ui.overall_result_label.setStyleSheet(style)

    def reset_overall_result_display(self):
        """重置总体测试结果显示"""
        # 测试中状态 - 黄底黑字
        style = """QLabel {
    background-color: #FFC107;
    border: 2px solid #F57C00;
    border-radius: 8px;
    padding: 10px;
    font-size: 50px;
    font-weight: bold;
    color: black;
}"""
        self.ui.overall_result_label.setText("测试中...")
        self.ui.overall_result_label.setStyleSheet(style)

    def reset_to_waiting_state(self):
        """重置到等待状态"""
        # 只有在非连续测试模式下才重置F12等待状态
        if not self.continuous_test_mode:
            self.waiting_for_f12 = False

        # 重置总体测试结果显示为等待状态
        if self.continuous_test_mode:
            # 连续测试模式下显示F12按键启动测试
            style = """QLabel {
    background-color: #17A2B8;
    border: 2px solid #117A8B;
    border-radius: 8px;
    padding: 10px;
    font-size: 40px;
    font-weight: bold;
    color: white;
}"""
            self.ui.overall_result_label.setText("F12按键启动测试")
        else:
            # 普通模式下显示等待测试状态
            style = """QLabel {
    background-color: #f0f0f0;
    border: 2px solid #cccccc;
    border-radius: 8px;
    padding: 10px;
    font-size: 50px;
    font-weight: bold;
    color: #666666;
}"""
            self.ui.overall_result_label.setText("等待测试...")

        self.ui.overall_result_label.setStyleSheet(style)

        # 重置进度条（只在非连续测试模式或特定情况下重置）
        if not self.continuous_test_mode or not self.waiting_for_f12:
            self.ui.progress_bar.setValue(0)

        # 注意：在连续测试模式下，这里不清理测试结果显示
        # 测试结果会保持到下次按F12时才清理

    def _on_result_display_timeout(self):
        """结果显示超时处理"""
        self.result_display_waiting = False
        self._set_waiting_for_next_test_and_clear_log()

    def clear_test_results_display(self):
        """清理所有测试结果显示"""
        # MAC地址检测结果清理
        self.ui.mac_value.setText("")
        self.ui.mac_status.setText("等待检测")
        self.ui.mac_status.setStyleSheet("")  # 清空样式，使用全局默认样式
        self.ui.mac_server_status.setText("等待验证")
        self.ui.mac_server_status.setStyleSheet("")  # 清空样式，使用全局默认样式

        # 固件版本结果清理
        self.ui.firmware_value.setText("")
        self.ui.firmware_status.setText("等待检测")
        self.ui.firmware_status.setStyleSheet("")  # 清空样式，使用全局默认样式

        # 陀螺仪结果清理
        self.ui.gyro_x_value.setText("")
        self.ui.gyro_y_value.setText("")
        self.ui.gyro_z_value.setText("")
        self.ui.gyro_status.setText("等待检测")
        self.ui.gyro_status.setStyleSheet("")  # 清空样式，使用全局默认样式

        # 麦克风结果清理
        self.ui.mic_value.setText("")
        self.ui.mic_status.setText("等待检测")
        self.ui.mic_status.setStyleSheet("")  # 清空样式，使用全局默认样式

        # 电流结果清理
        self.ui.charge_current.setText("")
        self.ui.sleep_current.setText("")
        self.ui.work_current.setText("")
        self.ui.current_status.setText("等待检测")
        self.ui.current_status.setStyleSheet("")  # 清空样式，使用全局默认样式

        # RGB灯结果清理
        self.ui.red_status.setText("等待检测")
        self.ui.red_status.setStyleSheet("")  # 清空样式，使用全局默认样式
        self.ui.green_status.setText("等待检测")
        self.ui.green_status.setStyleSheet("")  # 清空样式，使用全局默认样式
        self.ui.blue_status.setText("等待检测")
        self.ui.blue_status.setStyleSheet("")  # 清空样式，使用全局默认样式
        self.ui.rgb_status.setText("等待检测")
        self.ui.rgb_status.setStyleSheet("")  # 清空样式，使用全局默认样式

    def _set_waiting_for_next_test_and_clear_log(self):
        """设置等待下一次测试的状态显示并清理界面日志"""
        if self.continuous_test_mode and self.waiting_for_f12:
            # 只在连续测试模式且等待F12状态下才更新
            style = """QLabel {
    background-color: #17A2B8;
    border: 2px solid #117A8B;
    border-radius: 8px;
    padding: 10px;
    font-size: 30px;
    font-weight: bold;
    color: white;
}"""
            self.ui.overall_result_label.setText("F12按键启动测试")
            self.ui.overall_result_label.setStyleSheet(style)

            # 清理界面日志显示
            self.ui.log_text.clear()
            # 重置文本格式，防止样式累积
            self.ui.log_text.setCurrentCharFormat(QTextCharFormat())
            self.add_log("======== 等待下一次测试 ========")
            self.add_log("请按F12键开始测试！")

    def _set_starting_for_next_test_and_clear_log(self):
        """设置清理界面日志,并直接开始测试"""
        if self.continuous_test_mode and self.waiting_for_f12:
            # 只在连续测试模式且等待F12状态下才更新
            style = """QLabel {
    background-color: #17A2B8;
    border: 2px solid #117A8B;
    border-radius: 8px;
    padding: 10px;
    font-size: 30px;
    font-weight: bold;
    color: white;
}"""
            #self.ui.overall_result_label.setText("F12按键启动测试")
            self.ui.overall_result_label.setStyleSheet(style)

            # 清理界面日志显示
            self.ui.log_text.clear()
            # 重置文本格式，防止样式累积
            self.ui.log_text.setCurrentCharFormat(QTextCharFormat())
            #self.add_log("======== 等待下一次测试 ========")
            #self.add_log("请按F12键开始测试！")
            self.on_f12_pressed()

    def _is_test_related_log(self, message):
        """判断是否是测试相关的日志"""
        test_keywords = [
            "检测到F12按键",
            "开始执行测试",
            "进入",
            "检测",
            "测试",
            "MAC",
            "固件",
            "陀螺仪",
            "麦克风",
            "电流",
            "RGB",
            "PASS",
            "FAIL",
            "验证",
            "响应",
            "超时",
            "成功",
            "失败"
        ]
        # 排除一些系统日志
        exclude_keywords = [
            "串口连接成功",
            "串口已断开",
            "解锁",
            "锁定",
            "等待F12",
            "请按F12",
            "退出连续测试模式",
            "进入连续测试模式"
        ]

        # 如果包含排除关键词，则不记录
        for keyword in exclude_keywords:
            if keyword in message:
                return False

        # 如果包含测试关键词，则记录
        for keyword in test_keywords:
            if keyword in message:
                return True

        return False

    def _remove_html_tags(self, text):
        """去除HTML标签"""
        clean = re.compile('<.*?>')
        return re.sub(clean, '', text)

    def _save_test_log(self):
        """保存当前测试的日志到文件"""
        try:
            if not self.current_test_logs or not self.current_test_start_time:
                return

            from config_manager import config_manager

            # 获取配置信息
            batch_name = config_manager.get_batch_name()
            product_model = config_manager.get_product_name()
            is_rework = config_manager.is_rework()
            mode_folder = "返工" if is_rework else "正常生产"

            # 生成文件名
            if self.current_test_mac:
                # 使用MAC地址命名
                mac_part = self.current_test_mac.replace(":", "").replace("-", "")
                filename_prefix = mac_part
            else:
                # MAC地址为空，使用时间命名
                filename_prefix = "NO_MAC"

            # 时间格式：YYYYMMDD_HHMMSS
            time_part = self.current_test_start_time.strftime("%Y%m%d_%H%M%S")
            result_part = self.current_test_result
            filename = f"{filename_prefix}_{time_part}_{result_part}.txt"

            # 创建目录结构
            log_base_dir = _get_app_dir() / "LOG" / "MODULE_LOG"
            result_dir = log_base_dir / mode_folder / batch_name / result_part
            result_dir.mkdir(parents=True, exist_ok=True)

            # 生成完整的文件路径
            file_path = result_dir / filename

            # 构建日志内容
            log_content = []
            log_content.append("=" * 50)
            log_content.append("宠物项圈自检测试报告")
            log_content.append("=" * 50)
            log_content.append(f"测试时间: {self.current_test_start_time.strftime('%Y-%m-%d %H:%M:%S')}")
            log_content.append(f"产品型号: {product_model}")
            log_content.append(f"批次号: {batch_name}")
            log_content.append(f"工作模式: {mode_folder}")
            log_content.append(f"MAC地址: {self.current_test_mac if self.current_test_mac else '未获取'}")
            log_content.append(f"测试结果: {self.current_test_result}")
            log_content.append("=" * 50)
            log_content.append("")

            # 添加测试日志
            log_content.append("测试详细日志:")
            log_content.extend(self.current_test_logs)

            log_content.append("")
            log_content.append("=" * 50)
            log_content.append(f"报告生成时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            log_content.append("=" * 50)

            # 写入文件
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(log_content))

            logger.debug(f"测试日志已保存: {file_path}")

        except Exception as e:
            logger.debug(f"保存测试日志失败: {e}")
        finally:
            # 清理当前测试记录
            self.current_test_logs = []
            self.current_test_mac = ""
            self.current_test_result = ""
            self.current_test_start_time = None