# -*- coding: utf-8 -*-
"""
日志配置模块 - 统一配置所有模块的日志格式
只负责控制台输出（带颜色），文件输出由 log_manager 统一管理
"""

import logging
import sys


class ColoredFormatter(logging.Formatter):
    """带颜色的控制台日志格式化器（仅在终端支持时使用）"""

    # ANSI颜色代码
    COLORS = {
        'DEBUG': '\033[36m',    # 青色
        'INFO': '\033[32m',     # 绿色
        'WARNING': '\033[33m',  # 黄色
        'ERROR': '\033[31m',    # 红色
        'CRITICAL': '\033[35m', # 紫色
        'RESET': '\033[0m'      # 重置
    }

    def format(self, record):
        # 添加颜色（如果支持）
        if hasattr(sys.stderr, 'isatty') and sys.stderr.isatty():
            levelname = record.levelname
            if levelname in self.COLORS:
                record.levelname = f"{self.COLORS[levelname]}{levelname}{self.COLORS['RESET']}"

        return super().format(record)


def setup_logger(name=None, level=logging.DEBUG):
    """
    配置并返回一个 logger 实例

    日志格式: [时间] [级别] [线程名] [模块名] 消息

    日志输出:
    - 控制台（带颜色，只显示时:分:秒）

    注意: 如果需要记录到文件，请使用 log_manager.write_run_log()

    Args:
        name: logger 名称，通常使用 __name__
        level: 日志级别，默认 DEBUG

    Returns:
        logging.Logger: 配置好的 logger 实例
    """
    logger = logging.getLogger(name)

    # 如果已经有 handler，说明已经配置过了，直接返回
    if logger.handlers:
        return logger

    logger.setLevel(level)

    # 日志格式: [时间] [级别] [线程名] [模块名] 消息
    console_log_format = '[%(asctime)s] [%(levelname)s] [%(threadName)s] [%(name)s] %(message)s'
    console_date_format = '%H:%M:%S'  # 控制台只显示时分秒

    # ========== 控制台 Handler ==========
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)

    # 使用带颜色的格式化器
    console_formatter = ColoredFormatter(console_log_format, datefmt=console_date_format)
    console_handler.setFormatter(console_formatter)

    logger.addHandler(console_handler)

    # 防止日志向上传播（避免重复输出）
    logger.propagate = False

    return logger


def set_global_log_level(level):
    """
    设置全局日志级别

    Args:
        level: 日志级别 (logging.DEBUG, logging.INFO, 等)
    """
    logging.getLogger().setLevel(level)

    # 更新所有已存在的 logger
    for logger_name in logging.Logger.manager.loggerDict:
        logger = logging.getLogger(logger_name)
        logger.setLevel(level)
        for handler in logger.handlers:
            handler.setLevel(level)
