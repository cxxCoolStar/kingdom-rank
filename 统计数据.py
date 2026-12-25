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
# 战报分享截图没有龙timenosee视角，用这个标记代替第一视角
SHARED_VIEW = "战报分享（我方）"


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

    rankings.sort(key=lambda row: (-(row["游戏数"] >= 8), -row["场均评分"], -row["MVP率"], -row["游戏数"], row["昵称"]))
    eligible_rank = 0
    for row in rankings:
        if row["游戏数"] >= 8:
            eligible_rank += 1
            row["排名"] = eligible_rank
            row["排名状态"] = "正式上榜"
        else:
            row["排名"] = ""
            row["排名状态"] = "场次不足（<8场）"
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
        if match["第一视角"] != SHARED_VIEW:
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
            expected_stem = f'战绩截图_{match["日期"]}_{match["时间"].replace(":", "-")}'
            assert path.stem in (expected_stem, expected_stem + "_补录"), match["原始截图"]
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
    qualified = [row for row in rankings if row["游戏数"] >= 8]
    short = [row for row in rankings if row["游戏数"] < 8]
    dates = sorted(row["日期"] for row in matches)
    players = len(rankings)
    table = [
        "# 对局统计与排名", "",
        f"累计 **{len(matches)} 场对局、{len(details)} 条玩家出场记录、{players} 个识别昵称**，覆盖 {dates[0]} 至 {dates[-1]}。正式上榜 {len(qualified)} 人，未上榜 {len(short)} 人。", "",
        "## 统计口径", "",
        "截图默认以龙timenosee为第一视角；顶部显示“胜利”时龙所在阵营获胜，显示“失败”时另一阵营获胜。2026-12-12 的 22:17、23:09、23:28 三场以臭臭我不怕为第一视角，均在左队且顶部显示胜利，胜方均为左队。2026-12-08 22:57 为战报分享截图（不含龙timenosee），按截图直接标注的“我方胜利／敌方失败”判定，我方（左队）计为胜方。MVP 按截图实际标记统计。排名按未舍入场均评分降序，同分依次按 MVP 率、游戏数降序，再按昵称排序。上榜条件：游戏数 ≥ 8（至少8场）；场次不足者保留统计，正式名次留空。英雄不再识别或汇总，历史逐局中已有英雄字段仅作为原始记录保留。", "",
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
    single_stat_specs = [
        ("场均评分", "场均评分", lambda value: f"{value:.2f}"),
        ("MVP 数", "MVP数", lambda value: f"{value:d}"),
        ("胜方 MVP", "胜方MVP", lambda value: f"{value:d}"),
        ("败方 MVP", "败方MVP", lambda value: f"{value:d}"),
        ("MVP 率", "MVP率", lambda value: f"{value:.2%}"),
        ("胜场", "胜场", lambda value: f"{value:d}"),
        ("胜率", "胜率", lambda value: f"{value:.2%}"),
        ("总杀敌", "总杀敌", lambda value: f"{value:d}"),
        ("总死亡", "总死亡", lambda value: f"{value:d}"),
        ("总助攻", "总助攻", lambda value: f"{value:d}"),
        ("场均杀敌", "场均杀敌", lambda value: f"{value:.2f}"),
        ("场均死亡", "场均死亡", lambda value: f"{value:.2f}"),
        ("场均助攻", "场均助攻", lambda value: f"{value:.2f}"),
    ]
    table.extend(["", "## 单项数据榜（游戏数 ≥ 8）", "", "仅统计正式上榜的玩家；同一单项出现并列第一时全部列出，比较使用未四舍五入的原始统计值。", "", "|项目|领先玩家|数值|", "|---|---|---:|"])
    for label, value_field, format_value in single_stat_specs:
        best_value = max(row[value_field] for row in qualified)
        leaders = [row["昵称"] for row in qualified if row[value_field] == best_value]
        table.append("|" + "|".join([label, "、".join(leaders), format_value(best_value)]) + "|")
    table.extend(["", "## 对局记录", "", "|编号|日期|时间|时长|顶部结果|第一视角所在阵营|胜方|", "|---|---|---|---|---|---|---|"])
    for match in matches:
        table.append("|" + "|".join([match["图片编号"], match["日期"], match["时间"], match["时长"], match["顶部结果"], match["视角所在阵营"], match["胜方"]]) + "|")
    table.extend(["", "## 杀敌、死亡与助攻", "", f"全部 {len(matches)} 场共录入 {len(details)} 条 K/D/A 记录。左右队击杀总数均与截图顶部比分一致。", "", "|排名|昵称|游戏数|总杀敌|总死亡|总助攻|场均杀敌|场均死亡|场均助攻|排名状态|", "|---|---|---:|---:|---:|---:|---:|---:|---:|---|"])
    for rank in rankings:
        table.append("|" + "|".join([
            str(rank["排名"]), rank["昵称"], str(rank["游戏数"]), str(rank["总杀敌"]), str(rank["总死亡"]), str(rank["总助攻"]),
            f'{rank["场均杀敌"]:.2f}', f'{rank["场均死亡"]:.2f}', f'{rank["场均助攻"]:.2f}', rank["排名状态"],
        ]) + "|")
    table.extend(["", "## 识别说明", "", "昵称、评分、K/D/A、MVP 和胜负按原图记录；同一固定昵称跨场归并。新增截图不进行图片查重，每张均作为新比赛登记，原图按比赛时间命名并见逐局明细。新录入对局不记录英雄。", "", "2026-12-16 新增 3 场（21:46、22:15、22:40），按龙timenosee视角判定：21:46 顶部胜利且龙在右队，右队获胜；22:15 顶部失败且龙在右队，左队获胜；22:40 顶部失败且龙在左队，右队获胜。截图未显示对局时长，登记为“截图未显示”。", "", "2026-12-08 22:57 一场由两张战报截图组成（我方胜利方、敌方失败方），第二张顶部重复出现的峰峰688 只登记一次；该图中“超人强”名前带装饰符号，按既有记录归并为“超人强”。", "", "2026-12-09 新增 3 场（22:38、23:01、23:22），龙timenosee 均在右队且顶部胜利，胜方为右。该批新昵称“烂尾的诗”“🍎爱吃香菜🍎”“不知名打野z”首次登记：“🍎爱吃香菜🍎”保留原图左右苹果装饰；“不知名打野z”原文末尾为上标小写 z，主字体缺该字形，转写为普通 z，待本人确认。", "", "2026-12-12 新增 3 场（22:17、23:09、23:28），按用户指定采用臭臭我不怕视角，三场该玩家均在左队且顶部胜利，左队均为胜方。23:09 右队第五位昵称经用户确认为“戔”。新增昵称“幸福一家梓”“东东弗神话”“睿睿我好困”“萌萌航的修狗”“愿意等你的人”按原图登记；“梦境注释♡”末尾装饰转写为 ♡，“泡泡酱′”末尾装饰转写为 ′。22:17 的“哎哟喂~~！”沿用既有符号转写。原始来源文件名依次为 59823ea1db6fea66b1f5e6c2e7f26ee4.jpg、b31ca027cf05f3297de5c8479f3e2226.jpg、3ee3ce86aaf1172804df178873386130.jpg，分别归档为同日对应时间的截图文件。", "", "## 数据核验", "", f"- 累计 {len(matches)} 场、{len(details)} 条出场记录、{players} 个昵称、{len(matches)*5} 个玩家胜场；每场10人且5人获胜。", f"- MVP 共 {sum(int(r['MVP']) for r in details)} 次，胜方 {sum(int(r['胜利']) and int(r['MVP']) for r in details)} 次、败方 {sum(not int(r['胜利']) and int(r['MVP']) for r in details)} 次。", "- 玩家场数、胜场、MVP、K/D/A 汇总均由逐局记录重算；每队击杀数与截图顶部比分一致。", "- 历史胜负核验修正：2026-11-27 21:05（截图268）龙在左队且顶部胜利，胜方左；23:57（截图276）龙在右队且顶部失败，胜方左。", "- 2026-12-24 用户确认“哎呦喂~~！”与“哎哟喂~~！”为同一玩家，原“哎呦喂~~！”的 5 场记录（图片编号 271、281、282、283、284）统一归入“哎哟喂~~！”，合计 33 场，原始昵称可通过来源截图核对。", ""])
    table.extend(["2026-12-22 用户确认“是匆匆过客”是“峡谷牧羊人”的小号。2026-12-21 的 21:25、21:47、22:09、22:32、23:01 五场（图片编号343–347）中，该玩家的记录均统一归入“峡谷牧羊人⁰”，原图保留昵称“↘是匆匆过客”供核对。", "", "全量复核确认 2026-12-07 21:40（截图291）右队首位昵称为“赆、*”，2026-12-08 21:55（截图292）右队首位为“臭臭我不怕”，2026-12-15 22:05（截图317）左队第四位为“西南交大农妹”，此前误录为对应英雄名，已按原图修正。2026-12-21 21:25（截图343）右队第四、第五位已按截图更正顺序。“懿”“汐”“戔”“寒·烬”均经原图核验为玩家昵称。", "", "2026-12-14 用户确认“鹏鹏林腿鹏眼鹏”为“哎哟喂~~！”的小号，历史记录中该小号写作“鹏鹏林鹏鹏”。其 2026-11-25 的 20:45、21:28、21:54、22:17、22:38、22:58 六场（图片编号 261、263、267、266、265、264）已统一归入“哎哟喂~~！”，原始昵称可通过逐局明细中的来源截图核对。", ""])
    table.extend(["", "2026-12-12 补录 2 场（20:48、22:39），2026-12-13 新增 3 场（20:59、21:34、22:08）。五场龙timenosee 均在左队，12 月 13 日 21:34 顶部失败，胜方为右队，其余四场顶部胜利，胜方为左队。新昵称“Zouoez2-4”“綑綁頭髮”“谢馆秦楼”按原图登记。“哎哟喂~~！”“孤刃赴长夜_”“梦境注释♡”沿用既有装饰符号转写。", "", "|日期|时间|来源文件名|归档截图|", "|---|---|---|---|"])
    for date, time, source in [
        ("2026-12-12", "20:48", "1bd16f41363e7f6f7a37de216207a509.png"),
        ("2026-12-12", "22:39", "e5a39b91ea777bf6e466c9e443bab208.png"),
        ("2026-12-13", "20:59", "f13098dbfc792930eb0d3124c25434e9.png"),
        ("2026-12-13", "21:34", "c43a4630b425dc9b0500c94efb435d72.png"),
        ("2026-12-13", "22:08", "a7b9c95d22644029e1952e7810b2e51a.png"),
    ]:
        path = f"战绩截图/{date}/战绩截图_{date}_{time.replace(':', '-')}.png"
        table.append(f"|{date}|{time}|{source}|[{Path(path).name}]({path})|")
    table.extend(["", "2026-12-11 补录 4 场（20:56、22:04、22:27、22:48），2026-12-12 补录 4 场（20:22、21:08、21:28、21:56），共新增 80 条玩家记录，编号 306–313。八场均采用龙timenosee视角；12 月 11 日 22:27 和 12 月 12 日 20:22 顶部失败且龙在右队，胜方为左队，其余六场胜方均为右队。12 月 12 日 20:22 左队第三位新昵称按原图登记为“惧あ人心/”，末尾斜线使用可读字符转写。“哎哟喂~~！”“孤刃赴长夜_”“梦境注释♡”沿用既有装饰符号转写。", "", "|日期|时间|来源文件名|归档截图|", "|---|---|---|---|"])
    for date, time, source in [
        ("2026-12-11", "20:56", "e29b99bb266d20fa409f03d7edc8051a.png"),
        ("2026-12-11", "22:04", "3426aa90e1be5d416e5f6ba476adb79b.png"),
        ("2026-12-11", "22:27", "3aec9021f8cce3f3e12362dbab29773b.png"),
        ("2026-12-11", "22:48", "a00122ca284b828cf58c8502c2402bcf.png"),
        ("2026-12-12", "20:22", "5803270c9a33de722a2fd20c2d2621c4.png"),
        ("2026-12-12", "21:08", "0d46b3c8b3ca220709848331406ee866.png"),
        ("2026-12-12", "21:28", "40c67c7076d909c9ca4ef7e4136460f3.png"),
        ("2026-12-12", "21:56", "0418dbac142330b7ddd19e81a9d60b3a.png"),
    ]:
        path = f"战绩截图/{date}/战绩截图_{date}_{time.replace(':', '-')}.png"
        table.append(f"|{date}|{time}|{source}|[{Path(path).name}]({path})|")
    table.extend(["", "2026-12-11 继续补录 2 场（21:19、21:45），编号 314、315，共新增 20 条玩家记录。两场均采用龙timenosee视角且顶部胜利，21:19 龙在右队，右队获胜；21:45 龙在左队，左队获胜。昵称沿用既有记录，“梦境注释♡”末尾装饰使用既有转写。", "", "|日期|时间|来源文件名|归档截图|", "|---|---|---|---|"])
    for time, source in [
        ("21:19", "fb57ee1cd50fe3716cab1e4dbed8d45f.png"),
        ("21:45", "61fd90c3a1f6063d55aff459d2e9e7c6.png"),
    ]:
        path = f"战绩截图/2026-12-11/战绩截图_2026-12-11_{time.replace(':', '-')}.png"
        table.append(f"|2026-12-11|{time}|{source}|[{Path(path).name}]({path})|")
    table.extend([
        "", "2026-12-19 新增 5 场（21:51、22:11、22:29、22:47、23:13），编号 328–332，共新增 50 条玩家记录。五场顶部均为胜利，按龙timenosee所在阵营判定，21:51 右队获胜，其余四场左队获胜。新增昵称为“蓝忘机要午睡”“会来的不要急”“✪怒拿狗头✪”“只抓猪打”“沐雨灬晨枫”“俺不中嘞”。“✪怒拿狗头✪”两侧的圆圈星形装饰转写为 ✪，“峡谷牧羊人⁰”沿用既有写法。每场双方均显示 MVP 标记，新增英雄字段留空并标记停用。", "",
        "|日期|时间|来源文件名|归档截图|", "|---|---|---|---|",
    ])
    for time, source in [
        ("21:51", "468aa3ec113fdf6fe3cb5b8901e1177e.jpg"),
        ("22:11", "b7c34e130531787850c0ce281b78b2f2.jpg"),
        ("22:29", "6fe48179d3664fa9c6ee9f0e41882c03.jpg"),
        ("22:47", "dfc97f322185d606d0cb57a28b4e4ee3.jpg"),
        ("23:13", "a9bb1545a095162fad888253df0b356a.jpg"),
    ]:
        path = f"战绩截图/2026-12-19/战绩截图_2026-12-19_{time.replace(':', '-')}.jpg"
        table.append(f"|2026-12-19|{time}|{source}|[{Path(path).name}]({path})|")
    table.extend([
        "", "2026-12-18 补录 10 场（19:44、20:07、20:38、20:56、21:14、21:31、21:52、22:14、22:40、23:04），编号 333–342，共新增 100 条玩家记录。十场龙timenosee均在左队，19:44、20:07、20:38、20:56、21:14、23:04 顶部胜利，左队获胜，其余四场顶部失败，右队获胜。新增昵称“寒·烬”“我就再吃一粒”按原图登记，“寒·烬”中间点使用可读字符 · 转写。19:44、20:07 的昵称末字经放大核对为“粒”，沿用原图登记。原图保留 JPG 或 PNG 格式，英雄字段留空并标记停用。", "",
        "|日期|时间|来源文件名|归档截图|", "|---|---|---|---|",
    ])
    for time, source in [
        ("19:44", "2237f4ab7760dcff13904996305ccab7.jpg"),
        ("20:07", "b151e3e75d1212779fc7ce73bbc49e74.jpg"),
        ("20:38", "0f4bea98898b4aae9e623588a455c71d.jpg"),
        ("20:56", "d216a35cdf4837696521701ecd12750b.png"),
        ("21:14", "329cb8f0f90fb4d7b6176149b4b363f6.png"),
        ("21:31", "cb24dc23e8bdb16717979820707a2f46.jpg"),
        ("21:52", "36d5ed1f961bbcbd767475e32763411a.jpg"),
        ("22:14", "f1e0dd490334281b2420268550acaab5.jpg"),
        ("22:40", "e4d9b2b5e9874efa7d349007e7513ad2.jpg"),
        ("23:04", "5b9a79442c766ff03098c438ab546235.jpg"),
    ]:
        path = f"战绩截图/2026-12-18/战绩截图_2026-12-18_{time.replace(':', '-')}{Path(source).suffix}"
        table.append(f"|2026-12-18|{time}|{source}|[{Path(path).name}]({path})|")
    table.extend([
        "", "2026-12-22 新增 6 场（20:45、21:04、21:28、21:40、21:59、22:17），编号 348–353，共新增 60 条玩家记录。六场均采用龙timenosee视角且位于左队，20:45、21:28、22:17 顶部胜利，左队获胜，其余三场顶部失败，右队获胜。22:17 顶部击杀比为 32∶36，胜负按顶部胜利标记与第一视角阵营判定。全部昵称沿用既有写法，每场双方均有 MVP 标记。原图按比赛日期时间归档，英雄字段留空并标记停用。", "",
        "|日期|时间|来源文件名|归档截图|", "|---|---|---|---|",
    ])
    for time, source in [
        ("20:45", "a114a95d07c840c9f78e042d579308e4.png"),
        ("21:04", "e937d390549cdf3a2dd848891ceef9ee.png"),
        ("21:28", "d7e7578f704c9e6566daa1b9772ec6ce.png"),
        ("21:40", "844639513167475bdd95766559447b27.png"),
        ("21:59", "bf34ed1a8dc92da6057b95459da1e8f5.png"),
        ("22:17", "e0cc1d77c5c828747b1b8fee66f69fd8.png"),
    ]:
        path = f"战绩截图/2026-12-22/战绩截图_2026-12-22_{time.replace(':', '-')}.png"
        table.append(f"|2026-12-22|{time}|{source}|[{Path(path).name}]({path})|")
    table.extend([
        "", "2026-12-23 新增 8 场（20:24、20:44、21:03、21:22、21:51、22:11、22:31、22:49），编号 354–361，共新增 80 条玩家记录。八场均采用龙timenosee视角，20:44、22:11 右队获胜，其余六场左队获胜。22:49 顶部击杀比为 23∶34，龙在左队且顶部胜利，胜方为左。全部昵称沿用既有写法，“峡谷牧羊人⁰”“孤刃赴长夜_”“赆、*”保留既有符号转写。每场双方均显示 MVP 标记，21:51 左队两人同为 12.4 分，按实际标记登记孤刃赴长夜_为 MVP。原图按比赛日期时间归档，英雄字段留空并标记停用。", "",
        "|日期|时间|来源文件名|归档截图|", "|---|---|---|---|",
    ])
    for time, source in [
        ("20:24", "b8109a13002b444511849dd3527896de.jpg"),
        ("20:44", "c5aec683bbde05c1f2d67f728674b8b8.jpg"),
        ("21:03", "37600fd95376b6a918afa6777a0245b4.jpg"),
        ("21:22", "5d27d23b20df0bddcc8e46c14e11100f.jpg"),
        ("21:51", "5472de7a9574a8a57965f637310916d3.jpg"),
        ("22:11", "58707f80a33d68e9ef2f4ec0a6d3cc80.jpg"),
        ("22:31", "c4ed1d9dfb03faf437e9ea7c507a1e29.jpg"),
        ("22:49", "3a293db9c7c48fbb851b17b3f0def94d.jpg"),
    ]:
        path = f"战绩截图/2026-12-23/战绩截图_2026-12-23_{time.replace(':', '-')}.jpg"
        table.append(f"|2026-12-23|{time}|{source}|[{Path(path).name}]({path})|")
    table.extend(["", "2026-12-24 用户确认昵称首字为“赆”，全部 9 场记录统一为“赆、*”。", ""])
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
    qualified = [row for row in rankings if row["游戏数"] >= 8]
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
    text(104, 232, f"上榜条件：游戏数 ≥ 8（至少8场）    上榜 {len(qualified)} 人 · 未上榜 {len(rankings)-len(qualified)} 人", 30, white, False, "lm")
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
    readme = re.sub(r"本期统计覆盖 \*\*.*?\*\*，逐局数据共 \*\*\d+ 场对局、\d+ 位玩家、\d+ 条玩家出场记录\*\*。正式上榜 \d+ 人，未上榜 \d+ 人。", f"本期统计覆盖 **{cn_date(dates[0])}至 {cn_date(dates[-1])}**，逐局数据共 **{len(matches)} 场对局、{len(rankings)} 位玩家、{len(details)} 条玩家出场记录**。正式上榜 {sum(r['游戏数'] >= 8 for r in rankings)} 人，未上榜 {sum(r['游戏数'] < 8 for r in rankings)} 人。", readme)
    readme = re.sub(r"玩家排名 CSV 保留全部 \d+ 人统计", f"玩家排名 CSV 保留全部 {len(rankings)} 人统计", readme)
    mvp_total = sum(int(row["MVP"]) for row in details)
    win_mvp_total = sum(int(row["胜利"]) and int(row["MVP"]) for row in details)
    readme = re.sub(r"累计共 \d+ 次 MVP，其中胜方 \d+ 次、败方 \d+ 次。", f"累计共 {mvp_total} 次 MVP，其中胜方 {win_mvp_total} 次、败方 {mvp_total-win_mvp_total} 次。", readme)
    readme = re.sub(r"(\| \[玩家逐局明细\.csv\]\(玩家逐局明细\.csv\) \| ).*? \|", rf"\g<1>{len(details)} 条玩家记录，包含原始战绩、来源截图及历史英雄字段（不再统计） |", readme)
    readme = re.sub(r"(\| \[对局识别\.csv\]\(对局识别\.csv\) \| ).*? \|", rf"\g<1>{len(matches)} 场对局的原始识读数据及第一视角、顶部结果、所在阵营和胜方 |", readme)
    readme = re.sub(r"\n\s*\n\s*\n", "\n\n", readme).rstrip() + "\n"
    readme_path.write_text(readme, encoding="utf-8")
    print(f"一致性验证通过，共{len(matches)}场，{len(rankings)}人，{len(details)}条记录；正式上榜 {sum(r['游戏数'] >= 8 for r in rankings)} 人。排行榜 {width}×{height}，已按日期生成 {len(image_dates)} 张累计榜（{RANKING_DIR}/内战战绩排行榜_日期.png）。")


if __name__ == "__main__":
    main()
