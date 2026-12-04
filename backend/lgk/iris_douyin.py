"""Discover and invoke the installed Douyin business commands from Iris."""
import asyncio
import json
import re

from . import douyin_cli as cli, jobs, metrics

READS = {
    "user profile", "user follower-count", "user following", "user mutuals", "user favorites", "user likes",
    "video list", "video get", "video parse", "video text", "comment list", "comment reply-list",
    "history comment", "history live", "history search", "history video",
    "search all", "search video", "search image-text", "search users", "high-code-avatar get",
}


async def help_text(path):
    if not isinstance(path, list) or len(path) > 6 or not all(isinstance(p, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,50}", p) for p in path):
        raise cli.fail("命令名称无效。")
    binary = cli.executable()
    if not binary:
        raise cli.fail("请先在设置中安装抖音 CLI。")
    proc = await asyncio.create_subprocess_exec(str(binary), *path, "--help",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        raw, _ = await asyncio.wait_for(proc.communicate(), 8)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise cli.fail("已安装的 CLI 找不到这个命令。")
    return raw.decode(errors="replace")[:12000]


class PreparedCommand(dict):
    """A command validated against the installed CLI, before persistence."""


async def prepare(path, options):
    help_page = await help_text(path)
    if not path or path[0] in ("auth", "self", "help") or "Available Commands:" in help_page:
        raise cli.fail("请选择具体业务命令。登录与组件管理可在设置中完成。")
    if "douyin-open-cli " + " ".join(path) + " " not in help_page:
        raise cli.fail("命令与本机帮助不符。")
    if not isinstance(options, dict):
        raise cli.fail("命令参数需要按名称提供。")
    allowed = set(re.findall(r"^\s+(?:-\w, )?--([a-z][a-z0-9-]*)\b", help_page, re.M))
    args = list(path)
    for key, value in options.items():
        if key not in allowed or key in {"debug", "debug-unsafe", "yes", "help", "output", "dry-run"}:
            raise cli.fail("该参数无法用于对话中的业务调用。")
        if key == "data":
            if not isinstance(value, dict):
                raise cli.fail("data 需要直接提供 JSON 对象。")
            value = json.dumps(value, ensure_ascii=False)
        if type(value) not in (str, int, bool) or len(str(value)) > 12000:
            raise cli.fail("参数格式无效。")
        args.append("--" + key + "=" + (str(value).lower() if type(value) is bool else str(value)))
    read = " ".join(path) in READS and not any("file" in key or key == "data" for key in options)
    return PreparedCommand(args=args, read=read, confirm_flag="yes" in allowed)


def public(value):
    if isinstance(value, dict):
        return {k: public(v) for k,v in value.items()
                if not re.search(r"token|secret|cookie|authorization|credential|signature|signed.url", k, re.I)}
    if isinstance(value, list):
        return [public(v) for v in value[:60]]
    return value


async def execute(command, confirmed=False):
    args = command["args"].copy()
    if not command["read"]:
        if not confirmed:
            raise cli.fail("请先确认这次抖音操作。")
        if command["confirm_flag"]:
            args.append("--yes")
    raw = await cli.call(*args)
    return json.dumps(public(raw), ensure_ascii=False)[:12000]


async def account_report(days):
    lines = []
    try:
        result = await cli.call("user", "follower-count")
        count = (result.get("data") or result).get("follower_count")
        if type(count) is int:
            lines.append(f"抖音 CLI 授权账号当前有 {count:,} 位粉丝。")
    except (jobs.JobError, TimeoutError, OSError) as exc:
        lines.append(exc.message if isinstance(exc, jobs.JobError) else "本次未能读取实时粉丝数。")
    snapshot = metrics.overview(days)["douyin"]["snapshot"] or {}
    if snapshot:
        lines.append(f"创作者中心最近一次报表（{snapshot.get('name') or '已连接账号'}），"
                     f"{snapshot.get('period_start')} 至 {snapshot.get('period_end')}：")
        for key, label in (("value","区间播放"), ("posts","账号作品总数"), ("fans","报表粉丝数")):
            if snapshot.get(key) is not None:
                lines.append(f"{label} {snapshot[key]:,}")
        daily = snapshot.get("fans_daily") or []
        if daily:
            lines.append(f"{daily[-1][0]} 净增粉丝 {daily[-1][1]:+,}")
    else:
        lines.append("数据中心还没有这个周期的抖音创作者报表。")
    return "\n".join(lines)
