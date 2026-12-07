"""设置写端点（V1.199 从 endpoints_read 拆出）。

``endpoints_read.py`` 贴 250 行体积守卫；设置保存是**写**操作（先校验后落盘、
热替换），与只读端点本就分属两侧，拆出来既瘦身又把读写分开。

纪律（沿用原实现，一条没改）：先校验、再落盘、最后热替换，不用重启；
Key 先摘出来不写，等非秘密配置校验通过才提交到 ``llm.env``。
"""

from __future__ import annotations

from ..app import App
from . import serialize_api
from .endpoints_read import _config, settings

__all__ = ["save_settings"]


def save_settings(app: App, body: dict) -> dict:
    """改配置：先校验、再落盘、最后热替换，**不用重启**。

    顺序是有意的：校验不过就不该写文件；写完才替换，
    避免「内存里生效了但磁盘没存」的半吊子状态。

    Key 走**同一条**纪律：先摘出来但**不写**，等非秘密配置校验通过了
    才落 ``llm.env``。反过来的话，配置没过而 Key 已改，就正好造出上面
    那个要避免的半吊子状态 —— 而且 Key 那一半用户根本看不到。
    """
    from ..config import config_from_settings, save_config
    from .llm_settings import split_key_fields

    base = _config(app)
    settings_body, pending_key = split_key_fields(body, base)
    new_config = config_from_settings(settings_body, base=base)   # 先校验
    if pending_key is not None:
        pending_key.commit()                                    # 过了才写
    save_config(new_config)
    app.apply_config(new_config)
    return settings(app)
