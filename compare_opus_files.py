"""
Opus 文件相似度对比工具
用于对比原始 opus 文件和麦克风采集的 opus 文件的相似度
"""

import os
from collections import Counter
import numpy as np


def read_binary_file(filepath):
    """读取二进制文件"""
    with open(filepath, 'rb') as f:
        return f.read()


def calculate_file_size_similarity(size1, size2):
    """
    计算文件大小相似度
    返回: 0-100 的相似度分数
    """
    if size1 == 0 or size2 == 0:
        return 0.0

    ratio = min(size1, size2) / max(size1, size2)
    return ratio * 100


def calculate_byte_distribution_similarity(data1, data2):
    """
    计算字节分布相似度（使用余弦相似度）
    返回: 0-100 的相似度分数
    """
    # 统计每个字节值的出现次数
    counter1 = Counter(data1)
    counter2 = Counter(data2)

    # 创建 0-255 的字节频率向量
    vec1 = np.array([counter1.get(i, 0) for i in range(256)])
    vec2 = np.array([counter2.get(i, 0) for i in range(256)])

    # 归一化
    vec1 = vec1 / (np.linalg.norm(vec1) + 1e-10)
    vec2 = vec2 / (np.linalg.norm(vec2) + 1e-10)

    # 余弦相似度
    similarity = np.dot(vec1, vec2)
    return similarity * 100


def calculate_chunk_matching_rate(data1, data2, chunk_size=100, step=500):
    """
    计算数据块匹配率
    从 data1 中提取特征块，在 data2 中搜索相似块
    返回: 0-100 的匹配率
    """
    if len(data1) < chunk_size or len(data2) < chunk_size:
        return 0.0

    # 从 data1 中提取特征块
    chunks = []
    for i in range(0, len(data1) - chunk_size, step):
        chunks.append(data1[i:i + chunk_size])

    if not chunks:
        return 0.0

    # 在 data2 中搜索每个特征块
    matched_count = 0
    for chunk in chunks:
        # 精确匹配
        if chunk in data2:
            matched_count += 1
            continue

        # 模糊匹配：允许一定差异
        for j in range(0, len(data2) - chunk_size, chunk_size // 2):
            chunk2 = data2[j:j + chunk_size]
            # 计算相似字节的比例
            similarity = sum(a == b for a, b in zip(chunk, chunk2)) / chunk_size
            if similarity > 0.8:  # 80% 相似即认为匹配
                matched_count += 1
                break

    match_rate = (matched_count / len(chunks)) * 100
    return match_rate


def calculate_correlation_similarity(data1, data2, sample_size=1000):
    """
    计算数据相关性（采样对比）
    返回: 0-100 的相似度分数
    """
    # 如果数据太长，进行采样
    min_len = min(len(data1), len(data2))
    if min_len == 0:
        return 0.0

    sample_size = min(sample_size, min_len)

    # 从相同位置采样
    indices = np.linspace(0, min_len - 1, sample_size, dtype=int)

    sample1 = np.array([data1[i] for i in indices])
    sample2 = np.array([data2[i] for i in indices])

    # 计算皮尔逊相关系数
    if np.std(sample1) == 0 or np.std(sample2) == 0:
        return 0.0

    correlation = np.corrcoef(sample1, sample2)[0, 1]
    # 将相关系数从 [-1, 1] 映射到 [0, 100]
    similarity = ((correlation + 1) / 2) * 100

    return similarity


def compare_opus_files(file1_path, file2_path, verbose=True):
    """
    对比两个 opus 文件的相似度

    返回:
        dict: 包含各项相似度指标和综合评分
    """
    # 读取文件
    data1 = read_binary_file(file1_path)
    data2 = read_binary_file(file2_path)

    size1 = len(data1)
    size2 = len(data2)

    # 计算各项指标
    size_similarity = calculate_file_size_similarity(size1, size2)
    byte_dist_similarity = calculate_byte_distribution_similarity(data1, data2)
    chunk_match_rate = calculate_chunk_matching_rate(data1, data2)
    correlation_similarity = calculate_correlation_similarity(data1, data2)

    # 综合评分（加权平均）
    overall_score = (
        size_similarity * 0.15 +           # 文件大小权重 15%
        byte_dist_similarity * 0.25 +       # 字节分布权重 25%
        chunk_match_rate * 0.35 +           # 块匹配率权重 35%
        correlation_similarity * 0.25       # 数据相关性权重 25%
    )

    results = {
        'file1': file1_path,
        'file2': file2_path,
        'file1_size': size1,
        'file2_size': size2,
        'size_similarity': size_similarity,
        'byte_distribution_similarity': byte_dist_similarity,
        'chunk_matching_rate': chunk_match_rate,
        'correlation_similarity': correlation_similarity,
        'overall_score': overall_score
    }

    if verbose:
        print("=" * 60)
        print("Opus 文件相似度对比报告")
        print("=" * 60)
        print(f"\n文件1: {file1_path}")
        print(f"  大小: {size1} 字节")
        print(f"\n文件2: {file2_path}")
        print(f"  大小: {size2} 字节")
        print("\n" + "-" * 60)
        print("相似度分析:")
        print("-" * 60)
        print(f"文件大小相似度:     {size_similarity:.2f}%")
        print(f"字节分布相似度:     {byte_dist_similarity:.2f}%")
        print(f"数据块匹配率:       {chunk_match_rate:.2f}%")
        print(f"数据相关性相似度:   {correlation_similarity:.2f}%")
        print("\n" + "=" * 60)
        print(f"综合相似度评分:     {overall_score:.2f}%")
        print("=" * 60)

        # 给出判定建议
        print("\n判定建议:")
        if overall_score >= 80:
            print("✓ 优秀 - 麦克风采集质量很好，数据高度相似")
        elif overall_score >= 60:
            print("✓ 良好 - 麦克风采集正常，数据较为相似")
        elif overall_score >= 40:
            print("⚠ 一般 - 麦克风采集可能有一定失真，建议检查")
        else:
            print("✗ 差 - 麦克风采集异常，数据差异较大")
        print()

    return results


if __name__ == "__main__":
    # 示例用法
    file1 = "voice/yuanshi.opus"  # 原始文件
    file2 = "voice/30cm下距离猫咪音频采集.opus"  # 采集的文件（请替换为实际文件名）

    # 检查文件是否存在
    if not os.path.exists(file1):
        print(f"错误: 文件 {file1} 不存在")
    elif not os.path.exists(file2):
        print(f"错误: 文件 {file2} 不存在")
        print(f"请将采集到的 opus 文件保存为 {file2}")
    else:
        results = compare_opus_files(file1, file2)
