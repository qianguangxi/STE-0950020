"""
配置管理器 - 读取CONFIG文件夹中的配置文件
"""

import configparser
import os
from pathlib import Path
import re
import sys
def validate_batch_name(batch_name):
    if not batch_name:
        return False, "批次名称不能为空"

    illegal_chars = r'[<>:"/\\|?*^]'
    if re.search(illegal_chars, batch_name):
        found_chars = re.findall(illegal_chars, batch_name)
        unique_chars = list(set(found_chars))
        return False, f"批次名称包含非法字符: {', '.join(unique_chars)}"
    return True,""

class ConfigManager:
    """配置管理器"""

    def __init__(self):
        if getattr(sys, 'frozen', False):
            base_dir = Path(sys.executable).parent
        else:
            base_dir = Path(__file__).parent
        self.config_dir = base_dir / "CONFIG"
        self.main_config = configparser.ConfigParser()
        self.test_config = configparser.ConfigParser()
        self.module_config = configparser.ConfigParser()
        self.missing_config_files = []  # 记录缺失的配置文件
        self.load_configs()

    def load_configs(self):
        """加载所有配置文件"""
        try:
            # 确定配置文件路径
            main_config_path = self.config_dir / "config.ini"
            module_config_path = self.config_dir / "module.ini"
            test_config_path = self.config_dir / "test_item_config.ini"

            # 先检查所有文件存在性
            if not main_config_path.exists():
                self.missing_config_files.append(f"config.ini ({main_config_path})")
            if not module_config_path.exists():
                self.missing_config_files.append(f"module.ini ({module_config_path})")
            if not test_config_path.exists():
                self.missing_config_files.append(f"test_item_config.ini ({test_config_path})")

            # 如果有文件缺失，加载默认配置并返回
            if self.missing_config_files:
                raise FileNotFoundError(f"配置文件缺失: {', '.join(self.missing_config_files)}")

            # 读取主配置文件
            self.main_config.read(main_config_path, encoding='utf-8-sig')  # 使用utf-8-sig处理BOM

            # 读取模块配置文件
            self.module_config.optionxform = str  # 保持key大小写
            self.module_config.read(module_config_path, encoding='utf-8-sig')  # 使用utf-8-sig处理BOM
            # 启动时根据当前型号同步固件版本号
            product_name = self.module_config.get('PRODUCT', 'CURRENT_PRODUCT_NAME', fallback='')
            if product_name and self.module_config.has_option('MODEL', product_name):
                firmware_ver = self.module_config.get('MODEL', product_name)
                if self.module_config.has_section('VERSION'):
                    self.module_config.set('VERSION', 'CURRENT_FW_VERSION', firmware_ver)
                with open(module_config_path, 'w', encoding='utf-8') as f:
                    self.module_config.write(f)

            # 加载测试项配置文件
            self.test_config.read(test_config_path, encoding='utf-8-sig')  # 使用utf-8-sig处理BOM

        except FileNotFoundError:
            # 配置文件缺失，加载默认配置后直接返回
            # missing_config_files 已在上方记录，validate_configuration() 会据此弹窗提示
            print(f"配置文件缺失，加载默认配置: {', '.join(self.missing_config_files)}")
            self._load_default_configs()
            return
        except Exception as e:
            print(f"配置文件加载错误: {e}")
            # 其他异常（如格式错误），也加载默认配置
            self._load_default_configs()

    def get_batch_name(self):
        """获取批次名称"""
        return self.main_config.get('UI', 'BATCH_NUMBER', fallback='DEFAULT_BATCH')

    def is_rework(self):
        """判断是否为返工"""
        return self.main_config.getboolean('UI', 'IS_REWORK', fallback=False)

    def is_pcba(self):
        """判断是否为PCBA模式（True=PCBA，False=成品）"""
        return self.main_config.getboolean('UI', 'IS_PCBA', fallback=False)

    def get_product_name(self):
        """获取产品型号"""
        return self.module_config.get('PRODUCT', 'CURRENT_PRODUCT_NAME', fallback='UNKNOWN')

    def get_model_list(self):
        """获取所有型号列表，返回 [(型号名, 版本号), ...]"""
        if self.module_config.has_section('MODEL'):
            return list(self.module_config.items('MODEL'))
        return []

    def set_current_product(self, product_name):
        """设置当前产品型号，同时更新 module.ini 和 VERSION/FIRMWARE_VER"""
        self.module_config.set('PRODUCT', 'CURRENT_PRODUCT_NAME', product_name)
        # 同步更新 VERSION 节的 FIRMWARE_VER
        firmware_ver = self.module_config.get('MODEL', product_name, fallback='')
        if firmware_ver and self.module_config.has_section('VERSION'):
            self.module_config.set('VERSION', 'CURRENT_FW_VERSION', firmware_ver)
        # 写回文件
        module_path = self.config_dir / "module.ini"
        with open(module_path, 'w', encoding='utf-8') as f:
            self.module_config.write(f)

    def get_mac_fix(self):
        """获取MAC固定前缀"""
        return self.main_config.get('UI', 'MAC_FIX', fallback='')

    def get_window_title(self):
        """获取窗口标题"""
        return self.main_config.get('UI', 'WINDOW_TITLE', fallback='')

    def get_com_port(self):
        return self.main_config.get('UI', 'COMMUNICATION_COM', fallback='COM13')

    def get_baudrate(self):
        return self.main_config.get('UI', 'COMMUNICATION_BAUDRATE', fallback='2000000')

    def get_database_url(self):
        """获取数据库URL"""
        return self.main_config.get('UI', 'DATABASE_URL', fallback='')

    def get_expected_firmware_version(self):
        """获取期望的固件版本号"""
        return self.module_config.get('VERSION', 'CURRENT_FW_VERSION', fallback='')

    def get_start_delay_time(self):
        """获取开始检测延时时间（现作为设备响应超时时间使用）"""
        return self.main_config.getint('UI', 'CONNECT_DELAY_TIME', fallback=5)

    def get_device_response_timeout(self):
        """获取设备响应超时时间"""
        return self.get_start_delay_time()  # 复用同一个配置项

    def get_reset_show_time(self):
        """获取测试完成后UI结果显示时间（秒）"""
        return self.main_config.getint('UI', 'RESET_SHOW_TIME', fallback=2)

    def get_production_mode_timeout(self):
        """获取进入产测模式超时时间（秒）"""
        return self.main_config.getint('UI', 'PRODUCTION_MODE_TIMEOUT', fallback=3)

    def get_mac_test_timeout(self):
        """获取MAC地址检测超时时间（秒）"""
        return self.main_config.getint('UI', 'MAC_TEST_TIMEOUT', fallback=5)

    def get_firmware_test_timeout(self):
        """获取固件版本检测超时时间（秒）"""
        return self.main_config.getint('UI', 'FIRMWARE_TEST_TIMEOUT', fallback=5)

    def get_gyro_test_timeout(self):
        """获取陀螺仪检测超时时间（秒）"""
        return self.main_config.getint('UI', 'GYRO_TEST_TIMEOUT', fallback=10)

    def get_mic_test_timeout(self):
        """获取麦克风检测超时时间（秒）"""
        return self.main_config.getint('UI', 'MIC_TEST_TIMEOUT', fallback=10)

    def get_mic_voice_collect_time(self):
        """获取麦克风语音采集持续时间（秒）"""
        return self.main_config.getint('UI', 'MIC_VOICE_COLLECT', fallback=5)

    def get_current_test_timeout(self):
        """获取电流检测超时时间（秒）"""
        return self.main_config.getint('UI', 'CURRENT_TEST_TIMEOUT', fallback=15)

    def get_rgb_test_timeout(self):
        """获取RGB灯检测超时时间（秒）"""
        return self.main_config.getint('UI', 'RGB_TEST_TIMEOUT', fallback=10)

    def get_rssi_test_timeout(self):
        """获取RSSI信号强度检测超时时间（秒）"""
        return self.main_config.getint('UI', 'RSSI_TEST_TIMEOUT', fallback=5)

    def get_unbind_test_timeout(self):
        """获取解绑测试超时时间（秒）"""
        return self.main_config.getint('UI', 'UNBIND_TEST_TIMEOUT', fallback=5)

    def get_bind_test_timeout(self):
        """获取绑定测试超时时间（秒）"""
        return self.main_config.getint('UI', 'BIND_TEST_TIMEOUT', fallback=5)

    def get_audio_loudness_timeout(self):
        """获取音频响度测试超时时间（秒）"""
        return self.main_config.getint('UI', 'AUDIO_LOUDNESS_TIMEOUT', fallback=10)

    def get_battery_test_timeout(self):
        """获取电量测试超时时间（秒）"""
        return self.main_config.getint('UI', 'BATTERY_TEST_TIMEOUT', fallback=5)

    def get_battery_to_zero_timeout(self):
        """获取电量归零测试超时时间（秒）"""
        return self.main_config.getint('UI', 'BATTERY_TO_ZERO_TIMEOUT', fallback=5)

    def get_snr_debug_mode(self):
        """获取SNR调试模式开关，默认关闭"""
        return self.main_config.getboolean('UI', 'SNR_DEBUG_MODE', fallback=False)

    def get_test_item_verify_config(self):
        """获取测试项验证配置"""
        return {
            'mac_address':    self.test_config.getboolean('TEST_ITEM_VERIFY', 'MAC_ADDRESS_VERIFY',    fallback=True),
            'fw_version':     self.test_config.getboolean('TEST_ITEM_VERIFY', 'FW_VERSION_VERIFY',     fallback=True),
            'gyro':           self.test_config.getboolean('TEST_ITEM_VERIFY', 'GYRO_VERIFY',           fallback=True),
            'voice':          self.test_config.getboolean('TEST_ITEM_VERIFY', 'VOICE_VERIFY',          fallback=True),
            'charge_current': self.test_config.getboolean('TEST_ITEM_VERIFY', 'CHARGE_CURRENT_VERIFY', fallback=True),
            'work_current':   self.test_config.getboolean('TEST_ITEM_VERIFY', 'WORK_CURRENT_VERIFY',   fallback=True),
            'rgb':            self.test_config.getboolean('TEST_ITEM_VERIFY', 'RGB_VERIFY',            fallback=True),
            'temperature':    self.test_config.getboolean('TEST_ITEM_VERIFY', 'TEMPERATURE_VERIFY',    fallback=True),
            'audio_loudness': self.test_config.getboolean('TEST_ITEM_VERIFY', 'AUDIO_LOUDNESS_VERIFY', fallback=True),
            'battery_level':  self.test_config.getboolean('TEST_ITEM_VERIFY', 'BATTERY_LEVEL_VERIFY',  fallback=True),
            'rssi':           self.test_config.getboolean('TEST_ITEM_VERIFY', 'RSSI_VERIFY',           fallback=True),
            'battery_reset':  self.test_config.getboolean('TEST_ITEM_VERIFY', 'BATTERY_TO_ZERO_VERIFY', fallback=False),
            'unbind':         self.test_config.getboolean('TEST_ITEM_VERIFY', 'UNBIND_VERIFY',         fallback=False),
            'bind':           self.test_config.getboolean('TEST_ITEM_VERIFY', 'BIND_VERIFY',           fallback=False),
        }

    def get_current_thresholds(self):
        """获取电流阈值配置"""
        return {
            'charge': {
                'min': self.test_config.getfloat('CURRENT_THRESHOLDS', 'CHARGE_MIN', fallback=10),
                'max': self.test_config.getfloat('CURRENT_THRESHOLDS', 'CHARGE_MAX', fallback=500)
            },
            'work': {
                'min': self.test_config.getfloat('CURRENT_THRESHOLDS', 'WORK_MIN', fallback=50),
                'max': self.test_config.getfloat('CURRENT_THRESHOLDS', 'WORK_MAX', fallback=200)
            }
        }

    def get_gyro_ranges(self):
        """获取陀螺仪范围配置"""
        return {
            'x_accel': {
                'min': self.test_config.getfloat('GYRO_RANGES', 'ACC_X_MIN', fallback=-3),
                'max': self.test_config.getfloat('GYRO_RANGES', 'ACC_X_MAX', fallback=3)
            },
            'x_gyro': {
                'min': self.test_config.getfloat('GYRO_RANGES', 'GYRO_X_MIN', fallback=-0.698),
                'max': self.test_config.getfloat('GYRO_RANGES', 'GYRO_X_MAX', fallback=0.698)
            },
            'y_accel': {
                'min': self.test_config.getfloat('GYRO_RANGES', 'ACC_Y_MIN', fallback=-3),
                'max': self.test_config.getfloat('GYRO_RANGES', 'ACC_Y_MAX', fallback=3)
            },
            'y_gyro': {
                'min': self.test_config.getfloat('GYRO_RANGES', 'GYRO_Y_MIN', fallback=-0.698),
                'max': self.test_config.getfloat('GYRO_RANGES', 'GYRO_Y_MAX', fallback=0.698)
            },
            'z_accel': {
                'min': self.test_config.getfloat('GYRO_RANGES', 'ACC_Z_MIN', fallback=-3),
                'max': self.test_config.getfloat('GYRO_RANGES', 'ACC_Z_MAX', fallback=3)
            },
            'z_gyro': {
                'min': self.test_config.getfloat('GYRO_RANGES', 'GYRO_Z_MIN', fallback=-0.698),
                'max': self.test_config.getfloat('GYRO_RANGES', 'GYRO_Z_MAX', fallback=0.698)
            }
        }

    def get_mic_threshold(self):
        """获取麦克风音频相似度阈值"""
        return self.test_config.getfloat('MIC_THRESHOLDS', 'MIC_THRESHOLD', fallback=60.0)

    def get_mic_snr_threshold(self):
        """获取麦克风SNR信噪比阈值（dB，低于此值判定为FAIL）"""
        return self.test_config.getfloat('MIC_THRESHOLDS', 'MIC_SNR_THRESHOLD', fallback=15.0)

    def get_snr_noise_percentile(self):
        """获取SNR底噪帧比例，默认0.1"""
        try:
            value = self.test_config.getfloat('MIC_THRESHOLDS', 'SNR_NOISE_PERCENTILE', fallback=0.1)
            # 限制在合理范围内
            return max(0.01, min(0.5, value))
        except (ValueError, TypeError):
            return 0.1

    def get_snr_signal_percentile(self):
        """获取SNR信号帧比例，默认0.3"""
        try:
            value = self.test_config.getfloat('MIC_THRESHOLDS', 'SNR_SIGNAL_PERCENTILE', fallback=0.3)
            # 限制在合理范围内
            return max(0.1, min(0.9, value))
        except (ValueError, TypeError):
            return 0.3

    def get_snr_trim_duration(self):
        """获取SNR计算时丢弃音频开头的时长(秒)，默认0.5秒，设为0则不丢弃"""
        try:
            value = self.test_config.getfloat('MIC_THRESHOLDS', 'SNR_TRIM_START', fallback=0.5)
            return max(0.0, min(3.0, value))
        except (ValueError, TypeError):
            return 0.5

    def get_temperature_thresholds(self):
        """获取充电温度阈值配置"""
        return {
            'min': self.test_config.getfloat('TEMPERATURE_THRESHOLDS', 'TEMP_MIN', fallback=-10),
            'max': self.test_config.getfloat('TEMPERATURE_THRESHOLDS', 'TEMP_MAX', fallback=60)
        }

    def get_audio_loudness_thresholds(self):
        """获取音频响度阈值配置"""
        return {
            'value':     self.test_config.getfloat('AUDIO_LOUDNESS_THRESHOLDS', 'AUDIO_LOUDNESS_VALUE',     fallback=6),
            'threshold': self.test_config.getfloat('AUDIO_LOUDNESS_THRESHOLDS', 'AUDIO_LOUDNESS_THRESHOLD', fallback=2),
        }

    def get_rssi_threshold(self):
        """获取RSSI信号强度阈值（dBm，低于此值判定为FAIL）"""
        return self.test_config.getfloat('RSSI_THRESHOLDS', 'RSSI_THRESHOLD', fallback=-50)

    def get_battery_level_thresholds(self):
        """获取电池电量阈值配置"""
        return {
            'min': self.test_config.getfloat('BATTERY_LEVEL_THRESHOLDS', 'BATTERY_LEVEL_MIN', fallback=60),
            'max': self.test_config.getfloat('BATTERY_LEVEL_THRESHOLDS', 'BATTERY_LEVEL_MAX', fallback=100),
        }

    def update_batch_name(self, batch_name):
        """更新批次名称"""
        self.main_config.set('UI', 'BATCH_NUMBER', batch_name)
        self.save_main_config()

    def update_rework_status(self, is_rework):
        """更新返工状态"""
        self.main_config.set('UI', 'IS_REWORK', '1' if is_rework else '0')
        self.save_main_config()

    def save_main_config(self):
        """保存主配置文件"""
        config_path = self.config_dir / "config.ini"
        with open(config_path, 'w', encoding='utf-8') as f:
            self.main_config.write(f)

    def reload_configs(self):
        """重新加载配置文件"""
        self.load_configs()

    def validate_mac_fix_format(self):
        """
        验证MAC_FIX配置格式
        返回: (是否有效, 错误信息列表)
        """
        mac_fix = self.get_mac_fix()
        if not mac_fix:
            # 如果未配置，返回有效（因为是可选项）
            return True, []

        errors = []
        prefixes = mac_fix.split()

        if not prefixes:
            errors.append("MAC_FIX配置为空")
            return False, errors

        for i, prefix in enumerate(prefixes, 1):
            # 去除分隔符
            normalized = prefix.replace(":", "").replace("-", "").upper()

            # 检查长度
            if len(normalized) != 6:
                errors.append(f"MAC前缀 #{i} '{prefix}' 长度错误: 应为6位十六进制字符（如 A87116），实际为{len(normalized)}位")
                continue
            # 检查是否为十六进制
            try:
                int(normalized, 16)
            except ValueError:
                errors.append(f"MAC前缀 #{i} '{prefix}' 格式错误: 包含非十六进制字符，必须为0-9、A-F")

        return len(errors) == 0, errors

    def get_missing_config_files(self):
        """获取缺失的配置文件列表"""
        return self.missing_config_files

    def validate_config(self):
        """验证配置文件是否完整"""
        missing_configs = []

        # 检查主配置文件中的必需项
        required_main_configs = {
            'BATCH_NUMBER': '批次号',
            'DATABASE_URL': '数据库URL'
        }

        for key, name in required_main_configs.items():
            value = self.main_config.get('UI', key, fallback='').strip()
            if not value:
                missing_configs.append(f"主配置文件 - {name} ({key})")

        # 检查MAC_FIX格式（如果配置了的话）
        mac_fix_valid, mac_fix_errors = self.validate_mac_fix_format()
        if not mac_fix_valid:
            for error in mac_fix_errors:
                missing_configs.append(f"主配置文件 - MAC_FIX格式错误: {error}")

        # 检查模块配置文件中的必需项
        fw_version = self.module_config.get('VERSION', 'CURRENT_FW_VERSION', fallback='').strip()
        if not fw_version:
            missing_configs.append("模块配置文件 - 期望固件版本 (CURRENT_FW_VERSION)")

        # 检查是否至少启用了一个测试项
        verify_config = self.get_test_item_verify_config()
        enabled_tests = [name for name, enabled in verify_config.items() if enabled]
        if not enabled_tests:
            missing_configs.append("测试项配置文件 - 至少需要启用一个测试项目")

        return missing_configs

    def get_ble_station_address(self):
        """获取BLE基站MAC地址（调试用，生产环境可留空）"""
        return self.main_config.get('BLE', 'BLE_STATION_ADDRESS', fallback='').strip()

    def get_ble_station_name(self):
        """获取BLE基站名称（用于按名称匹配）"""
        return self.main_config.get('BLE', 'BLE_STATION_NAME', fallback='').strip()

    def get_ble_write_uuid(self):
        """获取BLE写特征UUID"""
        return self.main_config.get('BLE', 'BLE_WRITE_UUID', fallback='0000ff11-0000-1000-8000-00805f9b34fb').strip()

    def get_ble_notify_uuid(self):
        """获取BLE通知特征UUID"""
        return self.main_config.get('BLE', 'BLE_NOTIFY_UUID', fallback='0000ff12-0000-1000-8000-00805f9b34fb').strip()

    def _load_default_configs(self):
        """加载默认配置"""
        print("使用默认配置...")

        # 确保 module_config 保持key大小写
        self.module_config.optionxform = str

        # 设置默认主配置
        self.main_config.add_section('UI')
        self.main_config.set('UI', 'BATCH_NUMBER', 'DEFAULT_BATCH')
        self.main_config.set('UI', 'IS_REWORK', '0')
        self.main_config.set('UI', 'IS_PCBA', '0')
        self.main_config.set('UI', 'RESET_SHOW_TIME', '8')
        self.main_config.set('UI', 'CONNECT_DELAY_TIME', '5')
        self.main_config.set('UI', 'COMMUNICATION_COM', 'COM13')
        self.main_config.set('UI', 'COMMUNICATION_BAUDRATE', '2000000')
        self.main_config.set('UI', 'MAC_FIX', '')
        self.main_config.set('UI', 'WINDOW_TITLE', '宠物项圈自检软件')
        self.main_config.set('UI', 'DATABASE_URL', '')
        self.main_config.set('UI', 'PRODUCTION_MODE_TIMEOUT', '3')
        self.main_config.set('UI', 'MAC_TEST_TIMEOUT', '5')
        self.main_config.set('UI', 'FIRMWARE_TEST_TIMEOUT', '5')
        self.main_config.set('UI', 'GYRO_TEST_TIMEOUT', '10')
        self.main_config.set('UI', 'MIC_TEST_TIMEOUT', '10')
        self.main_config.set('UI', 'MIC_VOICE_COLLECT', '5')
        self.main_config.set('UI', 'CURRENT_TEST_TIMEOUT', '15')
        self.main_config.set('UI', 'RGB_TEST_TIMEOUT', '10')
        self.main_config.set('UI', 'RSSI_TEST_TIMEOUT', '5')
        self.main_config.set('UI', 'UNBIND_TEST_TIMEOUT', '5')
        self.main_config.set('UI', 'BIND_TEST_TIMEOUT', '5')
        self.main_config.set('UI', 'AUDIO_LOUDNESS_TIMEOUT', '10')
        self.main_config.set('UI', 'BATTERY_TEST_TIMEOUT', '5')
        self.main_config.set('UI', 'BATTERY_TO_ZERO_TIMEOUT', '5')
        self.main_config.set('UI', 'SNR_DEBUG_MODE', '0')

        # 设置默认BLE配置
        self.main_config.add_section('BLE')
        self.main_config.set('BLE', 'BLE_STATION_ADDRESS', '')
        self.main_config.set('BLE', 'BLE_STATION_NAME', '')
        self.main_config.set('BLE', 'BLE_WRITE_UUID', '0000ff11-0000-1000-8000-00805f9b34fb')
        self.main_config.set('BLE', 'BLE_NOTIFY_UUID', '0000ff12-0000-1000-8000-00805f9b34fb')

        # 设置默认模块配置
        self.module_config.add_section('PRODUCT')
        self.module_config.set('PRODUCT', 'CURRENT_PRODUCT_NAME', 'UNKNOWN')

        self.module_config.add_section('VERSION')
        self.module_config.set('VERSION', 'CURRENT_FW_VERSION', '')

        self.module_config.add_section('MODEL')

        # 设置默认测试项验证配置
        self.test_config.add_section('TEST_ITEM_VERIFY')
        self.test_config.set('TEST_ITEM_VERIFY', 'MAC_ADDRESS_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'FW_VERSION_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'GYRO_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'VOICE_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'CHARGE_CURRENT_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'WORK_CURRENT_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'RGB_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'TEMPERATURE_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'AUDIO_LOUDNESS_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'BATTERY_LEVEL_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'RSSI_VERIFY', '1')
        self.test_config.set('TEST_ITEM_VERIFY', 'BATTERY_TO_ZERO_VERIFY', '0')
        self.test_config.set('TEST_ITEM_VERIFY', 'UNBIND_VERIFY', '0')
        self.test_config.set('TEST_ITEM_VERIFY', 'BIND_VERIFY', '0')

        # 设置默认电流阈值配置
        self.test_config.add_section('CURRENT_THRESHOLDS')
        self.test_config.set('CURRENT_THRESHOLDS', 'CHARGE_MIN', '10')
        self.test_config.set('CURRENT_THRESHOLDS', 'CHARGE_MAX', '500')
        self.test_config.set('CURRENT_THRESHOLDS', 'SLEEP_MIN', '0.1')
        self.test_config.set('CURRENT_THRESHOLDS', 'SLEEP_MAX', '5')
        self.test_config.set('CURRENT_THRESHOLDS', 'WORK_MIN', '50')
        self.test_config.set('CURRENT_THRESHOLDS', 'WORK_MAX', '200')

        # 设置默认陀螺仪范围配置
        self.test_config.add_section('GYRO_RANGES')
        self.test_config.set('GYRO_RANGES', 'ACC_X_MIN', '-1000')
        self.test_config.set('GYRO_RANGES', 'ACC_X_MAX', '1000')
        self.test_config.set('GYRO_RANGES', 'ACC_Y_MIN', '-1000')
        self.test_config.set('GYRO_RANGES', 'ACC_Y_MAX', '1000')
        self.test_config.set('GYRO_RANGES', 'ACC_Z_MIN', '-1000')
        self.test_config.set('GYRO_RANGES', 'ACC_Z_MAX', '1000')
        self.test_config.set('GYRO_RANGES', 'GYRO_X_MIN', '-1000')
        self.test_config.set('GYRO_RANGES', 'GYRO_X_MAX', '1000')
        self.test_config.set('GYRO_RANGES', 'GYRO_Y_MIN', '-1000')
        self.test_config.set('GYRO_RANGES', 'GYRO_Y_MAX', '1000')
        self.test_config.set('GYRO_RANGES', 'GYRO_Z_MIN', '-1000')
        self.test_config.set('GYRO_RANGES', 'GYRO_Z_MAX', '1000')

        # 设置默认麦克风阈值配置
        self.test_config.add_section('MIC_THRESHOLDS')
        self.test_config.set('MIC_THRESHOLDS', 'MIC_THRESHOLD', '60.0')
        self.test_config.set('MIC_THRESHOLDS', 'MIC_SNR_THRESHOLD', '15.0')

        # 设置默认温度阈值配置
        self.test_config.add_section('TEMPERATURE_THRESHOLDS')
        self.test_config.set('TEMPERATURE_THRESHOLDS', 'TEMP_MIN', '-10')
        self.test_config.set('TEMPERATURE_THRESHOLDS', 'TEMP_MAX', '60')

        # 设置默认音频响度阈值配置
        self.test_config.add_section('AUDIO_LOUDNESS_THRESHOLDS')
        self.test_config.set('AUDIO_LOUDNESS_THRESHOLDS', 'AUDIO_LOUDNESS_VALUE', '6')
        self.test_config.set('AUDIO_LOUDNESS_THRESHOLDS', 'AUDIO_LOUDNESS_THRESHOLD', '2')

        # 设置默认RSSI阈值配置
        self.test_config.add_section('RSSI_THRESHOLDS')
        self.test_config.set('RSSI_THRESHOLDS', 'RSSI_THRESHOLD', '-50')

        # 设置默认电池电量阈值配置
        self.test_config.add_section('BATTERY_LEVEL_THRESHOLDS')
        self.test_config.set('BATTERY_LEVEL_THRESHOLDS', 'BATTERY_LEVEL_MIN', '60')
        self.test_config.set('BATTERY_LEVEL_THRESHOLDS', 'BATTERY_LEVEL_MAX', '100')

# 创建全局配置管理器实例
try:
    config_manager = ConfigManager()
except Exception as e:
    print(f"配置管理器初始化失败: {e}")
    # 创建一个空实例并加载默认配置，确保程序不会崩溃
    config_manager = ConfigManager.__new__(ConfigManager)
    config_manager.config_dir = Path(__file__).parent / "CONFIG"
    config_manager.main_config = configparser.ConfigParser()
    config_manager.test_config = configparser.ConfigParser()
    config_manager.module_config = configparser.ConfigParser()
    config_manager.module_config.optionxform = str
    config_manager.missing_config_files = []
    config_manager._load_default_configs()