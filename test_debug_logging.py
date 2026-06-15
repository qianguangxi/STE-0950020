# -*- coding: utf-8 -*-
"""
测试调试日志功能
验证 logger.debug() 是否正确输出到文件
"""

from logger_config import setup_logger
from pathlib import Path
import time

def test_debug_logging():
    """测试调试日志输出"""
    print("开始测试调试日志功能...")
    print()

    # 创建logger
    logger = setup_logger(__name__)

    # 写入不同级别的日志
    logger.debug("这是一条DEBUG级别日志 - 包含协议帧数据: 5A A5 00 01 02 00 05")
    logger.info("这是一条INFO级别日志")
    logger.warning("这是一条WARNING级别日志")
    logger.error("这是一条ERROR级别日志")

    # 模拟协议帧日志
    logger.debug("发送帧: 5A A5 00 01 02 00 05")
    logger.debug("接收帧: 5A A5 00 03 03 00 05 00")

    # 模拟多条日志
    print("写入100条测试日志...")
    for i in range(100):
        logger.debug(f"测试日志 #{i+1} - 这是一条用于测试的调试信息")

    print()
    print("日志写入完成！")
    print()

    # 检查生成的日志文件
    import datetime
    log_dir = Path(__file__).parent / "LOG" / "RUN_LOG"
    today = datetime.datetime.now().strftime('%Y%m%d')

    debug_log_files = list(log_dir.glob(f"debug_log_{today}*.log"))
    debug_log_files.sort()

    print(f"找到 {len(debug_log_files)} 个调试日志文件:")
    print("-" * 80)

    for log_file in debug_log_files:
        file_size = log_file.stat().st_size
        size_kb = file_size / 1024
        print(f"  {log_file.name:<30} {size_kb:>8.2f} KB")

        # 显示文件前几行内容
        print(f"\n  文件内容预览 ({log_file.name}):")
        print("  " + "-" * 76)
        with open(log_file, 'r', encoding='utf-8') as f:
            for i, line in enumerate(f):
                if i < 10:  # 只显示前10行
                    print(f"  {line.rstrip()}")
                else:
                    break
        print("  " + "-" * 76)
        print()

    print("-" * 80)
    print()

    if debug_log_files:
        print("调试日志功能正常！日志已写入文件。")
    else:
        print("未找到调试日志文件，可能有问题。")

    print()
    print("测试完成！")

if __name__ == "__main__":
    test_debug_logging()
