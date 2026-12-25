"""校验识读结果，并把核对后的对局登记进 CSV（规则见 AGENTS.md）。"""
from collections import Counter
from datetime import date as Date
from pathlib import Path
import csv
import difflib
import json
import os
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SCREENSHOT_DIR = ROOT / "战绩截图"
MATCH_CSV = ROOT / "对局识别.csv"
DETAIL_CSV = ROOT / "玩家逐局明细.csv"
STATS_SCRIPT = ROOT / "统计数据.py"
HERO_NAMES_FILE = ROOT / "web" / "hero_names.json"
FIRST_PERSON = "龙timenosee"
HERO_STATUS = "不统计（已停用）"


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        return list(reader.fieldnames), list(reader)


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run_stats():
    """运行统计脚本，返回 (是否成功, 输出)。"""
    try:
        result = subprocess.run(
            [sys.executable, str(STATS_SCRIPT)], cwd=ROOT, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=300,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    except subprocess.TimeoutExpired:
        return False, "统计脚本运行超时"
    output = (result.stdout + result.stderr).strip()
    return result.returncode == 0, output[-3000:]


def _int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def clean_draft(data):
    """把网页提交的核对结果整理成统一类型。"""
    players = []
    for item in data.get("players") or []:
        try:
            score = f'{float(str(item.get("score", "")).strip()):.1f}'
        except ValueError:
            score = ""
        players.append({
            "side": item.get("side"), "slot": _int(item.get("slot")),
            "name": str(item.get("name", "")).strip(), "score": score,
            "kills": _int(item.get("kills")), "deaths": _int(item.get("deaths")),
            "assists": _int(item.get("assists")), "mvp": bool(item.get("mvp")),
        })
    return {
        "date": str(data.get("date", "")).strip(), "time": str(data.get("time", "")).strip(),
        "duration": str(data.get("duration", "")).strip(), "result": str(data.get("result", "")).strip(),
        "left_kills": _int(data.get("left_kills")), "right_kills": _int(data.get("right_kills")),
        "players": players, "notes": str(data.get("notes", "") or ""),
    }


def known_names():
    """历史昵称，按出场次数从多到少排列。"""
    _, details = read_csv(DETAIL_CSV)
    return [name for name, _ in Counter(row["昵称"] for row in details).most_common()]


def hero_names():
    """读取本地维护的王者荣耀英雄名称集合。"""
    try:
        data = json.loads(HERO_NAMES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    names = data.get("heroes", []) if isinstance(data, dict) else []
    if not isinstance(names, list):
        return set()
    return {str(name).strip() for name in names if str(name).strip()}


def name_key(name):
    return re.sub(r"[\W_]+", "", name.lower())


def resolve_file(relative):
    path = (ROOT / relative).resolve()
    if SCREENSHOT_DIR.resolve() not in path.parents or not path.is_file():
        raise ValueError("截图文件不存在")
    return path


def target_path(draft, source):
    stem = f'战绩截图_{draft["date"]}_{draft["time"].replace(":", "-")}'
    return SCREENSHOT_DIR / draft["date"] / f"{stem}{source.suffix.lower()}"


def check(draft, relative):
    """返回 (errors, warnings)。errors 不为空时不能登记。"""
    errors, warnings = [], []
    try:
        Date.fromisoformat(draft.get("date", ""))
    except ValueError:
        errors.append("比赛日期格式应为 YYYY-MM-DD")
    if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", draft.get("time", "")):
        errors.append("开局时间格式应为 HH:MM")
    if not re.match(r"^\d{1,3}:[0-5]\d$", draft.get("duration", "")):
        errors.append("对局时长格式应为 MM:SS")
    if draft.get("result") not in ("胜利", "失败"):
        errors.append("顶部结果只能是“胜利”或“失败”")

    players = draft.get("players") or []
    names = known_names()
    known = set(names)
    heroes = hero_names()
    by_key = {}
    for name in names:
        by_key.setdefault(name_key(name), name)

    for side in ("左", "右"):
        team = [p for p in players if p.get("side") == side]
        if len(team) != 5:
            errors.append(f"{side}队应为 5 人，当前 {len(team)} 人")
            continue
        if sorted(p.get("slot") or 0 for p in team) != [1, 2, 3, 4, 5]:
            errors.append(f"{side}队位置编号应为 1 到 5")
        team_kills = draft.get("left_kills" if side == "左" else "right_kills")
        if not isinstance(team_kills, int) or team_kills < 0:
            errors.append(f"{side}队顶部击杀数缺失或无效")
        for p in team:
            label = f'{side}{p.get("slot")}'
            if not p.get("name"):
                errors.append(f"{label} 昵称为空")
            try:
                if float(p.get("score", "")) < 0:
                    raise ValueError
            except ValueError:
                errors.append(f"{label} 评分无效")
            for key, text in (("kills", "杀敌"), ("deaths", "死亡"), ("assists", "助攻")):
                if not isinstance(p.get(key), int) or p[key] < 0:
                    errors.append(f"{label} {text}应为非负整数")
        kills = [p["kills"] for p in team if isinstance(p.get("kills"), int)]
        if isinstance(team_kills, int) and len(kills) == 5 and sum(kills) != team_kills:
            errors.append(f"{side}队杀敌之和 {sum(kills)} 与顶部击杀数 {team_kills} 不一致")

    all_names = [p.get("name") for p in players if p.get("name")]
    for name, count in Counter(all_names).items():
        if count > 1:
            errors.append(f"昵称“{name}”在同一场出现了 {count} 次")
    if all_names.count(FIRST_PERSON) != 1:
        errors.append(f"没有找到第一视角玩家 {FIRST_PERSON}，无法判定胜负")
    mvps = sum(bool(p.get("mvp")) for p in players)
    if mvps > 2:
        errors.append(f"MVP 标记有 {mvps} 个，每场最多 2 个")
    elif mvps == 0:
        warnings.append("没有勾选任何 MVP，请确认截图中确实没有 MVP 标记")

    for name in all_names:
        if name in heroes:
            warnings.append(f'昵称“{name}”与英雄名称重合，请回看原图确认是否误识别为英雄名')
        if name in known:
            continue
        guess = by_key.get(name_key(name))
        similar = difflib.get_close_matches(name, names, n=1, cutoff=0.6)
        if guess:
            warnings.append(f"“{name}”可能是已知昵称“{guess}”（仅符号不同），请确认是否改用已知写法")
        elif similar:
            warnings.append(f"“{name}”是新昵称，与已知昵称“{similar[0]}”相似，请对照原图确认是否为同一人")
        else:
            warnings.append(f"“{name}”是新昵称，请对照原图确认")

    if not errors:
        _, matches = read_csv(MATCH_CSV)
        if any(m["日期"] == draft["date"] and m["时间"] == draft["time"] for m in matches):
            errors.append(f'{draft["date"]} {draft["time"]} 已有登记对局，可能是重复截图')
        try:
            source = resolve_file(relative)
            target = target_path(draft, source)
            if target.exists() and target != source:
                errors.append(f"目标文件 {target.relative_to(ROOT).as_posix()} 已存在")
            elif source.parent.name != draft["date"]:
                warnings.append(f'截图日期与上传时选择的日期不同，将移动到 战绩截图/{draft["date"]}/')
        except ValueError as error:
            errors.append(str(error))
    return errors, warnings


def register(draft, relative):
    """登记一场对局并重算统计。失败时恢复 CSV 与截图位置。返回 (目标路径, 统计输出)。"""
    errors, _ = check(draft, relative)
    if errors:
        raise ValueError("；".join(errors))
    source = resolve_file(relative)
    target = target_path(draft, source)
    match_fields, matches = read_csv(MATCH_CSV)
    detail_fields, details = read_csv(DETAIL_CSV)
    backup = (MATCH_CSV.read_bytes(), DETAIL_CSV.read_bytes())

    players = {(p["side"], int(p["slot"])): p for p in draft["players"]}
    me = next(p for p in draft["players"] if p["name"] == FIRST_PERSON)
    winner = me["side"] if draft["result"] == "胜利" else ("右" if me["side"] == "左" else "左")
    match_id = str(max(int(m["图片编号"]) for m in matches) + 1)
    relative_target = target.relative_to(ROOT).as_posix()

    match = {field: "" for field in match_fields}
    match.update({
        "图片编号": match_id, "日期": draft["date"], "时间": draft["time"], "时长": draft["duration"],
        "胜方": winner, "第一视角": FIRST_PERSON, "顶部结果": draft["result"], "视角所在阵营": me["side"],
        "左方总杀敌": str(draft["left_kills"]), "右方总杀敌": str(draft["right_kills"]),
        "原始截图": relative_target, "英雄识别状态": HERO_STATUS,
    })
    new_details = []
    for side in ("左", "右"):
        for slot in range(1, 6):
            p = players[(side, slot)]
            match[f"{side}{slot}"] = f'{p["name"]}|{p["score"]}' + ("|M" if p["mvp"] else "")
            match[f"{side}{slot}杀敌/死亡/助攻"] = f'{p["kills"]}/{p["deaths"]}/{p["assists"]}'
            row = {field: "" for field in detail_fields}
            row.update({
                "图片编号": match_id, "日期": draft["date"], "时间": draft["time"], "阵营": side,
                "昵称": p["name"], "评分": p["score"], "胜利": "1" if side == winner else "0",
                "MVP": "1" if p["mvp"] else "0", "杀敌": str(p["kills"]), "死亡": str(p["deaths"]),
                "助攻": str(p["assists"]), "原始截图": relative_target, "英雄识别状态": HERO_STATUS,
            })
            new_details.append(row)

    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
    try:
        write_csv(MATCH_CSV, match_fields, matches + [match])
        write_csv(DETAIL_CSV, detail_fields, details + new_details)
        ok, output = run_stats()
        if not ok:
            raise RuntimeError(output or "统计脚本校验未通过")
    except Exception:
        MATCH_CSV.write_bytes(backup[0])
        DETAIL_CSV.write_bytes(backup[1])
        target.rename(source)
        if target.parent != source.parent and not any(target.parent.iterdir()):
            target.parent.rmdir()
        run_stats()
        raise
    old_folder = source.parent
    if old_folder != target.parent and not any(old_folder.iterdir()):
        old_folder.rmdir()
    return relative_target, output
