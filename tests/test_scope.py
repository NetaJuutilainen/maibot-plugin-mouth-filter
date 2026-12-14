"""分群白名单 / 黑名单 / 私聊开关单测。"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

PLUGIN_DIR = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("mouth_filter_plugin_test", PLUGIN_DIR / "plugin.py")
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
sys.modules["mouth_filter_plugin_test"] = mod
spec.loader.exec_module(mod)


class DummyLogger:
    def debug(self, *a, **k): pass
    def info(self, *a, **k): pass
    def warning(self, *a, **k): pass


async def main() -> None:
    # 1. 默认配置向后兼容（空白名单 + 空黑名单 + 私聊开启）
    default_cfg = mod.MouthFilterConfig()
    assert default_cfg.filter.whitelist_groups == []
    assert default_cfg.filter.blacklist_groups == []
    assert default_cfg.filter.enable_private is True

    plugin = mod.MouthFilterPlugin()
    plugin._plugin_config_instance = default_cfg

    async def fake_get_all_streams():
        return [
            {"stream_id": "cold_allow_stream", "group_id": "10001", "is_group_session": True},
            {"stream_id": "cold_other_stream", "group_id": "10002", "is_group_session": True},
            {"stream_id": "cold_priv_stream", "group_id": "", "is_group_session": False},
        ]

    plugin._ctx = SimpleNamespace(
        logger=DummyLogger(),
        chat=SimpleNamespace(get_all_streams=fake_get_all_streams),
    )

    # 默认配置下群聊、私聊、未知会话均保持原有过滤行为
    res_def = await plugin.hook_before_post_process(response="你个傻逼", session_id="unknown_sid")
    assert res_def and "傻逼" not in res_def["modified_kwargs"]["response"]
    print("[OK] 1. 默认配置完全向后兼容")

    # 2. 启用分群白名单（仅 10001）+ 关闭私聊
    scoped_cfg = mod.MouthFilterConfig.model_validate({
        "filter": {
            "whitelist_groups": ["10001"],
            "blacklist_groups": [],
            "enable_private": False,
        }
    })
    plugin._plugin_config_instance = scoped_cfg

    await plugin.hook_track_session({
        "session_id": "sid_10001",
        "message_info": {"group_info": {"group_id": "10001"}, "additional_config": {}},
    })
    res_allow = await plugin.hook_before_post_process(response="你个傻逼", session_id="sid_10001")
    assert res_allow and res_allow["action"] == "continue"
    assert "傻逼" not in res_allow["modified_kwargs"]["response"]
    print("[OK] 2. 白名单群 10001 正常触发打码")

    for gid in ("10002", "10003"):
        sid = f"sid_{gid}"
        await plugin.hook_track_session({
            "session_id": sid,
            "message_info": {"group_info": {"group_id": gid}, "additional_config": {}},
        })
        res_other = await plugin.hook_before_post_process(response="你个傻逼", session_id=sid)
        assert res_other is None, f"群 {gid} 应放行，实际返回 {res_other}"
    print("[OK] 3. 非白名单群 (10002, 10003) 直接放行")

    await plugin.hook_track_session({
        "session_id": "sid_priv",
        "message_info": {"user_info": {"user_id": "20001"}, "additional_config": {}},
    })
    assert await plugin.hook_before_post_process(response="你个傻逼", session_id="sid_priv") is None
    print("[OK] 4. 私聊 (enable_private=False) 直接放行")

    # 5. 冷启动未入站缓存 -> 通过 get_all_streams 兜底解析
    res_cold_allow = await plugin.hook_before_post_process(response="你个傻逼", session_id="cold_allow_stream")
    assert res_cold_allow and "傻逼" not in res_cold_allow["modified_kwargs"]["response"]
    assert await plugin.hook_before_post_process(response="你个傻逼", session_id="cold_other_stream") is None
    assert await plugin.hook_before_post_process(response="你个傻逼", session_id="cold_priv_stream") is None
    print("[OK] 5. 冷启动通过 get_all_streams 兜底解析准确分流")

    # 6. 未知会话保守放行 & 黑名单优先于白名单
    assert await plugin.hook_before_post_process(response="你个傻逼", session_id="never_seen_sid") is None
    plugin._plugin_config_instance.filter.blacklist_groups = ["10001"]
    assert await plugin.hook_before_post_process(response="你个傻逼", session_id="sid_10001") is None
    print("[OK] 6. 未知会话保守放行 & 黑名单优先于白名单")

    print("ALL_SCOPE_TESTS_PASSED")


if __name__ == "__main__":
    asyncio.run(main())
