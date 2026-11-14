// 用**真实服务抓下来的**忙时队列快照驱动面板格式化函数，确认渲染文本正确。
//
// 为什么不用手搓的假数据：手搓的假数据永远恰好符合我写的解析逻辑，
// 证明不了"后端真实字段名与前端读取字段名一致"。这里读的是
// /voice/capabilities 在 5 个并发合成请求期间的真实返回。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const snap = JSON.parse(readFileSync(process.argv[2] || "_burst.json", "utf-8"));
const V = await import("../js/domains/voice/voice-status.js");

const q = V.describeQueue(snap);
const r = V.describeRoute({ engine: "audio8", rule: "plan-default", source: "方案预设(audio8_clone)", note: "x", chain: ["audio8"] });

console.log("queue  →", q.text);
console.log("route  →", r.text);
console.log("level  →", q.level);

assert.ok(/排队中 \d+ 条/.test(q.text), `必须含「排队中 N 条」，实际：${q.text}`);
assert.ok(q.text.includes(String(snap.depth)), `排队长必须与后端 depth(${snap.depth}) 一致`);
assert.ok(q.text.includes("正在合成 1 条"), `实际：${q.text}`);
assert.ok(q.text.includes(`上限 ${snap.max_depth}`));
assert.ok(q.busy === true);
// 真实快照里 avg_queue_wait_ms=857，应显示成 857ms
assert.ok(q.text.includes("平均等 857ms"), `实际：${q.text}`);

console.log("\nOK: 真实忙时快照渲染正确");
