"""
配置文件
用户可以在这里修改各种配置参数
"""

# 应用程序配置
APP_CONFIG = {
    'title': '宠物项圈自检软件',
    'version': '1.0.0',
    'author': 'Your Company',
    'window_size': (1200, 800),
    'min_window_size': (100, 700)
}

# 串口通信配置
SERIAL_CONFIG = {
    'default_baudrate': 115200,
    'timeout': 1,
    'response_timeout': 5,
    'available_baudrates': [9600, 19200, 38400, 57600, 115200, 230400]
}

# AT指令配置
AT_COMMANDS = {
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
    'rgb_status': 'AT+RGB_STATUS?'
}

# 服务器配置 - 用户需要根据实际情况修改
SERVER_CONFIG = {
    'base_url': 'http://your-server.com/api',  # TODO: 修改为实际的服务器地址
    'mac_verify_endpoint': '/mac/verify',
    'timeout': 10,
    'headers': {
        'Content-Type': 'application/json',
        'User-Agent': 'PetCollar-SelfCheck/1.0'
    },
    'retry_count': 3,
    'retry_delay': 1  # 秒
}

# 检测参数配置
CHECK_CONFIG = {
    'rgb_test_delay': 0.5,  # RGB测试每个颜色的显示时间（秒）
    'rgb_off_delay': 0.2,   # RGB关闭延迟时间（秒）
    'check_interval': 0.5,  # 检测项目之间的间隔时间（秒）
    'progress_update_interval': 0.1  # 进度更新间隔（秒）
}

# 日志配置
LOG_CONFIG = {
    'max_log_lines': 1000,  # 最大日志行数
    'auto_save': True,     # 是否自动保存日志
    'log_format': '[{timestamp}] {message}',
    'timestamp_format': '%Y-%m-%d %H:%M:%S'
}

# 响应解析配置
RESPONSE_PATTERNS = {
    'mac': r'\+MAC:([A-Fa-f0-9:]{17}|[A-Fa-f0-9]{12})',
    'firmware': r'\+VER:(.+)',
    'gyro_x': r'\+GYRO_X:(-?\d+\.?\d*)',
    'gyro_y': r'\+GYRO_Y:(-?\d+\.?\d*)',
    'gyro_z': r'\+GYRO_Z:(-?\d+\.?\d*)',
    'mic_pass': r'\+MIC_TEST:PASS',
    'mic_fail': r'\+MIC_TEST:FAIL',
    'current_charge': r'\+CURRENT_CHARGE:(\d+\.?\d*)',
    'current_sleep': r'\+CURRENT_SLEEP:(\d+\.?\d*)',
    'current_work': r'\+CURRENT_WORK:(\d+\.?\d*)',
    'rgb_red_on': r'\+RGB_STATUS:RED=1',
    'rgb_green_on': r'\+RGB_STATUS:GREEN=1',
    'rgb_blue_on': r'\+RGB_STATUS:BLUE=1'
}

# 电流检测阈值配置
CURRENT_THRESHOLDS = {
    'charge': {
        'min': 10,   # mA
        'max': 500   # mA
    },
    'sleep': {
        'min': 0.1,  # mA
        'max': 5     # mA
    },
    'work': {
        'min': 50,   # mA
        'max': 200   # mA
    }
}

# 陀螺仪校准值合理范围配置
GYRO_RANGES = {
    'x': {'min': -1000, 'max': 1000},
    'y': {'min': -1000, 'max': 1000},
    'z': {'min': -1000, 'max': 1000}
}

# UI样式配置
UI_STYLES = {
    'success_color': 'green',
    'error_color': 'red',
    'warning_color': 'orange',
    'info_color': 'blue',
    'button_height': 35,
    'group_margin': 10
}