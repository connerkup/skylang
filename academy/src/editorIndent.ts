export interface IndentEdit {
  nextValue: string;
  selectionStart: number;
  selectionEnd: number;
}

/**
 * Computes auto-indentation and outdent edits for Enter, Tab/Shift+Tab,
 * and leading-whitespace Backspace in the code editor.
 */
export function computeIndentEdit(
  value: string,
  start: number,
  end: number,
  key: string,
  shiftKey: boolean
): IndentEdit | null {
  if (key === "Enter") {
    const lineStart = value.lastIndexOf("\n", start - 1) + 1;
    const lineBefore = value.slice(lineStart, start);
    const baseIndent = lineBefore.match(/^[ \t]*/)?.[0] ?? "";
    const codeBefore = lineBefore.replace(/(?:#|\/\/).*$/, "").trimEnd();
    const opensBlock = codeBefore.endsWith(":") || codeBefore.endsWith("{");

    if (codeBefore.endsWith("{") && value[end] === "}") {
      const insert = "\n" + baseIndent + "  \n" + baseIndent;
      const cursor = start + 1 + baseIndent.length + 2;
      return {
        nextValue: value.slice(0, start) + insert + value.slice(end),
        selectionStart: cursor,
        selectionEnd: cursor,
      };
    }

    const nextIndent = opensBlock ? baseIndent + "  " : baseIndent;
    const insert = "\n" + nextIndent;
    const cursor = start + insert.length;
    return {
      nextValue: value.slice(0, start) + insert + value.slice(end),
      selectionStart: cursor,
      selectionEnd: cursor,
    };
  }

  if (key === "Tab") {
    if (!shiftKey && (start === end || !value.slice(start, end).includes("\n"))) {
      return {
        nextValue: value.slice(0, start) + "  " + value.slice(end),
        selectionStart: start + 2,
        selectionEnd: start + 2,
      };
    }

    const blockStart = value.lastIndexOf("\n", start - 1) + 1;
    const lineEndIdx = value.indexOf("\n", end);
    const blockEnd = lineEndIdx === -1 ? value.length : lineEndIdx;
    const block = value.slice(blockStart, blockEnd);
    const lines = block.split("\n");

    if (!shiftKey) {
      const indented = lines.map((ln) => "  " + ln).join("\n");
      return {
        nextValue: value.slice(0, blockStart) + indented + value.slice(blockEnd),
        selectionStart: start + 2,
        selectionEnd: end + 2 * lines.length,
      };
    }

    let firstRemoved = 0;
    let totalRemoved = 0;
    const outdented = lines.map((ln, idx) => {
      let removed = 0;
      if (ln.startsWith("  ")) removed = 2;
      else if (ln.startsWith(" ") || ln.startsWith("\t")) removed = 1;
      if (idx === 0) firstRemoved = removed;
      totalRemoved += removed;
      return ln.slice(removed);
    });

    if (totalRemoved === 0) return null;
    const newStart = Math.max(blockStart, start - firstRemoved);
    const newEnd = Math.max(newStart, end - totalRemoved);
    return {
      nextValue: value.slice(0, blockStart) + outdented.join("\n") + value.slice(blockEnd),
      selectionStart: newStart,
      selectionEnd: newEnd,
    };
  }

  if (key === "Backspace" && !shiftKey && start === end && start > 0) {
    const lineStart = value.lastIndexOf("\n", start - 1) + 1;
    const lineBefore = value.slice(lineStart, start);
    if (lineBefore.length >= 2 && /^ +$/.test(lineBefore)) {
      const remove = lineBefore.length % 2 === 0 ? 2 : 1;
      return {
        nextValue: value.slice(0, start - remove) + value.slice(end),
        selectionStart: start - remove,
        selectionEnd: start - remove,
      };
    }
  }

  return null;
}
