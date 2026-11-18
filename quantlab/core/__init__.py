"""各层共用的基础：配置、数据库、运行记录、日志。"""
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")    # 评级日和截止时间都是美东的日期和时间
