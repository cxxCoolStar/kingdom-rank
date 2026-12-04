"""调用视觉大模型识读王者荣耀战绩截图。

支持两种协议：
- Anthropic Messages 协议（官方 anthropic SDK），适用于 Anthropic 官方及兼容该协议的中转（如云链API）。
- OpenAI Chat Completions 协议（官方 openai SDK），适用于 OpenAI 官方及各类兼容中转。
"""
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
import base64
import json
import re

import anthropic
import openai
from PIL import Image

SETTINGS_FILE = Path(__file__).resolve().parent / "settings.local.json"

PROVIDERS = {
    "syixn": {
        "label": "云链API（合作厂商）",
        "base_url": "https://api.syixn.com",
        "protocols": ["anthropic", "openai"],
        "signup_url": "https://api.syixn.com/",
    },
    "openai": {
        "label": "OpenAI 协议（官方或兼容中转）",
        "base_url": "https://api.openai.com/v1",
        "protocols": ["openai"],
    },
    "anthropic": {
        "label": "Anthropic 协议（官方或兼容中转）",
        "base_url": "https://api.anthropic.com",
        "protocols": ["anthropic"],
    },
}
DEFAULT_SETTINGS = {"provider": "syixn", "protocol": "anthropic", "base_url": PROVIDERS["syixn"]["base_url"], "model": "claude-opus-5-5", "api_key": ""}
# 图片生成（卡通海报）只支持 OpenAI 图片接口 /v1/images/generations
DEFAULT_IMAGE_SETTINGS = {"share": True, "base_url": PROVIDERS["syixn"]["base_url"], "api_key": "", "model": "gpt-image-2"}
# 在 Anthropic 官方接口上，以下模型默认开启服务端拒答回退（中转网关不一定支持该 beta 参数，因此只对官方地址启用）
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}

SYSTEM_PROMPT = """你是王者荣耀对局结算截图的数据识读员，只输出 JSON，不输出任何其他文字。

截图版式：
- 左上角一行为“创建房间  时长  日期 时间”，例如“创建房间 15:48 2026/11/27 23:35”，其中 15:48 是对局时长，2026/11/27 23:35 是开局日期时间。
- 顶部中央为“左队击杀数  胜利/失败  右队击杀数”。胜利/失败是截图拍摄者视角的结果。
- 左右两侧各 5 行玩家，左侧蓝色、右侧红色。每行包含：英雄头像（头像左上角可能有“MVP”字样标记）、评分（大号数字，如 8.5）、昵称、杀敌 / 死亡 / 助攻（如 6 / 6 / 1）、经济（四到五位数，忽略）。
- 昵称前可能有段位徽章、“银牌游走”等称号或带数字的小图标，这些都不属于昵称。

识读要求：
- 按从上到下的顺序输出每队 5 名玩家。
- 昵称尽量保留原样，包括大小写、符号和上标。若与提供的“已知昵称”只是装饰符号转写不同，使用已知昵称的写法。
- 每队 5 人的杀敌之和应等于顶部对应队伍的击杀数；不一致时请重新核对数字。
- 无法确认的内容写进 notes，不要编造。

输出格式（严格 JSON）：
{"date":"YYYY-MM-DD","time":"HH:MM","duration":"MM:SS","result":"胜利或失败","left_kills":整数,"right_kills":整数,
 "left":[{"name":"昵称","score":评分数字,"kills":整数,"deaths":整数,"assists":整数,"mvp":true或false}, ...共5个],
 "right":[...同上共5个],
 "notes":"不确定之处，没有则为空字符串"}"""


class RecognizeError(Exception):
    pass


# ---------- 设置 ----------
def load_settings():
    settings = dict(DEFAULT_SETTINGS)
    image = dict(DEFAULT_IMAGE_SETTINGS)
    if SETTINGS_FILE.is_file():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            image.update(saved.pop("image", None) or {})
            settings.update(saved)
        except (OSError, ValueError):
            pass
    settings["image"] = image
    return settings


def check_url(url):
    url = (url or "").strip().rstrip("/")
    if urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
        raise ValueError("接口地址需以 http:// 或 https:// 开头")
    return url


def mask(key):
    return f"{key[:3]}…{key[-4:]}" if len(key) > 8 else ("已填写" if key else "")


def image_settings():
    """返回实际用于画图的地址、Key、模型（共用时取识别接口的地址和 Key）。"""
    settings = load_settings()
    image = settings["image"]
    if image.get("share"):
        return {"base_url": settings["base_url"], "api_key": settings.get("api_key", ""), "model": image["model"]}
    return {"base_url": image["base_url"], "api_key": image.get("api_key", ""), "model": image["model"]}


def save_settings(data):
    settings = load_settings()
    provider = data.get("provider", settings["provider"])
    if provider not in PROVIDERS:
        raise ValueError("未知的服务商")
    protocol = data.get("protocol", settings["protocol"])
    if protocol not in PROVIDERS[provider]["protocols"]:
        protocol = PROVIDERS[provider]["protocols"][0]
    base_url = check_url(data.get("base_url") or PROVIDERS[provider]["base_url"])
    model = (data.get("model") or "").strip()
    if not model:
        raise ValueError("请填写模型名称")
    settings.update(provider=provider, protocol=protocol, base_url=base_url, model=model)
    if data.get("api_key"):
        settings["api_key"] = data["api_key"].strip()

    image_data = data.get("image")
    if isinstance(image_data, dict):
        image = settings["image"]
        image["share"] = bool(image_data.get("share", image["share"]))
        image["model"] = (image_data.get("model") or image["model"]).strip()
        if not image["share"]:
            image["base_url"] = check_url(image_data.get("base_url") or image["base_url"])
            if image_data.get("api_key"):
                image["api_key"] = image_data["api_key"].strip()
    SETTINGS_FILE.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    return settings


def public_settings():
    settings = load_settings()
    key = settings.get("api_key", "")
    image = settings["image"]
    effective = image_settings()
    return {
        "provider": settings["provider"], "protocol": settings["protocol"],
        "base_url": settings["base_url"], "model": settings["model"],
        "has_key": bool(key), "key_hint": mask(key),
        "image": {
            "share": image["share"], "base_url": image["base_url"], "model": image["model"],
            "has_key": bool(image.get("api_key")), "key_hint": mask(image.get("api_key", "")),
            "ready": bool(effective["api_key"] and effective["base_url"] and effective["model"]),
        },
        "providers": PROVIDERS,
    }


def is_ready():
    settings = load_settings()
    return bool(settings.get("api_key") and settings.get("base_url") and settings.get("model"))


# ---------- 调用模型 ----------
def anthropic_base(url):
    return re.sub(r"/v1/?$", "", url.rstrip("/"))


def openai_base(url):
    url = url.rstrip("/")
    return url + "/v1" if urlparse(url).path in ("", "/") else url


def encode_image(path):
    with Image.open(path) as image:
        image = image.convert("RGB")
        if image.width > 2600:
            image = image.resize((2600, round(image.height * 2600 / image.width)), Image.LANCZOS)
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=92)
    return base64.standard_b64encode(buffer.getvalue()).decode("ascii")


def call_anthropic(settings, user_content):
    client = anthropic.Anthropic(api_key=settings["api_key"], base_url=anthropic_base(settings["base_url"]), timeout=300.0, max_retries=1)
    params = {"model": settings["model"], "max_tokens": 16000, "system": SYSTEM_PROMPT, "messages": [{"role": "user", "content": user_content}]}
    official = urlparse(settings["base_url"]).netloc == "api.anthropic.com"
    if official and settings["model"] in FALLBACK_MODELS:
        response = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **params)
    else:
        response = client.messages.create(**params)
    if response.stop_reason == "refusal":
        raise RecognizeError("模型拒绝处理这张图片，请换一个模型重试")
    if response.stop_reason == "max_tokens":
        raise RecognizeError("模型输出被截断，请重试")
    return "".join(block.text for block in response.content if block.type == "text")


def call_openai(settings, image_b64, text):
    client = openai.OpenAI(api_key=settings["api_key"], base_url=openai_base(settings["base_url"]), timeout=300.0, max_retries=1)
    response = client.chat.completions.create(
        model=settings["model"],
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}", "detail": "high"}},
                {"type": "text", "text": text},
            ]},
        ],
    )
    if not response.choices:
        raise RecognizeError("接口没有返回识别结果")
    return response.choices[0].message.content or ""


def friendly_error(error):
    for sdk in (anthropic, openai):
        if isinstance(error, sdk.AuthenticationError):
            return "API Key 无效或已过期，请检查设置"
        if isinstance(error, sdk.PermissionDeniedError):
            return "没有权限调用该模型（可能是余额不足或未开通），请检查订阅"
        if isinstance(error, sdk.NotFoundError):
            return "找不到接口或模型，请检查接口地址、协议和模型名称"
        if isinstance(error, sdk.RateLimitError):
            return "请求过于频繁或额度不足，请稍后再试"
        if isinstance(error, sdk.BadRequestError):
            return f"请求被拒绝：{getattr(error, 'message', error)}"
        if isinstance(error, sdk.APIStatusError):
            return f"接口返回错误（HTTP {error.status_code}）：{getattr(error, 'message', error)}"
        if isinstance(error, sdk.APIConnectionError):
            return "无法连接接口地址，请检查网络或地址是否正确"
    return None


def request_model(image_b64, text):
    settings = load_settings()
    if not is_ready():
        raise RecognizeError("请先在“识别接口设置”中填写接口地址、模型和 API Key")
    try:
        if settings["protocol"] == "anthropic":
            content = [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}},
                {"type": "text", "text": text},
            ]
            return call_anthropic(settings, content)
        return call_openai(settings, image_b64, text)
    except RecognizeError:
        raise
    except Exception as error:  # 统一转成中文提示
        message = friendly_error(error)
        if message:
            raise RecognizeError(message) from error
        raise


def chat_text(prompt, timeout=120.0):
    """用识别接口的对话模型做一次纯文本问答。"""
    settings = load_settings()
    if not is_ready():
        raise RecognizeError("请先填写接口地址、模型和 API Key")
    try:
        if settings["protocol"] == "anthropic":
            client = anthropic.Anthropic(api_key=settings["api_key"], base_url=anthropic_base(settings["base_url"]), timeout=timeout, max_retries=0)
            response = client.messages.create(model=settings["model"], max_tokens=4000, messages=[{"role": "user", "content": prompt}])
            reply = "".join(block.text for block in response.content if block.type == "text")
        else:
            client = openai.OpenAI(api_key=settings["api_key"], base_url=openai_base(settings["base_url"]), timeout=timeout, max_retries=0)
            response = client.chat.completions.create(model=settings["model"], messages=[{"role": "user", "content": prompt}])
            reply = response.choices[0].message.content if response.choices else ""
    except Exception as error:
        message = friendly_error(error)
        if message:
            raise RecognizeError(message) from error
        raise
    return (reply or "").strip()


IMAGE_MODEL_PATTERN = re.compile(r"image|dall-?e|flux|midjourney|stable-?diffusion|sdxl|seedream|imagen|recraft|ideogram|kolors|jimeng", re.I)


def list_models(protocol, base_url, api_key):
    """返回 [{id, kind}]，kind 为 image（画图）或 chat（对话/识别）。"""
    base_url = check_url(base_url)
    if not api_key:
        raise RecognizeError("请先填写 API Key")
    try:
        if protocol == "anthropic":
            client = anthropic.Anthropic(api_key=api_key, base_url=anthropic_base(base_url), timeout=30.0, max_retries=0)
            items = [(m.id, []) for m in client.models.list(limit=1000)]
        else:
            client = openai.OpenAI(api_key=api_key, base_url=openai_base(base_url), timeout=30.0, max_retries=0)
            items = []
            for m in client.models.list():
                extra = getattr(m, "model_extra", None) or {}
                items.append((m.id, extra.get("supported_endpoint_types") or []))
    except Exception as error:
        message = friendly_error(error)
        if message:
            raise RecognizeError(message) from error
        raise RecognizeError(f"获取模型列表失败：{error}") from error
    models = []
    for model_id, types in items:
        image = "image-generation" in types or bool(IMAGE_MODEL_PATTERN.search(model_id))
        models.append({"id": model_id, "kind": "image" if image else "chat"})
    models.sort(key=lambda m: m["id"])
    return models


def test_connection():
    return chat_text("只回复 OK", timeout=60.0)[:200]


# ---------- 解析 ----------
def parse_json(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RecognizeError(f"模型没有返回 JSON：{text[:200]}")
    try:
        return json.loads(text[start:end + 1])
    except ValueError as error:
        raise RecognizeError(f"模型返回的 JSON 无法解析：{error}") from error


def to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def to_score(value):
    try:
        return f"{float(str(value).strip()):.1f}"
    except (TypeError, ValueError):
        return ""


def normalize(raw):
    players = []
    for side_key, side in (("left", "左"), ("right", "右")):
        for slot, item in enumerate((raw.get(side_key) or [])[:5], 1):
            item = item if isinstance(item, dict) else {}
            players.append({
                "side": side, "slot": slot, "name": str(item.get("name", "")).strip(),
                "score": to_score(item.get("score")), "kills": to_int(item.get("kills")),
                "deaths": to_int(item.get("deaths")), "assists": to_int(item.get("assists")),
                "mvp": bool(item.get("mvp")),
            })
    date = str(raw.get("date", "")).strip().replace("/", "-")
    if re.match(r"^\d{4}-\d{1,2}-\d{1,2}$", date):
        y, m, d = date.split("-")
        date = f"{y}-{int(m):02d}-{int(d):02d}"
    time = str(raw.get("time", "")).strip()
    if re.match(r"^\d{1,2}:\d{2}$", time):
        time = time.zfill(5)
    return {
        "date": date, "time": time, "duration": str(raw.get("duration", "")).strip(),
        "result": str(raw.get("result", "")).strip(),
        "left_kills": to_int(raw.get("left_kills")), "right_kills": to_int(raw.get("right_kills")),
        "players": players, "notes": str(raw.get("notes", "") or "").strip(),
    }


def recognize(path, known_names):
    text = (
        "请识读这张战绩截图。\n已知昵称（同一玩家请沿用这些写法）：\n"
        + "、".join(known_names)
        + "\n\n只输出 JSON。"
    )
    reply = request_model(encode_image(path), text)
    return normalize(parse_json(reply))
