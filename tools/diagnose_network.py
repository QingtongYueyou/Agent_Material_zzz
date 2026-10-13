"""Read-only network checks; no project imports, API keys, or extra dependencies."""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone


TARGETS = ("api.deepseek.com", "api.materialsproject.org", "repo.anaconda.com")
INTERNAL_REPO = "yum-only.oss-cn-beijing-matbdcloud-d01-a.res.matbdcloud.cn"
FAKE_RANGE = ipaddress.ip_network("198.18.0.0/15")


def run(command: list[str], timeout: float) -> dict:
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        return {"exit_code": result.returncode, "stdout": result.stdout.strip(),
                "stderr": result.stderr.strip()}
    except subprocess.TimeoutExpired:
        return {"exit_code": -1, "stdout": "", "stderr": "检查超过时间限制"}
    except OSError as exc:
        return {"exit_code": -1, "stdout": "", "stderr": str(exc)}


def dns(host: str, timeout: float) -> dict:
    # A subprocess bounds the OS resolver's timeout without leaving worker threads.
    code = ("import json,socket,sys; print(json.dumps(sorted({r[4][0] "
            "for r in socket.getaddrinfo(sys.argv[1],443,socket.AF_INET,"
            "socket.SOCK_STREAM)})))")
    result = run([sys.executable, "-c", code, host], timeout)
    ips = json.loads(result["stdout"]) if result["exit_code"] == 0 else []
    return {"host": host, "ok": bool(ips), "ipv4": ips,
            "suspect_fake_ip": any(ipaddress.ip_address(ip) in FAKE_RANGE for ip in ips),
            "error": result["stderr"][-1200:]}


def tcp(ip: str, timeout: float) -> dict:
    start = time.monotonic()
    try:
        with socket.create_connection((ip, 443), timeout=timeout):
            result = {"ok": True, "error": ""}
    except OSError as exc:
        result = {"ok": False, "error": str(exc)}
    return {"ip": ip, "port": 443, "seconds": round(time.monotonic() - start, 3), **result}


def http(url: str, timeout: float, ip: str | None = None, *, direct: bool = True) -> dict:
    # Disable ~/.curlrc so local headers/credentials do not affect this probe.
    command = ["curl", "-q", "-4", "-sS", "-o", os.devnull,
               "--connect-timeout", str(timeout), "--max-time", str(timeout + 5),
               "--write-out", "%{http_code}|%{remote_ip}|%{time_connect}|%{time_total}"]
    if direct:
        command.extend(["--noproxy", "*"])
    if ip:
        host = url.split("/", 3)[2]
        command.extend(["--resolve", f"{host}:443:{ip}"])
    command.append(url)
    result = run(command, timeout + 8)
    fields = result["stdout"].split("|")
    status = fields[0] if len(fields) == 4 else "000"
    return {"url": url, "mode": "direct" if direct else "environment_proxy",
            "forced_ipv4": ip, "curl_exit": result["exit_code"],
            "http_status": status, "remote_ip": fields[1] if len(fields) == 4 else "",
            "received_http_response": result["exit_code"] == 0 and status != "000",
            "seconds": fields[3] if len(fields) == 4 else "",
            "error": result["stderr"][-1200:]}


def conclusions(report: dict) -> list[str]:
    messages = []
    if any(item["received_http_response"] for item in report["internal_http"]):
        messages.append("内网/本机对照请求收到 HTTP 响应，说明至少这些路径可连接。")
    else:
        messages.append("内网/本机对照也未收到 HTTP 响应，不能将失败仅归因于公网出口。")
    for item in report["public_targets"]:
        host = item["host"]
        if item["dns"]["suspect_fake_ip"]:
            messages.append(f"{host} 的 DNS 返回特殊测试地址，疑似代理 Fake IP，不能作为真实公网地址证据。")
        elif not item["dns"]["ok"]:
            messages.append(f"{host} 系统 DNS 解析失败。")
        if any(check["received_http_response"] for check in item["https"]):
            messages.append(f"{host} 直连收到 HTTP 响应；仍需验证 API 权限、响应内容和真实业务调用。")
        elif item["tcp"] and all(not check["ok"] for check in item["tcp"]):
            messages.append(f"{host} 所测 IP 的 TCP 443 均失败：绕过 DNS 仍不通，问题不只涉及 DNS。请检查出口、路由、防火墙及目标侧限制。")
        elif any(check["ok"] for check in item["tcp"]):
            messages.append(f"{host} 至少一个 TCP 443 连接成功，但未得到完整 HTTP 响应；检查 HTTPS 错误和网络中间设备。")
        elif not item["dns"]["ok"]:
            messages.append(f"{host} 尚无真实 IP 测试结果，不能判断其公网直连能力；请补充 --resolve。")
        if item.get("proxy_https", {}).get("received_http_response"):
            messages.append(f"{host} 使用当前进程环境中的代理收到 HTTP 响应，可进一步验证该代理是否可供应用使用。")
    messages.append("结果仅适用于本次时间、所测域名和 IP；不能证明所有公网不可达，也不能确定阻断发生在哪一层。")
    return messages


def parse_resolve(value: str) -> tuple[str, str]:
    try:
        host, address = value.split("=", 1)
        parsed = ipaddress.ip_address(address)
        if host not in TARGETS or parsed.version != 4 or not parsed.is_global:
            raise ValueError
        return host, str(parsed)
    except ValueError:
        raise argparse.ArgumentTypeError("格式为受测域名=真实公网IPv4，例如 api.deepseek.com=实际IP；拒绝私网及 Fake IP")


def self_test() -> None:
    failed_dns = {"ok": False, "suspect_fake_ip": False}
    record = {"host": TARGETS[0], "dns": failed_dns, "tcp": [], "https": []}
    report = {"internal_http": [{"received_http_response": True}], "public_targets": [record]}
    assert any("尚无真实 IP" in s for s in conclusions(report))
    assert not any("问题不只涉及 DNS" in s for s in conclusions(report))
    record["tcp"] = [{"ok": False}]
    assert any("问题不只涉及 DNS" in s for s in conclusions(report))
    record["tcp"] = [{"ok": True}]
    assert any("至少一个 TCP" in s for s in conclusions(report))
    record["https"] = [{"received_http_response": True}]
    assert any("直连收到 HTTP" in s for s in conclusions(report))
    assert parse_resolve("api.deepseek.com=1.1.1.1") == ("api.deepseek.com", "1.1.1.1")
    for address in ("198.18.1.36", "127.0.0.1", "172.31.67.15"):
        try:
            parse_resolve(f"api.deepseek.com={address}")
        except argparse.ArgumentTypeError:
            pass
        else:
            raise AssertionError(f"应拒绝 {address}")
    print("自检通过：区分 DNS、TCP、HTTP 证据，并拒绝 Fake IP/私网测试地址。")


def main() -> int:
    parser = argparse.ArgumentParser(description="材料系统内网/公网诊断，无需 API 密钥或额外 Python 依赖")
    parser.add_argument("--resolve", action="append", type=parse_resolve, default=[],
                        help="绕过 DNS 测试：域名=真实公网IPv4，可重复指定")
    parser.add_argument("--timeout", type=float, default=8, help="DNS/TCP/连接超时秒数，默认8")
    parser.add_argument("--output-dir", type=Path, default=Path("network-reports"))
    parser.add_argument("--self-test", action="store_true", help="运行离线自检，不访问网络或写报告")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not 1 <= args.timeout <= 30:
        parser.error("timeout 必须在1至30秒之间")
    if not shutil.which("curl"):
        parser.error("未找到 curl，请先安装系统 curl")
    proxy_vars = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "system": platform.platform(), "hostname": socket.gethostname(),
              "proxy_environment_present": {name: bool(os.environ.get(name)) for name in proxy_vars},
              "note": "不读取项目 .env，不发送 API 密钥；默认直连，代理测试仅使用当前进程环境。",
              "network_config": {}, "internal_http": [], "public_targets": []}
    for filename in ("/etc/resolv.conf", "/etc/nsswitch.conf"):
        path = Path(filename)
        if path.is_file():
            try:
                content = path.read_text(errors="replace")
                if filename.endswith("nsswitch.conf"):
                    content = "\n".join(line for line in content.splitlines() if line.startswith("hosts:"))
                report["network_config"][filename] = content
            except OSError as exc:
                report["network_config"][filename] = str(exc)
    if shutil.which("ip"):
        report["network_config"]["ip_route"] = run(["ip", "route"], args.timeout)
    if shutil.which("nmcli"):
        result = run(["nmcli", "-g", "GENERAL.DEVICE,IP4.GATEWAY,IP4.DNS", "device", "show"], args.timeout)
        report["network_config"]["networkmanager_dns"] = result
    for url in ("http://127.0.0.1:8080/health", "http://127.0.0.1:8090/health",
                f"http://{INTERNAL_REPO}/yum-repos/anolis8.8/"):
        print(f"检查内网/本机：{url}", flush=True)
        report["internal_http"].append(http(url, args.timeout))
    for host in TARGETS:
        print(f"检查公网目标：{host}", flush=True)
        resolved = dns(host, args.timeout)
        addresses = [address for name, address in args.resolve if name == host]
        addresses += [address for address in resolved["ipv4"][:2]
                      if ipaddress.ip_address(address).is_global]
        addresses = list(dict.fromkeys(addresses))
        record = {"host": host, "dns": resolved, "tcp": [],
                  "https": [http(f"https://{host}/", args.timeout)]}
        for address in addresses:
            print(f"  绕过 DNS：{host} -> {address}:443", flush=True)
            check = tcp(address, args.timeout)
            record["tcp"].append(check)
            if check["ok"]:
                record["https"].append(http(f"https://{host}/", args.timeout, address))
        if any(report["proxy_environment_present"].values()):
            record["proxy_https"] = http(f"https://{host}/", args.timeout, direct=False)
        report["public_targets"].append(record)
    report["conclusions"] = conclusions(report)
    # Curl diagnostics normally contain no credentials; mask any inherited proxy authority.
    for name in proxy_vars:
        value = os.environ.get(name)
        if value:
            report = json.loads(json.dumps(report, ensure_ascii=False).replace(value, "[代理地址已隐藏]"))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    json_path = args.output_dir / f"network-{stamp}.json"
    text_path = args.output_dir / f"network-{stamp}.txt"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    readable = ["材料系统网络诊断报告", f"UTC时间：{report['timestamp_utc']}",
                "", "结论：", *[f"- {line}" for line in report["conclusions"]],
                "", "原始检查结果：", json.dumps(report, ensure_ascii=False, indent=2)]
    text_path.write_text("\n".join(readable), encoding="utf-8")
    print("\n".join(report["conclusions"]))
    print(f"\n文本报告：{text_path.resolve()}\nJSON报告：{json_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
