"""Recognize common weekly schedules even when no model is configured."""
import re

DIGITS = "零一二三四五六七八九"
NUMBER = r"[0-9零〇一二两三四五六七八九十]{1,3}"
DAY = r"[一二三四五六日天]"
PERIOD = rf"每天|每日|工作日|周末|每晚|每早|每(?:周|星期){DAY}(?:(?:到|至|、|和|及|，|,)(?:周|星期)?{DAY})*"
CLOCK = rf"(?P<period>凌晨|早上|早晨|上午|中午|下午|傍晚|晚间|晚上|晚)?\s*(?P<hour>{NUMBER})(?:(?:[:：])(?P<minute>\d{{2}})|[点时](?:钟)?(?:(?P<half>半)|(?P<part>{NUMBER})分)?)"
SCHEDULE = re.compile(rf"(?P<days>{PERIOD})(?:的)?\s*{CLOCK}")


def number(raw):
    raw = raw.replace("两", "二").replace("〇", "零")
    if raw.isascii():
        return int(raw)
    if "十" in raw:
        left, right = raw.split("十", 1)
        return (DIGITS.index(left) if left else 1) * 10 + (DIGITS.index(right) if right else 0)
    return int("".join(str(DIGITS.index(c)) for c in raw))


def propose(question):
    match = SCHEDULE.search(question)
    if not match or re.search(r"不要|不用|取消任务|举例|假设|为什么|[？?]|怎么办|怎么创建|如何创建", question):
        return None
    if re.search(r"仅限|截止|直到|只执行|隔周|节假日|仅执行|共执行|执行\d+次", question):
        return None
    try:
        hour = number(match["hour"])
        minute = 30 if match["half"] else number(match["minute"] or match["part"] or "0")
    except ValueError:
        return None
    period = match["period"] or ("晚上" if match["days"] == "每晚" else "")
    if period in ("下午","傍晚","晚上","晚间","晚") and 0 < hour < 12:
        hour += 12
    elif period == "中午" and hour in (1, 2):
        hour += 12
    elif period == "凌晨" and hour == 12:
        hour = 0
    if not 0 <= hour < 24 or not 0 <= minute < 60:
        return None
    freq = match["days"]
    days = list(range(1, 8))
    if freq == "工作日":
        days = days[:5]
    elif freq == "周末":
        days = [6,7]
    elif freq.startswith(("每周","每星期")):
        days = ["一二三四五六日".index(x.replace("天","日")) + 1 for x in re.findall(DAY, freq)]
        if "到" in freq or "至" in freq:
            if len(days) != 2 or days[0] > days[1]:
                return None
            days = list(range(days[0],days[1]+1))
    action = (question[:match.start()] + question[match.end():]).strip(" ，,。！：:")
    action = re.sub(r"^(?:(?:麻烦|请|你|然后呢?|帮我|给我|创建(?:一个)?例行任务)[\s，,:：]*)+", "", action)
    if not action:
        return None
    name = action[:42]
    from .douyin_cli import SOURCES, import_intent
    if sources := import_intent(action):
        name = "收录抖音" + "和".join(SOURCES[s] for s in sources)
    return {"name":name, "prompt":action, "weekdays":sorted(set(days)), "clock":f"{hour:02}:{minute:02}", "state":"pending"}


def from_model(candidate):
    if not isinstance(candidate, dict):
        return None
    clock, days = candidate.get("clock"), candidate.get("weekdays")
    if not isinstance(clock, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", clock):
        return None
    if not isinstance(days, list) or not days or any(type(d) != int or not 1 <= d <= 7 for d in days):
        return None
    for key, limit in (("name",100),("prompt",2000)):
        val = candidate.get(key)
        if not isinstance(val,str) or not 0 < len(val.strip()) <= limit:
            return None
    return {"name":candidate["name"].strip(), "prompt":candidate["prompt"].strip(), "clock":clock,
            "weekdays":sorted(set(days)), "state":"pending"}
