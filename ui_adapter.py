"""
UI适配器 - 使用Qt Designer生成的mainwindow.py
这样当界面需要修改时，只需要修改.ui文件并重新转换，其他代码无需大幅修改
"""

from PyQt5.QtWidgets import QMainWindow
from mainwindow import Ui_MainWindow


class SelfCheckUI(QMainWindow):
    """自检软件UI类 - 使用Qt Designer生成的界面"""

    def __init__(self):
        super().__init__()

        # 创建UI对象并设置界面
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)

        # 初始化界面设置
        self.init_ui_settings()

    def init_ui_settings(self):
        """初始化界面设置"""
        # 设置默认的波特率
        self.setStyleSheet("""
                      QMainWindow, QWidget {
                          background-color: #E3F2FD;
                      }
                    QPushButton
                    {
                        background - color: white; / *按钮保持白色 * /
                    }

                      QTextEdit, QPlainTextEdit {
                          background-color: white;  /* 文本框保持白色 */
                      }
                  """)

        self.ui.baudrate_combo.setCurrentText("115200")

        # 设置分割器比例
        self.ui.splitter.setSizes([350, 800])

        self.ui.product_model_value.setStyleSheet("background-color: #E3F2FD; color: blue; font-weight: bold;")

        #注意，下面这一句表示移除了原来有UI界面的那个页面,现在只保留了日志打印栏，这样的话，当测试项有变动时，与UI显示不冲突！
        self.ui.tab_widget.removeTab(0)

    # 为了保持与原来代码的兼容性，创建属性访问器
    @property
    def port_combo(self):
        return self.ui.port_combo

    @property
    def baudrate_combo(self):
        return self.ui.baudrate_combo

    @property
    def connect_btn(self):
        return self.ui.connect_btn

    @property
    def disconnect_btn(self):
        return self.ui.disconnect_btn

    @property
    def lock_unlock_btn(self):
        return self.ui.lock_unlock_btn

    @property
    def start_all_btn(self):
        return self.ui.start_all_btn

    @property
    def stop_btn(self):
        return self.ui.stop_btn

    # 单项检测按钮已移除，配置文件控制测试项目

    @property
    def clear_log_btn(self):
        return self.ui.clear_log_btn

    @property
    def save_log_btn(self):
        return self.ui.save_log_btn

    @property
    def progress_bar(self):
        return self.ui.progress_bar

    @property
    def status_label(self):
        return self.ui.status_label

    @property
    def log_text(self):
        return self.ui.log_text

    @property
    def tab_widget(self):
        return self.ui.tab_widget

    # MAC地址检测相关
    @property
    def mac_value(self):
        return self.ui.mac_value

    @property
    def mac_status(self):
        return self.ui.mac_status

    @property
    def mac_server_status(self):
        return self.ui.mac_server_status

    # 固件版本相关
    @property
    def firmware_value(self):
        return self.ui.firmware_value

    @property
    def firmware_status(self):
        return self.ui.firmware_status

    # 陀螺仪相关
    @property
    def gyro_x_value(self):
        return self.ui.gyro_x_value

    @property
    def gyro_y_value(self):
        return self.ui.gyro_y_value

    @property
    def gyro_z_value(self):
        return self.ui.gyro_z_value

    @property
    def gyro_status(self):
        return self.ui.gyro_status

    # 麦克风相关
    @property
    def mic_value(self):
        return self.ui.mic_value

    @property
    def mic_status(self):
        return self.ui.mic_status

    # 电流相关
    @property
    def charge_current(self):
        return self.ui.charge_current

    @property
    def sleep_current(self):
        return self.ui.sleep_current

    @property
    def work_current(self):
        return self.ui.work_current

    @property
    def current_status(self):
        return self.ui.current_status

    # RGB灯相关
    @property
    def red_status(self):
        return self.ui.red_status

    @property
    def green_status(self):
        return self.ui.green_status

    @property
    def blue_status(self):
        return self.ui.blue_status

    @property
    def rgb_status(self):
        return self.ui.rgb_status

    # 统计显示相关
    @property
    def pass_count_value(self):
        return self.ui.pass_count_value

    @property
    def fail_count_value(self):
        return self.ui.fail_count_value

    @property
    def total_count_value(self):
        return self.ui.total_count_value

    @property
    def pass_rate_value(self):
        return self.ui.pass_rate_value

    # 整体测试结果显示
    @property
    def overall_result_label(self):
        return self.ui.overall_result_label

    # 批次信息显示
    @property
    def batch_name_value(self):
        return self.ui.batch_name_value

    @property
    def product_name_value(self):
        return self.ui.product_model_value

    @property
    def work_mode_value(self):
        return self.ui.work_mode_value

    @property
    def product_type_value(self):
        return self.ui.product_type_value

