"""
Opus解码器封装类
使用ctypes调用opus.dll进行Opus音频解码
"""

import ctypes
import sys
import os
from pathlib import Path
from logger_config import setup_logger

logger = setup_logger(__name__)


class OpusDecoder:
    """Opus解码器封装类"""

    # Opus错误码常量
    OPUS_OK = 0
    OPUS_BAD_ARG = -1
    OPUS_BUFFER_TOO_SMALL = -2
    OPUS_INTERNAL_ERROR = -3
    OPUS_INVALID_PACKET = -4
    OPUS_UNIMPLEMENTED = -5
    OPUS_INVALID_STATE = -6
    OPUS_ALLOC_FAIL = -7

    def __init__(self, sample_rate=16000, channels=1):
        """
        初始化Opus解码器

        Args:
            sample_rate: 采样率 (8000, 12000, 16000, 24000, 或 48000 Hz)
            channels: 声道数 (1=单声道, 2=立体声)
        """
        self.sample_rate = sample_rate
        self.channels = channels
        self.decoder = None
        self.opus_lib = None

        # 加载opus.dll
        self._load_opus_dll()

        # 创建解码器
        self._create_decoder()

    def _load_opus_dll(self):
        """加载opus.dll并定义函数签名"""
        try:
            # 获取DLL路径（兼容PyInstaller打包，DLL外置于exe同级目录）
            if getattr(sys, 'frozen', False):
                base_path = Path(sys.executable).parent
            else:
                base_path = Path(__file__).parent
            dll_path = base_path / "DLL" / "opus.dll"

            if not dll_path.exists():
                raise FileNotFoundError(f"找不到opus.dll: {dll_path}")

            # 加载DLL
            self.opus_lib = ctypes.CDLL(str(dll_path))
            logger.debug(f"成功加载opus.dll: {dll_path}")

            # ===== 定义函数签名 =====

            # opus_decoder_create(opus_int32 Fs, int channels, int *error) -> OpusDecoder*
            self.opus_lib.opus_decoder_create.argtypes = [
                ctypes.c_int32,  # Fs (采样率)
                ctypes.c_int,    # channels (声道数)
                ctypes.POINTER(ctypes.c_int)  # error (错误码指针)
            ]
            self.opus_lib.opus_decoder_create.restype = ctypes.c_void_p

            # opus_decode(OpusDecoder *st, const unsigned char *data, opus_int32 len,
            #             opus_int16 *pcm, int frame_size, int decode_fec) -> int
            self.opus_lib.opus_decode.argtypes = [
                ctypes.c_void_p,  # OpusDecoder*
                ctypes.POINTER(ctypes.c_ubyte),  # data
                ctypes.c_int32,   # len
                ctypes.POINTER(ctypes.c_int16),  # pcm
                ctypes.c_int,     # frame_size
                ctypes.c_int      # decode_fec
            ]
            self.opus_lib.opus_decode.restype = ctypes.c_int

            # opus_decoder_destroy(OpusDecoder *st) -> void
            self.opus_lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
            self.opus_lib.opus_decoder_destroy.restype = None

            # opus_packet_get_nb_samples(const unsigned char packet[], opus_int32 len, opus_int32 Fs) -> int
            self.opus_lib.opus_packet_get_nb_samples.argtypes = [
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_int32,
                ctypes.c_int32
            ]
            self.opus_lib.opus_packet_get_nb_samples.restype = ctypes.c_int

            # opus_packet_get_nb_frames(const unsigned char packet[], opus_int32 len) -> int
            self.opus_lib.opus_packet_get_nb_frames.argtypes = [
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_int32
            ]
            self.opus_lib.opus_packet_get_nb_frames.restype = ctypes.c_int

            logger.debug("opus.dll函数签名定义完成")

        except Exception as e:
            logger.error(f"加载opus.dll失败: {e}")
            raise

    def _create_decoder(self):
        """创建Opus解码器"""
        try:
            error = ctypes.c_int()

            # 调用opus_decoder_create
            self.decoder = self.opus_lib.opus_decoder_create(
                self.sample_rate,
                self.channels,
                ctypes.byref(error)
            )

            if error.value != self.OPUS_OK:
                raise RuntimeError(f"创建Opus解码器失败，错误码: {error.value}")

            if not self.decoder:
                raise RuntimeError("创建Opus解码器失败，返回NULL")

            logger.info(f"Opus解码器创建成功 (采样率={self.sample_rate}Hz, 声道={self.channels})")

        except Exception as e:
            logger.error(f"创建Opus解码器失败: {e}")
            raise

    def decode_packet(self, packet_data, max_frame_size=5760):
        """
        解码单个Opus数据包

        Args:
            packet_data: Opus编码的数据包 (bytes)
            max_frame_size: 最大帧大小（每声道采样数），默认5760 (120ms @ 48kHz)

        Returns:
            bytes: 解码后的PCM数据 (16位有符号整数)，或 None (解码失败)
        """
        try:
            if not packet_data:
                logger.warning("数据包为空")
                return None

            # 确保packet_data是bytes类型
            if isinstance(packet_data, bytearray):
                packet_data = bytes(packet_data)
            elif not isinstance(packet_data, bytes):
                logger.error(f"packet_data类型错误: {type(packet_data)}")
                return None

            # 创建ctypes数组 - 从bytes直接创建
            packet_array = (ctypes.c_ubyte * len(packet_data)).from_buffer_copy(packet_data)

            # 获取数据包的采样数
            nb_samples = self.opus_lib.opus_packet_get_nb_samples(
                packet_array,
                len(packet_data),
                self.sample_rate
            )

            if nb_samples <= 0:
                logger.warning(f"无效的数据包，采样数={nb_samples}")
                return None

            # 创建PCM输出缓冲区
            frame_size = min(nb_samples, max_frame_size)
            pcm_buffer = (ctypes.c_int16 * (frame_size * self.channels))()

            # 解码
            decoded_samples = self.opus_lib.opus_decode(
                self.decoder,
                packet_array,
                len(packet_data),
                pcm_buffer,
                frame_size,
                0  # decode_fec = 0 (不使用FEC)
            )

            if decoded_samples < 0:
                logger.error(f"解码失败，错误码: {decoded_samples}")
                return None

            # 转换为bytes - 使用struct将c_int16数组转换为bytes
            import struct
            pcm_values = pcm_buffer[:decoded_samples * self.channels]
            pcm_bytes = struct.pack(f'{len(pcm_values)}h', *pcm_values)
            logger.debug(f"解码成功: {len(packet_data)}字节 -> {decoded_samples}采样 ({len(pcm_bytes)}字节PCM)")

            return pcm_bytes

        except Exception as e:
            logger.error(f"解码数据包失败: {e}")
            return None

    def decode_file_with_frame_info(self, opus_file_path, frame_info_path, output_pcm_path=None):
        """
        使用帧信息文件解码Opus文件

        Args:
            opus_file_path: Opus文件路径
            frame_info_path: 帧信息文件路径（每行一个帧长度）
            output_pcm_path: 输出PCM文件路径（可选）

        Returns:
            bytes: 完整的PCM数据，或 None
        """
        try:
            # 读取Opus文件
            with open(opus_file_path, 'rb') as f:
                opus_data = f.read()

            # 读取帧长度信息
            with open(frame_info_path, 'r') as f:
                frame_lengths = [int(line.strip()) for line in f if line.strip()]

            logger.info(f"读取Opus文件: {opus_file_path} ({len(opus_data)}字节)")
            logger.info(f"帧数量: {len(frame_lengths)}")

            # 逐帧解码
            all_pcm_data = bytearray()
            offset = 0

            for i, frame_len in enumerate(frame_lengths):
                if offset + frame_len > len(opus_data):
                    logger.warning(f"帧{i}超出文件范围")
                    break

                frame_data = opus_data[offset:offset + frame_len]
                pcm_data = self.decode_packet(frame_data)

                if pcm_data:
                    all_pcm_data.extend(pcm_data)
                else:
                    logger.warning(f"帧{i}解码失败")

                offset += frame_len

            pcm_bytes = bytes(all_pcm_data)

            if pcm_bytes and output_pcm_path:
                with open(output_pcm_path, 'wb') as f:
                    f.write(pcm_bytes)
                logger.info(f"PCM数据已保存: {output_pcm_path} ({len(pcm_bytes)}字节)")

            return pcm_bytes

        except Exception as e:
            logger.error(f"解码文件失败: {e}")
            return None

    def decode_file(self, opus_file_path, output_pcm_path=None, fixed_frame_size=None):
        """
        解码整个Opus文件为PCM数据

        自动检测数据格式：
        - 带帧长前缀格式: [2字节大端帧长][Opus帧数据][2字节帧长][Opus帧数据]...
        - 固定帧大小格式: 每帧固定N字节连续排列

        Args:
            opus_file_path: Opus文件路径
            output_pcm_path: 输出PCM文件路径（可选）
            fixed_frame_size: 固定帧大小（字节），如果为None则尝试智能识别

        Returns:
            bytes: 完整的PCM数据，或 None (解码失败)
        """
        try:
            # 读取Opus文件
            with open(opus_file_path, 'rb') as f:
                opus_data = f.read()

            logger.info(f"读取Opus文件: {opus_file_path} ({len(opus_data)}字节)")

            # 诊断日志：打印文件前32字节hex
            if len(opus_data) >= 32:
                logger.info(f"文件前32字节: {' '.join(f'{b:02X}' for b in opus_data[:32])}")
            elif len(opus_data) > 0:
                logger.info(f"文件全部字节({len(opus_data)}): {' '.join(f'{b:02X}' for b in opus_data)}")

            if fixed_frame_size:
                # 使用固定帧大小解码
                return self._decode_fixed_frame_size(opus_data, fixed_frame_size, output_pcm_path)

            # 自动检测格式：检查前2字节是否为合理的帧长前缀
            # 先尝试跳过前导零字节（某些数据流开头可能有零填充）
            detect_data = opus_data
            skip_offset = 0
            while skip_offset + 2 <= len(detect_data):
                probe_len = int.from_bytes(detect_data[skip_offset:skip_offset + 2], 'big')
                if probe_len > 0:
                    break
                skip_offset += 2  # 跳过 00 00 (零长度前缀)
            if skip_offset > 0:
                logger.info(f"跳过前导零字节: {skip_offset} 字节")

            if skip_offset + 4 <= len(detect_data):
                first_len = int.from_bytes(detect_data[skip_offset:skip_offset + 2], 'big')
                # Opus帧通常在3~1000字节之间，且帧长+前缀不应超过总数据长度
                if 1 <= first_len <= 1000 and (skip_offset + 2 + first_len) <= len(detect_data):
                    # 进一步验证：检查第一帧之后的下一个前缀是否也合理
                    next_offset = skip_offset + 2 + first_len
                    if next_offset + 2 <= len(detect_data):
                        second_len = int.from_bytes(detect_data[next_offset:next_offset + 2], 'big')
                        if 1 <= second_len <= 1000:
                            logger.info(f"检测到帧长前缀格式，首帧长度={first_len}, 第二帧长度={second_len} (跳过{skip_offset}字节前导零)")
                            return self._decode_with_length_prefix(opus_data, prefix_size=2, output_pcm_path=output_pcm_path)
                    else:
                        # 数据只有一帧，仅靠首帧长度判断
                        logger.info(f"检测到帧长前缀格式（单帧），首帧长度={first_len}")
                        return self._decode_with_length_prefix(opus_data, prefix_size=2, output_pcm_path=output_pcm_path)

            # Fallback: 智能检测固定帧大小模式
            logger.info("未检测到帧长前缀，使用固定帧大小模式")
            return self._decode_auto_detect(opus_data, output_pcm_path)

        except Exception as e:
            logger.error(f"解码文件失败: {e}")
            return None

    def _decode_fixed_frame_size(self, opus_data, frame_size, output_pcm_path=None):
        """按固定帧大小解码"""
        all_pcm_data = bytearray()
        offset = 0
        frame_count = 0

        while offset < len(opus_data):
            # 获取当前帧
            frame_end = min(offset + frame_size, len(opus_data))
            frame_data = opus_data[offset:frame_end]

            if len(frame_data) < 2:  # Opus帧至少2字节
                break

            # 解码帧
            pcm_data = self.decode_packet(frame_data)

            if pcm_data:
                all_pcm_data.extend(pcm_data)
                frame_count += 1
            else:
                logger.warning(f"帧{frame_count}解码失败 (offset={offset}, size={len(frame_data)})")

            offset += frame_size

        logger.info(f"成功解码 {frame_count} 帧")
        pcm_bytes = bytes(all_pcm_data)

        if pcm_bytes and output_pcm_path:
            with open(output_pcm_path, 'wb') as f:
                f.write(pcm_bytes)
            logger.info(f"PCM数据已保存: {output_pcm_path} ({len(pcm_bytes)}字节)")

        return pcm_bytes

    def _decode_with_length_prefix(self, opus_data, prefix_size=2, output_pcm_path=None):
        """解码带帧长前缀的 Opus 数据流

        数据格式: [前缀N字节(大端帧长)] [Opus帧数据] [前缀] [Opus帧] ...

        Args:
            opus_data: 带帧长前缀的Opus数据 (bytes)
            prefix_size: 帧长前缀字节数，默认2
            output_pcm_path: 输出PCM/WAV文件路径（可选）

        Returns:
            bytes: 完整的PCM数据，或 None
        """
        all_pcm_data = bytearray()
        offset = 0
        frame_index = 0
        decode_success = 0
        decode_fail = 0
        zero_skip_count = 0

        # 诊断日志：打印前16字节hex
        if len(opus_data) >= 16:
            logger.info(f"帧长前缀解码 - 数据前16字节: {' '.join(f'{b:02X}' for b in opus_data[:16])}")

        while offset + prefix_size <= len(opus_data):
            # 读取帧长（大端序）
            frame_len = int.from_bytes(opus_data[offset:offset + prefix_size], 'big')

            # 跳过零长度帧（可能是填充或对齐数据）
            if frame_len == 0:
                zero_skip_count += 1
                offset += prefix_size
                continue

            offset += prefix_size

            # 验证帧长合理性
            if frame_len > 1000 or offset + frame_len > len(opus_data):
                logger.warning(f"帧{frame_index}: 无效帧长={frame_len}, offset={offset - prefix_size}, 停止解析")
                break

            # 提取并解码 Opus 帧
            frame_data = opus_data[offset:offset + frame_len]
            pcm_data = self.decode_packet(frame_data)

            if pcm_data:
                all_pcm_data.extend(pcm_data)
                decode_success += 1
                logger.debug(f"帧{frame_index}: {frame_len}字节 -> {len(pcm_data) // 2}采样")
            else:
                decode_fail += 1
                logger.warning(f"帧{frame_index}: 解码失败 (offset={offset}, size={frame_len})")

            offset += frame_len
            frame_index += 1

        logger.info(f"帧长前缀解码完成: 共{frame_index}帧, 成功{decode_success}, 失败{decode_fail}, 跳过零帧{zero_skip_count}")

        pcm_bytes = bytes(all_pcm_data) if all_pcm_data else None

        # 保存 WAV
        if output_pcm_path and pcm_bytes:
            self._save_wav(output_pcm_path, pcm_bytes)

        return pcm_bytes

    def _save_wav(self, output_path, pcm_data):
        """将PCM数据保存为WAV文件

        Args:
            output_path: 输出文件路径
            pcm_data: PCM数据 (bytes, 16位有符号整数)
        """
        try:
            import wave
            with wave.open(output_path, 'wb') as wav_file:
                wav_file.setnchannels(self.channels)
                wav_file.setsampwidth(2)  # 16位 = 2字节
                wav_file.setframerate(self.sample_rate)
                wav_file.writeframes(pcm_data)
            logger.info(f"WAV文件已保存: {output_path} ({len(pcm_data)}字节PCM)")
        except Exception as e:
            logger.error(f"保存WAV文件失败: {e}")

    def _decode_auto_detect(self, opus_data, output_pcm_path=None):
        """自动检测帧边界（实验性）"""
        # 尝试常见的帧大小
        common_sizes = [120, 160, 240, 320, 480, 640, 960, 1920]

        for size in common_sizes:
            logger.debug(f"尝试帧大小: {size}字节")
            try:
                result = self._decode_fixed_frame_size(opus_data, size)
                if result and len(result) > 0:
                    logger.info(f"自动检测成功，帧大小: {size}字节")
                    if output_pcm_path:
                        with open(output_pcm_path, 'wb') as f:
                            f.write(result)
                    return result
            except:
                continue

        logger.error("自动检测失败，请指定fixed_frame_size参数")
        return None

    def decode_stream(self, opus_stream_data):
        """
        解码Opus流数据（支持多帧）

        Args:
            opus_stream_data: Opus流数据 (bytes)

        Returns:
            bytes: 解码后的PCM数据，或 None
        """
        try:
            # TODO: 实现多帧解码
            # 需要解析Opus帧边界
            # 目前先使用简单的单帧解码
            return self.decode_packet(opus_stream_data)

        except Exception as e:
            logger.error(f"解码流数据失败: {e}")
            return None

    def __del__(self):
        """析构函数，释放解码器资源"""
        if self.decoder and self.opus_lib:
            try:
                self.opus_lib.opus_decoder_destroy(self.decoder)
                logger.debug("Opus解码器已销毁")
            except:
                pass


def pcm_to_wav(pcm_data, sample_rate, channels, output_wav_path):
    """
    将PCM数据转换为WAV文件

    Args:
        pcm_data: PCM数据 (bytes, 16位有符号整数)
        sample_rate: 采样率
        channels: 声道数
        output_wav_path: 输出WAV文件路径
    """
    try:
        import wave

        with wave.open(output_wav_path, 'wb') as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)  # 16位 = 2字节
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm_data)

        logger.info(f"WAV文件已保存: {output_wav_path}")
        return True

    except Exception as e:
        logger.error(f"保存WAV文件失败: {e}")
        return False


if __name__ == "__main__":
    # 简单测试
    print("Opus解码器模块加载成功")
    print(f"采样率: 16000 Hz")
    print(f"声道数: 1 (单声道)")
