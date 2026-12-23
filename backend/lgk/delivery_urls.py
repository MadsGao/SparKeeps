"""Only public work URLs. No arbitrary hosts, ports, userinfo or redirect services."""
import re
from urllib.parse import urlsplit, parse_qs


def canonical(raw):
    if not isinstance(raw, str) or len(raw) > 2048 or not re.fullmatch(r'https://[!-~]+', raw) or '\\' in raw:
        raise ValueError("invalid")
    parsed = urlsplit(raw)
    host, path = parsed.netloc.lower(), parsed.path.rstrip('/')
    if host in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):
        if host == 'youtu.be':
            key = path[1:]
        elif path == '/watch':
            key = parse_qs(parsed.query, max_num_fields=32).get('v',[''])[0]
        elif re.fullmatch(r'/(shorts|live|embed)/[A-Za-z0-9_-]{11}',path):
            key = path.split('/')[-1]
        else:
            raise ValueError("invalid")
        if re.fullmatch('[A-Za-z0-9_-]{11}',key):
            return 'https://youtu.be/'+key
    rules = (
        (('www.bilibili.com','bilibili.com','m.bilibili.com'),r'/video/(?:BV[a-zA-Z0-9]{10}|av[1-9][0-9]{0,19})'),
        (('www.douyin.com','douyin.com'),r'/(?:video|note)/[0-9]{1,24}'),
        (('www.xiaohongshu.com','xiaohongshu.com'),r'/(?:explore|discovery/item)/[a-f0-9]{24}'),
        (('x.com','www.x.com','twitter.com','www.twitter.com'),r'/(?:[a-zA-Z0-9_]{1,15}|i/web)/status/[0-9]{1,24}'),
    )
    for domains, pattern in rules:
        if host in domains and re.fullmatch(pattern,path):
            return 'https://'+domains[0]+path
    raise ValueError("invalid")
