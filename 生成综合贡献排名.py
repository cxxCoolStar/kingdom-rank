from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
import csv

from PIL import Image, ImageDraw, ImageFont

from 统计数据 import font_file, font_runs, read_csv

ROOT = Path(__file__).resolve().parent
CSV_OUTPUT = "玩家综合贡献排名.csv"
MARKDOWN_OUTPUT = "综合贡献排名.md"
IMAGE_OUTPUT = "内战综合贡献排行榜.png"


def write_csv(name, fields, rows):
    with (ROOT / name).open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def recent_participation_points(match_date, as_of):
    age_days = (as_of - date.fromisoformat(match_date)).days
    if age_days < 3:
        return Decimal("2")
    if age_days < 7:
        return Decimal("1")
    if age_days < 15:
        return Decimal("0.5")
    if age_days < 30:
        return Decimal("0.25")
    return Decimal("0")


def score_for_game(index, row, as_of):
    if index <= 10:
        participation = Decimal("1.0")
    elif index <= 20:
        participation = Decimal("0.3")
    elif index <= 40:
        participation = Decimal("0.1")
    elif index <= 60:
        participation = Decimal("0.05")
    else:
        participation = Decimal("0.01")

    win_points = Decimal("0.5") if int(row["胜利"]) else Decimal("0")
    mvp_points = Decimal("2") if int(row["胜利"]) and int(row["MVP"]) else (Decimal("1") if int(row["MVP"]) else Decimal("0"))
    rating = Decimal(row["评分"])
    rating_points = Decimal("0")
    if rating >= 10:
        rating_points += Decimal("1")
    if rating >= 12:
        rating_points += Decimal("1")

    recent_points = recent_participation_points(row["日期"], as_of)
    return participation, win_points, mvp_points, rating_points, recent_points


def build_contribution_rankings(details, as_of=None):
    as_of = as_of or date.today()
    players = defaultdict(list)
    for row in details:
        players[row["昵称"]].append(row)

    rankings = []
    for name, rows in players.items():
        participation_points = Decimal("0")
        win_points = Decimal("0")
        mvp_points = Decimal("0")
        rating_points = Decimal("0")
        recent_points = Decimal("0")
        for index, row in enumerate(rows, 1):
            participation, win, mvp, rating, recent = score_for_game(index, row, as_of)
            participation_points += participation
            win_points += win
            mvp_points += mvp
            rating_points += rating
            recent_points += recent

        games = len(rows)
        wins = sum(int(row["胜利"]) for row in rows)
        mvps = sum(int(row["MVP"]) for row in rows)
        score_sum = sum(Decimal(row["评分"]) for row in rows)
        record = {
            "昵称": name,
            "综合贡献分": participation_points + win_points + mvp_points + rating_points + recent_points,
            "参赛分": participation_points,
            "近期活跃分": recent_points,
            "胜场分": win_points,
            "MVP分": mvp_points,
            "评分奖励分": rating_points,
            "游戏数": games,
            "胜场": wins,
            "胜率": Decimal(wins) / games,
            "MVP数": mvps,
            "MVP率": Decimal(mvps) / games,
            "场均评分": score_sum / games,
        }
        rankings.append(record)

    rankings.sort(key=lambda row: (
        -row["综合贡献分"], -row["胜率"], -row["MVP率"], -row["游戏数"], row["昵称"],
    ))
    for index, row in enumerate(rankings, 1):
        row["排名"] = index
    return rankings


def write_ranking_csv(rankings):
    fields = [
        "排名", "昵称", "综合贡献分", "参赛分", "近期活跃分", "胜场分", "MVP分", "评分奖励分",
        "游戏数", "胜场", "胜率", "MVP数", "MVP率", "场均评分",
    ]
    rows = []
    for rank in rankings:
        rows.append({
            "排名": rank["排名"],
            "昵称": rank["昵称"],
            "综合贡献分": f'{rank["综合贡献分"]:.2f}',
            "参赛分": f'{rank["参赛分"]:.2f}',
            "近期活跃分": f'{rank["近期活跃分"]:.2f}',
            "胜场分": f'{rank["胜场分"]:.2f}',
            "MVP分": f'{rank["MVP分"]:.2f}',
            "评分奖励分": f'{rank["评分奖励分"]:.2f}',
            "游戏数": rank["游戏数"],
            "胜场": rank["胜场"],
            "胜率": f'{rank["胜率"]:.4f}',
            "MVP数": rank["MVP数"],
            "MVP率": f'{rank["MVP率"]:.4f}',
            "场均评分": f'{rank["场均评分"]:.4f}',
        })
    write_csv(CSV_OUTPUT, fields, rows)


def write_markdown(rankings, details, as_of):
    dates = sorted(row["日期"] for row in details)
    table = [
        "# 综合贡献排名预览", "",
        f"本表基于 **{len(set(row['图片编号'] for row in details))} 场对局、{len(rankings)} 位玩家、{len(details)} 条出场记录**计算，覆盖 {dates[0]} 至 {dates[-1]}。近期活跃分以 **{as_of.isoformat()}** 为计算日期。", "",
        "## 计分规则", "",
        "- 前 10 场参赛分：每场 1.0 分。",
        "- 第 11 至 20 场参赛分：每场 0.3 分。",
        "- 第 21 至 40 场参赛分：每场 0.1 分。",
        "- 第 41 至 60 场参赛分：每场 0.05 分。",
        "- 第 61 场起参赛分：每场 0.01 分。",
        "- 每场胜利：0.5 分。",
        "- 胜方 MVP：2 分；败方 MVP：1 分。",
        "- 单场评分达到 10 分：1 分；达到 12 分：再加 1 分。",
        "- 近期活跃分按比赛日期计算，每场仅取一个档位：最近 3 天 +2 分，第 4–7 天 +1 分，第 8–15 天 +0.5 分，第 16–30 天 +0.25 分，超过 30 天 +0 分。",
        "- 排序依次按综合贡献分、胜率、MVP率、游戏数降序，最后按昵称排序。", "",
        "## 排名", "",
        "|排名|昵称|综合贡献分|参赛分|近期活跃分|胜场分|MVP分|评分奖励分|游戏数|胜场|胜率|MVP数|MVP率|场均评分|",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for rank in rankings:
        table.append("|" + "|".join([
            str(rank["排名"]), rank["昵称"], f'{rank["综合贡献分"]:.2f}', f'{rank["参赛分"]:.2f}',
            f'{rank["近期活跃分"]:.2f}', f'{rank["胜场分"]:.2f}', f'{rank["MVP分"]:.2f}', f'{rank["评分奖励分"]:.2f}',
            str(rank["游戏数"]), str(rank["胜场"]), f'{rank["胜率"]:.2%}', str(rank["MVP数"]),
            f'{rank["MVP率"]:.2%}', f'{rank["场均评分"]:.2f}',
        ]) + "|")
    (ROOT / MARKDOWN_OUTPUT).write_text("\n".join(table) + "\n", encoding="utf-8")


def render(rankings, details, target, as_of):
    width, row_height, top = 3600, 96, 360
    height = top + row_height * len(rankings) + 180
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        ratio = y / height
        draw.line((0, y, width, y), fill=(int(12 - ratio * 5), int(30 - ratio * 10), int(53 - ratio * 14)))

    def font(size, bold=False):
        path, index = font_file(bold)
        return ImageFont.truetype(str(path), size, index=index)

    gold, white, muted = "#E8C77C", "#E8EFF8", "#9CB2CC"

    def text(x, y, value, size=28, color=white, bold=False, anchor="mm"):
        runs = font_runs(str(value), bold)
        if len(runs) == 1:
            draw.text((x, y), str(value), font=font(size, bold), fill=color, anchor=anchor)
            return
        fonts = [ImageFont.truetype(str(spec[0]), size, index=spec[1]) for spec, _ in runs]
        widths = [fnt.getlength(run) for fnt, (_, run) in zip(fonts, runs)]
        left = {"l": x, "m": x - sum(widths) / 2, "r": x - sum(widths)}[anchor[0]]
        for fnt, (_, run), width_value in zip(fonts, runs, widths):
            draw.text((left, y), run, font=fnt, fill=color, anchor="l" + anchor[1])
            left += width_value

    draw.rectangle((64, 58, 73, 148), fill=gold)
    text(104, 96, "毛大校友群 · 王者荣耀内战综合贡献榜", 60, gold, True, "lm")
    dates = sorted(row["日期"] for row in details)
    text(104, 178, f"{dates[0]} — {dates[-1]}    累计 {len(set(row['图片编号'] for row in details))} 场 · {len(rankings)} 位玩家 · {len(details)} 条出场记录", 30, muted, False, "lm")
    text(104, 232, f"综合分含参赛、近期活跃、胜场、MVP及评分奖励    近期活跃分计算日期：{as_of.isoformat()}", 30, white, False, "lm")

    columns = [
        ("排名", 110), ("昵称", 420), ("综合分", 760), ("参赛分", 970), ("近期活跃", 1190),
        ("胜场分", 1400), ("MVP分", 1600), ("评分奖励", 1840), ("游戏数", 2080), ("胜场", 2280),
        ("胜率", 2480), ("MVP数", 2680), ("MVP率", 2870), ("场均评分", 3100),
    ]
    draw.rectangle((64, 292, width - 64, top), fill="#183653")
    for title, x in columns:
        text(x, 326, title, 25, gold, True)
    for index, rank in enumerate(rankings):
        y = top + index * row_height
        fill = "#17334B" if index < 3 else ("#102A43" if index % 2 == 0 else "#0D243B")
        draw.rectangle((64, y, width - 64, y + row_height - 1), fill=fill)
        draw.line((64, y + row_height - 1, width - 64, y + row_height - 1), fill="#28415B", width=1)
        center = y + row_height / 2
        values = [
            rank["排名"], rank["昵称"], f'{rank["综合贡献分"]:.2f}', f'{rank["参赛分"]:.2f}',
            f'{rank["近期活跃分"]:.2f}', f'{rank["胜场分"]:.2f}', f'{rank["MVP分"]:.2f}', f'{rank["评分奖励分"]:.2f}',
            rank["游戏数"], rank["胜场"], f'{rank["胜率"]:.2%}', rank["MVP数"],
            f'{rank["MVP率"]:.2%}', f'{rank["场均评分"]:.2f}',
        ]
        for column_index, (value, (_, x)) in enumerate(zip(values, columns)):
            color = gold if column_index in (0, 2) else white
            size = 27 if column_index != 1 else 25
            if column_index == 1:
                while draw.textlength(str(value), font=font(size)) > 340:
                    size -= 1
            text(x, center, value, size, color, column_index in (0, 2))

    foot = top + len(rankings) * row_height
    text(104, foot + 55, "预览榜单按全部出场玩家排序，当前未替换正式战绩排行榜。", 27, muted, False, "lm")
    text(104, foot + 105, f"近期活跃分截至 {as_of.isoformat()}，每场仅按一个日期档位计分。", 27, muted, False, "lm")
    image.save(target)
    return width, height


def main():
    _, details = read_csv("玩家逐局明细.csv")
    as_of = date.today()
    rankings = build_contribution_rankings(details, as_of)
    write_ranking_csv(rankings)
    write_markdown(rankings, details, as_of)
    width, height = render(rankings, details, ROOT / IMAGE_OUTPUT, as_of)
    print(f"综合贡献排名已生成，共{len(rankings)}人，活跃分截至{as_of.isoformat()}，榜单尺寸 {width}×{height}。")


if __name__ == "__main__":
    main()
