// A very small Markdown renderer for assistant replies.
//
// It exists instead of a library for one reason: everything here is model
// output, and model output contains database values. A cell holding
// `<img src=x onerror=alert(1)>` is not hypothetical — it is just a string
// somebody typed into a CRM years ago. So this builds DOM nodes and assigns
// every leaf through `textContent`; `innerHTML` appears nowhere. Markup in the
// data renders as the text it is, and cannot execute.
//
// Supported, because it is what a data answer needs: pipe tables, bullet and
// numbered lists, headings, fenced code, **bold**, `code`. Deliberately absent:
// links, images, raw HTML — each would be an injection surface bought for
// nothing.

const BOLD_OR_CODE = /(\*\*[^*]+\*\*|`[^`]+`)/g;

/** Inline spans → text nodes plus <strong>/<code>. Never HTML. */
function inline(target, text) {
  for (const part of String(text).split(BOLD_OR_CODE)) {
    if (!part) continue;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      const strong = document.createElement("strong");
      strong.textContent = part.slice(2, -2);
      target.append(strong);
    } else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      const code = document.createElement("code");
      code.textContent = part.slice(1, -1);
      target.append(code);
    } else {
      target.append(document.createTextNode(part));
    }
  }
  return target;
}

const isTableRow = (line) => line.trim().startsWith("|") && line.includes("|", 1);
const isDivider = (line) => /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(line) && line.includes("-");

// `\|` is a pipe inside a value, not a cell boundary. A CRM note reading
// "paid | pending" would otherwise open an extra column and push every cell
// after it one place to the right — a quietly wrong table, which is worse than
// an obviously broken one.
function splitRow(line) {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split(/(?<!\\)\|/).map((cell) => cell.trim().replace(/\\\|/g, "|"));
}

function buildTable(lines) {
  const table = document.createElement("table");
  const [head, ...body] = lines;

  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const cell of splitRow(head)) {
    headRow.append(inline(document.createElement("th"), cell));
  }
  thead.append(headRow);
  table.append(thead);

  const tbody = document.createElement("tbody");
  for (const line of body) {
    const row = document.createElement("tr");
    for (const cell of splitRow(line)) {
      row.append(inline(document.createElement("td"), cell));
    }
    tbody.append(row);
  }
  table.append(tbody);

  // Wide results must scroll inside the bubble rather than stretching the page.
  const wrap = document.createElement("div");
  wrap.className = "table-wrap";
  wrap.append(table);
  return wrap;
}

function buildList(items, ordered) {
  const list = document.createElement(ordered ? "ol" : "ul");
  for (const item of items) {
    list.append(inline(document.createElement("li"), item));
  }
  return list;
}

/** Render Markdown into a fresh element. Safe to call on untrusted text. */
export function renderMarkdown(text) {
  const root = document.createElement("div");
  root.className = "md";
  const lines = String(text ?? "").split("\n");

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Fenced code — taken verbatim, never parsed.
    if (line.trim().startsWith("```")) {
      const body = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        body.push(lines[i]);
        i += 1;
      }
      i += 1;
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = body.join("\n");
      pre.append(code);
      root.append(pre);
      continue;
    }

    // Table: a header row, a divider, then body rows.
    if (isTableRow(line) && i + 1 < lines.length && isDivider(lines[i + 1])) {
      const block = [line];
      i += 2;
      while (i < lines.length && isTableRow(lines[i])) {
        block.push(lines[i]);
        i += 1;
      }
      root.append(buildTable(block));
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      const el = document.createElement(`h${Math.min(heading[1].length + 2, 6)}`);
      root.append(inline(el, heading[2]));
      i += 1;
      continue;
    }

    const bullet = /^\s*[-*+]\s+(.*)$/;
    const numbered = /^\s*\d+[.)]\s+(.*)$/;
    if (bullet.test(line) || numbered.test(line)) {
      const ordered = numbered.test(line);
      const pattern = ordered ? numbered : bullet;
      const items = [];
      while (i < lines.length && pattern.test(lines[i])) {
        items.push(lines[i].match(pattern)[1]);
        i += 1;
      }
      root.append(buildList(items, ordered));
      continue;
    }

    // Paragraph: consecutive plain lines, joined.
    const paragraph = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !isTableRow(lines[i]) &&
      !bullet.test(lines[i]) &&
      !numbered.test(lines[i]) &&
      !lines[i].trim().startsWith("```") &&
      !/^#{1,4}\s/.test(lines[i])
    ) {
      paragraph.push(lines[i].trim());
      i += 1;
    }
    root.append(inline(document.createElement("p"), paragraph.join(" ")));
  }

  return root;
}
