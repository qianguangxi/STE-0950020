"""
测试解码猫咪音频文件 (每帧120字节)
"""

from pathlib import Path
from opus_decoder import OpusDecoder, pcm_to_wav

def test_decode():
    voice_dir = Path(__file__).parent / "voice"
    cat_opus = voice_dir / "30cm下距离猫咪音频采集.opus"
    cat_wav = voice_dir / "30cm下距离猫咪音频采集.wav"

    print("="*60)
    print("测试解码 30cm下距离猫咪音频采集.opus")
    print("="*60)
    print(f"输入文件: {cat_opus}")
    print(f"输出文件: {cat_wav}")
    print(f"帧大小: 120 字节")
    print(f"采样率: 16000 Hz")
    print(f"声道: 1 (单声道)")
    print("-"*60)

    if not cat_opus.exists():
        print(f"错误: 文件不存在 - {cat_opus}")
        return False

    # 创建解码器
    print("创建Opus解码器...")
    decoder = OpusDecoder(sample_rate=16000, channels=1)

    # 解码文件 (固定帧大小120字节)
    print("开始解码...")
    pcm_data = decoder.decode_file(
        str(cat_opus),
        fixed_frame_size=120
    )

    if pcm_data and len(pcm_data) > 0:
        print(f"解码成功! PCM数据大小: {len(pcm_data)} 字节")

        # 保存为WAV
        print("保存为WAV文件...")
        pcm_to_wav(pcm_data, 16000, 1, str(cat_wav))

        # 计算音频时长
        duration = len(pcm_data) / (16000 * 1 * 2)  # 2字节每采样
        print(f"音频时长: {duration:.2f} 秒")
        print("="*60)
        print("解码成功!")
        print("="*60)
        return True
    else:
        print("解码失败!")
        return False

if __name__ == "__main__":
    test_decode()
