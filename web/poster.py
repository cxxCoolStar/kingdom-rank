"""卡通海报：AI 画插画 + 程序排版数据。

流程：
1. plan()：用对话模型为选手写一句搞笑台词，并给出英雄外观、吉祥物的英文描述（失败时用内置兜底）。
2. illustrate()：调用 OpenAI 图片接口画一张无文字的卡通插画，左侧与底部留白给数据面板。
3. compose()：用 Pillow 把标题、排行榜、选手数据、台词精确排版到插画上，保证数字与排行榜一致。
"""
from datetime import datetime
from io import BytesIO
from pathlib import Path
import base64
import json
import re
import time

import openai
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import recognizer

ROOT = Path(__file__).resolve().parent.parent
POSTER_DIR = ROOT / "海报"
WIN_FONTS = Path("C:/Windows/Fonts")
NOTO = Path("/usr/share/fonts/opentype/noto")  # Docker / Linux：fonts-noto-cjk
DEJAVU = Path("/usr/share/fonts/truetype/dejavu")
# 字体规格为（文件, ttc 序号）；Noto Sans CJK 的 ttc 中第 2 个为简体中文
NOTO_BOLD = (NOTO / "NotoSansCJK-Bold.ttc", 2)


def first_font(*specs):
    return next((spec for spec in specs if spec[0].is_file()), specs[-1])


FONT_FILES = {
    "bold": first_font((WIN_FONTS / "msyhbd.ttc", 0), NOTO_BOLD),
    "regular": first_font((WIN_FONTS / "msyh.ttc", 0), (NOTO / "NotoSansCJK-Regular.ttc", 2)),
    "title": first_font((WIN_FONTS / "STHUPO.TTF", 0), (WIN_FONTS / "msyhbd.ttc", 0), NOTO_BOLD),
}
# 昵称里主字体缺失的字符（如 ⁰、の、한）依次在这些备用字体中查找
FALLBACK_FILES = [spec for spec in [
    (WIN_FONTS / "msyhbd.ttc", 0), (WIN_FONTS / "segoeuib.ttf", 0), (WIN_FONTS / "YuGothB.ttc", 0),
    (WIN_FONTS / "malgunbd.ttf", 0), (WIN_FONTS / "seguisym.ttf", 0),
    NOTO_BOLD, (DEJAVU / "DejaVuSans-Bold.ttf", 0), (DEJAVU / "DejaVuSans.ttf", 0),
] if spec[0].is_file()]
STYLES = {"cute": "可爱", "funny": "搞笑", "both": "可爱 + 搞笑"}

GOLD = (245, 200, 92)
DEEP = (16, 30, 66)
RED = (205, 45, 55)
CREAM = (255, 248, 228)
INK = (52, 34, 30)


class PosterError(Exception):
    pass


# ---------- 文案与画面规划 ----------
def fallback_plan(player, hero):
    name = player["name"]
    quote = f"{name}：数据会说话，我负责搞笑！" if not hero else f"{name}带着{hero}上分，对面已经在打字了！"
    return {"quote": quote[:30], "hero_look": "", "mascot": ""}


def plan(player, hero, style):
    """返回 {quote, hero_look, mascot}。对话模型不可用时返回兜底文案。"""
    if not recognizer.is_ready():
        return fallback_plan(player, hero)
    stats = (
        f"排名：{player['rank'] or '未上榜'}；游戏数 {player['games']}；场均评分 {player['avg_score']:.2f}；"
        f"MVP {player['mvp']}；胜率 {player['win_rate'] * 100:.2f}%；"
        f"场均杀敌/死亡/助攻 {player['avg_kills']:.2f}/{player['avg_deaths']:.2f}/{player['avg_assists']:.2f}"
    )
    prompt = (
        "你在给大学校友群的王者荣耀内战做一张卡通海报。请根据选手数据完成三件事，只输出 JSON：\n"
        f"选手昵称：{name_safe(player['name'])}\n本命英雄：{hero or '未填写'}\n风格：{STYLES.get(style, '可爱 + 搞笑')}\n{stats}\n\n"
        '1. "quote"：一句中文台词，不超过 22 个字，友善地调侃或夸奖选手，可以结合昵称谐音、英雄特点和数据，不要人身攻击。\n'
        '2. "hero_look"：用英文描述该英雄在《王者荣耀》中的标志性外观（发色、服装、武器、动物特征等，30 词以内），用于画 Q 版形象；未填写英雄则为空字符串。\n'
        '3. "mascot"：如果昵称能联想到一个可爱的小吉祥物（例如 peanut 联想到戴墨镜的花生），用英文描述它（15 词以内），否则为空字符串。\n'
        '输出格式：{"quote":"...","hero_look":"...","mascot":"..."}'
    )
    try:
        reply = recognizer.chat_text(prompt)
        start, end = reply.find("{"), reply.rfind("}")
        data = json.loads(reply[start:end + 1])
        result = fallback_plan(player, hero)
        for key in ("quote", "hero_look", "mascot"):
            if isinstance(data.get(key), str) and data[key].strip():
                result[key] = data[key].strip()
        result["quote"] = result["quote"][:30]
        return result
    except Exception:
        return fallback_plan(player, hero)


def name_safe(name):
    return name.replace("\n", " ")[:40]


# ---------- 插画 ----------
def build_prompt(player, hero, style, hero_look, mascot):
    mood = {
        "cute": "cute and adorable",
        "funny": "hilarious, exaggerated comic expressions",
        "both": "cute, adorable and funny with exaggerated comic expressions",
    }.get(style, "cute, adorable and funny")
    hero_part = (
        f"(2) right next to him, a chibi version of the Honor of Kings hero '{hero}'"
        + (f": {hero_look}" if hero_look else " with the hero's iconic look and weapon")
        + ", striking a cool, playful pose; "
    ) if hero else "(2) a big shiny golden trophy next to him; "
    mascot_part = f"(3) a small funny mascot near the gamer: {mascot}. " if mascot else ""
    return (
        f"Chibi cartoon illustration, {mood}, vibrant esports arena stage with confetti, spotlights, "
        "crown motifs and banners, purple-blue and gold palette, polished anime game-poster style. "
        "Landscape poster composition: main characters in the upper-center and right area; keep the left 30% "
        "and the bottom 35% of the image simple (soft blurred arena and crowd silhouettes) because text panels "
        "will be overlaid there. Characters: (1) a cheerful chibi young gamer with a headset, big laughing face, "
        "fist pump, white-and-gold hoodie, tiny golden crown, laptop in front; "
        + hero_part + mascot_part
        + "Absolutely no text, no letters, no numbers, no logos, no watermark."
    )


def illustrate(prompt):
    config = recognizer.image_settings()
    if not (config["api_key"] and config["base_url"] and config["model"]):
        raise PosterError("请先在“识别设置”中配置图片生成接口（地址、Key、模型）")
    client = openai.OpenAI(api_key=config["api_key"], base_url=recognizer.openai_base(config["base_url"]), timeout=300.0, max_retries=0)
    try:
        response = client.images.generate(model=config["model"], prompt=prompt, size="1536x1024", n=1)
    except Exception as error:
        message = recognizer.friendly_error(error)
        if message:
            raise PosterError(message) from error
        raise
    if not response.data:
        raise PosterError("图片接口没有返回图片")
    item = response.data[0]
    if getattr(item, "b64_json", None):
        data = base64.b64decode(item.b64_json)
    elif getattr(item, "url", None):
        import requests
        data = requests.get(item.url, timeout=60).content
    else:
        raise PosterError("图片接口返回格式无法识别")
    return Image.open(BytesIO(data)).convert("RGB")


# ---------- 排版工具 ----------
def load(spec, size):
    path, index = spec
    return ImageFont.truetype(str(path), size, index=index)


def font(size, kind="bold"):
    return load(FONT_FILES[kind], size)


def fit_font(draw, text, max_width, size, kind="bold", min_size=12):
    while size > min_size and draw.textlength(text, font=font(size, kind)) > max_width:
        size -= 2
    return font(size, kind)


def shadow_box(base, box, radius, fill, outline=None, width=0, blur=14, offset=(0, 8)):
    """带柔和阴影的圆角矩形。"""
    x0, y0, x1, y1 = box
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((x0 + offset[0], y0 + offset[1], x1 + offset[0], y1 + offset[1]), radius, fill=(0, 0, 0, 110))
    base.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(blur)))
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius, fill=fill, outline=outline, width=width)
    base.alpha_composite(layer)


def crown(draw, cx, cy, size, color):
    w, h = size, size * 0.7
    points = [
        (cx - w / 2, cy + h / 2), (cx - w / 2, cy - h / 4), (cx - w / 4, cy + h / 8), (cx, cy - h / 2),
        (cx + w / 4, cy + h / 8), (cx + w / 2, cy - h / 4), (cx + w / 2, cy + h / 2),
    ]
    draw.polygon(points, fill=color, outline=(120, 80, 20))
    for px in (cx - w / 2, cx, cx + w / 2):
        py = cy - h / 4 if px != cx else cy - h / 2
        draw.ellipse((px - size * 0.08, py - size * 0.08, px + size * 0.08, py + size * 0.08), fill=color, outline=(120, 80, 20))


def stroked(draw, xy, text, fnt, fill, stroke, width, anchor="mm"):
    draw.text(xy, text, font=fnt, fill=fill, stroke_width=width, stroke_fill=stroke, anchor=anchor)


# ---------- 多字体渲染：昵称里的特殊符号（如 ⁰、の）主字体缺字时自动换备用字体 ----------
_cmaps = {}


def _cmap(spec):
    if spec not in _cmaps:
        from fontTools.ttLib import TTFont
        try:
            tt = TTFont(str(spec[0]), fontNumber=spec[1], lazy=True)
            _cmaps[spec] = set(tt.getBestCmap() or {})
        except Exception:
            _cmaps[spec] = set()
    return _cmaps[spec]


def _runs(text, kind):
    order = [FONT_FILES[kind]] + [f for f in FALLBACK_FILES if f != FONT_FILES[kind]]
    runs = []
    for ch in text:
        chosen = next((f for f in order if ord(ch) in _cmap(f)), order[0]) if not ch.isspace() else order[0]
        if runs and runs[-1][0] == chosen:
            runs[-1][1] += ch
        else:
            runs.append([chosen, ch])
    return runs


def rich_width(text, size, kind="bold"):
    return sum(load(f, size).getlength(run) for f, run in _runs(text, kind))


def rich_fit(text, max_width, size, kind="bold", min_size=12):
    while size > min_size and rich_width(text, size, kind) > max_width:
        size -= 2
    return size


def rich_text(draw, xy, text, size, fill, kind="bold", anchor="mm", stroke=0, stroke_fill=None):
    """支持 l/m/r + m 锚点的多字体文字。"""
    primary = font(size, kind)
    ascent, descent = primary.getmetrics()
    width = rich_width(text, size, kind)
    x, y = xy
    left = {"l": x, "m": x - width / 2, "r": x - width}[anchor[0]]
    baseline = y + (ascent - descent) / 2
    for name, run in _runs(text, kind):
        fnt = load(name, size)
        draw.text((left, baseline), run, font=fnt, fill=fill, anchor="ls", stroke_width=stroke, stroke_fill=stroke_fill)
        left += fnt.getlength(run)


# ---------- 合成海报 ----------
def compose(illustration, ranking, player, hero, quote):
    """ranking 为 /api/ranking 的返回；player 为其中一行。"""
    W = 1672
    H = round(W * 0.75)
    art = illustration.resize((W, round(illustration.height * W / illustration.width)), Image.LANCZOS)
    canvas = Image.new("RGBA", (W, H), DEEP + (255,))
    # 插画底部不足时，用插画底部镜像模糊延伸，衔接自然
    if art.height < H:
        strip = art.crop((0, art.height - 260, W, art.height)).transpose(Image.FLIP_TOP_BOTTOM)
        strip = strip.resize((W, H - art.height + 40)).filter(ImageFilter.GaussianBlur(18))
        canvas.paste(strip, (0, art.height - 40))
    canvas.paste(art.crop((0, 0, W, min(art.height, H))), (0, 0))
    fade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fade)
    for y in range(H):
        alpha = int(max(0, (y - H * 0.55) / (H * 0.45)) * 150)
        fd.line((0, y, W, y), fill=(12, 10, 40, alpha))
    canvas.alpha_composite(fade)
    draw = ImageDraw.Draw(canvas)

    left_w = round(W * 0.27)
    pad = 28

    # 标题（左上）
    shadow_box(canvas, (pad, 22, pad + left_w, 196), 28, (24, 22, 70, 225), GOLD + (255,), 4)
    stroked(draw, (pad + left_w / 2, 62), "毛大校友群 · 王者荣耀", font(30, "title"), (255, 255, 255), DEEP, 4)
    stroked(draw, (pad + left_w / 2, 122), "内战战绩榜", fit_font(draw, "内战战绩榜", left_w - 40, 76, "title"), GOLD, (150, 30, 40), 6)
    period = f"{ranking['start'].replace('-', '.')} – {ranking['date'].replace('-', '.')} · 累计 {ranking['matches']} 场"
    draw.text((pad + left_w / 2, 172), period, font=fit_font(draw, period, left_w - 40, 22, "regular"), fill=(230, 225, 255), anchor="mm")

    # 排行榜（左侧）
    top = 214
    shadow_box(canvas, (pad, top, pad + left_w, H - pad), 26, (20, 26, 70, 228), (130, 140, 220, 255), 3)
    crown(draw, pad + 46, top + 36, 34, GOLD)
    draw.text((pad + 78, top + 36), "内战排行榜", font=font(32, "title"), fill=(255, 255, 255), anchor="lm")
    draw.text((pad + left_w - 22, top + 38), "场均评分", font=font(18, "regular"), fill=(200, 205, 255), anchor="rm")
    qualified = [r for r in ranking["rows"] if r["qualified"]]
    row_h = 52
    capacity = max(3, (H - pad - (top + 78) - 10) // row_h)
    rows = qualified[:capacity]
    if player["qualified"] and player not in rows:
        rows = qualified[:capacity - 2] + [None, player]
    y = top + 78
    medal = {1: GOLD, 2: (205, 215, 235), 3: (222, 150, 90)}
    for row in rows:
        if row is None:
            draw.text((pad + left_w / 2, y + row_h / 2), "· · ·", font=font(24), fill=(200, 205, 255), anchor="mm")
            y += row_h
            continue
        me = row["name"] == player["name"]
        if me:
            shadow_box(canvas, (pad + 10, y + 2, pad + left_w - 10, y + row_h - 2), 14, (255, 220, 120, 255), RED + (255,), 3, blur=6, offset=(0, 3))
        color = RED if me else (255, 255, 255)
        if row["rank"] in medal:
            crown(draw, pad + 36, y + row_h / 2 - 2, 22, medal[row["rank"]])
        draw.text((pad + 62, y + row_h / 2), str(row["rank"]), font=font(24), fill=INK if me else (255, 255, 255), anchor="mm")
        rich_text(draw, (pad + 90, y + row_h / 2), row["name"], rich_fit(row["name"], left_w - 190, 22), INK if me else color, anchor="lm")
        draw.text((pad + left_w - 24, y + row_h / 2), f"{row['avg_score']:.2f}", font=font(24), fill=RED if me else GOLD, anchor="rm")
        y += row_h
    if not player["qualified"]:
        note = f"{player['name']} 场次不足，暂未上榜"
        rich_text(draw, (pad + left_w / 2, H - pad - 26), note, rich_fit(note, left_w - 40, 20, "regular"), (255, 210, 120), "regular")

    # 右侧区域
    rx0, rx1 = pad + left_w + 26, W - pad

    # 本命英雄标签（右上）
    if hero:
        tag = f"本命英雄 · {hero}"
        tag_size = rich_fit(tag, 340, 32, "title")
        tw = rich_width(tag, tag_size, "title")
        shadow_box(canvas, (rx1 - tw - 52, 30, rx1, 96), 20, CREAM + (250,), (150, 110, 40, 255), 3)
        rich_text(draw, (rx1 - tw / 2 - 26, 63), tag, tag_size, INK, "title")

    # 选手名牌
    card_top = round(H * 0.60)
    name_cx = (rx0 + rx1) / 2
    badge = "高光选手"
    shadow_box(canvas, (name_cx - 110, card_top - 150, name_cx + 110, card_top - 100), 24, (255, 210, 90, 255), (160, 100, 20, 255), 3, blur=8)
    crown(draw, name_cx - 82, card_top - 128, 30, (255, 240, 150))
    draw.text((name_cx + 14, card_top - 125), badge, font=font(28, "title"), fill=(120, 40, 20), anchor="mm")
    ribbon = (rx0 + 70, card_top - 96, rx1 - 70, card_top - 8)
    shadow_box(canvas, ribbon, 30, RED + (255,), GOLD + (255,), 5)
    name_size = rich_fit(player["name"], ribbon[2] - ribbon[0] - 80, 76)
    rich_text(draw, (name_cx, (ribbon[1] + ribbon[3]) / 2), player["name"], name_size, (255, 244, 200), stroke=5, stroke_fill=(110, 20, 20))

    # 数据卡
    card = (rx0, card_top + 8, rx1, H - 150)
    shadow_box(canvas, card, 30, CREAM + (248,), (205, 160, 70, 255), 5)
    medal_cx, medal_cy, medal_r = card[0] + 120, (card[1] + card[3]) / 2, 92
    draw.ellipse((medal_cx - medal_r, medal_cy - medal_r, medal_cx + medal_r, medal_cy + medal_r), fill=(255, 214, 102), outline=(190, 130, 30), width=6)
    draw.ellipse((medal_cx - medal_r + 14, medal_cy - medal_r + 14, medal_cx + medal_r - 14, medal_cy + medal_r - 14), outline=(255, 245, 200), width=3)
    if player["qualified"]:
        draw.text((medal_cx, medal_cy - 34), "排名", font=font(28, "title"), fill=INK, anchor="mm")
        stroked(draw, (medal_cx, medal_cy + 22), f"第{player['rank']}名", fit_font(draw, f"第{player['rank']}名", 150, 48, "title"), RED, (255, 255, 255), 3)
    else:
        draw.text((medal_cx, medal_cy - 26), "未上榜", font=font(32, "title"), fill=INK, anchor="mm")
        draw.text((medal_cx, medal_cy + 22), f"{player['games']} 场", font=font(28), fill=RED, anchor="mm")

    cells = [
        ("游戏场数", str(player["games"]), False), ("场均评分", f"{player['avg_score']:.2f}", True),
        ("MVP", str(player["mvp"]), False), ("胜率", f"{player['win_rate'] * 100:.2f}%", True),
        ("总击杀", str(player["kills"]), False), ("总死亡", str(player["deaths"]), False),
        ("总助攻", str(player["assists"]), False),
        ("场均 K / D / A", f"{player['avg_kills']:.2f} / {player['avg_deaths']:.2f} / {player['avg_assists']:.2f}", True),
    ]
    gx0, gx1 = medal_cx + medal_r + 30, card[2] - 26
    gy0, gy1 = card[1] + 22, card[3] - 22
    cols, gap = 4, 14
    cw = (gx1 - gx0 - gap * (cols - 1)) / cols
    ch = (gy1 - gy0 - gap) / 2
    for i, (label, value, hot) in enumerate(cells):
        cx0 = gx0 + (i % cols) * (cw + gap)
        cy0 = gy0 + (i // cols) * (ch + gap)
        draw.rounded_rectangle((cx0, cy0, cx0 + cw, cy0 + ch), 16, fill=(255, 255, 255), outline=(232, 210, 160), width=2)
        draw.text((cx0 + cw / 2, cy0 + ch * 0.3), label, font=font(22), fill=(110, 90, 80), anchor="mm")
        vf = fit_font(draw, value, cw - 20, 44)
        draw.text((cx0 + cw / 2, cy0 + ch * 0.68), value, font=vf, fill=RED if hot else INK, anchor="mm")

    # 台词气泡
    bubble = (rx0 + 40, H - 128, rx1 - 40, H - 36)
    shadow_box(canvas, bubble, 40, (255, 252, 240, 252), (60, 40, 30, 255), 4)
    quote_size = rich_fit(quote, bubble[2] - bubble[0] - 80, 40, "title")
    rich_text(draw, ((bubble[0] + bubble[2]) / 2, (bubble[1] + bubble[3]) / 2), quote, quote_size, INK, "title")

    return canvas.convert("RGB")


# ---------- 保存 ----------
def safe_filename(text):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .") or "选手"


def save(image, date, name, kind="海报"):
    folder = POSTER_DIR / date
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%H%M%S")
    path = folder / f"{kind}_{date}_{safe_filename(name)}_{stamp}.png"
    image.save(path)
    return path


KEEP_SECONDS = 10 * 60  # 海报和插画在服务器上只保留 10 分钟，用户需及时下载


def cleanup(max_age=KEEP_SECONDS):
    """删除超过 max_age 秒的海报和插画，并移除空的日期文件夹。"""
    if not POSTER_DIR.is_dir():
        return
    deadline = time.time() - max_age
    for folder in POSTER_DIR.iterdir():
        if not folder.is_dir():
            continue
        for file in folder.iterdir():
            try:
                if file.is_file() and file.stat().st_mtime < deadline:
                    file.unlink()
            except OSError:
                pass  # 文件可能正被读取或已被删除，下一轮再处理
        try:
            folder.rmdir()  # 仅在文件夹为空时成功
        except OSError:
            pass
