import pymysql
import re
from logger_config import setup_logger
# 创建模块日志记录器
logger = setup_logger(__name__)

def check_mac(mac: str):
    '''
    检查字符串是否为MAC地址字符串
    :param mac:
    :return:
    '''
    if re.match(r"^[0-9a-fA-F]{12}$", mac):
        return True
    else:
        raise InvalidMACException("无效的MAC： %s" % mac)

class InvalidMACException(Exception):
    pass

class InsertMACException(Exception):
    pass


class MySqlOper:
    # UserName = "hy_test"
    # PassWord = "1"
    # SQLDB = "mac_manange"
    # IP = "192.168.0.151"
    # DataTable = "mac_file"

    UserName = "root"
    PassWord = "1"
    SQLDB = "mac_manange"
    IP = "192.168.110.2"
    DataTable = "mac_file"



    def __init__(self):
        # 连接数据库
        # self.conn = pymysql.connect(host=MySqlOper.IP,port=3307, user=MySqlOper.UserName, password=MySqlOper.PassWord, database=MySqlOper.SQLDB, connect_timeout=1, read_timeout=1, write_timeout=1)
        self.conn = pymysql.connect(host=MySqlOper.IP, user=MySqlOper.UserName, password=MySqlOper.PassWord,
                                    database=MySqlOper.SQLDB, connect_timeout=1, read_timeout=1, write_timeout=1)
        # 使用cursor()方法创建一个游标对象cursor
        self.cursor = self.conn.cursor()  # 游标对象用于执行查询和获取结果

        pass




    def check_mac_straight_two(self, mac_list: list):
        for mac_temp in mac_list:
            if self.check_mac_in_db(mac_temp):
                logger.info("校验失败，该模块所占用地址%s已存在数据库，基地址:%s" % (mac_temp, mac_list[0]))
                return True
        return False

    def insert_mac_straight_two(self, mac_list: list):
        for mac_temp in mac_list:
            self.insert_mac_to_db(mac_temp)


    def insert_mac_to_db(self, mac: str):
        sql = ("""insert into %s (data) values('%s')""" % (MySqlOper.DataTable, mac))
        try:
            # 执行sql语句
            self.cursor.execute(sql)
            # 提交到数据库执行
            self.conn.commit()
        except Exception as e:
            logger.error("写入数据%s时出错:%s" % (mac, e))
            # Rollback in case there is any error
            self.conn.rollback()
            raise InsertMACException("写入数据%s时出错:%s" % (mac, e))

    def check_mac_in_db(self, mac: str):
        check_mac(mac)
        sql = """select * from %s where data='%s'""" % (MySqlOper.DataTable, mac)
        # 执行SQL语句
        self.cursor.execute(sql)
        # 获取所有的记录列表
        results = self.cursor.fetchall()
        if len(results) != 0:
            logger.info("地址%s 查询结果: %s" % (mac, str(results)))
            return True
        else:
            logger.info("地址%s 查询结果: %s" % (mac, str(results)))
            return False

    def close(self):
        self.conn.close()


if __name__ == "__main__":
    # if check_mac("112233445566"):
    #     print("ssss")
    # else:
    #     print("dddd")
    test = MySqlOper()
    test.cursor.execute("""create table mac_file(data varchar(20))""")
    # test.insert_mac_to_db("112233E00005")
    # print(test.check_mac_in_db("112233445566"))

    test.close()
