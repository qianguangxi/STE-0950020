"""
BLE 设备通信客户端
支持持续指令交互模式，自动解析 WiFi 扫描响应数据
"""

import asyncio
import logging
from typing import Optional, List, Dict, Any
from bleak import BleakScanner, BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from handle_protocol import BLEProtocolHandler

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class PacketParser:
    """数据包解析器 - 处理 BLE 通信数据"""
    
    # 协议常量
    FRAME_HEADER = bytes.fromhex("5AA5")
    HEADER_LENGTH = 7  # Head(2) + RSV(1) + Opcode(1) + Length(1) + Attr_type(2)
    
    @staticmethod
    def parse_wifi_scan_response(data: bytes) -> Optional[Dict[str, Any]]:
        """
        解析 WiFi 扫描响应数据包
        
        Args:
            data: 原始字节数据
            
        Returns:
            解析后的字典数据，包含头部信息和 SSID 列表
        """
        if len(data) < PacketParser.HEADER_LENGTH:
            logger.warning("数据包过短")
            return None
        
        # 解析头部
        header_info = PacketParser._parse_header(data)
        if not header_info:
            return None
        
        # 解析参数部分
        param_data = data[PacketParser.HEADER_LENGTH:]
        ssid_info = PacketParser._parse_ssid_list(param_data)
        
        return {
            **header_info,
            **ssid_info
        }
    
    @staticmethod
    def _parse_header(data: bytes) -> Optional[Dict[str, Any]]:
        """解析数据包头部"""
        head = data[0:2]
        
        # 验证帧头
        if head != PacketParser.FRAME_HEADER:
            logger.warning(f"无效的帧头：{head.hex().upper()}")
            return None
        
        return {
            'head': head.hex().upper(),
            'rsv': data[2],
            'opcode': data[3],
            'length': data[4],
            'attr_type': int.from_bytes(data[5:7], 'big')
        }
    
    @staticmethod
    def _parse_ssid_list(param_data: bytes) -> Dict[str, Any]:
        """解析 SSID 列表"""
        if len(param_data) < 3:
            logger.warning("参数数据不足")
            return {'ssids': [], 'total_packets': 0, 'packet_index': 0, 'ssid_count': 0}
        
        total_packets = param_data[0]
        packet_index = param_data[1]
        ssid_count = param_data[2]
        
        ssids = []
        offset = 3
        
        for i in range(ssid_count):
            if offset >= len(param_data):
                logger.warning(f"数据提前结束，只解析到 {i} 个 SSID")
                break
            
            ssid_len = param_data[offset]
            offset += 1
            
            if offset + ssid_len > len(param_data):
                logger.warning("SSID 数据不完整")
                break
            
            ssid_bytes = param_data[offset:offset + ssid_len]
            offset += ssid_len
            
            # 尝试解码为字符串
            ssid_str = PacketParser._decode_ssid(ssid_bytes)
            ssids.append(ssid_str)
        
        return {
            'total_packets': total_packets,
            'packet_index': packet_index,
            'ssid_count': ssid_count,
            'ssids': ssids
        }
    
    @staticmethod
    def _decode_ssid(ssid_bytes: bytes) -> str:
        """解码 SSID 字节串为字符串"""
        try:
            return ssid_bytes.decode('utf-8')
        except UnicodeDecodeError:
            try:
                return ssid_bytes.decode('gbk')
            except UnicodeDecodeError:
                return ssid_bytes.hex()
    
    @staticmethod
    def print_parsed_data(parsed_data: Dict[str, Any]) -> None:
        """打印解析后的数据"""
        if not parsed_data:
            return
        
        print("\n" + "=" * 60)
        print("数据包解析结果")
        print("=" * 60)
        print(f"帧头：{parsed_data.get('head', 'N/A')}")
        print(f"RSV: {parsed_data.get('rsv', 0):02X}")
        print(f"Opcode: {parsed_data.get('opcode', 0):02X}")
        print(f"Length: {parsed_data.get('length', 0)} (0x{parsed_data.get('length', 0):02X})")
        print(f"属性类型：0x{parsed_data.get('attr_type', 0):04X}")
        print(f"\n总包数：{parsed_data.get('total_packets', 0)}")
        print(f"包序号：{parsed_data.get('packet_index', 0)}")
        print(f"SSID 个数：{parsed_data.get('ssid_count', 0)}")
        
        ssids = parsed_data.get('ssids', [])
        if ssids:
            print(f"\nSSID 列表:")
            print("-" * 60)
            for i, ssid in enumerate(ssids, 1):
                print(f"  [{i:2d}] {ssid}")
            print("-" * 60)
            print(f"共解析 {len(ssids)} 个 WiFi 网络")
        print("=" * 60)


class BLEClient:
    """BLE 客户端 - 管理设备连接和通信"""
    
    # WiFi 扫描指令特征
    WIFI_SCAN_COMMAND = bytes.fromhex("5AA50000020008")
    WIFI_SCAN_OPCODE = 0x02  # WiFi 扫描响应的操作码
    
    def __init__(self, target_address: str, target_name: Optional[str] = None,
                 write_uuid: str = None, notify_uuid: str = None):
        """
        初始化 BLE 客户端
        
        Args:
            target_address: 目标设备地址
            target_name: 目标设备名称（可选）
            write_uuid: 写入特征 UUID
            notify_uuid: 通知特征 UUID
        """
        self.target_address = target_address.lower()
        self.target_name = target_name
        self.write_uuid = write_uuid
        self.notify_uuid = notify_uuid
        self.mac_received_callback = None  # 非None时为集成模式，收到项圈MAC时调用

        self.device: Optional[BLEDevice] = None
        self.client: Optional[BleakClient] = None
        self.parser = PacketParser()
        self.protocol_handler = BLEProtocolHandler()
        self.last_command: Optional[bytes] = None  # 记录最后发送的指令
        
        # 通知回调
        self._notification_callback = self._handle_notification
    
    async def scan_devices(self, timeout: float = 5.0) -> List[BLEDevice]:
        """
        扫描 BLE 设备
        
        Args:
            timeout: 扫描超时时间（秒）
            
        Returns:
            发现的设备列表
        """
        logger.info("开始扫描蓝牙设备...")
        devices = await BleakScanner.discover(timeout=timeout)
        logger.info(f"发现 {len(devices)} 个设备")
        return devices
    
    def find_target_device(self, devices: List[BLEDevice]) -> Optional[BLEDevice]:
        """
        查找目标设备
        
        Args:
            devices: 设备列表
            
        Returns:
            目标设备对象，未找到返回 None
        """
        # 优先精确匹配地址
        # 生产时把这里屏蔽，用下面按名称匹配的方法连接
        for device in devices:
            if device.address.lower() == self.target_address:
                logger.info(f"找到目标设备（地址匹配）: {device.address}")
                self.device = device
                return device
        
        # 尝试按名称匹配
        if self.target_name:
            for device in devices:
                if device.name and self.target_name.lower() in device.name.lower():
                    logger.info(f"找到目标设备（名称匹配）: {device.name} - {device.address}")
                    self.device = device
                    return device
        
        logger.error(f"未找到设备地址 {self.target_address}")
        return None
    
    async def connect(self, timeout: float = 10.0) -> bool:
        """
        连接到目标设备
        
        Args:
            timeout: 连接超时时间
            
        Returns:
            连接是否成功
        """
        if not self.device:
            logger.error("没有可用的设备")
            return False
        
        try:
            self.client = BleakClient(self.device.address, timeout=timeout)
            await self.client.connect()
            logger.info(f"已连接到设备：{self.device.address}")
            return True
        except Exception as e:
            logger.error(f"连接失败：{e}")
            return False
    
    async def disconnect(self) -> None:
        """断开设备连接"""
        if self.client:
            await self.client.stop_notify(self.notify_uuid)
            await self.client.disconnect()
            logger.info("已断开连接")
    
    async def subscribe_notifications(self) -> bool:
        """
        订阅通知
        
        Returns:
            订阅是否成功
        """
        if not self.client or not self.client.is_connected:
            logger.error("客户端未连接")
            return False
        
        try:
            await self.client.start_notify(self.notify_uuid, self._notification_callback)
            logger.info("已订阅通知")
            return True
        except Exception as e:
            logger.error(f"订阅通知失败：{e}")
            return False
    
    def _handle_notification(self, sender, data: bytes) -> None:
        """
        处理收到的通知

        集成模式（mac_received_callback 不为 None）：解析所有帧，识别 MAC 上报
        调试模式（mac_received_callback 为 None）：原有 WiFi 扫描解析逻辑
        """
        logger.info(f"收到通知：{data.hex().upper()}")

        if self.mac_received_callback is not None:
            # 集成模式：用专用解析方法识别 MAC 通知帧（16字节，Attr_type=0x2000）
            mac = self.protocol_handler.parse_mac_notification(data)
            if mac:
                logger.info(f"收到项圈 MAC 上报：{mac}")
                self.mac_received_callback(mac)
        else:
            # 调试模式：仅当最后发送的是 WiFi 扫描指令时才解析
            if self.last_command == self.WIFI_SCAN_COMMAND:
                parsed_data = self.parser.parse_wifi_scan_response(data)
                self.parser.print_parsed_data(parsed_data)
                self.last_command = None
            else:
                print("（非 WiFi 扫描响应，不解析）")
    
    async def send_command(self, command: bytes) -> bool:
        """
        发送指令
        
        Args:
            command: 要发送的指令字节
            
        Returns:
            发送是否成功
        """
        if not self.client or not self.client.is_connected:
            logger.error("客户端未连接")
            return False
        
        try:
            await self.client.write_gatt_char(self.write_uuid, command)
            logger.info(f"指令已发送：{command.hex().upper()}")
            
            # 仅当是 WiFi 扫描指令时才记录，用于后续解析
            if command == self.WIFI_SCAN_COMMAND:
                self.last_command = command
            else:
                self.last_command = None
            
            return True
        except Exception as e:
            logger.error(f"发送失败：{e}")
            return False
    
    def wait_for_collar_mac(self, timeout: float = 30, stop_check=None) -> Optional[str]:
        """
        同步阻塞，等待基站上报项圈 MAC 地址。
        在 PyQt 子线程中调用，内部新建独立 asyncio 事件循环。

        Args:
            timeout:    最长等待秒数
            stop_check: 可选回调，返回 False 时提前退出（用于响应 F12）
                        例如 lambda: self.checking

        Returns:
            项圈 MAC 字符串（如 "A87116108040"），超时或中断返回 None
        """
        result = [None]

        async def _run():
            asyncio_event = asyncio.Event()
            loop = asyncio.get_running_loop()

            def on_mac(mac):
                result[0] = mac
                loop.call_soon_threadsafe(asyncio_event.set)

            self.mac_received_callback = on_mac

            # 扫描并查找目标设备
            devices = await self.scan_devices()
            if not self.find_target_device(devices):
                return

            # 连接
            if not await self.connect():
                return

            # 订阅通知
            if not await self.subscribe_notifications():
                await self.disconnect()
                return

            # 轮询等待，支持 stop_check 提前退出
            elapsed = 0.0
            step = 0.2
            while elapsed < timeout and not asyncio_event.is_set():
                if stop_check is not None and not stop_check():
                    break
                await asyncio.sleep(step)
                elapsed += step

            await self.disconnect()
            self.mac_received_callback = None

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_run())
        finally:
            loop.close()

        return result[0]

    async def __aenter__(self):
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """异步上下文管理器出口"""
        await self.disconnect()


class CommandHandler:
    """命令处理器 - 处理用户输入"""
    
    @staticmethod
    async def get_command() -> Optional[bytes]:
        """
        获取用户输入的指令
        
        Returns:
            指令字节，用户输入 q 时返回 None
        """
        try:
            loop = asyncio.get_event_loop()
            cmd_input = await loop.run_in_executor(
                None, 
                input,
                "\n请输入指令 (十六进制，空格分隔，输入 q 退出): "
            )
            
            if cmd_input.strip().lower() == 'q':
                return None
            
            # 转换为字节
            try:
                command = bytes.fromhex(cmd_input.replace(' ', ''))
                return command
            except ValueError as e:
                logger.error(f"无效的十六进制格式：{e}")
                return None
                
        except Exception as e:
            logger.error(f"输入错误：{e}")
            return None


class BLEInteractiveSession:
    """BLE 交互会话管理器"""
    
    def __init__(self, config: Dict[str, str]):
        """
        初始化交互会话
        
        Args:
            config: 配置字典，包含 address, name, write_uuid, notify_uuid
        """
        self.client = BLEClient(
            target_address=config.get('address', ''),
            target_name=config.get('name'),
            write_uuid=config.get('write_uuid'),
            notify_uuid=config.get('notify_uuid')
        )
        self.command_handler = CommandHandler()
        self.response_timeout = 20  # 响应等待时间（秒）
    
    async def run(self) -> None:
        """运行交互会话"""
        # 扫描设备
        devices = await self.client.scan_devices()
        self._print_devices(devices)
        
        # 查找目标设备
        target_device = self.client.find_target_device(devices)
        if not target_device:
            return
        
        device_name = target_device.name if target_device.name else "(无名称)"
        print(f"\n找到目标设备：{device_name} - {target_device.address}")
        
        # 连接设备
        if not await self.client.connect():
            return
        
        # 订阅通知
        if not await self.client.subscribe_notifications():
            await self.client.disconnect()
            return
        
        # 进入交互模式
        print("\n" + "=" * 60)
        print("=== 进入持续指令交互模式 ===")
        print("可以输入十六进制格式的指令发送，输入 'q' 退出")
        print("=" * 60)
        
        # 交互循环
        await self._interaction_loop()
    
    def _print_devices(self, devices: List[BLEDevice]) -> None:
        """打印设备列表"""
        print(f"\n发现 {len(devices)} 个设备：")
        for device in devices:
            name = device.name if device.name else "(无名称)"
            print(f"  {name} - {device.address}")
    
    async def _interaction_loop(self) -> None:
        """交互循环"""
        while True:
            # 获取用户输入
            command = await self.command_handler.get_command()
            
            # 用户退出
            if command is None:
                logger.info("用户退出交互")
                break
            
            # 发送指令
            if await self.client.send_command(command):
                print("等待设备响应...\n")
                await asyncio.sleep(self.response_timeout)
            else:
                logger.error("发送失败，退出交互")
                break


async def main():
    """主函数"""
    # 配置
    config = {
        'address': "a8:71:16:10:80:4c",
        'name': "GuluLoop804C",
        'write_uuid': "0000ff11-0000-1000-8000-00805f9b34fb",
        'notify_uuid': "0000ff12-0000-1000-8000-00805f9b34fb"
    }
    
    # 创建并运行交互会话
    session = BLEInteractiveSession(config)
    await session.run()


if __name__ == '__main__':
    asyncio.run(main())
