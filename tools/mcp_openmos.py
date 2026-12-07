"""OpenCode 用的 OpenMOS MCP 入口（stdio）。

## 为什么需要一个壳

opencode 起 MCP 子进程时，环境里没有 `OPENMOS_TOKEN`。三个选择：

1. 把令牌写进 `opencode.jsonc` —— **不行**：那就是把密钥放进配置文件，
   这个文件的归宿是「被复制、被同步、被发给别人」。本仓纪律：密钥只进 `.env`。
2. 让用户先去系统环境变量里设一次 —— 能把事办成，但换机器/重装就忘，
   症状是「工具一个都没有」，而人不会想到是环境变量。
3. 一个二十行的壳，从 OpenMOS 的 `backend/.env` 现读。**选这个。**

## 它做什么

- 把 `src/` 插进 `sys.path`（用这个脚本的绝对路径算，不依赖 cwd）；
- 从 `.env` 取 `OPENMOS_INTERNAL_TOKEN` 交给 `OPENMOS_TOKEN`（已设则不覆盖）;
- 其余两个键给默认值：`OPENMOS_BASE_URL=http://127.0.0.1:5000`、
  `OPENMOS_PRINCIPAL=mos:49`；
- 然后原样调 `freeagent.services.openmos_mcp.main()`。

## 用法（opencode.jsonc）

    "mcp": {
      "openmos": {
        "type": "local",
        "command": ["<python.exe>", "D:\\PycharmProjects\\freeagent\\tools\\mcp_openmos.py"],
        "enabled": true
      }
    }

换机器时改这里的两处：`OPENMOS_HOME`（找 .env）与 principal（找谁）。
两者都可用同名环境变量覆盖，不必改代码。
"""

from __future__ import annotations

import os
import pathlib
import sys


def _load_env_file(path: pathlib.Path) -> dict[str, str]:
    """极简 .env 读取：只认 KEY=VALUE，忽略注释与空行。

    不引入 python-dotenv —— 这个壳必须能在**任何**装了 Python 的机器上跑，
    多一个第三方依赖就多一种「opencode 里起不来」的理由。
    """
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, value = line.partition('=')
        values[key.strip()] = value.strip()
    return values


def main() -> int:
    repo = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo / 'src'))

    openmos_home = pathlib.Path(
        os.environ.get('OPENMOS_HOME', r'D:\PycharmProjects\openmos')
    )
    env_file = openmos_home / 'backend' / '.env'
    values = _load_env_file(env_file)

    token = os.environ.get('OPENMOS_TOKEN') or values.get('OPENMOS_INTERNAL_TOKEN', '')
    if not token:
        # 起不来就明说、退出码非 0：静默起一个查不了数的服务，
        # 会让「没配好」表现成「工具一个都没有」。
        sys.stderr.write(f'[mcp-openmos] 找不到内部令牌：{env_file} 里没有 OPENMOS_INTERNAL_TOKEN\n')
        return 2

    os.environ['OPENMOS_TOKEN'] = token
    os.environ.setdefault('OPENMOS_BASE_URL', 'http://127.0.0.1:5000')
    os.environ.setdefault('OPENMOS_PRINCIPAL', 'mos:49')
    os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

    from freeagent.services.openmos_mcp import main as serve_main

    return serve_main()


if __name__ == '__main__':
    raise SystemExit(main())
