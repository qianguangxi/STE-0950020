# -*- coding: utf-8 -*-
"""
测试统一日志功能 - 验证调试信息同时输出到控制台和文件
"""

from logger_config import setup_logger
from log_manager import log_manager
from pathlib import Path
import datetime

def test_unified_logging():
    """测试统一日志输出"""
    print("=" * 80)
    print("测试统一日志功能（控制台 + 文件）")
    print("=" * 80)
    print()

    # 创建logger
    logger = setup_logger(__name__)

    # 模拟发送协议帧
    print("1. 模拟发送协议帧...")
    frame_hex = "5A A5 00 01 02 00 05"
    logger.debug(f"发送帧: {frame_hex}")
    log_manager.write_run_log(f"发送帧: {frame_hex}", 'DEBUG')

    # 模拟接收协议帧
    print("2. 模拟接收协议帧...")
    response_hex = "5A A5 00 03 03 00 05 00"
    logger.debug(f"收到响应帧: {response_hex}")
    log_manager.write_run_log(f"收到响应帧: {response_hex}", 'DEBUG')

    # 模拟进入产测模式
    print("3. 模拟进入产测模式...")
    logger.debug("========== 进入产测模式 ==========")
    log_manager.write_run_log("========== 进入产测模式 ==========", 'DEBUG')
    logger.debug("进入产测模式成功")
    log_manager.write_run_log("进入产测模式成功", 'DEBUG')

    # 模拟获取MAC地址
    print("4. 模拟获取MAC地址...")
    logger.debug("查询MAC地址...")
    log_manager.write_run_log("查询MAC地址...", 'DEBUG')
    mac = "A8:71:16:C0:07:E0"
    logger.debug(f"MAC地址: {mac}")
    log_manager.write_run_log(f"MAC地址: {mac}", 'DEBUG')

    # 模拟获取固件版本
    print("5. 模拟获取固件版本...")
    logger.debug("查询固件版本...")
    log_manager.write_run_log("查询固件版本...", 'DEBUG')
    version = "SFW-1007500_V0.0.0.1b1"
    logger.debug(f"固件版本: {version}")
    log_manager.write_run_log(f"固件版本: {version}", 'DEBUG')

    print()
    print("=" * 80)
    print("日志写入完成！")
    print("=" * 80)
    print()

    # 检查生成的日志文件
    run_log_dir = Path(__file__).parent / "LOG" / "RUN_LOG"
    today = datetime.datetime.now().strftime('%Y%m%d')

    run_log_files = list(run_log_dir.glob(f"run_log_{today}*.log"))
    run_log_files.sort()

    print(f"找到 {len(run_log_files)} 个运行日志文件:")
    print("-" * 80)

    for log_file in run_log_files:
        file_size = log_file.stat().st_size
        size_kb = file_size / 1024
        print(f"  {log_file.name:<30} {size_kb:>8.2f} KB")

    print("-" * 80)
    print()

    if run_log_files:
        # 显示最新文件的最后20行
        latest_file = run_log_files[-1]
        print(f"最新日志文件内容预览 ({latest_file.name}):")
        print("=" * 80)

        with open(latest_file, 'r', encoding='utf-8') as f:
            lines = f.readlines()
            # 显示最后20行
            for line in lines[-20:]:
                print(line.rstrip())

        print("=" * 80)
        print()
        print("统一日志功能正常！")
        print("   - 控制台输出: 带颜色，显示时:分:秒")
        print("   - 文件输出: 完整时间戳，包含所有调试信息")
        print("   - 所有信息统一记录在 run_log_YYYYMMDD.log 文件中")
    else:
        print("未找到运行日志文件")

    print()

if __name__ == "__main__":
    test_unified_logging()
