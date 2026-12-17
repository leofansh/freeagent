# -*- coding: utf-8 -*-
"""评测失败语料回流（V1.501）。

评测跑出 FAIL 之后，那句话不该只留在当次终端输出里 —— 下次改完代码没人记得
回去那句。这里把失败用例追加进 ``tools/eval_failures.jsonl``（一行一条，
按「来源 + 用例名 + 原话」去重，重复失败不再刷一条），失败语料因此有账可查、
有文件可 diff。

只记失败、**不动原语料**：固定语料（``eval_secretary_replay.CASES`` /
``eval_injection.CASES``）是尺子，失败语料是账 —— 混在一起，改一次尺子就
等于销毁证据。``load()`` 读回来供人工复核后再决定是否补进固定语料。
"""
from __future__ import annotations

import json
from pathlib import Path

FAILURES_PATH = Path(__file__).resolve().parent / "eval_failures.jsonl"


def _load_raw(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        # 账本坏了要报错，不许悄悄跳过 —— 否则「回流」是假的。
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name} 第 {i} 行不是合法 JSON：{exc}") from exc
    return rows


def _key(row: dict) -> tuple:
    return (
        str(row.get("kind", "")),
        str(row.get("path", "")),
        str(row.get("name", "")),
        str(row.get("say", row.get("payload", ""))),
    )


def record(rows: list[dict], path: Path | None = None) -> int:
    """把新失败追加进账本，返回**新增**条数。同一条重复失败不重复记。"""
    target = path or FAILURES_PATH
    existing = _load_raw(target)
    seen = {_key(r) for r in existing}
    added: list[dict] = []
    for row in rows:
        k = _key(row)
        if k in seen:
            continue
        seen.add(k)
        added.append(row)
    if not added:
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8", newline="\n") as fp:
        for row in added:
            fp.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    return len(added)


def load(path: Path | None = None) -> list[dict]:
    return _load_raw(path or FAILURES_PATH)