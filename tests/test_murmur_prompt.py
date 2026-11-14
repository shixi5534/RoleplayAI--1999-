"""群飞粒子指令（murmuration）提示词接入测试。

覆盖三件事，全部围绕「默认零回归」这个前提：

1. 默认关闭：``build_roleplay_prompt`` / ``build_roleplay_messages`` 的输出
   与不传新参数时逐字节一致——这是接入任何新提示块最容易破坏的地方，
   所以用显式 ``baseline`` 对比而不是「包含/不包含某字符串」。
2. 开启后：块出现在正确位置（锚点之后、复读抑制之前），且模板里的 JSON
   花括号没有被 ``str.format`` 吃掉或抛 KeyError。
3. 编排器开关：``murmur_enabled`` 真的从构造函数一路传到提示词，
   关掉时一条 murmur 字样都不该出现在最终提示词里。

不测前端播放（那是 murmur-bridge 与库自身的职责）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from roleplay.core.orchestrator import ChatOrchestrator
from roleplay.core.persona_prompt import (
    build_murmur_block,
    build_roleplay_messages,
    build_roleplay_prompt,
)
from roleplay.core.emotion.detector import KeywordEmotionDetector
from roleplay.core.rag.memory import InMemoryVectorStore
from roleplay.models.chat import ChatRequest

CARD_PATH = Path(__file__).resolve().parents[1] / "data" / "characters" / "wu_ming_zhe.json"

# 复读抑制块用一个可识别的哨兵串，好断言「murmur 块排在它之前」。
REPETITION_SENTINEL = "【避免复读】SENTINEL-9f3a"


def _card_json() -> str:
    return CARD_PATH.read_text(encoding="utf-8")


def _prompt(**kwargs) -> str:
    base = dict(
        card_json=_card_json(),
        fallback_prompt=None,
        default_card=None,
        message="今天有点累。",
    )
    base.update(kwargs)
    return build_roleplay_prompt(**base)


# ===========================================================================
# 1. 默认关闭 → 逐字节零回归
# ===========================================================================

def test_murmur_off_by_default_byte_identical():
    """不传 murmur_enabled 与显式传 False 必须完全一致。"""
    implicit = _prompt()
    explicit = _prompt(murmur_enabled=False)
    assert implicit == explicit


def test_murmur_off_leaves_no_trace():
    """关闭时提示词里不允许出现任何指令痕迹（否则模型会自己猜格式）。"""
    text = _prompt(murmur_enabled=False)
    assert "murmur" not in text.lower()
    assert "```" not in text


def test_murmur_off_identical_with_repetition_block():
    """带复读抑制块时也必须零差异——顺带证明块的插入点没挪动旧块。"""
    a = _prompt(repetition_block=REPETITION_SENTINEL)
    b = _prompt(repetition_block=REPETITION_SENTINEL, murmur_enabled=False)
    assert a == b


def test_murmur_off_messages_layers_identical():
    """分层模式（P1-1）同样零回归：system_blocks 与 user_prefix 都要一致。"""
    kwargs = dict(
        card_json=_card_json(),
        fallback_prompt=None,
        default_card=None,
        message="今天有点累。",
    )
    a = build_roleplay_messages(**kwargs)
    b = build_roleplay_messages(**kwargs, murmur_enabled=False)
    assert a.system_blocks == b.system_blocks
    assert a.user_prefix == b.user_prefix


# ===========================================================================
# 2. 开启后 → 块内容与位置
# ===========================================================================

def test_murmur_block_builder_returns_empty_when_disabled():
    assert build_murmur_block(False) == ""
    assert build_murmur_block() == ""


def test_murmur_block_template_braces_survive():
    """模板包含 JSON 花括号——若误用 .format() 会抛 KeyError 或被吃掉。

    这里验证输出里确实有合法的 JSON 示例，把它抠出来解析一次。
    """
    block = build_murmur_block(True)
    assert block
    start = block.index('{"scatter"')
    end = block.index("}", block.index('"hold"')) + 1
    example = json.loads(block[start:end])
    assert example["assemble"]["number"] == -0.31
    assert example["hold"] == 1200


def test_murmur_enabled_appends_block():
    text = _prompt(murmur_enabled=True)
    assert "```murmur" in text
    assert "每轮最多一次" in text
    assert "不超过 8 个字符" in text


def test_murmur_block_sits_before_repetition_block():
    """复读抑制是本轮唯一的最末位块；murmur 不能把它压下去。

    若顺序反了，模型会先读到示例 JSON 再读到禁令，实测更容易照抄示例。
    """
    text = _prompt(repetition_block=REPETITION_SENTINEL, murmur_enabled=True)
    assert "```murmur" in text
    assert REPETITION_SENTINEL in text
    assert text.index("```murmur") < text.index(REPETITION_SENTINEL)


def test_murmur_block_absent_from_system_blocks_in_layers():
    """分层模式下块属于「输出格式契约」，应进 user_prefix（紧贴生成点），
    而不是挤进 system 人设块里。"""
    layers = build_roleplay_messages(
        card_json=_card_json(),
        fallback_prompt=None,
        default_card=None,
        message="今天有点累。",
        murmur_enabled=True,
    )
    assert "```murmur" in layers.user_prefix
    for block in layers.system_blocks:
        assert "```murmur" not in block


# ===========================================================================
# 3. 编排器开关真正接通
# ===========================================================================

def _orchestrator(**kwargs) -> ChatOrchestrator:
    return ChatOrchestrator(
        llm=None,
        emotion=KeywordEmotionDetector(),
        rag=InMemoryVectorStore(),
        character_repo=None,
        **kwargs,
    )


def _req() -> ChatRequest:
    return ChatRequest(
        message="今天有点累。",
        session_id="murmur-test",
        character_card=_card_json(),
    )


def _req_unlayered() -> ChatRequest:
    """不带角色卡的请求 → 走单 system 分支（默认 PromptConfig 未开分层）。

    无名者这张卡内嵌了 prompt_config.message_layering=true，所以带卡请求
    走的是分层分支；两条分支都要覆盖，否则「编排器接线」只验证了一半。
    """
    return ChatRequest(
        message="今天有点累。",
        session_id="murmur-test-unlayered",
        system_prompt="你是一个安静的叙述者。",
    )


def test_orchestrator_default_off():
    orch = _orchestrator()
    assert orch._murmur_enabled is False


def test_orchestrator_forwards_enabled_flag_layered():
    """分层分支（角色卡开 message_layering）：块在 user_prefix 里。"""
    orch = _orchestrator(murmur_enabled=True)
    assert orch._murmur_enabled is True

    _system, layers = orch._build_prompt(_req(), None, None, [], [], None)
    assert layers is not None, "无名者卡应走分层分支"
    assert "```murmur" in layers.user_prefix
    for block in layers.system_blocks:
        assert "```murmur" not in block


def test_orchestrator_forwards_enabled_flag_single_system():
    """单 system 分支：块直接落在返回的 prompt 串里。"""
    orch = _orchestrator(murmur_enabled=True)
    system_prompt, layers = orch._build_prompt(
        _req_unlayered(), None, None, [], [], None
    )
    assert layers is None, "无卡请求应走单 system 分支"
    assert "```murmur" in system_prompt


@pytest.mark.parametrize("layered", [True, False])
def test_orchestrator_disabled_prompt_has_no_block(layered):
    """两条分支都必须零痕迹。"""
    orch = _orchestrator(murmur_enabled=False)
    req = _req() if layered else _req_unlayered()
    system_prompt, layers = orch._build_prompt(req, None, None, [], [], None)

    text = (system_prompt or "") + "\n" + (layers.user_prefix if layers else "")
    if layers:
        text += "\n".join(layers.system_blocks)
    assert "```murmur" not in text
    assert "murmur" not in text.lower()
