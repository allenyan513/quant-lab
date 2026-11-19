"""self.notify：网站已经改成拉取了，这里不真的发任何东西，只记一行日志（架构文档 6.5 节）。

日志里只写地址和字节数，不写请求头（旧算法的请求头里有令牌）。
"""


class Notify:
    def __init__(self, log):
        self._log = log                       # (message) -> None

    def _note(self, kind: str, target, data=None) -> bool:
        size = len(data.encode("utf-8")) if isinstance(data, str) else len(data or b"")
        self._log(f"notify.{kind}：没有真的发送（新平台不推送）。目标 {target}，{size} 字节")
        return True

    def web(self, address, data=None, headers=None) -> bool:
        return self._note("web", address, data)

    def email(self, address, subject="", message="", data="", headers=None) -> bool:
        return self._note("email", address, message)

    def sms(self, phone_number, message="") -> bool:
        return self._note("sms", "（电话号码不记）", message)

    def telegram(self, id, message="", token=None) -> bool:
        return self._note("telegram", id, message)

    def ftp(self, hostname, username, password, file_name, content, port=21) -> bool:
        return self._note("ftp", hostname, content)
