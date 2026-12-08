from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import csv
import re
import shutil
import statistics

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
SCREENSHOT_DIR = "战绩截图"
RANKING_DIR = "排行榜"
LATEST_IMAGE = "内战战绩排行榜.png"


def read_csv(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        return list(reader.fieldnames), list(reader)


def write_csv(name, fields, rows):
    with (ROOT / name).open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def f4(value):
    return f"{value:.4f}"


def build_rankings(details):
    players = defaultdict(list)
    for row in details:
        players[row["昵称"]].append(row)

    rankings = []
    for name, rows in players.items():
        count = len(rows)
        wins = sum(int(row["胜利"]) for row in rows)
        mvps = sum(int(row["MVP"]) for row in rows)
        win_mvp = sum(int(row["胜利"]) and int(row["MVP"]) for row in rows)
        loss_mvp = mvps - win_mvp
        scores = [float(row["评分"]) for row in rows]
        score_sum = sum(Decimal(row["评分"]) for row in rows)
        record = {
            "昵称": name,
            "游戏数": count,
            "场均评分": score_sum / count,
            "MVP数": mvps,
            "胜方MVP": win_mvp,
            "败方MVP": loss_mvp,
            "MVP率": Decimal(mvps) / count,
            "胜场": wins,
            "胜率": Decimal(wins) / count,
            "最高评分": max(Decimal(row["评分"]) for row in rows),
            "最低评分": min(Decimal(row["评分"]) for row in rows),
            "评分标准差": Decimal(str(statistics.pstdev(scores))),
        }
        for key in ("杀敌", "死亡", "助攻"):
            total = sum(int(row[key]) for row in rows)
            record["总" + key] = total
            record["场均" + key] = Decimal(total) / count
        rankings.append(record)

    rankings.sort(key=lambda row: (-(row["游戏数"] > 5), -row["场均评分"], -row["MVP率"], -row["游戏数"], row["昵称"]))
    eligible_rank = 0
    for row in rankings:
        if row["游戏数"] > 5:
            eligible_rank += 1
            row["排名"] = eligible_rank
            row["排名状态"] = "正式上榜"
        else:
            row["排名"] = ""
            row["排名状态"] = "场次不足（≤5场）"
    return rankings


def validate(matches, details, rankings):
    by_match = defaultdict(list)
    by_player = defaultdict(list)
    for row in details:
        assert int(row["杀敌"]) >= 0 and int(row["死亡"]) >= 0 and int(row["助攻"]) >= 0
        assert Decimal(row["评分"]) >= 0
        by_match[row["图片编号"]].append(row)
        by_player[row["昵称"]].append(row)
    assert len(matches) * 10 == len(details)
    assert set(by_match) == {row["图片编号"] for row in matches}
    for match in matches:
        rows = by_match[match["图片编号"]]
        assert len(rows) == 10
        assert sum(int(row["胜利"]) for row in rows) == 5
        assert sum(int(row["MVP"]) for row in rows) <= 2
        assert sum(int(row["胜利"]) and int(row["MVP"]) for row in rows) + sum(not int(row["胜利"]) and int(row["MVP"]) for row in rows) == sum(int(row["MVP"]) for row in rows)
        expected_winner = match["视角所在阵营"] if match["顶部结果"] == "胜利" else ("右" if match["视角所在阵营"] == "左" else "左")
        assert match["胜方"] == expected_winner
        assert any(row["昵称"] == match["第一视角"] and row["阵营"] == match["视角所在阵营"] for row in rows)
        for side in ("左", "右"):
            team = [row for row in rows if row["阵营"] == side]
            assert len(team) == 5
            assert sum(int(row["杀敌"]) for row in team) == int(match[side + "方总杀敌"])
            for index, row in enumerate(team, 1):
                entry = match[f"{side}{index}"].split("|")
                assert entry[0] == row["昵称"] and Decimal(entry[1]) == Decimal(row["评分"])
                assert (len(entry) > 2 and entry[2] == "M") == bool(int(row["MVP"]))
                assert match[f"{side}{index}杀敌/死亡/助攻"] == f'{row["杀敌"]}/{row["死亡"]}/{row["助攻"]}'
        if match["原始截图"]:
            path = Path(match["原始截图"])
            assert (ROOT / path).is_file(), match["原始截图"]
            assert path.parent.as_posix() == f'{SCREENSHOT_DIR}/{match["日期"]}', match["原始截图"]
            assert path.stem == f'战绩截图_{match["日期"]}_{match["时间"].replace(":", "-")}', match["原始截图"]
            assert all(row["原始截图"] == match["原始截图"] for row in rows)
        if match["日期"] >= "2026-12-03":
            assert match["原始截图"]
            assert all(not row["英雄"] and row["英雄识别状态"] == "不统计（已停用）" for row in rows)
    assert sum(int(row["胜利"]) for row in details) == len(matches) * 5
    assert sum(int(row["MVP"]) for row in details) == sum(int(row["胜方MVP"]) + int(row["败方MVP"]) for row in rankings)
    assert len(rankings) == len(by_player)
    for rank in rankings:
        rows = by_player[rank["昵称"]]
        assert len(rows) == rank["游戏数"]
        assert sum(int(row["胜利"]) for row in rows) == rank["胜场"]
        assert sum(int(row["MVP"]) for row in rows) == rank["MVP数"]
        for key in ("杀敌", "死亡", "助攻"):
            assert sum(int(row[key]) for row in rows) == rank["总" + key]


def make_stats_markdown(matches, rankings, details):
    qualified = [row for row in rankings if row["游戏数"] > 5]
    short = [row for row in rankings if row["游戏数"] <= 5]
    dates = sorted(row["日期"] for row in matches)
    players = len(rankings)
    table = [
        "# 对局统计与排名", "",
        f"累计 **{len(matches)} 场对局、{len(details)} 条玩家出场记录、{players} 个识别昵称**，覆盖 {dates[0]} 至 {dates[-1]}。正式上榜 {len(qualified)} 人，未上榜 {len(short)} 人。", "",
        "## 统计口径", "",
        "全部截图以龙timenosee为第一视角；顶部显示“胜利”时龙所在阵营获胜，显示“失败”时另一阵营获胜。MVP 按截图实际标记统计。排名按未舍入场均评分降序，同分依次按 MVP 率、游戏数降序，再按昵称排序。上榜条件：游戏数 > 5（至少6场）；场次不足者保留统计，正式名次留空。英雄不再识别或汇总，历史逐局中已有英雄字段仅作为原始记录保留。", "",
        "## 排名", "",
        "|排名|昵称|游戏数|场均评分|MVP数|胜方MVP|败方MVP|胜场|胜率|排名状态|",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for rank in rankings:
        table.append("|" + "|".join([
            str(rank["排名"]), rank["昵称"], str(rank["游戏数"]), f'{rank["场均评分"]:.2f}',
            str(rank["MVP数"]), str(rank["胜方MVP"]), str(rank["败方MVP"]), str(rank["胜场"]),
            f'{rank["胜率"]:.2%}', rank["排名状态"],
        ]) + "|")
    table.extend(["", "## 对局记录", "", "|编号|日期|时间|时长|顶部结果|龙所在阵营|胜方|", "|---|---|---|---|---|---|---|"])
    for match in matches:
        table.append("|" + "|".join([match["图片编号"], match["日期"], match["时间"], match["时长"], match["顶部结果"], match["视角所在阵营"], match["胜方"]]) + "|")
    table.extend(["", "## 杀敌、死亡与助攻", "", f"全部 {len(matches)} 场共录入 {len(details)} 条 K/D/A 记录。左右队击杀总数均与截图顶部比分一致。", "", "|排名|昵称|游戏数|总杀敌|总死亡|总助攻|场均杀敌|场均死亡|场均助攻|排名状态|", "|---|---|---:|---:|---:|---:|---:|---:|---:|---|"])
    for rank in rankings:
        table.append("|" + "|".join([
            str(rank["排名"]), rank["昵称"], str(rank["游戏数"]), str(rank["总杀敌"]), str(rank["总死亡"]), str(rank["总助攻"]),
            f'{rank["场均杀敌"]:.2f}', f'{rank["场均死亡"]:.2f}', f'{rank["场均助攻"]:.2f}', rank["排名状态"],
        ]) + "|")
    table.extend(["", "## 识别说明", "", "昵称、评分、K/D/A、MVP 和胜负按原图记录；同一固定昵称跨场归并。2026-12-03 新增 6 场，不进行图片查重，原图按比赛时间命名并见逐局明细。新录入对局不记录英雄。", "", "## 数据核验", "", f"- 累计 {len(matches)} 场、{len(details)} 条出场记录、{players} 个昵称、{len(matches)*5} 个玩家胜场；每场10人且5人获胜。", f"- MVP 共 {sum(int(r['MVP']) for r in details)} 次，胜方 {sum(int(r['胜利']) and int(r['MVP']) for r in details)} 次、败方 {sum(not int(r['胜利']) and int(r['MVP']) for r in details)} 次。", "- 玩家场数、胜场、MVP、K/D/A 汇总均由逐局记录重算；每队击杀数与截图顶部比分一致。", "- 历史胜负核验修正：2026-11-27 21:05（截图268）龙在左队且顶部胜利，胜方左；23:57（截图276）龙在右队且顶部失败，胜方左。", "- 历史昵称“哎呦喂~~！”与“哎哟喂~~！”分别保留，未合并。", ""])
    return "\n".join(table)


# Windows 用微软雅黑；Linux / Docker 用思源黑体（Noto Sans CJK，ttc 中第 2 个字体为简体中文）
FONT_CANDIDATES = {
    False: [(Path("C:/Windows/Fonts/msyh.ttc"), 0), (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"), 2)],
    True: [(Path("C:/Windows/Fonts/msyhbd.ttc"), 0), (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"), 2)],
}


def font_file(bold):
    for path, index in FONT_CANDIDATES[bold]:
        if path.is_file():
            return path, index
    raise FileNotFoundError("找不到中文字体：请安装微软雅黑或 Noto Sans CJK（fonts-noto-cjk）")


# 昵称里主字体缺失的符号（如 ⁰）改用备用字体绘制
FALLBACK_FONTS = [(Path("C:/Windows/Fonts/seguisym.ttf"), 0), (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), 0)]
_cmaps = {}


def font_cmap(spec):
    if spec not in _cmaps:
        try:
            from fontTools.ttLib import TTFont
            _cmaps[spec] = set(TTFont(str(spec[0]), fontNumber=spec[1], lazy=True).getBestCmap() or {})
        except Exception:
            _cmaps[spec] = set()
    return _cmaps[spec]


def font_runs(value, bold):
    """把文字按可用字体切成若干段，返回 [(字体规格, 文字), ...]。"""
    primary = font_file(bold)
    order = [primary] + [spec for spec in FALLBACK_FONTS if spec[0].is_file()]
    runs = []
    for ch in value:
        spec = primary if ch.isspace() or ord(ch) in font_cmap(primary) else next((s for s in order if ord(ch) in font_cmap(s)), primary)
        if runs and runs[-1][0] == spec:
            runs[-1][1] += ch
        else:
            runs.append([spec, ch])
    return runs


def render(rankings, details, target):
    qualified = [row for row in rankings if row["游戏数"] > 5]
    width, row_height, top = 3600, 112, 360
    height = top + row_height * len(qualified) + 220
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        ratio = y / height
        draw.line((0, y, width, y), fill=(int(12 - ratio * 5), int(30 - ratio * 10), int(53 - ratio * 14)))
    def font(size, bold=False):
        path, index = font_file(bold)
        return ImageFont.truetype(str(path), size, index=index)

    gold, white, muted = "#E8C77C", "#E8EFF8", "#9CB2CC"

    def text(x, y, value, size=30, color=white, bold=False, anchor="mm"):
        runs = font_runs(str(value), bold)
        if len(runs) == 1:
            draw.text((x, y), str(value), font=font(size, bold), fill=color, anchor=anchor)
            return
        fonts = [ImageFont.truetype(str(spec[0]), size, index=spec[1]) for spec, _ in runs]
        widths = [fnt.getlength(run) for fnt, (_, run) in zip(fonts, runs)]
        left = {"l": x, "m": x - sum(widths) / 2, "r": x - sum(widths)}[anchor[0]]
        for fnt, (_, run), w in zip(fonts, runs, widths):
            draw.text((left, y), run, font=fnt, fill=color, anchor="l" + anchor[1])
            left += w

    draw.rectangle((64, 58, 73, 148), fill=gold)
    text(104, 96, "毛大校友群 · 王者荣耀内战战绩", 60, gold, True, "lm")
    dates = sorted(row["日期"] for row in details)
    text(104, 178, f"{dates[0]} — {dates[-1]}    累计 {len(set(row['图片编号'] for row in details))} 场 · {len(rankings)} 位玩家 · {len(details)} 条出场记录", 30, muted, False, "lm")
    text(104, 232, f"上榜条件：游戏数 > 5（至少6场）    上榜 {len(qualified)} 人 · 未上榜 {len(rankings)-len(qualified)} 人", 30, white, False, "lm")
    columns = [("排名", 110), ("昵称", 390), ("游戏数", 850), ("场均评分", 1080), ("MVP数", 1300), ("胜方MVP", 1520), ("败方MVP", 1740), ("胜率", 1980), ("总杀敌", 2200), ("总死亡", 2420), ("总助攻", 2640), ("场均杀敌／死亡／助攻", 3100)]
    draw.rectangle((64, 292, width-64, top), fill="#183653")
    for title, x in columns:
        text(x, 326, title, 27, gold, True)
    for index, rank in enumerate(qualified):
        y = top + index * row_height
        draw.rectangle((64, y, width-64, y+row_height-1), fill=("#17334B" if index < 3 else ("#102A43" if index % 2 == 0 else "#0D243B")))
        draw.line((64, y+row_height-1, width-64, y+row_height-1), fill="#28415B", width=1)
        center = y + row_height / 2
        values = [rank["排名"], rank["昵称"], rank["游戏数"], f'{rank["场均评分"]:.2f}', rank["MVP数"], rank["胜方MVP"], rank["败方MVP"], f'{rank["胜率"]:.2%}', rank["总杀敌"], rank["总死亡"], rank["总助攻"], " / ".join(f'{rank["场均"+key]:.2f}' for key in ("杀敌", "死亡", "助攻"))]
        for j, (value, (_, x)) in enumerate(zip(values, columns)):
            color = gold if j in (0, 3) else ("#9FCCF0" if j == 5 else ("#C6B1E1" if j == 6 else white))
            size = 31 if j != 1 else 29
            if j == 1:
                while draw.textlength(str(value), font=font(size)) > 420:
                    size -= 1
            text(x, center, value, size, color, j in (0, 3))
    foot = top + len(qualified) * row_height
    text(104, foot+55, "排名依据未舍入的场均评分；同分依次按 MVP 率、游戏数降序，再按昵称排序。", 28, muted, False, "lm")
    text(104, foot+105, "历史逐局英雄字段仅作原始记录；不再生成英雄统计。", 28, muted, False, "lm")
    image.save(target)
    return width, height


def render_daily(details):
    """每个比赛日生成一张截至当天的累计排行榜，最新一张同时复制为根目录的排行榜图片。"""
    folder = ROOT / RANKING_DIR
    folder.mkdir(exist_ok=True)
    dates = sorted({row["日期"] for row in details})
    for date in dates:
        subset = [row for row in details if row["日期"] <= date]
        size = render(build_rankings(subset), subset, folder / f"内战战绩排行榜_{date}.png")
    shutil.copyfile(folder / f"内战战绩排行榜_{dates[-1]}.png", ROOT / LATEST_IMAGE)
    return size, dates


def main():
    _, details = read_csv("玩家逐局明细.csv")
    _, matches = read_csv("对局识别.csv")
    rankings = build_rankings(details)
    validate(matches, details, rankings)
    fields = ["排名", "昵称", "游戏数", "场均评分", "MVP数", "胜方MVP", "败方MVP", "MVP率", "胜场", "胜率", "最高评分", "最低评分", "评分标准差", "总杀敌", "场均杀敌", "总死亡", "场均死亡", "总助攻", "场均助攻", "排名状态"]
    output = []
    for rank in rankings:
        output.append({field: (f4(rank[field]) if isinstance(rank.get(field), Decimal) else rank.get(field, "")) for field in fields})
    write_csv("玩家排名.csv", fields, output)
    (ROOT / "统计结果.md").write_text(make_stats_markdown(matches, rankings, details), encoding="utf-8")
    (width, height), image_dates = render_daily(details)
    readme_path = ROOT / "README.md"
    readme = readme_path.read_text(encoding="utf-8")
    readme = re.sub(r"尺寸为 \d+ × \d+", f"尺寸为 {width} × {height}", readme)
    dates = sorted(row["日期"] for row in matches)
    def cn_date(value):
        year, month, day = value.split("-")
        return f"{year} 年 {int(month)} 月 {int(day)} 日"
    readme = re.sub(r"本期统计覆盖 \*\*.*?\*\*，逐局数据共 \*\*\d+ 场对局、\d+ 位玩家、\d+ 条玩家出场记录\*\*。正式上榜 \d+ 人，未上榜 \d+ 人。", f"本期统计覆盖 **{cn_date(dates[0])}至 {cn_date(dates[-1])}**，逐局数据共 **{len(matches)} 场对局、{len(rankings)} 位玩家、{len(details)} 条玩家出场记录**。正式上榜 {sum(r['游戏数'] > 5 for r in rankings)} 人，未上榜 {sum(r['游戏数'] <= 5 for r in rankings)} 人。", readme)
    readme = re.sub(r"玩家排名 CSV 保留全部 \d+ 人统计", f"玩家排名 CSV 保留全部 {len(rankings)} 人统计", readme)
    mvp_total = sum(int(row["MVP"]) for row in details)
    win_mvp_total = sum(int(row["胜利"]) and int(row["MVP"]) for row in details)
    readme = re.sub(r"累计共 \d+ 次 MVP，其中胜方 \d+ 次、败方 \d+ 次。", f"累计共 {mvp_total} 次 MVP，其中胜方 {win_mvp_total} 次、败方 {mvp_total-win_mvp_total} 次。", readme)
    readme = re.sub(r"(\| \[玩家逐局明细\.csv\]\(玩家逐局明细\.csv\) \| ).*? \|", rf"\g<1>{len(details)} 条玩家记录，包含原始战绩、来源截图及历史英雄字段（不再统计） |", readme)
    readme = re.sub(r"(\| \[对局识别\.csv\]\(对局识别\.csv\) \| ).*? \|", rf"\g<1>{len(matches)} 场对局的原始识读数据及第一视角、顶部结果、所在阵营和胜方 |", readme)
    readme = re.sub(r"\n\s*\n\s*\n", "\n\n", readme).rstrip() + "\n"
    readme_path.write_text(readme, encoding="utf-8")
    print(f"一致性验证通过，共{len(matches)}场，{len(rankings)}人，{len(details)}条记录；正式上榜 {sum(r['游戏数'] > 5 for r in rankings)} 人。排行榜 {width}×{height}，已按日期生成 {len(image_dates)} 张累计榜（{RANKING_DIR}/内战战绩排行榜_日期.png）。")


if __name__ == "__main__":
    main()
