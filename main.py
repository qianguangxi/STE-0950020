"""
宠物项圈自检软件 - 主程序入口
"""

import sys
import os
import threading
import time
from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QIcon

# 导入自定义模块
from ui_adapter import SelfCheckUI
from controller import SelfCheckController
from main_logic import SelfCheckLogic
from config_manager import config_manager
from server import Server, MesResultException

# 设置Qt插件路径（解决"无法初始化任何Qt平台插件"的问题）
if hasattr(sys, '_MEIPASS'):
    # PyInstaller打包后的路径
    plugin_path = os.path.join(sys._MEIPASS, 'PyQt5', 'Qt5', 'plugins')
else:
    # 开发环境路径
    import PyQt5
    plugin_path = os.path.join(os.path.dirname(PyQt5.__file__), 'Qt5', 'plugins')

# 设置Qt插件搜索路径
os.environ['QT_PLUGIN_PATH'] = plugin_path
QApplication.addLibraryPath(plugin_path)

class SelfCheckApplication:
    """主应用程序类"""

    def __init__(self):
        # 创建QApplication实例
        self.app = QApplication(sys.argv)
        self.app.setApplicationName(config_manager.get_window_title())
        #self.app.setApplicationVersion("1.0.0")

        # Server实例（MES系统）
        self.server = None

        # 设置应用程序属性
        self.setup_application()

        # 创建主要组件
        self.ui = None
        self.logic = None
        self.controller = None

        # 初始化组件
        self.init_components()

    def setup_application(self):
        """设置应用程序属性"""
        # 设置高DPI缩放
        if hasattr(Qt, 'AA_EnableHighDpiScaling'):
            self.app.setAttribute(Qt.AA_EnableHighDpiScaling, True)

        if hasattr(Qt, 'AA_UseHighDpiPixmaps'):
            self.app.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

        # 设置应用程序图标（如果存在）
        icon_path = 'icon.ico'
        if os.path.exists(icon_path):
            self.app.setWindowIcon(QIcon(icon_path))

    def setup_window_title(self):
        """设置窗口标题（根据模式添加标识）"""
        base_title = config_manager.get_window_title()
        if config_manager.is_rework():
            title_with_mode = f"{base_title}（返工）"
        else:
            title_with_mode = f"{base_title}（正常生产）"
        self.ui.setWindowTitle(title_with_mode)

    def initialize_mes_system(self):
        """初始化MES系统（仅正常生产模式需要）"""
        if config_manager.is_rework():
            # 返工模式不需要MES验证
            return True

        # 检查是否为本地数据库模式（110.2），跳过MES初始化但检查数据库连接
        database_url = config_manager.get_database_url()
        if '110.2' in database_url:
            print("使用本地数据库模式（110.2），跳过MES初始化，检查数据库连接...")
            try:
                from sql import MySqlOper
                db = MySqlOper()
                db.close()
                print("本地数据库（110.2）连接成功")
                return True
            except Exception as e:
                msg_box = QMessageBox(self.ui)
                msg_box.setIcon(QMessageBox.Critical)
                msg_box.setWindowTitle("本地数据库连接失败")
                msg_box.setText(
                    f"本地数据库模式需要连接MySQL数据库，但连接失败！\n\n"
                    f"数据库地址: 192.168.110.2\n\n"
                    f"错误信息: {str(e)}\n\n"
                    f"可能的原因：\n"
                    f"• MySQL服务未启动\n"
                    f"• 数据库地址不可达\n"
                    f"• 用户名或密码错误\n"
                    f"• 数据库 mac_manange 不存在\n\n"
                    f"点击确定退出软件。"
                )
                msg_box.setStandardButtons(QMessageBox.Ok)
                msg_box.exec_()
                return False

        # DEFAULT/LOCAL 模式：使用CSV本地查重，跳过MES初始化
        if database_url.strip().upper() in ('DEFAULT', 'LOCAL') or database_url.strip() == '':
            print("使用CSV本地查重模式（DEFAULT/LOCAL），跳过MES初始化")
            return True

        # 正常生产模式需要MES验证
        print("正常生产模式，正在初始化MES系统...")

        # 使用线程初始化MES以避免界面卡死
        mes_init_result = {'success': False, 'message': '', 'completed': False}

        def init_mes_thread():
            try:
                database_url = config_manager.get_database_url()
                if not database_url:
                    mes_init_result['success'] = False
                    mes_init_result['message'] = '服务器地址未配置'
                    return
                # 确保URL以/结尾
                if not database_url.endswith('/'):
                    database_url += '/'
                self.server = Server(database_url)
                mes_init_result['success'] = True
            except Exception as e:
                mes_init_result['success'] = False
                mes_init_result['message'] = str(e)
            finally:
                mes_init_result['completed'] = True

        # 启动MES初始化线程
        init_thread = threading.Thread(target=init_mes_thread, daemon=True)
        init_thread.start()

        # 等待初始化完成，最多等待30秒
        wait_time = 0
        while not mes_init_result['completed'] and wait_time < 30:
            QApplication.processEvents()  # 保持界面响应
            time.sleep(0.1)
            wait_time += 0.1

        # 检查初始化结果
        if not mes_init_result['completed']:
            # 超时情况
            msg_box = QMessageBox(self.ui)
            msg_box.setIcon(QMessageBox.Critical)
            msg_box.setWindowTitle("MES系统连接超时")
            msg_box.setText(
                f"服务器地址: {config_manager.get_database_url()}连接异常。\n\n"
                f"点击确定退出软件。"
            )
            msg_box.setStandardButtons(QMessageBox.Ok)
            msg_box.exec_()
            return False

        if not mes_init_result['success']:
            # MES初始化失败
            database_url = config_manager.get_database_url()
            if "/cmw/hk/api/" in database_url:
                server_address = database_url.split("/cmw/hk/api/")[0]
            else:
                server_address = database_url.rstrip('/')

            msg_box = QMessageBox(self.ui)
            msg_box.setIcon(QMessageBox.Critical)
            msg_box.setWindowTitle("MES系统连接失败")
            msg_box.setText(
                f"正常生产模式需要连接MES系统，但连接失败！\n\n"
                f"服务器地址: {server_address}\n\n"
                f"错误信息: {mes_init_result['message']}\n\n"
                f"详细诊断：\n"
                f"1. 可以ping通: {server_address.split('://')[-1].split('/')[0]}\n"
                f"2. 但MES API调用失败\n\n"
                f"可能的原因：\n"
                f"• MES服务未在指定端口运行\n"
                f"• API路径配置错误\n"
                f"• 服务器返回错误响应\n"
                f"• 认证或权限问题\n\n"
                f"建议解决方案：\n"
                f"• 查看软件日志文件获取详细错误信息\n"
                f"• 验证API接口地址配置\n"
                f"• 或切换到返工模式进行测试\n\n"
                f"详细错误日志请查看软件日志文件。\n\n"
                f"点击确定退出软件。"
            )
            msg_box.setStandardButtons(QMessageBox.Ok)
            msg_box.exec_()
            return False

        print(f"MES系统初始化成功")
        print(f"[MES] 本机MAC地址: {self.server.loacl_mac}")

        # 同步批次信息（同时验证机器权限）
        batch_sync_success = self._sync_batch_info_with_mes()
        if not batch_sync_success:
            return False
        return True

    def _sync_batch_info_with_mes(self):
        """从MES系统同步批次信息并验证机器权限"""
        try:
            print("正在验证机器权限并获取MES批次信息...")

            # 从MES系统获取批次号（同时验证机器权限）
            try:
                mes_batch_number = self.server.get_batch_number()
                message = "批次号获取成功，机器权限验证通过"
            except MesResultException as e:
                mes_batch_number = None
                message = str(e)
            except Exception as e:
                mes_batch_number = None
                message = f"MES连接失败: {str(e)}"

            if mes_batch_number:
                local_batch_number = config_manager.get_batch_name()

                print(f"机器权限验证通过")
                print(f"本地批次号: {local_batch_number}")
                print(f"MES批次号: {mes_batch_number}")

                # 如果批次号不匹配，询问用户是否更新
                if mes_batch_number != local_batch_number:
                    reply = QMessageBox.question(
                        self.ui,
                        "批次信息不一致",
                        f"机器权限验证通过，但发现批次信息不一致：\n\n"
                        f"本地配置批次: {local_batch_number}\n"
                        f"MES系统批次: {mes_batch_number}\n\n"
                        f"是否将本地批次更新为MES系统批次？",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.Yes
                    )

                    if reply == QMessageBox.Yes:
                        # 更新本地配置
                        config_manager.update_batch_name(mes_batch_number)
                        print(f"批次信息已更新为: {mes_batch_number}")

                        QMessageBox.information(
                            self.ui,
                            "批次信息同步成功",
                            f"本地批次号已更新为: {mes_batch_number}\n\n"
                            f"请重新启动软件以确保配置生效。"
                        )
                        # 用户确认后退出程序，让操作员手动重启
                        sys.exit(0)
                    else:
                        QMessageBox.warning(
                            self.ui,
                            "批次信息不同步",
                            f"保持本地批次配置: {local_batch_number}\n\n"
                            f"注意：这可能导致MES系统追溯问题。"
                        )
                else:
                    print("机器权限验证通过，批次信息一致")

                return True  # 权限验证成功

            else:
                # 权限验证失败
                print(f"机器权限验证失败: {message}")

                # 根据错误类型提供不同的处理方案
                if "未在MES系统中注册" in message:
                    msg_box = QMessageBox(self.ui)
                    msg_box.setIcon(QMessageBox.Critical)
                    msg_box.setWindowTitle("机器权限验证失败")
                    msg_box.setText(
                        f"本机MAC地址未在MES系统中加入机器组白名单中！\n\n"
                        f"错误信息：{message}\n\n"
                        f"解决方案：\n"
                        f"• 联系管理员将本机MAC添加到系统中\n"
                        f"• 或切换到返工模式继续工作\n\n"
                        f"点击确定退出软件。"
                    )
                    msg_box.setStandardButtons(QMessageBox.Ok)
                    msg_box.exec_()
                    return False

                elif "502错误" in message:
                    QMessageBox.warning(
                        self.ui,
                        "MES服务暂时不可用",
                        f"MES服务器暂时不可用：{message}\n\n"
                        f"建议解决方案：\n"
                        f"• 联系管理员检查服务状态\n"
                        f"• 或临时切换到返工模式继续工作\n\n"
                        f"现在将退出软件。"
                    )
                    return False

                else:
                    QMessageBox.warning(
                        self.ui,
                        "MES连接问题",
                        f"无法连接到MES系统：{message}\n\n"
                        f"将退出软件，请检查网络连接后重试。"
                    )
                    return False

        except Exception as e:
            error_msg = f"MES权限验证异常: {str(e)}"
            print(error_msg)
            QMessageBox.critical(
                self.ui,
                "MES权限验证异常",
                f"{error_msg}\n\n"
                f"点击确定退出软件。"
            )
            return False

    def show_mode_dialog(self):
        """显示模式弹窗"""
        if config_manager.is_rework():
            QMessageBox.information(
                self.ui,
                "模式提醒",
                "当前选择的是返工批次\n\n"
                f"批次名称: {config_manager.get_batch_name()}\n"
                f"产品型号: {config_manager.get_product_name()}\n\n"
                "返工模式，无需MES验证！"
            )
        else:
            mes_status = "已连接" if self.server is not None else "未连接"
            auth_status = "已授权" if self.server is not None else "未授权"

            QMessageBox.information(
                self.ui,
                "模式提醒",
                "当前选择的是正常生产批次\n\n"
                f"批次名称: {config_manager.get_batch_name()}\n"
                f"产品型号: {config_manager.get_product_name()}\n"
                f"MES系统: {mes_status}\n"
                f"本机权限: {auth_status}\n\n"
                "正常生产模式，准备开始检测！"
            )

    def init_components(self):
        """初始化应用程序组件"""
        try:
            # 创建UI界面
            self.ui = SelfCheckUI()

            # 设置窗口标题（根据模式添加标识）
            self.setup_window_title()

            # 创建业务逻辑
            self.logic = SelfCheckLogic(server=self.server)

            # 创建控制器（连接UI和业务逻辑）
            self.controller = SelfCheckController(self.ui, self.logic)

            # 显示主窗口
            self.ui.show()

            # 初始化MES系统（正常生产模式需要）
            if not self.initialize_mes_system():
                # MES初始化失败，退出程序
                sys.exit(1)

            # MES初始化成功后，将server实例传递给业务逻辑
            if self.server is not None:
                self.logic.server = self.server

            # 显示模式弹窗
            QTimer.singleShot(300,self.show_mode_dialog)
            # self.show_mode_dialog()

        except Exception as e:
            error_msg = f"应用程序初始化失败: {str(e)}"
            print(error_msg)
            QMessageBox.critical(None, "错误", error_msg)
            sys.exit(1)

    def run(self):
        """运行应用程序"""
        try:
            #程序进入Qt事件循环，等待用户操作
            return self.app.exec_()
        except KeyboardInterrupt:
            print("用户中断程序")
            return 0
        except Exception as e:
            error_msg = f"应用程序运行异常: {str(e)}"
            print(error_msg)
            QMessageBox.critical(None, "错误", error_msg)
            return 1

    def cleanup(self):
        """清理资源"""
        if self.logic:
            try:
                self.logic.disconnect_serial()
            except:
                pass
            # 释放BLU2设备
            if self.logic.blu_handler:
                try:
                    self.logic.blu_handler.turn_off_power()
                except:
                    pass
                self.logic.blu_handler = None


def validate_configuration():
    """验证配置文件完整性"""
    try:
        # 先检查配置文件是否缺失
        missing_files = config_manager.get_missing_config_files()
        if missing_files:
            error_title = "配置文件缺失"
            error_message = "以下配置文件不存在，软件无法启动：\n\n"
            for file_path in missing_files:
                error_message += f"• {file_path}\n"
            error_message += "\n请确认CONFIG文件夹中包含以下文件：\n"
            error_message += "• config.ini - 主配置文件\n"
            error_message += "• module.ini - 模块配置文件\n"
            error_message += "• test_item_config.ini - 测试项配置文件\n\n"
            error_message += "请恢复配置文件后重新启动软件。"

            app = QApplication(sys.argv)
            msg_box = QMessageBox()
            msg_box.setIcon(QMessageBox.Critical)
            msg_box.setWindowTitle(error_title)
            msg_box.setText(error_message)
            msg_box.setStandardButtons(QMessageBox.Ok)
            msg_box.exec_()
            return False

        # 再检查配置内容完整性（原有逻辑）
        missing_configs = config_manager.validate_config()
        if missing_configs:
            # 构建详细的错误信息
            error_title = "配置文件验证失败"
            error_message = "以下配置项为空或缺失，软件无法正常运行：\n\n"

            for i, config in enumerate(missing_configs, 1):
                error_message += f"{i}. {config}\n"

            error_message += "\n请检查以下配置文件并填写相应的参数：\n"
            error_message += ".CONFIG/config.ini - 主配置文件\n"
            error_message += ".CONFIG/module.ini - 模块配置文件\n"
            error_message += ".CONFIG/test_item_config.ini - 测试项配置文件\n\n"
            error_message += "配置完成后请重新启动软件。"

            # 显示错误对话框
            app = QApplication(sys.argv)
            msg_box = QMessageBox()
            msg_box.setIcon(QMessageBox.Critical)
            msg_box.setWindowTitle(error_title)
            msg_box.setText(error_message)
            msg_box.setStandardButtons(QMessageBox.Ok)
            msg_box.exec_()
            return False

        # 配置内容验证通过后，检查音频参考文件
        try:
            # 获取测试项配置，判断音频测试是否启用
            test_item_config = config_manager.get_test_item_verify_config()
            if test_item_config.get('voice', False) or test_item_config.get('audio_loudness', False):
                # 确定 voice 目录路径（与exe同级）
                if getattr(sys, 'frozen', False):
                    app_dir = os.path.dirname(sys.executable)
                else:
                    app_dir = os.path.dirname(os.path.abspath(__file__))
                voice_dir = os.path.join(app_dir, 'voice')

                # 检查 yuanshi.wav 和 金机.wav 是否存在
                required_audio_files = ['yuanshi.wav', '金机.wav']
                missing_audio_files = []
                for audio_file in required_audio_files:
                    audio_path = os.path.join(voice_dir, audio_file)
                    if not os.path.exists(audio_path):
                        missing_audio_files.append(audio_path)

                # 如果有缺失文件，弹窗提示
                if missing_audio_files:
                    error_message = "以下音频参考文件不存在：\n\n"
                    for file_path in missing_audio_files:
                        error_message += f"• {file_path}\n"
                    error_message += "\n请将参考音频文件放到 voice 文件夹后重新启动软件。"

                    app = QApplication(sys.argv)
                    msg_box = QMessageBox()
                    msg_box.setIcon(QMessageBox.Warning)
                    msg_box.setWindowTitle("音频参考文件缺失")
                    msg_box.setText(error_message)
                    msg_box.setStandardButtons(QMessageBox.Ok)
                    msg_box.exec_()
                    return False
        except Exception as e:
            error_msg = f"音频参考文件检查过程中发生错误: {str(e)}"
            print(error_msg)
            try:
                app = QApplication(sys.argv)
                QMessageBox.warning(None, "音频参考文件检查错误", error_msg)
            except:
                pass
            return False

        return True

    except Exception as e:
        error_msg = f"配置验证过程中发生错误: {str(e)}"
        print(error_msg)
        try:
            app = QApplication(sys.argv)
            QMessageBox.critical(None, "配置验证错误", error_msg)
        except:
            pass
        return False

def main():
    """主函数"""
    # 检查依赖库
    try:
        import serial
        import requests
    except ImportError as e:
        missing_lib = str(e).split("'")[1]
        error_msg = f"缺少必要的依赖库: {missing_lib}\n请使用以下命令安装:\npip install {missing_lib}"
        print(error_msg)

        # 如果PyQt5可用，显示图形化错误信息
        try:
            app = QApplication(sys.argv)
            QMessageBox.critical(None, "依赖库缺失", error_msg)
        except:
            pass
        return 1

    # 验证配置文件
    print("正在验证配置文件...")
    if not validate_configuration():
        print("配置验证失败，程序退出。")
        return 1

    print("配置验证通过，启动应用程序...")
    # 创建并运行应用程序
    app = SelfCheckApplication()

    try:
        exit_code = app.run()
    finally:
        app.cleanup()
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
