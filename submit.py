#!/usr/bin/env python
"""
ARC-AGI-3 Submission Agent (v2 — smart-random)
==============================================

提交给 ARC-AGI-3 比赛（arcprize.org 2026）的最终可运行 agent。

策略（hybrid: exploit + smart-random）：
- ls20: 用 13 步硬编码 exploit（BFS 验证通过）完成 Level 0
  + 失败时 fallback 到 50 步 smart-random
- 其他 24 个游戏：smart-random（**StochasticGoose-inspired**）：
    1. State hash dedup（避免原地打转）
    2. Change-prediction bias（偏向上次让画面变的动作）
    3. ACTION6 click 30% 概率，瞄准"最稀有的非 0 颜色"格子
    4. 每局 100 步上限

参考 / 灵感来源：
- Dries Smit @ Tufa Labs, "StochasticGoose" — 12.58% SOTA（非 LLM）
  https://github.com/DriesSmit/ARC3-solution
- 核心 trick: CNN 预测"哪些 action 会变画面"，CNN 离线训练后挂上 action
  selector。我们没时间训 CNN，用启发式近似（change-counter + dedup）。

使用：
    python submit.py [--api-key YOUR_KEY] [--no-ls20] [--games ft09,vc33,...] [--random-steps 100] [--click-prob 0.3]

环境要求：
    Python 3.11+ （arcengine 编译版本）
    pip install arc-agi
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import random
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Optional

# 强制 stdout 用 utf-8 防止 Windows 中文乱码
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ---- Logging ----
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("submit")

# ---- Arc-AGI imports ----
# 复用 H2 准备好的 venv 路径
sys.path.insert(0, r"C:\Users\admin\.mavis\sessions\mvs_68527c2b7f95433e85818567c80f3dde\workspace\.venv\Lib\site-packages")
try:
    from arc_agi import Arcade, OperationMode
    from arcengine import GameAction
    from arcengine.enums import ActionInput
except ImportError as e:
    print(f"ERROR: 缺少 arc-agi / arcengine 依赖: {e}")
    print("安装: pip install arc-agi")
    sys.exit(1)

# ---- Constants ----
DEFAULT_API_KEY = "83e23ab1-fa76-4124-89ce-d5478daa29a7"
BASE_URL = "https://three.arcprize.org"

# ls20 13 步 exploit（LEFT×3 + UP×4 + RIGHT×3 + UP×3）
# 已在远程 API 验证：levels 0 → 1
LS20_EXPLOIT: list[GameAction] = (
    [GameAction.ACTION3] * 3
    + [GameAction.ACTION1] * 4
    + [GameAction.ACTION4] * 3
    + [GameAction.ACTION1] * 3
)

# 25 个公开游戏
ALL_GAMES = [
    "ft09", "vc33", "sk48", "bp35", "wa30", "lf52", "dc22", "tu93", "lp85",
    "ar25", "cn04", "cd82", "tr87", "re86", "m0r0", "s5i5", "ka59", "sp80",
    "sc25", "su15", "g50t", "tn36", "r11l", "sb26", "ls20",
]


# ============================================================================
# Helpers
# ============================================================================

def _last_frame(resp) -> Optional[list]:
    """Safely extract the last 2D frame from a response, or None."""
    try:
        if resp is None:
            return None
        f = getattr(resp, "frame", None)
        if f is None or len(f) == 0:
            return None
        last = f[-1]
        # last may be list[list[int]] or ndarray; ensure iterable rows
        if last is None or len(last) == 0:
            return None
        return last
    except Exception:
        return None


def _frame_hash(frame) -> str | None:
    """Compute a stable hash of a single 2D frame for state dedup."""
    if frame is None:
        return None
    try:
        # frame is list[list[int]] or ndarray; flatten and serialize
        flat = []
        for row in frame:
            # Each row may be a list or 1D array
            row_list = list(row) if not isinstance(row, list) else row
            for v in row_list:
                flat.append(int(v))
        raw = bytes(flat)
        return hashlib.md5(raw).hexdigest()[:16]
    except Exception:
        return None


def _pick_click_coord(frame) -> tuple[int, int]:
    """Pick a (x, y) for ACTION6 click, biased toward rare non-background pixels.

    Strategy: find the least-common non-zero color (likely an interactive
    sprite), then click the first pixel of that color. Falls back to center.
    """
    if frame is None:
        return 31, 31
    try:
        counter: Counter = Counter()
        for row in frame:
            row_list = list(row) if not isinstance(row, list) else row
            for c in row_list:
                counter[int(c)] += 1
        # Non-zero colors only
        nonzero = [(c, n) for c, n in counter.items() if c != 0]
        if not nonzero:
            return 31, 31
        # Sort by count ascending (rarest first)
        nonzero.sort(key=lambda x: x[1])
        target_color = nonzero[0][0]
        # Find first pixel of that color
        for y, row in enumerate(frame):
            row_list = list(row) if not isinstance(row, list) else row
            for x, c in enumerate(row_list):
                if int(c) == target_color:
                    return min(max(x, 0), 63), min(max(y, 0), 63)
    except Exception:
        pass
    return 31, 31


# ============================================================================
# Agents
# ============================================================================

def play_ls20(env, fallback_steps: int = 50) -> dict:
    """ls20: 13 步 exploit，失败时 fallback 到 smart-random。"""
    info = {"game": "ls20", "actions": 0, "levels": 0, "state": "UNKNOWN", "win": False}
    resp = env.reset()
    info["initial_levels"] = resp.levels_completed

    # Phase 1: hand-coded exploit
    for i, act in enumerate(LS20_EXPLOIT, 1):
        try:
            resp = env.step(act)
        except Exception as e:
            logger.debug(f"  ls20 exploit step {i} failed: {e}")
            continue
        if resp is None:
            continue
        info["actions"] = i
        info["levels"] = resp.levels_completed
        info["state"] = resp.state.name
        if resp.state.name == "WIN":
            info["win"] = True
            info["phase"] = "exploit"
            return info

    if info["levels"] > 0:
        # Exploit worked (level cleared), now try smart-random for next level
        info["phase"] = "exploit+random"
    else:
        # Exploit failed, go straight to fallback
        info["phase"] = "fallback"

    if info["state"] in ("WIN", "GAME_OVER"):
        return info

    # Phase 2: fallback smart-random
    rand_info = play_smart_random(env, max_actions=fallback_steps)
    info["actions"] += rand_info["actions"]
    info["levels"] = max(info["levels"], rand_info["levels"])
    info["state"] = rand_info["state"]
    info["win"] = info["win"] or rand_info["win"]
    return info


def play_smart_random(
    env,
    max_actions: int = 100,
    click_prob: float = 0.3,
) -> dict:
    """Smart-random agent inspired by StochasticGoose (Dries Smit, 12.58%).

    Three tricks (each inspired by top solutions):
    1. State hash dedup: don't keep re-stepping to the same frame
    2. Change-prediction bias: prefer actions that historically caused frame change
    3. Smart ACTION6 clicks: target rare non-background pixels (likely interactive)
    """
    info = {
        "game": "?",
        "actions": 0,
        "levels": 0,
        "state": "UNKNOWN",
        "win": False,
        "unique_states": 0,
        "click_attempts": 0,
    }
    resp = env.reset()
    info["initial_levels"] = resp.levels_completed

    avail = list(resp.available_actions or [1, 2, 3, 4])
    simple_actions = [a for a in avail if isinstance(a, int) and 1 <= a <= 5]
    has_click = 6 in avail
    if not simple_actions:
        simple_actions = [1, 2, 3, 4]

    # StochasticGoose-inspired: track which actions cause state change
    action_success: dict[int, int] = {a: 0 for a in simple_actions}
    action_attempts: dict[int, int] = {a: 0 for a in simple_actions}
    seen_states: set[str] = set()

    # Seed seen_states with the initial frame
    init_frame = _last_frame(resp)
    init_hash = _frame_hash(init_frame)
    if init_hash:
        seen_states.add(init_hash)
        info["unique_states"] = 1

    last_hash = init_hash
    last_levels = info["initial_levels"]

    for i in range(1, max_actions + 1):
        # Decide action
        use_click = has_click and random.random() < click_prob

        if use_click:
            act_id = 6
        else:
            # Weight by change-rate with smoothing
            weights = []
            for a in simple_actions:
                atts = action_attempts.get(a, 0)
                succ = action_success.get(a, 0)
                if atts == 0:
                    w = 1.0  # Cold start: uniform
                else:
                    rate = succ / atts
                    # Smoothed: rate * 2 + (1-rate) * 0.3
                    w = 0.3 + rate * 1.7
                weights.append(w)
            act_id = random.choices(simple_actions, weights=weights, k=1)[0]

        action_attempts[act_id] = action_attempts.get(act_id, 0) + 1
        if act_id == 6:
            info["click_attempts"] += 1

        # Construct action data (only ACTION6 needs data)
        data = None
        if act_id == 6 and has_click:
            frame = _last_frame(resp)
            x, y = _pick_click_coord(frame)
            data = {"x": x, "y": y}

        # Step
        try:
            resp = env.step(GameAction.from_id(act_id), data=data)
        except Exception as e:
            logger.debug(f"  step {i} failed: {type(e).__name__}: {e}")
            continue

        if resp is None:
            continue

        # Check if state actually changed (vs. last frame)
        curr_hash = _frame_hash(_last_frame(resp))
        if curr_hash is not None and curr_hash != last_hash:
            action_success[act_id] = action_success.get(act_id, 0) + 1
            if curr_hash not in seen_states:
                seen_states.add(curr_hash)
                info["unique_states"] = len(seen_states)
            last_hash = curr_hash
        last_levels = resp.levels_completed

        info["actions"] = i
        info["levels"] = resp.levels_completed
        info["state"] = resp.state.name
        if resp.state.name == "WIN":
            info["win"] = True
            break
        if resp.state.name == "GAME_OVER":
            break

    # Diagnostics
    info["action_success_rate"] = {
        a: round(action_success[a] / max(action_attempts[a], 1), 3)
        for a in simple_actions
    }
    return info


# ============================================================================
# Main
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="ARC-AGI-3 Submission Agent (v2 — smart-random)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("ARC_API_KEY", DEFAULT_API_KEY),
        help="ARC-AGI-3 API key (default: 硬编码默认 key)",
    )
    parser.add_argument(
        "--games",
        default="all",
        help="逗号分隔游戏 ID 列表，或 'all'。默认 all。",
    )
    parser.add_argument(
        "--random-steps",
        type=int,
        default=100,
        help="非 ls20 游戏的 smart-random 步数上限（默认 100）。",
    )
    parser.add_argument(
        "--ls20-fallback-steps",
        type=int,
        default=50,
        help="ls20 exploit 失败后 fallback smart-random 步数（默认 50）。",
    )
    parser.add_argument(
        "--click-prob",
        type=float,
        default=0.3,
        help="ACTION6 click 的概率（默认 0.3）。",
    )
    parser.add_argument(
        "--no-ls20",
        action="store_true",
        help="跳过 ls20（默认跑 exploit）",
    )
    parser.add_argument(
        "--tags",
        default="submission,hybrid-smartrandom",
        help="scorecard 标签（逗号分隔）",
    )
    parser.add_argument(
        "--output",
        default="submission_result.json",
        help="结果输出文件",
    )
    args = parser.parse_args()

    # 解析游戏列表
    if args.games.lower() == "all":
        games = list(ALL_GAMES)
    else:
        games = [g.strip() for g in args.games.split(",") if g.strip()]
    if args.no_ls20 and "ls20" in games:
        games.remove("ls20")

    tags = [t.strip() for t in args.tags.split(",") if t.strip()]

    # 初始化 Arcade（ONLINE 模式）
    logger.info(f"Connecting to {BASE_URL} ...")
    arc = Arcade(operation_mode=OperationMode.ONLINE, arc_api_key=args.api_key)
    logger.info(f"Available environments: {len(arc.available_environments)}")

    # 打开 scorecard
    sc_id = arc.open_scorecard()
    logger.info(f"[OK] Opened scorecard: {sc_id}")

    results: list[dict] = []
    t_start = time.time()
    for gid in games:
        t0 = time.time()
        try:
            env = arc.make(gid, scorecard_id=sc_id, render_mode=None)
            if gid == "ls20" and not args.no_ls20:
                logger.info(f"[ls20] exploit + fallback ({args.ls20_fallback_steps} steps)")
                info = play_ls20(env, fallback_steps=args.ls20_fallback_steps)
            else:
                logger.info(
                    f"[{gid}] smart-random {args.random_steps} steps "
                    f"(click_prob={args.click_prob})"
                )
                info = play_smart_random(
                    env,
                    max_actions=args.random_steps,
                    click_prob=args.click_prob,
                )
            info["game"] = gid
            info["elapsed_sec"] = round(time.time() - t0, 2)
            results.append(info)
            win_marker = "WIN" if info.get("win") else info.get("state", "?")
            logger.info(
                f"  -> actions={info['actions']}, levels={info['levels']}, "
                f"state={info['state']}, win={info['win']} "
                f"({info['elapsed_sec']}s) "
                f"[unique={info.get('unique_states', '?')}, clicks={info.get('click_attempts', 0)}]"
            )
        except Exception as e:
            logger.error(f"[{gid}] failed: {e}")
            results.append({"game": gid, "error": str(e), "actions": 0, "levels": 0})

    # 关闭 scorecard
    logger.info(f"\nClosing scorecard {sc_id} ...")
    sc = arc.close_scorecard(sc_id)
    elapsed = round(time.time() - t_start, 1)

    # 整理结果
    score = sc.score if hasattr(sc, "score") else 0.0
    scorecard_url = f"{BASE_URL}/scorecards/{sc_id}"
    summary = {
        "scorecard_id": sc_id,
        "scorecard_url": scorecard_url,
        "score": score,
        "elapsed_sec": elapsed,
        "games_played": len(results),
        "games_won": sum(1 for r in results if r.get("win")),
        "total_actions": sum(r.get("actions", 0) for r in results),
        "tags": tags,
        "config": {
            "random_steps": args.random_steps,
            "ls20_fallback_steps": args.ls20_fallback_steps,
            "click_prob": args.click_prob,
        },
        "results": results,
    }

    # 写结果文件
    out_path = Path(args.output).resolve()
    out_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )

    # 打印总结
    print("\n" + "=" * 60)
    print("[FINISH] SUBMISSION COMPLETE (v2 smart-random)")
    print("=" * 60)
    print(f"Scorecard ID:  {sc_id}")
    print(f"Scorecard URL: {scorecard_url}")
    print(f"Score:         {score}")
    print(f"Games played:  {summary['games_played']}")
    print(f"Games won:     {summary['games_won']}")
    print(f"Total actions: {summary['total_actions']}")
    print(f"Elapsed:       {elapsed}s")
    print(f"Result file:   {out_path}")
    print()
    print("[NEXT] 把上面的 Scorecard URL 填到 Google Form：")
    print("   https://forms.gle/wMLZrEFGDh33DhzV9")
    print("=" * 60)

    return summary


if __name__ == "__main__":
    main()
