def test():
    with open('voice/默认 关自动增益.opus', 'rb') as f:
        data = f.read()

    with open('voice/默认 关自动增益.txt', 'w') as out:
        hex_data = ' '.join(f'{b:02x}' for b in data)
        out.write(hex_data)

    print(f"已成功将 {len(data)} 字节数据提取到 voice/30cm下距离猫咪音频采集.txt")


if __name__ == '__main__':
    test()