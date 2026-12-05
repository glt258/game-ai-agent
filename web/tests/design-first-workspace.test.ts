import assert from "node:assert/strict";
import {test} from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {DesignFirstMarkdownPreview} from "../features/combat-designer/DesignFirstWorkspace";

test("Design-first preview renders headings, lists and inline emphasis", () => {
  const markup = renderToStaticMarkup(createElement(DesignFirstMarkdownPreview, {
    markdown: "# 方案\n\n- **资源路径**\n- `E` 触发后消耗状态\n\n1. 审核\n2. 保存",
  }));

  assert.match(markup, /<h1><span>方案<\/span><\/h1>/);
  assert.match(markup, /<ul><li><strong>资源路径<\/strong><\/li>/);
  assert.match(markup, /<code>E<\/code><span> 触发后消耗状态<\/span>/);
  assert.match(markup, /<ol><li><span>审核<\/span><\/li><li><span>保存<\/span><\/li><\/ol>/);
});

test("Design-first preview renders user text as text, not markup", () => {
  const markup = renderToStaticMarkup(createElement(DesignFirstMarkdownPreview, {
    markdown: "<script>alert('not executable')</script>",
  }));

  assert.match(markup, /&lt;script&gt;/);
  assert.doesNotMatch(markup, /<script>/);
});
