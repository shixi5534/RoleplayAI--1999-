import { describe, expect, it, vi } from "vitest";
import { createFrameCoalescer, type CancelFrame, type ScheduleFrame } from "./frame-coalescer";

/** Minimal manual frame clock: callbacks run only when the test ticks it. */
function createFrameClock() {
  let next = 1;
  const queue = new Map<number, () => void>();
  const schedule: ScheduleFrame = (cb) => {
    const id = next++;
    queue.set(id, cb);
    return id;
  };
  const cancel: CancelFrame = (id) => {
    queue.delete(id);
  };
  const tick = () => {
    const pending = [...queue.entries()];
    queue.clear();
    for (const [, cb] of pending) cb();
  };
  return { schedule, cancel, tick, size: () => queue.size };
}

describe("createFrameCoalescer", () => {
  it("coalesces many notifies into one flush per frame", () => {
    const clock = createFrameClock();
    const flush = vi.fn();
    const coalescer = createFrameCoalescer(flush, clock.schedule, clock.cancel);

    coalescer.notify();
    coalescer.notify();
    coalescer.notify();
    expect(clock.size()).toBe(1);
    expect(flush).not.toHaveBeenCalled();

    clock.tick();
    expect(flush).toHaveBeenCalledTimes(1);
    expect(coalescer.isPending()).toBe(false);

    coalescer.notify();
    clock.tick();
    expect(flush).toHaveBeenCalledTimes(2);
  });

  it("flushNow runs immediately and cancels the scheduled frame", () => {
    const clock = createFrameClock();
    const flush = vi.fn();
    const coalescer = createFrameCoalescer(flush, clock.schedule, clock.cancel);

    coalescer.notify();
    coalescer.flushNow();
    expect(flush).toHaveBeenCalledTimes(1);
    expect(clock.size()).toBe(0);

    clock.tick();
    expect(flush).toHaveBeenCalledTimes(1);
  });

  it("flushNow without a pending frame still flushes once", () => {
    const clock = createFrameClock();
    const flush = vi.fn();
    const coalescer = createFrameCoalescer(flush, clock.schedule, clock.cancel);
    coalescer.flushNow();
    expect(flush).toHaveBeenCalledTimes(1);
  });

  it("cancel drops the scheduled flush and silences later notifies", () => {
    const clock = createFrameClock();
    const flush = vi.fn();
    const coalescer = createFrameCoalescer(flush, clock.schedule, clock.cancel);

    coalescer.notify();
    coalescer.cancel();
    expect(clock.size()).toBe(0);
    clock.tick();
    coalescer.notify();
    clock.tick();
    expect(flush).not.toHaveBeenCalled();
  });
});
