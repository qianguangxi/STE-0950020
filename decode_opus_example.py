"""
Opus解码示例脚本
演示如何使用OpusDecoder类解码Opus文件
"""

import os
from pathlib import Path
from opus_decoder import OpusDecoder, pcm_to_wav
from logger_config import setup_logger

logger = setup_logger(__name__)


def decode_opus_file_to_wav(opus_file_path, wav_file_path, sample_rate=16000, channels=1):
    """
    将Opus文件解码为WAV文件

    Args:
        opus_file_path: 输入的Opus文件路径
        wav_file_path: 输出的WAV文件路径
        sample_rate: 采样率，默认16000 Hz
        channels: 声道数，默认1 (单声道)

    Returns:
        bool: True (成功) 或 False (失败)
    """
    try:
        print(f"\n{'='*60}")
        print(f"开始解码Opus文件")
        print(f"{'='*60}")
        print(f"输入文件: {opus_file_path}")
        print(f"输出文件: {wav_file_path}")
        print(f"采样率: {sample_rate} Hz")
        print(f"声道数: {channels}")
        print(f"-"*60)

        # 检查输入文件是否存在
        if not os.path.exists(opus_file_path):
            print(f"错误: 文件不存在 - {opus_file_path}")
            return False

        # 创建解码器
        print("创建Opus解码器...")
        decoder = OpusDecoder(sample_rate=sample_rate, channels=channels)

        # 解码文件
        print("开始解码...")
        pcm_data = decoder.decode_file(opus_file_path)

        if not pcm_data:
            print("错误: 解码失败")
            return False

        print(f"解码成功! PCM数据大小: {len(pcm_data)} 字节")

        # 转换为WAV文件
        print(f"保存为WAV文件...")
        success = pcm_to_wav(pcm_data, sample_rate, channels, wav_file_path)

        if success:
            # 计算音频时长
            duration = len(pcm_data) / (sample_rate * channels * 2)  # 2字节每采样
            print(f"{'='*60}")
            print(f"解码完成!")
            print(f"WAV文件: {wav_file_path}")
            print(f"文件大小: {os.path.getsize(wav_file_path)} 字节")
            print(f"音频时长: {duration:.2f} 秒")
            print(f"{'='*60}\n")
            return True
        else:
            print("错误: 保存WAV文件失败")
            return False

    except Exception as e:
        print(f"解码过程出错: {e}")
        logger.error(f"解码出错: {e}", exc_info=True)
        return False


def main():
    """主函数 - 解码示例"""

    # 确定voice目录
    voice_dir = Path(__file__).parent / "voice"

    # 示例1: 解码采集的音频文件 (caiji.opus)
    caiji_opus = voice_dir / "caiji.opus"
    caiji_wav = voice_dir / "caiji.wav"

    if caiji_opus.exists():
        print("\n【示例1】解码采集的音频文件 (caiji.opus)")
        decode_opus_file_to_wav(
            str(caiji_opus),
            str(caiji_wav),
            sample_rate=16000,
            channels=1
        )
    else:
        print(f"\n提示: 未找到采集文件 {caiji_opus}")
        print(f"请先运行麦克风测试以生成该文件")

    # 示例2: 解码原始音频文件 (yuanshi.opus)
    yuanshi_opus = voice_dir / "yuanshi.opus"
    yuanshi_wav = voice_dir / "yuanshi.wav"

    if yuanshi_opus.exists():
        print("\n【示例2】解码原始音频文件 (yuanshi.opus)")
        decode_opus_file_to_wav(
            str(yuanshi_opus),
            str(yuanshi_wav),
            sample_rate=16000,
            channels=1
        )
    else:
        print(f"\n提示: 未找到原始文件 {yuanshi_opus}")

    print("\n" + "="*60)
    print("解码示例执行完成")
    print("="*60)


if __name__ == "__main__":
    main()
