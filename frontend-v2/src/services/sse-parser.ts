export interface SSEEvent {
  event: string;
  data: string;
}

export function createSSEParser(onEvent: (event: SSEEvent) => void) {
  let buffer = "";

  function dispatch(block: string) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split(/\r\n|\n|\r/)) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
    }
    if (data.length && data.join("\n")) onEvent({ event, data: data.join("\n") });
  }

  return {
    feed(text: string) {
      buffer += text;
      let match: RegExpExecArray | null;
      const separator = /\r\n\r\n|\n\n|\r\r/g;
      while ((match = separator.exec(buffer))) {
        dispatch(buffer.slice(0, match.index));
        buffer = buffer.slice(match.index + match[0].length);
        separator.lastIndex = 0;
      }
    },
    finish() {
      if (buffer.trim()) dispatch(buffer);
      buffer = "";
    },
  };
}
