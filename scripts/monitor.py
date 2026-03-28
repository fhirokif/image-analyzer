#!/usr/bin/env python3
"""
Monitor - master_status.json を読み込み、指定日の全プロジェクト状況を一覧表示
アラート案件を最上部に赤で強調、進捗バー付き

Usage:
  python scripts/monitor.py            # 今日の日付に該当する日を表示
  python scripts/monitor.py --day 20   # 20日を表示
  python scripts/monitor.py --all      # 全日表示
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path


# ── ANSI カラー ──────────────────────────────────────
RED = "\033[31m"
YELLOW = "\033[33m"
GREEN = "\033[32m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"
BG_RED = "\033[41m"

BAR_LEN = 10
FILLED = "█"
EMPTY = "░"


def color_for_rate(rate: float) -> str:
    if rate < 70:
        return RED
    if rate < 85:
        return YELLOW
    return GREEN


def progress_bar(rate: float) -> str:
    filled = round(rate / 100 * BAR_LEN)
    empty = BAR_LEN - filled
    c = color_for_rate(rate)
    return f"{c}{FILLED * filled}{DIM}{EMPTY * empty}{RESET}"


def badge(stats: dict) -> str:
    rate = stats["availability_rate"]
    if stats["alert"]:
        return f"{RED}{BOLD} ALERT{RESET}"
    if rate < 85:
        return f"{YELLOW} NOTE{RESET}"
    return f"{GREEN} OK{RESET}"


def print_header(title: str):
    w = 58
    print()
    print(f"{BOLD}{'─' * w}{RESET}")
    print(f"{BOLD}  {title}{RESET}")
    print(f"{BOLD}{'─' * w}{RESET}")


def print_project_line(project: str, stats: dict):
    rate = stats["availability_rate"]
    avail = stats["available_slots"]
    total = stats["total_slots"]
    bar = progress_bar(rate)
    bdg = badge(stats)
    c = color_for_rate(rate)

    print(f"  {c}{BOLD}{project:<16}{RESET} {bar} {c}{rate:5.1f}%{RESET}"
          f"  ({avail}/{total}){bdg}")


def find_day_entries(projects: dict, day_num: int):
    """各プロジェクトから day_num に該当する日のデータを抽出"""
    entries = []  # (project_name, day_key, stats)

    for proj_name, proj_data in projects.items():
        for day_key, stats in proj_data.get("days", {}).items():
            # day_key = "金/20" → day = 20
            parts = day_key.split("/")
            if len(parts) == 2 and parts[1].isdigit():
                if int(parts[1]) == day_num:
                    entries.append((proj_name, day_key, stats))
    return entries


def show_day(projects: dict, day_num: int, label: str = ""):
    entries = find_day_entries(projects, day_num)

    if not entries:
        print(f"\n  {DIM}日付 {day_num}日 のデータが見つかりません{RESET}")
        return

    # アラート順 (alert=True 最上位) → 空き率の昇順
    entries.sort(key=lambda e: (not e[2]["alert"], e[2]["availability_rate"]))

    day_label = label or entries[0][1]
    alert_count = sum(1 for _, _, s in entries if s["alert"])

    print_header(f"📅 {day_label}  ({len(entries)} プロジェクト"
                 f"{f' / {RED}{BOLD}{alert_count} ALERT{RESET}' if alert_count else ''})")

    printed_separator = False
    for proj_name, _, stats in entries:
        if not stats["alert"] and not printed_separator and alert_count > 0:
            print(f"  {DIM}{'· ' * 29}{RESET}")
            printed_separator = True
        print_project_line(proj_name, stats)


def show_all_days(projects: dict):
    """全日を時系列で表示"""
    # 全日キーを収集
    all_days = {}
    for proj_data in projects.values():
        for day_key in proj_data.get("days", {}):
            parts = day_key.split("/")
            if len(parts) == 2 and parts[1].isdigit():
                all_days[int(parts[1])] = day_key

    for day_num in sorted(all_days):
        show_day(projects, day_num, all_days[day_num])

    # 全体サマリー
    print_header("📊 全体サマリー")
    for proj_name, proj_data in projects.items():
        ov = proj_data["overall"]
        rate = ov["availability_rate"]
        bar = progress_bar(rate)
        c = color_for_rate(rate)
        alerts = ov["alert_days"]

        print(f"  {c}{BOLD}{proj_name:<16}{RESET} {bar} {c}{rate:5.1f}%{RESET}"
              f"  ({ov['available_slots']}/{ov['total_slots']})")
        if alerts:
            print(f"  {RED}  └ アラート日: {', '.join(alerts)}{RESET}")

    print()


def main():
    parser = argparse.ArgumentParser(description="予約状況モニター")
    parser.add_argument("--day", type=int, help="表示する日（例: 20）")
    parser.add_argument("--all", action="store_true", help="全日表示")
    args = parser.parse_args()

    data_dir = Path(__file__).parent.parent / "data"
    status_file = data_dir / "master_status.json"

    if not status_file.exists():
        print(f"{RED}master_status.json が見つかりません。先に aggregator.py を実行してください。{RESET}")
        sys.exit(1)

    with open(status_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    projects = data.get("projects", {})
    threshold = data.get("alert_threshold_pct", 70.0)

    print(f"\n  {DIM}生成日時: {data.get('generated_at', '?')}  "
          f"アラート閾値: {threshold}%{RESET}")

    if not projects:
        print(f"  {DIM}プロジェクトデータがありません{RESET}")
        return

    if args.all:
        show_all_days(projects)
    else:
        day_num = args.day if args.day else date.today().day
        show_day(projects, day_num)
        print()


if __name__ == "__main__":
    main()
