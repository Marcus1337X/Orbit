import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from ipaddress import ip_address
from time import monotonic
from urllib.parse import unquote

from langcodes import Language


REGION_URL = "https://ipwho.is/?fields=success,ip,country,country_code,region,timezone.id"
PROTOCOLS = ("socks5", "http", "https")
ENDPOINT = r"(?P<host>\[[^\]]+\]|[^:\s@,;|/]+):(?P<port>\d{1,5})"
AUTH = r"(?P<user>[^:]+):(?P<password>.+)"


@dataclass(frozen=True)
class Proxy:
    scheme: str
    host: str
    port: int
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)

    def __post_init__(self):
        if self.scheme not in PROTOCOLS or not 1 <= self.port <= 65535:
            raise ValueError("请检查协议和端口")
        host = self.host.strip()
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        try:
            if "%" in host:
                raise ValueError
            host = str(ip_address(host))
        except ValueError:
            host = host.encode("idna").decode().lower()
            if (len(host) > 253 or re.fullmatch(r"[\d.]+", host) or
                    not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                            for part in host.split("."))):
                raise ValueError("请检查代理地址") from None
        object.__setattr__(self, "host", host)
        if bool(self.username) != bool(self.password):
            raise ValueError("请同时填写账号和密码")
        if ":" in self.username or re.search(r"[\x00-\x1f\x7f]", self.username + self.password):
            raise ValueError("请检查账号和密码")
        if self.scheme == "socks5" and max(len(s.encode()) for s in (self.username, self.password)) > 255:
            raise ValueError("SOCKS5 账号或密码过长")

    @property
    def server(self) -> str:
        address = f"[{self.host}]" if ":" in self.host else self.host
        return f"{self.scheme}://{address}:{self.port}"

    @classmethod
    def parse(cls, text: str, default=PROTOCOLS[0]):
        text = text.strip()
        if "\n" in text or "\r" in text:
            raise ValueError("一次只能导入一个代理")
        prefix = re.match(r"(?i)^(https?|socks5h?)(?:://|[\s,;|]+)", text)
        scheme = default
        if prefix:
            scheme = prefix[1].lower().replace("socks5h", "socks5")
            text = text[prefix.end():].strip()
        elif "://" in text:
            raise ValueError("不支持的代理协议")

        separator = r"\s*[,;|]\s*|\s+"
        fields = re.split(separator, text)
        if len(fields) in (2, 4) and all(":" not in part or part.startswith("[") for part in fields):
            text = ":".join(fields)
        endpoint = re.fullmatch(ENDPOINT + "/?", text)
        if endpoint:
            return cls(scheme, endpoint["host"], int(endpoint["port"]))
        for divider in (r"\s*@\s*", f"(?:{separator})", ":"):
            first = re.fullmatch(ENDPOINT + divider + AUTH, text)
            last = re.fullmatch(AUTH + divider + ENDPOINT + "/?", text)
            if not first and not last:
                continue
            if first and last:
                if prefix and "://" in prefix[0] and "@" in text:
                    first = None
                elif looks_like_host(first["host"]) == looks_like_host(last["host"]):
                    raise ValueError("无法区分地址和账号，请使用 协议://账号:密码@地址:端口")
                elif looks_like_host(last["host"]):
                    first = None
            match = first or last
            user, password = match["user"], match["password"]
            if "@" in divider:
                user, password = unquote(user), unquote(password)
            return cls(scheme, match["host"], int(match["port"]), user, password)
        raise ValueError("请检查代理信息")


def looks_like_host(value):
    return "." in value or value.startswith("[") or value.lower() == "localhost"


@dataclass(frozen=True)
class ExitInfo:
    status: str
    latency: int
    ip: str = ""
    location: str = ""
    country: str = ""
    locale: str = ""
    timezone: str = ""


def check_exit(proxy: Proxy | None) -> ExitInfo:
    # 禁用 curl 用户配置和系统代理例外。凭据只从标准输入传递。
    args = [os.path.join(os.environ["SystemRoot"], "System32", "curl.exe"),
            "-q", "-sS", "--max-time", "8", "--noproxy", "", "--proxy",
            proxy.server.replace("socks5://", "socks5h://") if proxy else "",
            "--write-out", "\n%{http_connect} %{http_code}", REGION_URL]
    config = ""
    if proxy and proxy.username:
        args.extend(["--config", "-"])
        credentials = json.dumps(f"{proxy.username}:{proxy.password}", ensure_ascii=False)
        config = f"proxy-user = {credentials}\n"
    start = monotonic()
    result = subprocess.run(args, input=config.encode(), capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    elapsed = round((monotonic() - start) * 1000)
    body, _, codes = result.stdout.rpartition(b"\n")
    if result.returncode == 28:
        return ExitInfo("超时", elapsed)
    if (b"407" in codes.split() or result.returncode == 67 or
            re.search(rb"user was rejected|no authentication method|no acceptable authentication", result.stderr, re.I)):
        return ExitInfo("认证失败", elapsed)
    if result.returncode or not codes.endswith(b" 200"):
        return ExitInfo("连接失败", elapsed)
    try:
        data = json.loads(body)
        country = data["country_code"]
        zone = data["timezone"]["id"]
        if (data["success"] is not True or not re.fullmatch("[A-Z]{2}", country)
                or not re.fullmatch(r"[A-Za-z0-9_+/-]+", zone)):
            raise ValueError
        language = Language.get(f"und-{country}").maximize().language
        location = " · ".join(filter(None, (data["country"], data.get("region"))))
        return ExitInfo("正常", elapsed, str(ip_address(data["ip"])), location, country, f"{language}-{country}", zone)
    except (ValueError, KeyError, TypeError):
        return ExitInfo("连接失败", elapsed)
