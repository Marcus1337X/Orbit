import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from ipaddress import ip_address
from time import monotonic
from urllib.parse import unquote, urlsplit

from langcodes import Language


REGION_URL = "https://ipwho.is/?fields=success,ip,country,country_code,region,timezone.id"
PROTOCOLS = ("socks5", "http", "https")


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
        scheme, sep, address = text.partition("://")
        if not sep:
            scheme, address = default, text
        parts = re.fullmatch(r"(\[[^\]]+\]|[^:@]+):(\d+):([^:]+):(.+)", address)
        if parts:
            host, port, user, password = parts.groups()
            return cls(scheme.lower(), host, int(port), user, password)
        url = urlsplit(f"{scheme}://{address}")
        if not url.hostname or not url.port or url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("请检查代理信息")
        return cls(url.scheme, url.hostname, url.port, unquote(url.username or ""), unquote(url.password or ""))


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
