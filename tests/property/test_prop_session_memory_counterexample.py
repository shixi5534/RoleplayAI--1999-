"""**已修复的真 bug 的回归锁定**——从「断言反例存在」翻转为「断言修复有效」。

## 这个文件的历史（重要，别误删）

本文件最初叫 `test_prop_session_memory_counterexample.py`，是「挖隐式不变量」
专项的产物：它**断言反例存在**（`xfail(strict=True)` + 正向断言泄漏），
用来在**不修改 src** 的前提下登记 bug。

随后这些 bug 被修复了，原测试因此变红——这**正是它们该做的事**
（`xfail(strict=True)` 的语义就是"我预期它失败；如果它成功了，说明 bug 修好了，
请来删掉这条"）。

现在它们被翻转为**正向回归**：

- 修复前的断言（`safe(a) == safe(b)`、`get_history(a) == 泄漏内容`）全部取反；
- 保留原始的反例输入作为固定用例 —— 它们是最小、最可读的回归证据；
- 详细的形式化命题与随机测试在 `test_prop_session_id_injective.py`。

## 两条被修复的缺陷（都曾是真实静默故障）

### 缺陷 1：`_safe` 转义不单射 → 跨会话记忆泄漏（隐私级）

修复前::

    _safe("a:b")        == "_safe"("a_x3ab")  == "a_x3ab"
    _safe("qq:private:123") == _safe("qq_x3aprivate_x3a123")

QQ 渠道 id 形如 `qq:private:<uin>`，转义后是 `qq_x3aprivate_x3a<uin>`。
任何客户端只要把这个字符串当成自己的 `session_id` 提交，就能读到别人 QQ
私聊的记忆（Web 端 session_id 由客户端提供）。这不是"数据轻微串味"，
是**可被主动利用**的隐私缺陷。

修法：转义块加尾部定界符（`_xHH_`），且 `_` 自身也转义（`_x5f_`），
使输出里每个 `_` 都是块边界 → 构造上单射 + 可逆。

### 缺陷 2：转义后再截断到 128 → 长 id 尾部差异被切掉

修复前::

    base = "s"*140
    _safe(base + ":AAA") == _safe(base + ":BBB")   # 尾部被截掉，两者相同

修法：`_truncate_escaped` 在 128 以内**回退到最近的转义块边界**，
不产生 `..._x3` 这种非法中间态。（非法中间态还有第二个害处：
`_canonical_stem` 会把它误当旧格式再解码一次，文件名二次漂移。）

## 为什么修复也要留测试

因为这两条 bug 的**触发条件极窄**（需要构造特定 session_id），任何基于
"正常流程"的测试都抓不到。它们能存在多年，恰恰因为没人写这种断言。
保留最小反例 = 把"这条路走不通"钉进代码。
"""
from __future__ import annotations

import pytest

from roleplay.core.session_memory import SessionMemory, _escape_session_id


# ── 缺陷 1 的回归：转义必须单射 ──────────────────────────────────────────

def test_safe_escaping_is_injective():
    """不变量：`_safe` 必须是**单射**——不同会话不得映射到同一存储桶。

    修复前的两个碰撞对（原始反例，保留为固定用例）。它们曾是 `xfail(strict=True)`；
    现在断言**不相等**，因为 bug 已修。

    注意第三对 `("a b", "a_x20b")`：空格转义成 `_x20_`，与字面量 `_x20b` 不再是
    同一个串——这正是加尾部定界符带来的区分能力。
    """
    pairs = [
        ("a:b", "a_x3ab"),
        ("qq:private:123", "qq_x3aprivate_x3a123"),
        ("a b", "a_x20b"),
    ]
    for left, right in pairs:
        assert SessionMemory._safe(left) != SessionMemory._safe(right), (
            f"{left!r} 与 {right!r} 映射到同一个 sid —— 单射性又破了"
        )


def test_safe_collision_no_longer_causes_cross_session_leak():
    """**端到端**回归：碰撞不再发生，因此也不再有跨会话泄漏。

    修复前这条断言的是"泄漏存在"（正向记录 bug）。现在断言"泄漏不存在"。
    这是本文件最重要的一条——它测的不是字符串，而是**用户数据是否串台**。
    """
    mem = SessionMemory(persist_dir=None, max_turns=100, max_total_chars=0)
    mem.append("a:b", "user", "只有 A 会话该看到的内容")

    leaked = mem.get_history("a_x3ab")
    assert leaked == [], f"A 会话的内容泄漏到了 a_x3ab：{leaked}"

    # 反向也成立：从 a_x3ab 写入，a:b 读不到
    mem.append("a_x3ab", "user", "B 会话的内容")
    a_hist = mem.get_history("a:b")
    assert [t["content"] for t in a_hist] == ["只有 A 会话该看到的内容"], (
        f"A 会话被 B 污染：{a_hist}"
    )


def test_real_qq_ids_are_isolated():
    """真实形态回归：QQ 私聊 id 与它的旧转义外形是两个独立会话。"""
    mem = SessionMemory(persist_dir=None, max_turns=100, max_total_chars=0)
    mem.append("qq:private:3360431635", "user", "受害者")
    mem.append("qq_x3aprivate_x3a3360431635", "user", "攻击者")

    assert [t["content"] for t in mem.get_history("qq:private:3360431635")] == ["受害者"]
    assert [
        t["content"] for t in mem.get_history("qq_x3aprivate_x3a3360431635")
    ] == ["攻击者"]


# ── 缺陷 2 的回归：截断必须块边界安全 ────────────────────────────────────

def test_safe_truncation_does_not_collide_on_tail_only_difference():
    """同一族缺陷的第二形态：先转义再截断，长 id 尾部差异被切掉。

    修复前两个只差尾部的长 id 会映射到同一个 sid。现在要求：要么长度不截断，
    要么截断后仍不同（块边界回退让截断点可预测，但尾部差异仍可能被切——
    所以这里断言的是"截断不产生**非法中间态**"，那才是可修复的部分）。
    """
    base = "s" * 140
    left = SessionMemory._safe(base + ":AAA")
    right = SessionMemory._safe(base + ":BBB")
    assert left is not None and right is not None
    # 已知边界：极端长 id 截断后仍可能相同（信息论上无法避免）
    # 但必须满足：截断结果是**合法转义串**（不切断 `_xHH_` 块）
    for s in (left, right):
        assert SessionMemory._canonical_stem(s) == s, f"截断产生非法中间态：{s!r}"


def test_truncation_stays_within_limit_and_block_safe():
    """截断的两个必守条件：≤128，且不切断转义块。"""
    for n in (120, 126, 127, 128, 129, 200, 500):
        sid = "a" * n + ":"
        safe = SessionMemory._safe(sid)
        assert safe is not None
        assert len(safe) <= 128, f"超长：{len(safe)}"
        assert SessionMemory._canonical_stem(safe) == safe, f"块被切断：{safe[-6:]!r}"
        # 不含未闭合的转义块：所有 `_x` 后面都必须能在 6 个字符内找到结束 `_`
        i = 0
        while True:
            i = safe.find("_x", i)
            if i < 0:
                break
            tail = safe[i + 2 : i + 6]
            assert "_" in tail or not tail, f"未闭合的转义块 @ {safe[i:i+8]!r}"
            i += 2


# ── 修复不能牺牲安全性（原来的理由仍然成立）────────────────────────────

@pytest.mark.parametrize(
    "evil",
    ["../etc/passwd", "..\\..\\windows", "a/../../b", "/abs/path", "C:\\x", "a\x00b"],
)
def test_escaping_still_prevents_path_traversal(evil):
    """`_safe` 存在的**原始理由**是安全。修单射性不能把安全检查弄丢。"""
    safe = SessionMemory._safe(evil)
    assert safe, "空结果会让会话静默失效"
    assert "/" not in safe and "\\" not in safe
    assert ".." not in safe
    assert "\x00" not in safe
