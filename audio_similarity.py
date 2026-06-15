"""
音频相似度对比模块 - 基于傅里叶变换的频域分析
用于对比参考音频和采集音频的频谱相似度，判断麦克风是否工作正常

优势：
1. 不受录制时间延迟影响
2. 不受音量大小影响（归一化频谱）
3. 对环境噪音有一定鲁棒性
4. 更符合声学特性
"""

import numpy as np
import wave
import os
from datetime import datetime
from logger_config import setup_logger

logger = setup_logger(__name__)

# matplotlib 延迟导入（避免 PyInstaller 打包时模块加载顺序问题）
_MATPLOTLIB_AVAILABLE = None  # None=未检测, True=可用, False=不可用
_plt = None


def _ensure_matplotlib():
    """延迟导入matplotlib，返回是否可用"""
    global _MATPLOTLIB_AVAILABLE, _plt
    if _MATPLOTLIB_AVAILABLE is not None:
        return _MATPLOTLIB_AVAILABLE
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        plt.rcParams['font.sans-serif'] = ['SimHei', 'Microsoft YaHei', 'WenQuanYi Micro Hei', 'sans-serif']
        plt.rcParams['axes.unicode_minus'] = False
        _plt = plt
        _MATPLOTLIB_AVAILABLE = True
        logger.info("matplotlib 导入成功，SNR调试图功能可用")
    except Exception as e:
        _MATPLOTLIB_AVAILABLE = False
        logger.error(f"matplotlib 导入失败: {e}")
        try:
            from log_manager import log_manager
            import traceback
            log_manager.write_run_log(f"matplotlib 导入失败: {e}\n{traceback.format_exc()}", 'ERROR')
        except:
            pass
    return _MATPLOTLIB_AVAILABLE


def read_wav_file(wav_path):
    """
    读取WAV文件的PCM数据

    Args:
        wav_path: WAV文件路径

    Returns:
        tuple: (sample_rate, pcm_data_array)
    """
    try:
        with wave.open(wav_path, 'rb') as wav_file:
            sample_rate = wav_file.getframerate()
            channels = wav_file.getnchannels()
            sampwidth = wav_file.getsampwidth()
            n_frames = wav_file.getnframes()

            # 读取所有帧
            frames = wav_file.readframes(n_frames)

            # 转换为numpy数组
            if sampwidth == 2:  # 16位
                dtype = np.int16
            elif sampwidth == 4:  # 32位
                dtype = np.int32
            else:
                raise ValueError(f"不支持的采样宽度: {sampwidth}")

            pcm_array = np.frombuffer(frames, dtype=dtype)

            # 如果是立体声，转换为单声道
            if channels == 2:
                pcm_array = pcm_array.reshape(-1, 2).mean(axis=1).astype(dtype)

            logger.debug(f"读取WAV: {wav_path}, 采样率={sample_rate}, 长度={len(pcm_array)}")

            return sample_rate, pcm_array

    except Exception as e:
        logger.error(f"读取WAV文件失败: {e}")
        return None, None


def normalize_audio(pcm_data):
    """
    归一化音频数据到 [-1.0, 1.0]

    Args:
        pcm_data: PCM数据数组

    Returns:
        numpy.array: 归一化后的数据
    """
    if len(pcm_data) == 0:
        return pcm_data

    # 转换为浮点数并归一化
    pcm_float = pcm_data.astype(np.float64)
    max_val = np.abs(pcm_float).max()

    if max_val > 0:
        pcm_normalized = pcm_float / max_val
    else:
        pcm_normalized = pcm_float

    return pcm_normalized


def compute_fft_spectrum(audio_data, sample_rate):
    """
    计算音频的FFT频谱

    Args:
        audio_data: 归一化后的音频数据
        sample_rate: 采样率

    Returns:
        tuple: (frequencies, magnitude_spectrum)
            frequencies: 频率数组 (Hz)
            magnitude_spectrum: 归一化幅度谱
    """
    # 应用汉明窗减少频谱泄漏
    window = np.hamming(len(audio_data))
    windowed_data = audio_data * window

    # 计算FFT
    fft_result = np.fft.rfft(windowed_data)

    # 计算幅度谱
    magnitude = np.abs(fft_result)

    # 归一化幅度谱
    if magnitude.max() > 0:
        magnitude = magnitude / magnitude.max()

    # 计算对应的频率
    frequencies = np.fft.rfftfreq(len(audio_data), 1.0 / sample_rate)

    return frequencies, magnitude


def extract_spectral_features(frequencies, magnitude, sample_rate):
    """
    从频谱中提取特征

    Args:
        frequencies: 频率数组
        magnitude: 幅度谱
        sample_rate: 采样率

    Returns:
        dict: 频谱特征
    """
    features = {}

    # 只分析有效频率范围（300Hz - 6000Hz，语音/音乐主体频率）
    # 排除低频噪音（风扇、空调等）和高频噪声
    valid_range = (frequencies >= 200) & (frequencies <= 8000)
    valid_freqs = frequencies[valid_range]
    valid_mag = magnitude[valid_range]

    if len(valid_mag) == 0 or valid_mag.max() == 0:
        logger.warning("频谱数据无效")
        return None

    # 1. 主频（Peak Frequency）- 幅度最大的频率
    peak_idx = np.argmax(valid_mag)
    features['peak_frequency'] = valid_freqs[peak_idx]
    features['peak_magnitude'] = valid_mag[peak_idx]

    # 2. 频谱质心（Spectral Centroid）- 频谱的"重心"
    spectral_centroid = np.sum(valid_freqs * valid_mag) / np.sum(valid_mag)
    features['spectral_centroid'] = spectral_centroid

    # 3. 频谱带宽（Spectral Bandwidth）
    spectral_bandwidth = np.sqrt(
        np.sum(((valid_freqs - spectral_centroid) ** 2) * valid_mag) / np.sum(valid_mag)
    )
    features['spectral_bandwidth'] = spectral_bandwidth

    # 4. 频谱滚降点（Spectral Rolloff）- 85%能量所在的频率
    cumulative_energy = np.cumsum(valid_mag ** 2)
    total_energy = cumulative_energy[-1]
    rolloff_threshold = 0.85 * total_energy
    rolloff_idx = np.where(cumulative_energy >= rolloff_threshold)[0]
    if len(rolloff_idx) > 0:
        features['spectral_rolloff'] = valid_freqs[rolloff_idx[0]]
    else:
        features['spectral_rolloff'] = valid_freqs[-1]

    # 5. 频谱能量
    features['spectral_energy'] = np.sum(valid_mag ** 2)

    # 6. 保存完整的归一化频谱用于后续比对
    features['frequencies'] = valid_freqs
    features['magnitude'] = valid_mag

    logger.debug(f"频谱特征: 主频={features['peak_frequency']:.1f}Hz, "
                 f"质心={features['spectral_centroid']:.1f}Hz, "
                 f"带宽={features['spectral_bandwidth']:.1f}Hz")

    return features


def compare_spectral_features(features1, features2):
    """
    比较两个音频的频谱特征

    Args:
        features1: 参考音频的频谱特征
        features2: 采集音频的频谱特征

    Returns:
        dict: 相似度指标
    """
    if not features1 or not features2:
        return None

    metrics = {}

    # 1. 主频相似度
    freq_diff = abs(features1['peak_frequency'] - features2['peak_frequency'])
    # 转换为相似度分数（频差100Hz内匹配，差1Hz扣1分）
    freq_similarity = max(0, 100 - freq_diff)
    metrics['peak_frequency_similarity'] = min(100, freq_similarity)

    # 2. 频谱质心相似度
    centroid_diff = abs(features1['spectral_centroid'] - features2['spectral_centroid'])
    centroid_similarity = max(0, 100 - centroid_diff / 10)
    metrics['centroid_similarity'] = min(100, centroid_similarity)

    # 3. 频谱相关系数
    # 插值使两个频谱在相同的频率点上
    freq1 = features1['frequencies']
    mag1 = features1['magnitude']
    freq2 = features2['frequencies']
    mag2 = features2['magnitude']

    # 使用共同的频率范围
    min_freq = max(freq1[0], freq2[0])
    max_freq = min(freq1[-1], freq2[-1])
    common_freqs = np.linspace(min_freq, max_freq, 1000)

    # 插值
    mag1_interp = np.interp(common_freqs, freq1, mag1)
    mag2_interp = np.interp(common_freqs, freq2, mag2)

    # 计算相关系数
    correlation = np.corrcoef(mag1_interp, mag2_interp)[0, 1]
    if np.isnan(correlation):
        correlation = 0.0
    metrics['spectral_correlation'] = correlation

    # 4. 频谱欧氏距离（归一化）
    euclidean_dist = np.sqrt(np.mean((mag1_interp - mag2_interp) ** 2))
    # 转换为相似度分数
    distance_similarity = max(0, 100 * (1 - euclidean_dist))
    metrics['spectral_distance_similarity'] = distance_similarity

    # 5. 余弦相似度
    dot_product = np.dot(mag1_interp, mag2_interp)
    norm1 = np.linalg.norm(mag1_interp)
    norm2 = np.linalg.norm(mag2_interp)
    if norm1 > 0 and norm2 > 0:
        cosine_sim = dot_product / (norm1 * norm2)
        metrics['cosine_similarity'] = cosine_sim
    else:
        metrics['cosine_similarity'] = 0.0

    logger.debug(f"频谱相似度指标: {metrics}")

    return metrics


def calculate_overall_score(metrics):
    """
    根据多个频域指标计算综合相似度评分

    Args:
        metrics: 频域相似度指标字典

    Returns:
        float: 综合相似度评分 (0-100)
    """
    if not metrics:
        return 0.0

    # 加权平均
    # 主频相似度（30%）- 验证核心频率
    peak_freq_score = metrics.get('peak_frequency_similarity', 0)

    # 频谱相关系数（30%）- 整体频谱形状
    correlation_score = (metrics.get('spectral_correlation', 0) + 1) / 2 * 100

    # 频谱距离相似度（20%）
    distance_score = metrics.get('spectral_distance_similarity', 0)

    # 余弦相似度（15%）
    cosine_score = (metrics.get('cosine_similarity', 0) + 1) / 2 * 100

    # 质心相似度（5%）
    centroid_score = metrics.get('centroid_similarity', 0)

    # 打印各维度独立得分和权重，方便后续调参
    logger.debug(f"各维度得分: 主频={peak_freq_score:.1f}(w=0.30), 相关={correlation_score:.1f}(w=0.30), "
                 f"距离={distance_score:.1f}(w=0.20), 余弦={cosine_score:.1f}(w=0.15), 质心={centroid_score:.1f}(w=0.05)")

    overall = (
        peak_freq_score * 0.30 +
        correlation_score * 0.30 +
        distance_score * 0.20 +
        cosine_score * 0.15 +
        centroid_score * 0.05
    )

    logger.debug(f"综合评分: {overall:.2f}")

    return overall


def save_snr_debug_chart(frame_energies, noise_percentile, signal_percentile, snr_value, output_dir, mac_address, passed, ref_frame_energies=None):
    """
    保存SNR能量分布调试图（两张子图）

    参数:
        frame_energies: list, 每帧的能量值（按时间顺序）
        noise_percentile: float, 底噪帧比例
        signal_percentile: float, 信号帧比例
        snr_value: float, 计算出的SNR值
        output_dir: str, 输出目录路径（通常为 IMAGE/{批次号}）
        mac_address: str, 模块MAC地址
        passed: bool, 本次SNR测试是否PASS
        ref_frame_energies: list or None, 参考音频(金机)的帧能量值（用于叠加显示）
    """
    if not _ensure_matplotlib():
        logger.warning("matplotlib 不可用，跳过保存SNR调试图")
        try:
            from log_manager import log_manager
            log_manager.write_run_log("matplotlib 不可用，跳过保存SNR调试图", 'WARNING')
        except:
            pass
        return

    plt = _plt
    try:
        sorted_energies = sorted(frame_energies)
        n_frames = len(sorted_energies)
        if n_frames == 0:
            logger.warning("frame_energies 为空，无法保存SNR调试图")
            return

        noise_count = max(1, int(n_frames * noise_percentile))
        signal_count = max(1, int(n_frames * signal_percentile))
        noise_mean = np.mean(sorted_energies[:noise_count])
        signal_mean = np.mean(sorted_energies[-signal_count:])

        # 构造输出路径（MAC地址从小端转大端）
        mac_clean = mac_address.replace(":", "").replace("-", "").upper() if mac_address else "UNKNOWN"
        # 小端转大端：每两个字符一组反转
        if len(mac_clean) == 12:
            mac_bytes = [mac_clean[i:i+2] for i in range(0, 12, 2)]
            mac_clean = ''.join(reversed(mac_bytes))
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        result_dir = "PASS" if passed else "FAIL"

        full_dir = os.path.join(output_dir, result_dir)
        os.makedirs(full_dir, exist_ok=True)

        filename = f"snr_energy_{mac_clean}_{timestamp}.png"
        filepath = os.path.join(full_dir, filename)

        # 将能量值转换为 dBFS: 10 * log10(energy)
        sorted_energies_db = [10 * np.log10(e) if e > 1e-12 else -120 for e in sorted_energies]
        frame_energies_db = [10 * np.log10(e) if e > 1e-12 else -120 for e in frame_energies]
        noise_mean_db = 10 * np.log10(noise_mean) if noise_mean > 1e-12 else -120
        signal_mean_db = 10 * np.log10(signal_mean) if signal_mean > 1e-12 else -120

        # 创建图表
        fig, axes = plt.subplots(2, 1, figsize=(12, 10))

        # 子图1：排序能量分布图
        ax1 = axes[0]
        x_sorted = np.arange(n_frames)

        # 构建颜色数组
        mid_count = n_frames - noise_count - signal_count
        if mid_count < 0:
            mid_count = 0
            noise_count = max(1, n_frames - signal_count)
        colors = ["blue"] * noise_count + ["gray"] * mid_count + ["red"] * signal_count
        # 长度修正
        if len(colors) < n_frames:
            colors.extend(["gray"] * (n_frames - len(colors)))
        elif len(colors) > n_frames:
            colors = colors[:n_frames]

        ax1.scatter(x_sorted, sorted_energies_db, c=colors, s=10, alpha=0.6)
        ax1.axvline(x=noise_count, color="blue", linestyle="--", linewidth=1.5,
                    label=f'Noise boundary ({noise_percentile * 100:.0f}%)')
        ax1.axvline(x=n_frames - signal_count, color="red", linestyle="--", linewidth=1.5,
                    label=f'Signal boundary ({signal_percentile * 100:.0f}%)')
        ax1.set_xlabel("Frame Index (Sorted by Energy)")
        ax1.set_ylabel("Frame Energy (dBFS)")
        ax1.set_title(f"SNR={snr_value:.2f}dB, Noise={noise_percentile * 100:.1f}%, Signal={signal_percentile * 100:.1f}%")
        ax1.legend(loc="upper left")
        ax1.grid(True, which='major', alpha=0.5)
        ax1.grid(True, which='minor', alpha=0.2)
        ax1.minorticks_on()

        # 子图2：时序能量图（带颜色标注各帧分类）
        ax2 = axes[1]
        x_time = np.arange(len(frame_energies_db))

        # 根据能量排序确定每帧的分类（噪声/中间/信号）
        energy_rank = np.argsort(np.argsort(frame_energies))  # 每帧的排名
        time_colors = []
        for rank in energy_rank:
            if rank < noise_count:
                time_colors.append("blue")
            elif rank >= n_frames - signal_count:
                time_colors.append("red")
            else:
                time_colors.append("lightgray")

        # 用散点图画帧，颜色区分分类
        ax2.scatter(x_time, frame_energies_db, c=time_colors, s=8, alpha=0.6, zorder=2)
        ax2.plot(x_time, frame_energies_db, color="gray", linewidth=0.4, alpha=0.4, zorder=1)

        # 叠加参考音频(金机)的能量曲线
        if ref_frame_energies is not None and len(ref_frame_energies) > 0:
            ref_energies_arr = np.array(ref_frame_energies, dtype=np.float64)
            ref_energies_arr = np.maximum(ref_energies_arr, 1e-12)
            ref_energies_db = 10 * np.log10(ref_energies_arr)
            x_ref = np.arange(len(ref_energies_db))
            ax2.plot(x_ref, ref_energies_db, color="green", linewidth=1.2, alpha=0.7, zorder=3,
                     label=f'金机参考 (mean {np.mean(ref_energies_db):.1f} dBFS)')

        ax2.axhline(y=noise_mean_db, color="blue", linestyle="--", linewidth=1.5,
                    label=f'Noise mean ({noise_mean_db:.1f} dBFS)')
        ax2.axhline(y=signal_mean_db, color="red", linestyle="--", linewidth=1.5,
                    label=f'Signal mean ({signal_mean_db:.1f} dBFS)')
        ax2.set_xlabel("Frame Index (Time Order)")
        ax2.set_ylabel("Frame Energy (dBFS)")
        ax2.set_title(f"时序能量分布 (MAC: {mac_address}) [蓝=底噪帧 红=信号帧 灰=中间帧 绿=金机]")
        ax2.legend(loc="upper right")
        ax2.grid(True, which='major', alpha=0.5)
        ax2.grid(True, which='minor', alpha=0.2)
        ax2.minorticks_on()

        plt.tight_layout()
        plt.savefig(filepath, dpi=150)
        plt.close(fig)

        logger.info(f"SNR调试图已保存: {filepath}")

    except Exception as e:
        logger.error(f"保存SNR调试图失败: {e}")
        try:
            from log_manager import log_manager
            import traceback
            log_manager.write_run_log(f"保存SNR调试图失败: {e}\n{traceback.format_exc()}", 'ERROR')
        except:
            pass


def calculate_snr(audio_data, sample_rate, frame_duration=0.02, noise_percentile=0.1, signal_percentile=0.3, trim_start=0.5, debug_info=None):
    """
    计算音频信噪比(SNR)

    原理：将音频分帧，取能量最低的帧作为底噪参考，取能量最高的帧作为信号参考

    Args:
        audio_data: 归一化后的音频数据 (numpy array, float)
        sample_rate: 采样率
        frame_duration: 每帧时长，默认20ms
        noise_percentile: 底噪帧比例，取能量最低的N%帧作为底噪参考（默认0.1）
        signal_percentile: 信号帧比例，取能量最高的N%帧作为信号参考（默认0.3）
        trim_start: 丢弃音频开头的时长(秒)，用于清洗编解码器启动静默帧（默认0.5）
        debug_info: dict or None, 如果不为None则保存调试图
            {
                'output_dir': str,      # IMAGE/{批次号} 目录路径
                'mac_address': str,     # MAC地址
                'snr_threshold': float, # SNR阈值（dB），用于判定passed
            }

    Returns:
        float: SNR值(dB)，越高越干净
    """
    frame_size = int(sample_rate * frame_duration)
    if len(audio_data) < frame_size * 5:
        return 0.0  # 音频太短，无法可靠计算SNR

    # 丢弃开头的启动静默帧
    trim_samples = int(sample_rate * trim_start)
    if trim_samples > 0 and trim_samples < len(audio_data) - frame_size * 5:
        audio_data = audio_data[trim_samples:]
        logger.debug(f"[SNR] 丢弃开头 {trim_start}秒 ({trim_samples} 采样点)")

    # 分帧计算能量
    frame_energies = []
    for i in range(0, len(audio_data) - frame_size, frame_size):
        frame = audio_data[i:i + frame_size]
        energy = np.mean(frame ** 2)
        frame_energies.append(energy)

    if not frame_energies:
        return 0.0

    sorted_energies = sorted(frame_energies)
    n_frames = len(sorted_energies)

    # 取能量最低的noise_percentile%帧作为底噪参考
    noise_count = max(1, int(n_frames * noise_percentile))
    noise_floor = np.mean(sorted_energies[:noise_count])

    # 取能量最高的signal_percentile%帧作为信号参考
    signal_count = max(1, int(n_frames * signal_percentile))
    signal_level = np.mean(sorted_energies[-signal_count:])

    # 计算SNR
    if noise_floor > 1e-10:  # 避免除零
        snr = 10 * np.log10(signal_level / noise_floor)
    else:
        snr = 60.0  # 底噪极低，认为非常干净

    snr = round(snr, 2)

    # 保存调试图
    if debug_info is not None:
        snr_threshold = debug_info.get('snr_threshold', 0)
        passed = snr >= snr_threshold
        save_snr_debug_chart(
            frame_energies=frame_energies,
            noise_percentile=noise_percentile,
            signal_percentile=signal_percentile,
            snr_value=snr,
            output_dir=debug_info.get('output_dir', ''),
            mac_address=debug_info.get('mac_address', ''),
            passed=passed,
            ref_frame_energies=debug_info.get('ref_frame_energies', None)
        )

    return snr


def compare_audio_files(reference_wav, captured_wav, threshold=60.0, max_shift=None,
                        noise_percentile=0.1, signal_percentile=0.3, trim_start=0.5, debug_info=None):
    """
    对比参考音频和采集音频的频谱相似度（基于FFT）

    Args:
        reference_wav: 参考音频文件路径（yuanshi_decoded.wav）
        captured_wav: 采集音频文件路径（caiji.wav）
        threshold: 相似度阈值（0-100），默认60
        max_shift: 保留参数（兼容性），在频域分析中不使用
        noise_percentile: 底噪帧比例，透传给calculate_snr（默认0.1）
        signal_percentile: 信号帧比例，透传给calculate_snr（默认0.3）
        trim_start: 丢弃音频开头的时长(秒)，透传给calculate_snr（默认0.5）
        debug_info: dict or None, SNR调试信息，透传给calculate_snr

    Returns:
        tuple: (is_similar: bool, similarity_score: float, details: dict)
    """
    logger.info("="*60)
    logger.info("开始音频频谱相似度对比（FFT方法）")
    logger.info("="*60)

    # 1. 读取音频文件
    logger.info(f"读取参考音频: {reference_wav}")
    ref_sr, ref_pcm = read_wav_file(reference_wav)
    if ref_pcm is None:
        logger.error("读取参考音频失败")
        return False, 0.0, {}

    logger.info(f"读取采集音频: {captured_wav}")
    cap_sr, cap_pcm = read_wav_file(captured_wav)
    if cap_pcm is None:
        logger.error("读取采集音频失败")
        return False, 0.0, {}

    # 2. 检查采样率
    if ref_sr != cap_sr:
        logger.warning(f"采样率不匹配: ref={ref_sr}, cap={cap_sr}")
        # 可以考虑重采样，但对于产测环境应该是相同的

    sample_rate = ref_sr

    # 3. 归一化音频
    logger.info("归一化音频数据...")
    ref_norm = normalize_audio(ref_pcm)
    cap_norm = normalize_audio(cap_pcm)

    # 3.5 计算采集音频的SNR（在归一化后、频谱比对前）
    logger.info("计算采集音频信噪比(SNR)...")
    # 如果开启调试模式，计算参考音频的帧能量并传入debug_info
    if debug_info is not None:
        frame_duration = 0.02
        frame_size = int(sample_rate * frame_duration)
        ref_trimmed = ref_norm[int(sample_rate * trim_start):] if trim_start > 0 else ref_norm
        ref_frame_energies = []
        for i in range(0, len(ref_trimmed) - frame_size, frame_size):
            frame = ref_trimmed[i:i + frame_size]
            energy = np.mean(frame ** 2)
            ref_frame_energies.append(energy)
        debug_info['ref_frame_energies'] = ref_frame_energies
    snr_value = calculate_snr(cap_norm, sample_rate,
                              noise_percentile=noise_percentile,
                              signal_percentile=signal_percentile,
                              trim_start=trim_start,
                              debug_info=debug_info)
    logger.info(f"  采集音频SNR: {snr_value:.2f} dB")

    # 4. 计算FFT频谱
    logger.info("计算参考音频FFT频谱...")
    ref_freqs, ref_magnitude = compute_fft_spectrum(ref_norm, sample_rate)

    logger.info("计算采集音频FFT频谱...")
    cap_freqs, cap_magnitude = compute_fft_spectrum(cap_norm, sample_rate)

    # 5. 提取频谱特征
    logger.info("提取频谱特征...")
    ref_features = extract_spectral_features(ref_freqs, ref_magnitude, sample_rate)
    cap_features = extract_spectral_features(cap_freqs, cap_magnitude, sample_rate)

    if not ref_features or not cap_features:
        logger.error("提取频谱特征失败")
        return False, 0.0, {}

    # 6. 比较频谱特征
    logger.info("比较频谱特征...")
    metrics = compare_spectral_features(ref_features, cap_features)

    if not metrics:
        logger.error("计算频谱相似度失败")
        return False, 0.0, {}

    # 7. 计算综合评分
    overall_score = calculate_overall_score(metrics)

    logger.info("-"*60)
    logger.info("频谱分析结果:")
    logger.info(f"  参考音频主频:  {ref_features['peak_frequency']:.1f} Hz")
    logger.info(f"  采集音频主频:  {cap_features['peak_frequency']:.1f} Hz")
    logger.info(f"  参考频谱质心:  {ref_features['spectral_centroid']:.1f} Hz")
    logger.info(f"  采集频谱质心:  {cap_features['spectral_centroid']:.1f} Hz")
    logger.info("-"*60)
    logger.info("相似度指标:")
    logger.info(f"  主频相似度:    {metrics.get('peak_frequency_similarity', 0):.2f}")
    logger.info(f"  频谱相关系数:  {metrics.get('spectral_correlation', 0):.4f}")
    logger.info(f"  频谱距离相似度:{metrics.get('spectral_distance_similarity', 0):.2f}")
    logger.info(f"  余弦相似度:    {metrics.get('cosine_similarity', 0):.4f}")
    logger.info(f"  质心相似度:    {metrics.get('centroid_similarity', 0):.2f}")
    logger.info(f"  综合评分:      {overall_score:.2f} / 100")
    logger.info(f"  判定阈值:      {threshold}")
    logger.info(f"  SNR信噪比:     {snr_value:.2f} dB")
    logger.info("-"*60)

    # 8. 判定结果
    is_similar = overall_score >= threshold

    if is_similar:
        logger.info(f"[PASS] 判定: 频谱相似 (评分 {overall_score:.2f} >= 阈值 {threshold})")
        logger.info("  麦克风工作正常")
    else:
        logger.warning(f"[FAIL] 判定: 频谱不相似 (评分 {overall_score:.2f} < 阈值 {threshold})")
        logger.warning("  麦克风可能存在问题")

    logger.info("="*60)

    # 返回详细信息
    details = {
        'overall_score': overall_score,
        'threshold': threshold,
        'snr': snr_value,
        'metrics': metrics,
        'reference_features': {
            'peak_frequency': ref_features['peak_frequency'],
            'spectral_centroid': ref_features['spectral_centroid'],
            'spectral_bandwidth': ref_features['spectral_bandwidth'],
        },
        'captured_features': {
            'peak_frequency': cap_features['peak_frequency'],
            'spectral_centroid': cap_features['spectral_centroid'],
            'spectral_bandwidth': cap_features['spectral_bandwidth'],
        },
        'reference_length': len(ref_pcm),
        'captured_length': len(cap_pcm),
    }

    return is_similar, overall_score, details


if __name__ == "__main__":
    # 测试代码
    from pathlib import Path

    voice_dir = Path(__file__).parent / "voice"
    ref_wav = voice_dir / "30cm下距离猫咪音频采集.wav"
    cap_wav = voice_dir / "caiji.wav"

    if ref_wav.exists() and cap_wav.exists():
        is_similar, score, details = compare_audio_files(str(ref_wav), str(cap_wav), threshold=70.0)

        print(f"\n最终结果: {'相似' if is_similar else '不相似'}")
        print(f"相似度评分: {score:.2f}")
    else:
        print("测试文件不存在")
