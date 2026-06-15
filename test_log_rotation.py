# -*- coding: utf-8 -*-
"""
测试日志轮转功能
"""

from log_manager import log_manager
import time

def test_log_rotation():
    """测试运行日志轮转"""
    print("开始测试日志轮转功能...")
    print(f"日志文件大小限制: {log_manager.MAX_LOG_FILE_SIZE / 1024 / 1024:.1f} MB")
    print()

    # 写入大量日志来触发轮转
    # 每条日志约 100 字节，写入 110,000 条约 11MB
    log_count = 110000
    print(f"准备写入 {log_count} 条日志（约 11MB）...")

    for i in range(log_count):
        log_manager.write_run_log(
            f"测试日志 #{i+1} - 这是一条用于测试日志轮转功能的测试日志消息",
            'INFO'
        )

        # 每10000条显示一次进度
        if (i + 1) % 10000 == 0:
            print(f"已写入 {i+1} 条日志...")

    print()
    print("日志写入完成！")
    print()

    # 检查生成的日志文件
    import datetime
    from pathlib import Path

    run_log_dir = Path(__file__).parent / "LOG" / "RUN_LOG"
    today = datetime.datetime.now().strftime('%Y%m%d')

    log_files = list(run_log_dir.glob(f"run_log_{today}*.log"))
    log_files.sort()

    print(f"找到 {len(log_files)} 个日志文件:")
    print("-" * 80)

    total_size = 0
    for log_file in log_files:
        file_size = log_file.stat().st_size
        total_size += file_size
        size_mb = file_size / 1024 / 1024
        print(f"  {log_file.name:<30} {size_mb:>8.2f} MB")

    print("-" * 80)
    print(f"总大小: {total_size / 1024 / 1024:.2f} MB")
    print()

    # 验证轮转是否正确
    if len(log_files) > 1:
        print("✅ 日志轮转功能正常！文件已自动分割。")
    else:
        print("⚠️  只有一个日志文件，可能未达到轮转阈值。")

    print()
    print("测试完成！")

if __name__ == "__main__":
    test_log_rotation()
