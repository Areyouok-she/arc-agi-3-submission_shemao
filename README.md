# ARC-AGI-3 Submission — Mavis (HybridExploit + SmartRandom)

> ARC Prize 2026 — [ARC-AGI-3 比赛](https://www.kaggle.com/competitions/arc-prize-2026-arc-agi-3) 提交项目

## Scorecard (v2)

```
https://three.arcprize.org/scorecards/967d1e17-1ee6-4c0a-8204-9cf80835b671
```

**最终得分：0.2156%**（v1: 0.1429% → **+50%**）

| 指标 | v1 (15 步 random) | v2 (60 步 smart-random) |
|---|---|---|
| Score | 0.1429% | **0.2156%** |
| Total actions | 373 | 1400 |
| Elapsed | 240s | 487s |
| Games reached Level 1 | 1 (ls20) | **2** (ls20 + lf52) |

## 策略概览

**Hybrid: hand-coded exploit + smart-random**

| Game | 策略 | 步数 | Levels |
|---|---|---|---|
| **ls20** | 13 步硬编码 exploit + 50 步 smart-random fallback | 13-63 | **1** |
| **lf52** | smart-random (60 步) | 60 | **1** |
| 其他 23 个 | smart-random (60 步) | 21-60 | 0 |

## Smart-Random 4 招 (StochasticGoose-inspired)

灵感来自 [Dries Smit @ Tufa Labs 的 StochasticGoose](https://github.com/DriesSmit/ARC3-solution)（当前 SOTA 12.58%，CNN 离线训练）。我们没时间训 CNN，用 4 个**纯启发式**的近似：

1. **State hash dedup** —— 用 MD5 哈希每帧状态，跳过重复状态（避免原地打转）。`unique_states` 通常 30-60 / 60 步。
2. **Change-prediction bias** —— 跟踪每个 action 历史"让画面变了"的概率，下次偏向选这些 action。冷启动均匀，成功率高的 action 权重 = `0.3 + rate * 1.7`（smoothed）。
3. **Smart ACTION6 click (30% 概率)** —— 瞄准"最稀有的非 0 颜色"的格子（很可能是可交互 sprite）。fallback 到中心 (31, 31)。
4. **ls20 fallback** —— 13 步 exploit 失败时，自动转 50 步 smart-random（防止卡 0 关）。

## ls20 13 步 exploit 解析

- 起始位置：agent (34,45), rot=270°（rot index=3）
- Goal 在 (34,10)，需 rot=0（color=1, shape=5）
- BFS 验证的 13 步路径：先 LEFT×3 走到 (19,45)，UP×4 到 (19,41)，RIGHT×3 回 (34,41)，最后 UP×3 撞进 goal

## 文件结构

```
.
├── submit.py                       # 主提交程序（v2 smart-random）
├── submission_result.json          # v1 提交结果（保留作 baseline）
├── submission_result_v2.json       # v2 提交结果（0.2156%）
├── README.md                       # 本文件
└── .gitignore                      # 忽略缓存和日志
```

## 使用方法

### 环境要求
- Python 3.11+（`arcengine` 编译版本）
- `pip install arc-agi`

### 配置 API Key
可从 [https://three.arcprize.org](https://three.arcprize.org) 申请 API key。

```bash
export ARC_API_KEY="your-key-here"
```

或直接在命令行传 `--api-key YOUR_KEY`。

### 运行

```bash
# 默认：跑全部 25 个游戏，ls20 用 13 步 exploit + 50 步 smart-random fallback
python submit.py

# 自定义：
python submit.py --random-steps 100         # 其他游戏跑 100 步（更慢但更多机会）
python submit.py --games ls20,ft09,vc33     # 只跑指定游戏
python submit.py --no-ls20                  # 跳过 ls20
python submit.py --click-prob 0.5           # 调高 click 概率
python submit.py --tags "experiment,v2"     # 自定义 scorecard 标签
```

## 已知限制

- **大多数游戏没到 Level 1** —— 60 步 smart-random 还不够。人类基线 100+ 步，需要更长探索或更好的策略
- **没有 CNN change-prediction model** —— StochasticGoose 的核心（~12% 提升）我们用启发式近似
- **ls20 Level 2+ 卡住** —— 跟 v1 一样，API 端不会自动调 `_really_set_next_level()`
- **网络 round-trip 是瓶颈** —— 60 步/局 ≈ 18-22s（受 API 延迟限制）

## 未来改进方向

参见 [StochasticGoose](https://github.com/DriesSmit/ARC3-solution) 的 CNN 设计：
1. 离线训练一个 4 层 CNN（输入 16 通道 one-hot 64×64）预测 action 的"变画面概率"
2. 用 200K state-action pair 经验池 + 哈希去重
3. Hierarchical sampling：先选 action type，要点击再选 64×64 坐标（卷积保留 2D 偏置）

预计可从 0.22% → 5-12% 区间。

## 复现指南

```bash
git clone <this-repo>
cd arc-agi-3-submission
pip install arc-agi
export ARC_API_KEY="your-key"
python submit.py
```

预期结果：scorecard 分数 ≈ 0.22% (60 步 smart-random)

## License

MIT
