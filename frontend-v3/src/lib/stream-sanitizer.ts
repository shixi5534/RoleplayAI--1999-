import { MOTION_DIRECTIVE } from "./utils";

/**
 * Stream sanitizer for SSE `chunk` events.
 *
 * The backend forwards every LLM token verbatim, so a chunk may be `" world"`
 * (leading space), `"    "` (indentation) or the first half of a motion
 * directive. Two things must hold while streaming:
 *
 *  1. whitespace is passed through untouched — English word gaps, code
 *     indentation and nested lists all live in the whitespace between tokens;
 *  2. `{动作: 微笑}` directives never reach the screen, even when the split
 *     between two chunks falls inside one.
 *
 * The sanitizer therefore only removes *complete* directives and holds back a
 * short, unclosed `{…` tail until the next chunk proves whether it is one. The
 * hold is bounded (length + no line break) so ordinary prose is never delayed
 * by more than one chunk; `flush()` releases whatever is held when the stream
 * ends.
 */

/** Longest unclosed `{…` tail that may be withheld; anything longer is plain text. */
const MAX_HELD_TAIL = 64;

export interface StreamSanitizer {
  /** Feed one chunk; returns the text that is safe to display right now. */
  push(text: string): string;
  /** Call when the stream ends: releases the held tail verbatim. */
  flush(): string;
  /** Takes the motion names found so far (empties the buffer). */
  takeMotions(): string[];
}

export function createStreamSanitizer(): StreamSanitizer {
  let pending = "";
  const motions: string[] = [];

  return {
    push(text: string): string {
      pending += text;
      pending = pending.replace(MOTION_DIRECTIVE, (_match, name: string) => {
        const motion = name.trim();
        if (motion) motions.push(motion);
        return "";
      });
      // A lone unclosed `{` may be the head of a directive cut in half by the
      // tokenizer: keep it back until the next chunk settles the question.
      const lastOpen = pending.lastIndexOf("{");
      if (lastOpen > pending.lastIndexOf("}")) {
        const tail = pending.slice(lastOpen);
        if (tail.length <= MAX_HELD_TAIL && !tail.includes("\n")) {
          const out = pending.slice(0, lastOpen);
          pending = tail;
          return out;
        }
      }
      const out = pending;
      pending = "";
      return out;
    },
    flush(): string {
      const out = pending;
      pending = "";
      return out;
    },
    takeMotions(): string[] {
      return motions.splice(0);
    },
  };
}
