from PyQt5.QtWidgets import (QMainWindow, QVBoxLayout, QHBoxLayout, QWidget,
                             QLabel, QPushButton, QLineEdit, QTextEdit, QGroupBox,
                             QGridLayout, QComboBox, QProgressBar, QFrame, QSplitter,
                             QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QPalette, QColor


class SelfCheckUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle("宠物项圈自检软件")
        self.setGeometry(100, 100, 1200, 800)
        self.setMinimumSize(1000, 700)

        # 创建中央部件
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        # 创建主布局
        main_layout = QHBoxLayout(central_widget)

        # 创建分割器
        splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(splitter)

        # 创建左侧控制面板
        control_panel = self.create_control_panel()
        splitter.addWidget(control_panel)

        # 创建右侧检测结果面板
        result_panel = self.create_result_panel()
        splitter.addWidget(result_panel)

        # 设置分割器比例
        splitter.setSizes([350, 850])

        # 应用样式
        self.apply_styles()

    def create_control_panel(self):
        """创建左侧控制面板"""
        control_widget = QWidget()
        layout = QVBoxLayout(control_widget)

        # 串口设置组
        serial_group = QGroupBox("串口设置")
        serial_layout = QGridLayout(serial_group)

        serial_layout.addWidget(QLabel("串口号:"), 0, 0)
        self.port_combo = QComboBox()
        self.port_combo.setEditable(True)
        serial_layout.addWidget(self.port_combo, 0, 1)

        serial_layout.addWidget(QLabel("波特率:"), 1, 0)
        self.baudrate_combo = QComboBox()
        self.baudrate_combo.addItems(["9600", "115200", "38400", "19200"])
        self.baudrate_combo.setCurrentText("115200")
        serial_layout.addWidget(self.baudrate_combo, 1, 1)

        self.connect_btn = QPushButton("连接")
        self.disconnect_btn = QPushButton("断开")
        self.disconnect_btn.setEnabled(False)
        serial_layout.addWidget(self.connect_btn, 2, 0)
        serial_layout.addWidget(self.disconnect_btn, 2, 1)

        layout.addWidget(serial_group)

        # 自检控制组
        check_group = QGroupBox("自检控制")
        check_layout = QVBoxLayout(check_group)

        self.start_all_btn = QPushButton("开始全部自检")
        self.start_all_btn.setEnabled(False)
        check_layout.addWidget(self.start_all_btn)

        self.stop_btn = QPushButton("停止检测")
        self.stop_btn.setEnabled(False)
        check_layout.addWidget(self.stop_btn)

        # 单项检测按钮
        self.mac_check_btn = QPushButton("MAC地址检测")
        self.firmware_check_btn = QPushButton("固件版本检测")
        self.gyro_check_btn = QPushButton("陀螺仪检测")
        self.mic_check_btn = QPushButton("麦克风检测")
        self.current_check_btn = QPushButton("电流检测")
        self.rgb_check_btn = QPushButton("RGB灯检测")

        single_checks = [self.mac_check_btn, self.firmware_check_btn,
                        self.gyro_check_btn, self.mic_check_btn,
                        self.current_check_btn, self.rgb_check_btn]

        for btn in single_checks:
            btn.setEnabled(False)
            check_layout.addWidget(btn)

        layout.addWidget(check_group)

        # 进度显示
        progress_group = QGroupBox("检测进度")
        progress_layout = QVBoxLayout(progress_group)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        progress_layout.addWidget(self.progress_bar)

        self.status_label = QLabel("状态: 未连接")
        progress_layout.addWidget(self.status_label)

        layout.addWidget(progress_group)

        # 添加弹性空间
        layout.addStretch()

        return control_widget

    def create_result_panel(self):
        """创建右侧结果面板"""
        result_widget = QWidget()
        layout = QVBoxLayout(result_widget)

        # 创建标签页
        self.tab_widget = QTabWidget()
        layout.addWidget(self.tab_widget)

        # 检测结果标签页
        result_tab = self.create_result_tab()
        self.tab_widget.addTab(result_tab, "检测结果")

        # 日志标签页
        log_tab = self.create_log_tab()
        self.tab_widget.addTab(log_tab, "日志信息")

        return result_widget

    def create_result_tab(self):
        """创建检测结果标签页"""
        result_widget = QWidget()
        layout = QVBoxLayout(result_widget)

        # MAC地址检测结果
        mac_group = QGroupBox("MAC地址检测")
        mac_layout = QGridLayout(mac_group)

        mac_layout.addWidget(QLabel("MAC地址:"), 0, 0)
        self.mac_value = QLineEdit()
        self.mac_value.setReadOnly(True)
        mac_layout.addWidget(self.mac_value, 0, 1)

        self.mac_status = QLabel("未检测")
        mac_layout.addWidget(self.mac_status, 0, 2)

        mac_layout.addWidget(QLabel("服务器验证:"), 1, 0)
        self.mac_server_status = QLabel("未验证")
        mac_layout.addWidget(self.mac_server_status, 1, 1, 1, 2)

        layout.addWidget(mac_group)

        # 固件版本检测结果
        firmware_group = QGroupBox("固件版本检测")
        firmware_layout = QGridLayout(firmware_group)

        firmware_layout.addWidget(QLabel("固件版本:"), 0, 0)
        self.firmware_value = QLineEdit()
        self.firmware_value.setReadOnly(True)
        firmware_layout.addWidget(self.firmware_value, 0, 1)

        self.firmware_status = QLabel("未检测")
        firmware_layout.addWidget(self.firmware_status, 0, 2)

        layout.addWidget(firmware_group)

        # 陀螺仪检测结果
        gyro_group = QGroupBox("陀螺仪检测")
        gyro_layout = QGridLayout(gyro_group)

        gyro_layout.addWidget(QLabel("X轴校准:"), 0, 0)
        self.gyro_x_value = QLineEdit()
        self.gyro_x_value.setReadOnly(True)
        gyro_layout.addWidget(self.gyro_x_value, 0, 1)

        gyro_layout.addWidget(QLabel("Y轴校准:"), 1, 0)
        self.gyro_y_value = QLineEdit()
        self.gyro_y_value.setReadOnly(True)
        gyro_layout.addWidget(self.gyro_y_value, 1, 1)

        gyro_layout.addWidget(QLabel("Z轴校准:"), 2, 0)
        self.gyro_z_value = QLineEdit()
        self.gyro_z_value.setReadOnly(True)
        gyro_layout.addWidget(self.gyro_z_value, 2, 1)

        self.gyro_status = QLabel("未检测")
        gyro_layout.addWidget(self.gyro_status, 0, 2, 3, 1)

        layout.addWidget(gyro_group)

        # 麦克风检测结果
        mic_group = QGroupBox("麦克风检测")
        mic_layout = QGridLayout(mic_group)

        mic_layout.addWidget(QLabel("采集状态:"), 0, 0)
        self.mic_value = QLineEdit()
        self.mic_value.setReadOnly(True)
        mic_layout.addWidget(self.mic_value, 0, 1)

        self.mic_status = QLabel("未检测")
        mic_layout.addWidget(self.mic_status, 0, 2)

        layout.addWidget(mic_group)

        # 电流检测结果
        current_group = QGroupBox("电流检测")
        current_layout = QGridLayout(current_group)

        current_layout.addWidget(QLabel("充电电流:"), 0, 0)
        self.charge_current = QLineEdit()
        self.charge_current.setReadOnly(True)
        current_layout.addWidget(self.charge_current, 0, 1)
        current_layout.addWidget(QLabel("mA"), 0, 2)

        current_layout.addWidget(QLabel("低功耗电流:"), 1, 0)
        self.sleep_current = QLineEdit()
        self.sleep_current.setReadOnly(True)
        current_layout.addWidget(self.sleep_current, 1, 1)
        current_layout.addWidget(QLabel("mA"), 1, 2)

        current_layout.addWidget(QLabel("工作电流:"), 2, 0)
        self.work_current = QLineEdit()
        self.work_current.setReadOnly(True)
        current_layout.addWidget(self.work_current, 2, 1)
        current_layout.addWidget(QLabel("mA"), 2, 2)

        self.current_status = QLabel("未检测")
        current_layout.addWidget(self.current_status, 0, 3, 3, 1)

        layout.addWidget(current_group)

        # RGB灯检测结果
        rgb_group = QGroupBox("RGB灯检测")
        rgb_layout = QGridLayout(rgb_group)

        rgb_layout.addWidget(QLabel("红灯:"), 0, 0)
        self.red_status = QLabel("未检测")
        rgb_layout.addWidget(self.red_status, 0, 1)

        rgb_layout.addWidget(QLabel("绿灯:"), 0, 2)
        self.green_status = QLabel("未检测")
        rgb_layout.addWidget(self.green_status, 0, 3)

        rgb_layout.addWidget(QLabel("蓝灯:"), 1, 0)
        self.blue_status = QLabel("未检测")
        rgb_layout.addWidget(self.blue_status, 1, 1)

        self.rgb_status = QLabel("未检测")
        rgb_layout.addWidget(self.rgb_status, 1, 2, 1, 2)

        layout.addWidget(rgb_group)

        return result_widget

    def create_log_tab(self):
        """创建日志标签页"""
        log_widget = QWidget()
        layout = QVBoxLayout(log_widget)

        # 日志控制
        log_control_layout = QHBoxLayout()
        self.clear_log_btn = QPushButton("清除日志")
        self.save_log_btn = QPushButton("保存日志")
        log_control_layout.addWidget(self.clear_log_btn)
        log_control_layout.addWidget(self.save_log_btn)
        log_control_layout.addStretch()

        layout.addLayout(log_control_layout)

        # 日志显示区域
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 9))
        layout.addWidget(self.log_text)

        return log_widget

    def apply_styles(self):
        """应用样式"""
        self.setStyleSheet("""
            QMainWindow {
                background-color: #f5f5f5;
            }

            QGroupBox {
                font-weight: bold;
                border: 2px solid #cccccc;
                border-radius: 5px;
                margin-top: 1ex;
                padding-top: 10px;
            }

            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
            }

            QPushButton {
                background-color: #4CAF50;
                border: none;
                color: white;
                padding: 8px 16px;
                text-align: center;
                font-size: 12px;
                border-radius: 4px;
            }

            QPushButton:hover {
                background-color: #45a049;
            }

            QPushButton:pressed {
                background-color: #3d8b40;
            }

            QPushButton:disabled {
                background-color: #cccccc;
                color: #666666;
            }

            QLineEdit {
                border: 1px solid #ddd;
                border-radius: 4px;
                padding: 4px;
                background-color: white;
            }

            QComboBox {
                border: 1px solid #ddd;
                border-radius: 4px;
                padding: 4px;
                background-color: white;
            }

            QTextEdit {
                border: 1px solid #ddd;
                border-radius: 4px;
                background-color: white;
            }

            QProgressBar {
                border: 1px solid #ddd;
                border-radius: 4px;
                text-align: center;
            }

            QProgressBar::chunk {
                background-color: #4CAF50;
                border-radius: 3px;
            }

            QLabel {
                color: #333333;
            }

            QTabWidget::pane {
                border: 1px solid #cccccc;
                border-radius: 4px;
            }

            QTabBar::tab {
                background-color: #e0e0e0;
                border: 1px solid #cccccc;
                padding: 8px 16px;
                margin-right: 2px;
            }

            QTabBar::tab:selected {
                background-color: white;
                border-bottom: 1px solid white;
            }
        """)