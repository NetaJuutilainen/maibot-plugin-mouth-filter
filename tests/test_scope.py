"""分群白名单 / 黑名单 / 私聊开关单测。"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
    manifest = json.loads((PLUGIN_DIR / "_manifest.json").read_text(encoding="utf-8"))
    assert "chat.get_all_streams" in manifest["capabilities"]

    plugin = mod.MouthFilterPlugin()
    plugin._plugin_config_instance = mod.MouthFilterConfig()
    streams = [
        {"stream_id": "allow", "group_id": "10001", "is_group_session": True},
        {"session_id": "other", "group_id": 10002, "is_group_session": True},
        SimpleNamespace(stream_id="priv", group_id="", is_group_session=False),
    ]
    get_streams = AsyncMock(return_value=streams)
    plugin._ctx = SimpleNamespace(
        logger=DummyLogger(),
        chat=SimpleNamespace(get_all_streams=get_streams),
    )

    async def reply(sid: str, **kwargs):
        return await plugin.hook_before_post_process(response="你个傻逼", session_id=sid, **kwargs)

    cfg = plugin.config.filter
    assert cfg.whitelist_groups == cfg.blacklist_groups == []
    assert cfg.enable_private is True
    with patch.object(plugin, "_resolve_session_scope", new_callable=AsyncMock) as resolve:
        result = await reply("unknown")
        assert result and "傻逼" not in result["modified_kwargs"]["response"]
        resolve.assert_not_awaited()
    get_streams.assert_not_awaited()
    print("[OK] 1. 声明查流能力，默认配置直接过滤且不查流")

    plugin._plugin_config_instance = mod.MouthFilterConfig.model_validate(tomllib.loads("""
        [filter]
        whitelist_groups = [10001, " 10003 ", " "]
        blacklist_groups = [10003, " 10004 "]
    """))
    cfg = plugin.config.filter
    assert cfg.whitelist_groups == ["10001", "10003"]
    assert cfg.blacklist_groups == ["10003", "10004"]
    assert await reply("direct", group_id=10003) is None
    get_streams.assert_not_awaited()
    print("[OK] 2. 整型群号与空白归一化，直传群号免查流，黑名单优先")

    result = await reply(" allow ")
    assert result and result["action"] == "continue"
    assert "傻逼" not in result["modified_kwargs"]["response"]
    assert await reply("other") is None
    assert await reply("priv") is not None
    cfg.enable_private = False
    assert await reply("priv") is None
    get_streams.assert_awaited_once_with(platform="all_platforms")
    print("[OK] 3. 冷启动一次查全平台，群聊和私聊独立生效，复用缓存")

    cfg.whitelist_groups = []
    cfg.blacklist_groups = []
    assert await reply("priv") is None
    assert await reply("other") is not None
    cfg.enable_private = True
    cfg.blacklist_groups = ["10002"]
    assert await reply("other") is None
    assert await reply("allow") is not None
    get_streams.assert_awaited_once()
    print("[OK] 4. 仅关闭私聊、仅配置黑名单均可独立生效")

    cfg.whitelist_groups = ["10001"]
    get_streams.reset_mock()
    with patch.object(mod, "monotonic", return_value=100.0) as now:
        assert await reply("missing") is None
        now.return_value += 29
        assert await reply("missing") is None
        get_streams.assert_awaited_once()
        streams.append({"stream_id": "new", "group_id": "10001"})
        assert await reply("new") is not None
        assert get_streams.await_count == 2
        now.return_value += 1
        streams.append({"stream_id": "missing", "group_id": "10001"})
        assert await reply("missing") is not None
        assert get_streams.await_count == 3
    print("[OK] 5. 未知会话放行，同一会话冷却 30 秒，新会话即时查询")

    get_streams.reset_mock()
    get_streams.side_effect = [{"success": False, "error": "failed"}, RuntimeError("failed")]
    assert await reply("error_dict") is None
    assert await reply("error_dict") is None
    assert await reply("error_rpc") is None
    assert await reply("allow") is not None
    assert get_streams.await_count == 2
    print("[OK] 6. 非列表与异常按未知会话处理，保留已知映射")

    async def delayed_streams(*, platform):
        await asyncio.sleep(0)  # 模拟 RPC 等待，让并发回复同时遇到缓存未命中
        return [
            {"stream_id": "group_a", "group_id": "10001"},
            {"stream_id": "group_b", "group_id": "10002"},
        ]

    cfg.blacklist_groups = []
    get_streams.reset_mock()
    get_streams.side_effect = delayed_streams
    results = await asyncio.gather(reply("group_a"), reply("group_b"), reply("group_a"))
    assert [bool(result) for result in results] == [True, False, True]
    get_streams.assert_awaited_once_with(platform="all_platforms")
    get_streams.reset_mock()
    assert await asyncio.gather(reply("absent"), reply("absent")) == [None, None]
    get_streams.assert_awaited_once_with(platform="all_platforms")
    print("[OK] 7. 并发回复共享查流结果，同一未知会话只刷新一次")

    print("ALL_SCOPE_TESTS_PASSED")


if __name__ == "__main__":
    asyncio.run(main())
