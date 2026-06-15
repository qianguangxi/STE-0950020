import requests
import json
import uuid


class MesResultException(Exception):
    pass


class MacCheckException(Exception):
    pass


class Server:
    def __init__(self, base_url):
        self.loacl_mac = self.get_loacl_mac_addr()
        if len(self.loacl_mac) != 12:
            raise MesResultException("本机MAC地址不为12位")
        # 生产测试
        self.BATCH_NUMBER_URL = base_url + "wifilogs/getBatchInfoByMachineMac?machineMac=%s" % self.loacl_mac  # 获取批次号
        self.MAC_ADDR_URL = base_url + "wifilogs/applyModule?machineMac=%s" % self.loacl_mac         # 获取MAC地址
        self.MAKE_SURE_MAC_URL = base_url + "wifilogs/comfirmModule?machineMac=%s" % self.loacl_mac  # 确认MAC地址
        self.DOUBLE_CHECK_URL = base_url + "wifilogs/checkModule?machineMac=%s" % self.loacl_mac     # 检查MAC地址
        self.UPLOAD_CORRECT_URL = base_url + "wifilogs/sendNormalLogAsString"                        # 上传正确LOG
        self.UPLOAD_WRONG_LOG_URL = base_url + "wifilogs/sendErrorLogAsString"                       # 上传失败LOG
        # 自检
        self.MAC_LOG_URL = base_url + "wifilogs/sendQcNormalLogAsString"             # 自检MAC地址查重和上传成功LOG
        self.UPLOAD_WRONG_LOG = base_url + "wifilogs/sendQcErrorLogAsString"        # 自检上传失败LOG
        self.MAC_CHECK_URL = base_url + "querylogs/qcCheckMacExist"                 # 自检MAC地址纯查重

    def get_batch_number(self):
        """
        # 应用场景：产测、自检
        # 从服务器获取工单信息
        :return: 工单号
        """
        result = self.url_get_request(self.BATCH_NUMBER_URL)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("获取工单信息发生异常：%s" % result)
        else:
            # print(result["data"]["name"])
            return result["data"]["name"]

    def get_batch_id(self):
        """获取当前工单的批次ID"""
        result = self.url_get_request(self.BATCH_NUMBER_URL)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("获取批次ID失败：%s" % result)
        return result["data"]["id"]

    def check_mac_in_self_check(self, mac):
        """
        自检MAC地址纯查重（不上传LOG）
        :param mac: MAC地址
        :return: True: MAC可用（未重复）, False: MAC已重复
        """
        # 先获取批次ID
        batch_id = self.get_batch_id()
        url = self.MAC_CHECK_URL + "?mac=%s&batchId=%s" % (mac, batch_id)

        result = self.url_get_request(url, timeout=15)

        if result.get("code") == 0:
            data = result.get("data", {})
            if data.get("confirm") == False and data.get("macInBatch") == True:
                return True  # MAC可用
            elif data.get("confirm") == True:
                return False  # MAC已重复
            else:
                raise MesResultException("MAC查重返回未知状态: %s" % result)
        else:
            raise MesResultException("查重MAC地址%s发生异常: %s" % (mac, result))

    def get_batch_name_by_machine_mac(self):
        """兼容旧接口：获取批次名称"""
        return self.get_batch_number()

    def get_mac_addr(self):
        """
        # 应用场景：产测
        # 从服务器获取MAC地址
        :return: MAC地址
        """
        result = self.url_get_request(self.MAC_ADDR_URL)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("获取MAC地址发生异常：%s" % result)
        else:
            return result["data"]

    def make_sure_mac(self, mac):
        """
        # 应用场景：产测
        # 确认MAC地址是否被使用
        :param mac: MAC地址
        :return: True: 确认MAC地址成功
        """
        URL = self.MAKE_SURE_MAC_URL + "&mac=%s" % mac
        # 确认MAC地址 上传mac1
        result = self.url_post_request(URL)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("确认MAC地址发生异常：%s" % result)
        else:
            return True

    def double_check_mac(self, mac_addr):
        """
        # 应用场景：产测
        # 二次检查MAC地址是否被使用
        :param mac_addr: MAC地址
        :return: True: 检查MAC地址成功
        """
        URL = self.DOUBLE_CHECK_URL + "&mac=%s" % mac_addr
        result = self.url_post_request(URL)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("检查MAC地址发生异常：%s" % result)
        else:
            return True

    def upload_correct_log(self, mac_addr, log_str):
        """
        # 应用场景：产测
        # 上传正确的Log
        :param mac_addr: MAC地址
        :param log_str:  上传到服务器的正确LOG（字符串）
        :return: True: 上传MAC地址和LOG成功
        """
        params = {"machineMac": self.loacl_mac, "mac": mac_addr, "log": log_str}
        result = self.url_post_request(self.UPLOAD_CORRECT_URL, params)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("上传正确Log发生异常：%s" % result)
        else:
            return True

    def upload_wrong_log(self, log_str):
        """
        # 应用场景：产测
        # 上传错误的LOG
        :param log_str: 上传到服务器的错误LOG（字符串）
        :return: True: 上传错误的LOG成功
        """
        # 上传错误的Log
        params = {"machineMac": self.loacl_mac, "log": log_str}
        result = self.url_post_request(self.UPLOAD_WRONG_LOG_URL, params)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("上传错误Log发生异常：%s" % result)
        else:
            return True

    def upload_mac_log(self, mac1, log_str, mac2=''):
        """
        # 应用场景：自检
        # MAC地址查重和上传成功的LOG
        :param mac1: MAC地址1
        :param log_str: 上传到服务器的正确LOG（字符串）
        :param mac2: MAC地址2（可选，默认为空）
        :return: True: MAC地址查重和上传成功的LOG成功  False: 数据库查询出错
        """
        if mac2:
            mac_str = mac1 + ',' + mac2
        else:
            mac_str = mac1
        params = {"machineMac": self.loacl_mac, "mac": mac_str, "log": log_str}
        result = self.url_post_request(self.MAC_LOG_URL, params)
        print(result)
        self.log_info = ''
        if result["code"] == 0 or result["msg"] == "请求成功":
            return True
        elif result["code"] == -64 or result["msg"] == "数据库查询操作错误":
            if result["data"] == ('该MAC地址(%s)已经质检过' % mac1):
                self.log_info = result["data"]
                return False
            elif result["data"] == ('该MAC地址(%s)已经质检过' % mac2):
                self.log_info = result["data"]
                return False
            else:
                raise MacCheckException(result["data"])
        else:
            raise MesResultException("MAC地址查重和上传成功的LOG发生异常：%s" % result)

    def upload_mac_wrong_log(self, log_str):
        """
        # 应用场景：自检
        # 上传自检失败的LOG
        :param log_str: 上传到服务器的失败LOG（字符串）
        :return: True: 上传失败的LOG成功
        """
        # 上传错误的Log
        params = {"machineMac": self.loacl_mac, "log": log_str}
        result = self.url_post_request(self.UPLOAD_WRONG_LOG, params)
        if result["code"] != 0 or result["msg"] != "请求成功":
            raise MesResultException("上传自检失败Log发生异常：%s" % result)
        else:
            return True

    @staticmethod
    def url_get_request(url: str, params: dict = None, timeout: float = 10):
        """
        # 发送get请求并返回结果
        :param url: 服务器请求的URL语句
        :param params: 服务器请求的参数（字典）
        :param timeout: 延时时间
        :return: 服务器请求的结果
        """
        response = requests.get(url=url, params=params, timeout=timeout)
        result = json.loads(response.text)
        return result

    @staticmethod
    def url_post_request(url: str, params: dict = None, timeout: float = 10):
        """
        # 发送post请求并返回结果
        :param url: 服务器请求的URL语句
        :param params: 服务器请求的参数（字典）
        :param timeout: 延时时间
        :return: 服务器请求的结果
        """
        if params:
            response = requests.post(url=url, data=params, timeout=timeout)
        else:
            response = requests.post(url=url, timeout=timeout)
        result = json.loads(response.text)
        return result

    @staticmethod
    def get_loacl_mac_addr():
        """
        # 获取此电脑MAC地址
        :return: MAC地址（大写）
        """
        # 获取本机MAC地址
        mac_addr = ''
        mac = uuid.UUID(int=uuid.getnode()).hex[-12:]
        mac_temp = ":".join([mac[e:e + 2] for e in range(0, 11, 2)])
        mac_addrs = mac_temp.split(":")
        for mac_addr_temp in mac_addrs:
            mac_addr += mac_addr_temp
        return mac_addr.upper()


if __name__ == '__main__':
    try:
        # text = "烧录失败"
        server = Server("http://192.168.0.30:20090/cmw/hk/api/test/wifis/")
        print(server.get_batch_number())
        # server.upload_wrong_log(text)
        # mac = server.get_mac_addr()
        # print(mac[0])
        # if server.make_sure_mac(mac[0]):
        #     if server.double_check_mac(mac[0]):
        #         print("检查成功，MAC地址已被使用")
        #         # 上传正确log
        #         text = "检查成功，MAC地址已被使用"
        #         server.upload_correct_log(mac[0], text)
        #     else:
        #         print("检查失败，MAC地址未被使用")
        #         text = "检查失败，MAC地址未被使用"
        #         server.upload_wrong_log(text)
        #         # 上传错误log
        # else:
        #     print("确认失败，MAC地址未被使用")
        #     # 上传错误log
        # # server.make_sure_mac()
    except Exception as e:
        raise MesResultException("服务器异常：%s" % format(e))
