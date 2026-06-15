#!/usr/bin/env python3
"""
调试HK MES URL和服务器响应
"""

import requests
import json
import sys
import os

# 添加src路径
sys.path.append(os.path.join(os.path.dirname(__file__), 'src'))

from src.base.hk.hk_data_source.hk_data_mes.hk_url_utils import get_check_mac_url, SELF_CHECK_URL
from src.base.hk.hk_data_source.hk_data_mes.hk_mes import get_batchid_name_by_machine_mac

def test_url_construction():
    """测试URL构建"""
    print("=" * 80)
    print("测试URL构建")
    print("=" * 80)

    test_mac = "A87116C007D0"

    print(f"SELF_CHECK_URL: {SELF_CHECK_URL}")
    print(f"测试MAC: {test_mac}")

    # 获取批次ID
    try:
        batch_id = get_batchid_name_by_machine_mac()
        print(f"获取批次ID: {batch_id}")

        url = get_check_mac_url(test_mac, batch_id)
        print(f"构建的URL: {url}")

        return url
    except Exception as e:
        print(f"❌ 获取批次ID失败: {e}")
        # 使用测试ID
        test_batch_id = 30
        print(f"使用测试批次ID: {test_batch_id}")
        url = get_check_mac_url(test_mac, test_batch_id)
        print(f"构建的URL: {url}")
        return url

def test_server_response(url):
    """测试服务器响应"""
    print("\n" + "=" * 80)
    print("测试服务器响应")
    print("=" * 80)

    try:
        print(f"发送GET请求到: {url}")
        response = requests.get(url, timeout=10)

        print(f"HTTP状态码: {response.status_code}")
        print(f"响应头: {dict(response.headers)}")
        print(f"响应内容长度: {len(response.text)}")
        print(f"响应内容: {response.text}")

        # 尝试解析JSON
        try:
            json_data = json.loads(response.text)
            print(f"✅ JSON解析成功:")
            print(json.dumps(json_data, indent=2, ensure_ascii=False))
            return True, json_data
        except json.JSONDecodeError as e:
            print(f"❌ JSON解析失败: {e}")
            print(f"响应可能是HTML或其他格式")

            # 检查是否是HTML响应
            if response.text.strip().startswith('<'):
                print("⚠️  响应似乎是HTML格式")
                print("前200字符:", response.text[:200])

            return False, None

    except requests.exceptions.RequestException as e:
        print(f"❌ 网络请求失败: {e}")
        return False, None

def test_alternative_urls():
    """测试可能的替代URL"""
    print("\n" + "=" * 80)
    print("测试可能的替代URL")
    print("=" * 80)

    base_url = "http://192.168.0.151:20090"
    test_mac = "A87116C007D0"
    test_batch = "zy_test"
    test_id = 30

    alternative_urls = [
        f"{base_url}/cmw/hk/api/test/wifis/querylogs/qcCheckMacExist?mac={test_mac}&batchId={test_id}",
        f"{base_url}/cmw/hk/api/v1/wifis/mac={test_mac}&batchName={test_batch}",
        f"{base_url}/wifis/mac={test_mac}&batchName={test_batch}",
        f"{base_url}/api/wifis/mac={test_mac}&batchName={test_batch}",
    ]

    for url in alternative_urls:
        print(f"\n尝试URL: {url}")
        try:
            response = requests.get(url, timeout=5)
            print(f"状态码: {response.status_code}")
            if response.status_code == 200:
                print(f"✅ 成功响应: {response.text[:100]}...")
            else:
                print(f"❌ 失败响应: {response.text[:100]}...")
        except Exception as e:
            print(f"❌ 请求失败: {e}")

def main():
    print("HK MES URL调试工具")
    print("=" * 80)

    # 1. 测试URL构建
    url = test_url_construction()

    # 2. 测试服务器响应
    success, json_data = test_server_response(url)

    # 3. 如果失败，测试替代URL
    if not success:
        test_alternative_urls()

    print("\n" + "=" * 80)
    print("调试总结:")
    if success:
        print("✅ HK MES服务器响应正常")
        print("✅ JSON解析成功")
    else:
        print("❌ HK MES服务器响应异常")
        print("⚠️  可能的原因:")
        print("   1. URL路径错误")
        print("   2. 服务器返回HTML错误页面")
        print("   3. API接口不存在或已更改")
        print("   4. 服务器配置问题")

    print("\n建议:")
    print("1. 检查服务器API文档")
    print("2. 确认正确的API端点路径")
    print("3. 验证服务器是否正常运行")
    print("=" * 80)

if __name__ == "__main__":
    main()